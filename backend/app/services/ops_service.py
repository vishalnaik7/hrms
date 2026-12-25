"""Operations data (Phase 15): background job runs, per-minute API metrics, the company operations
dashboard and the platform operations console.

Everything shown is read from the database; nothing is estimated. Platform views contain counts and
route names only: no employee data, payloads or error messages from companies.
"""

import functools
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, TypeVar

from sqlalchemy import Date, cast, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.models import (
    ApiMetric,
    Employee,
    IntegrationConnection,
    IntegrationDelivery,
    Notification,
    PayrollBatchJob,
    ReportRun,
    StoredFile,
    Tenant,
    TenantMembership,
    UserImport,
    WorkerJobRun,
    Workflow,
    WorkflowApproval,
    WorkflowExecution,
)

log = logging.getLogger("ops")
T = TypeVar("T")

JOB_RUN_RETENTION = timedelta(days=14)
METRIC_RETENTION = timedelta(days=30)
# Job passes that are always recorded (otherwise only failures and passes that did something).
ALWAYS_RECORDED = {"periodic"}
MAX_RANGE_DAYS = 92


def _now() -> datetime:
    return datetime.now(UTC)


# --- Background job runs -------------------------------------------------------------------------


@dataclass
class JobRun:
    processed: int = 0


@contextmanager
def job(name: str) -> Iterator[JobRun]:
    """Time one worker pass and record it (failures always; successes when they processed
    something or the job is in ``ALWAYS_RECORDED``). Recording never hides the job's own error."""
    run = JobRun()
    started = _now()
    t0 = time.perf_counter()
    error: str | None = None
    try:
        yield run
    except Exception as exc:
        error = type(exc).__name__[:120]
        raise
    finally:
        if error or run.processed or name in ALWAYS_RECORDED:
            try:
                with rls.system_session("worker: job runs") as db:
                    db.add(
                        WorkerJobRun(
                            job=name[:40],
                            started_at=started,
                            duration_ms=int((time.perf_counter() - t0) * 1000),
                            ok=error is None,
                            processed=int(run.processed),
                            error=error,
                        )
                    )
                    db.commit()
            except Exception:
                log.exception("could not record a job run")


def tracked(name: str) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Decorator for worker jobs: record each pass with ``job`` (processed = ``count_of(result)``)."""

    def deco(fn: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            with job(name) as run:
                result = fn(*args, **kwargs)
                run.processed = count_of(result)
                return result

        return wrapper

    return deco


def count_of(result: Any) -> int:
    """A job's "processed" count from its return value (an int, a tuple of ints or a dict of ints)."""
    if isinstance(result, bool):
        return int(result)
    if isinstance(result, int):
        return result
    if isinstance(result, (tuple, list)):
        return sum(count_of(x) for x in result)
    if isinstance(result, dict):
        return sum(count_of(v) for k, v in result.items() if k != "paused" and isinstance(v, (int, tuple, list, dict)))
    return 0


def purge_old(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    now = now or _now()
    jobs = getattr(
        db.execute(delete(WorkerJobRun).where(WorkerJobRun.started_at < now - JOB_RUN_RETENTION)), "rowcount", 0
    )
    metrics = getattr(db.execute(delete(ApiMetric).where(ApiMetric.bucket < now - METRIC_RETENTION)), "rowcount", 0)
    db.commit()
    return {"job_runs": jobs or 0, "api_metrics": metrics or 0}


# --- API metrics ---------------------------------------------------------------------------------

Key = tuple[datetime, str, uuid.UUID | None, str, str, int]


@dataclass
class _Buffer:
    lock: threading.Lock = field(default_factory=threading.Lock)
    data: dict[Key, list[int]] = field(default_factory=dict)
    last_flush: float = field(default_factory=time.monotonic)


_buffer = _Buffer()
FLUSH_SECONDS = 30


def observe(tenant_id: uuid.UUID | None, method: str, route: str, status: int, duration_ms: float) -> None:
    """Count one request (called by the request middleware; cheap, in memory)."""
    s = get_settings()
    if not s.api_metrics_enabled:
        return
    bucket = _now().replace(second=0, microsecond=0)
    key: Key = (bucket, str(tenant_id) if tenant_id else "-", tenant_id, method[:7], route[:200], status // 100)
    ms = int(duration_ms)
    flush_now = False
    with _buffer.lock:
        row = _buffer.data.get(key)
        if row is None:
            _buffer.data[key] = [1, ms, ms]
        else:
            row[0] += 1
            row[1] += ms
            row[2] = max(row[2], ms)
        if time.monotonic() - _buffer.last_flush >= FLUSH_SECONDS:
            _buffer.last_flush = time.monotonic()
            flush_now = True
    if flush_now:
        threading.Thread(target=flush, name="api-metrics-flush", daemon=True).start()


def take() -> dict[Key, list[int]]:
    with _buffer.lock:
        data, _buffer.data = _buffer.data, {}
        return data


def write(db: Session, data: dict[Key, list[int]]) -> int:
    """Add counted requests to ``api_metrics`` (upsert per minute and route)."""
    for (bucket, scope, tenant_id, method, route, status_class), (n, total, peak) in data.items():
        stmt = pg_insert(ApiMetric).values(
            bucket=bucket,
            scope=scope,
            tenant_id=tenant_id,
            method=method,
            route=route,
            status_class=status_class,
            count=n,
            total_ms=total,
            max_ms=peak,
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["bucket", "scope", "method", "route", "status_class"],
                set_={
                    "count": ApiMetric.count + stmt.excluded.count,
                    "total_ms": ApiMetric.total_ms + stmt.excluded.total_ms,
                    "max_ms": func.greatest(ApiMetric.max_ms, stmt.excluded.max_ms),
                },
            )
        )
    return len(data)


def flush() -> int:
    data = take()
    if not data:
        return 0
    try:
        with rls.system_session("api metrics") as db:
            n = write(db, data)
            db.commit()
            return n
    except Exception:
        log.exception("could not store API metrics")
        return 0


# --- Shared helpers ------------------------------------------------------------------------------


def _range(date_from: date | None, date_to: date | None) -> tuple[datetime, datetime]:
    end_day = date_to or _now().date()
    start_day = date_from or (end_day - timedelta(days=29))
    if start_day > end_day:
        raise ValidationFailedError("The start date is after the end date", details=[{"field": "date_from"}])
    if (end_day - start_day).days > MAX_RANGE_DAYS:
        raise ValidationFailedError(f"Choose at most {MAX_RANGE_DAYS} days", details=[{"field": "date_from"}])
    start = datetime(start_day.year, start_day.month, start_day.day, tzinfo=UTC)
    end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=UTC) + timedelta(days=1)
    return start, end


def _counts(rows: Any) -> dict[Any, int]:
    return {k: int(v or 0) for k, v in rows}


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _api_summary(db: Session, conditions: list[Any], start: datetime) -> dict[str, Any]:
    day = cast(ApiMetric.bucket, Date)
    rows = db.execute(
        select(
            day,
            func.sum(ApiMetric.count),
            func.sum(ApiMetric.count).filter(ApiMetric.status_class == 5),
            func.sum(ApiMetric.count).filter(ApiMetric.status_class == 4),
            func.sum(ApiMetric.total_ms),
            func.max(ApiMetric.max_ms),
        )
        .where(*conditions)
        .group_by(day)
        .order_by(day)
    ).all()
    trend = [
        {
            "date": d,
            "requests": int(n or 0),
            "server_errors": int(e5 or 0),
            "client_errors": int(e4 or 0),
            "avg_ms": round(int(total or 0) / int(n), 1) if n else None,
            "max_ms": peak,
        }
        for d, n, e5, e4, total, peak in rows
    ]
    slow = db.execute(
        select(
            ApiMetric.method,
            ApiMetric.route,
            func.sum(ApiMetric.count),
            func.sum(ApiMetric.total_ms),
            func.max(ApiMetric.max_ms),
            func.sum(ApiMetric.count).filter(ApiMetric.status_class == 5),
        )
        .where(*conditions)
        .group_by(ApiMetric.method, ApiMetric.route)
        .order_by((func.sum(ApiMetric.total_ms) / func.nullif(func.sum(ApiMetric.count), 0)).desc())
        .limit(10)
    ).all()
    total_requests = sum(t["requests"] for t in trend)
    total_errors = sum(t["server_errors"] for t in trend)
    return {
        "requests": total_requests,
        "server_errors": total_errors,
        "server_error_rate": _pct(total_errors, total_requests),
        "trend": trend,
        "slowest_routes": [
            {
                "method": m,
                "route": r,
                "requests": int(n or 0),
                "avg_ms": round(int(t or 0) / int(n), 1) if n else None,
                "max_ms": peak,
                "server_errors": int(e or 0),
            }
            for m, r, n, t, peak, e in slow
        ],
        "collected_since": db.scalar(select(func.min(ApiMetric.bucket)).where(*conditions[1:]))
        if len(conditions) > 1
        else None,
        "window_start": start,
    }


# --- Company operations dashboard ----------------------------------------------------------------


def overview(
    db: Session,
    ctx: AuthContext,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    if not ctx.has(Perm.OPERATIONS_READ):
        raise PermissionDeniedError("You cannot view the operations dashboard")
    start, end = _range(date_from, date_to)
    t = ctx.tenant_id
    now = _now()
    in_dept = (
        WorkflowExecution.employee_id.in_(
            select(Employee.id).where(Employee.tenant_id == t, Employee.department_id == department_id)
        )
        if department_id
        else None
    )

    # Workflows: runs started in the window, by status; per workflow failure counts.
    run_cond = [
        WorkflowExecution.tenant_id == t,
        WorkflowExecution.created_at >= start,
        WorkflowExecution.created_at < end,
    ]
    if in_dept is not None:
        run_cond.append(in_dept)
    by_status = _counts(
        db.execute(
            select(WorkflowExecution.status, func.count()).where(*run_cond).group_by(WorkflowExecution.status)
        ).all()
    )
    finished = by_status.get("succeeded", 0) + by_status.get("failed", 0)
    failing = db.execute(
        select(Workflow.id, Workflow.name, func.count())
        .join(WorkflowExecution, WorkflowExecution.workflow_id == Workflow.id)
        .where(*run_cond, WorkflowExecution.status == "failed")
        .group_by(Workflow.id, Workflow.name)
        .order_by(func.count().desc())
        .limit(5)
    ).all()

    # Approvals: pending now, overdue now (SLA breaches), and decided in the window.
    appr = [WorkflowApproval.tenant_id == t]
    if department_id:
        appr.append(
            WorkflowApproval.employee_id.in_(
                select(Employee.id).where(Employee.tenant_id == t, Employee.department_id == department_id)
            )
        )
    pending, overdue, oldest = db.execute(
        select(
            func.count().filter(WorkflowApproval.status == "pending"),
            func.count().filter(WorkflowApproval.status == "pending", WorkflowApproval.due_at < now),
            func.min(WorkflowApproval.created_at).filter(WorkflowApproval.status == "pending"),
        ).where(*appr)
    ).one()
    decided_cond = [*appr, WorkflowApproval.decided_at >= start, WorkflowApproval.decided_at < end]
    decided, on_time, escalated = db.execute(
        select(
            func.count(),
            func.count().filter(
                WorkflowApproval.due_at.is_(None) | (WorkflowApproval.decided_at <= WorkflowApproval.due_at)
            ),
            func.count().filter(WorkflowApproval.status == "escalated"),
        ).where(*decided_cond)
    ).one()

    # Integrations and webhook deliveries (company-wide; not department-specific).
    conns = _counts(
        db.execute(
            select(IntegrationConnection.status, func.count())
            .where(IntegrationConnection.tenant_id == t)
            .group_by(IntegrationConnection.status)
        ).all()
    )
    disabled = (
        db.scalar(
            select(func.count())
            .select_from(IntegrationConnection)
            .where(IntegrationConnection.tenant_id == t, IntegrationConnection.enabled.is_(False))
        )
        or 0
    )
    dcond = [
        IntegrationDelivery.tenant_id == t,
        IntegrationDelivery.created_at >= start,
        IntegrationDelivery.created_at < end,
    ]
    dstat = _counts(
        db.execute(
            select(IntegrationDelivery.status, func.count()).where(*dcond).group_by(IntegrationDelivery.status)
        ).all()
    )
    dsettled = dstat.get("succeeded", 0) + dstat.get("failed", 0)

    # Notifications (e-mail and push copies created in the window).
    ncond = [Notification.tenant_id == t, Notification.created_at >= start, Notification.created_at < end]
    email = _counts(
        db.execute(
            select(Notification.email_status, func.count())
            .where(*ncond, Notification.email_status.is_not(None))
            .group_by(Notification.email_status)
        ).all()
    )
    push = _counts(
        db.execute(
            select(Notification.push_status, func.count())
            .where(*ncond, Notification.push_status.is_not(None))
            .group_by(Notification.push_status)
        ).all()
    )
    in_app = db.scalar(select(func.count()).select_from(Notification).where(*ncond)) or 0

    # Background jobs of this company that failed in the window.
    def failed(model: Any, status_col: Any, failed_value: str, ts: Any) -> int:
        return (
            db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.tenant_id == t, status_col == failed_value, ts >= start, ts < end)
            )
            or 0
        )

    jobs = {
        "report_runs": failed(ReportRun, ReportRun.status, "failed", ReportRun.created_at),
        "user_imports": failed(UserImport, UserImport.status, "failed", UserImport.created_at),
        "payroll_batches": failed(PayrollBatchJob, PayrollBatchJob.status, "failed", PayrollBatchJob.created_at),
        "file_scans": failed(StoredFile, StoredFile.scan_status, "scan_failed", StoredFile.created_at),
        "workflow_runs": by_status.get("failed", 0),
    }

    api = _api_summary(db, [ApiMetric.tenant_id == t, ApiMetric.bucket >= start, ApiMetric.bucket < end], start)
    return {
        "generated_at": now,
        "date_from": start.date(),
        "date_to": (end - timedelta(days=1)).date(),
        "department_id": department_id,
        "workflows": {
            "runs": sum(by_status.values()),
            "by_status": by_status,
            "success_rate": _pct(by_status.get("succeeded", 0), finished),
            "most_failing": [{"workflow_id": i, "name": n, "failed": c} for i, n, c in failing],
        },
        "approvals": {
            "pending": pending,
            "overdue": overdue,
            "oldest_pending_at": oldest,
            "decided": decided,
            "decided_on_time_rate": _pct(on_time, decided),
            "escalated": escalated,
        },
        "integrations": {
            "connections": sum(conns.values()),
            "by_status": conns,
            "disabled": disabled,
        },
        "webhooks": {
            "deliveries": sum(dstat.values()),
            "by_status": dstat,
            "success_rate": _pct(dstat.get("succeeded", 0), dsettled),
        },
        "notifications": {
            "in_app": in_app,
            "email": email,
            "email_failure_rate": _pct(email.get("failed", 0), email.get("sent", 0) + email.get("failed", 0)),
            "push": push,
        },
        "background_jobs": {"failed": jobs, "total_failed": sum(jobs.values())},
        "api": api,
        "notes": [
            "Department filter applies to workflow runs and approvals; other sections are company-wide.",
            "API metrics are collected from the moment Phase 15 was deployed; earlier days show no data.",
        ],
    }


# --- Platform operations -------------------------------------------------------------------------


def _require_platform(ctx: Any) -> None:
    if not ctx.has(Perm.PLATFORM_OPERATIONS_READ):
        raise PermissionDeniedError("You cannot view platform operations")


def platform_overview(db: Session, ctx: Any, *, days: int = 7) -> dict[str, Any]:
    """Aggregates across companies. Reads companies' delivery and notification tables only as counts
    (system scope for those statements); no payloads, names or messages leave this function."""
    _require_platform(ctx)
    if not 1 <= days <= 30:
        raise ValidationFailedError("Choose between 1 and 30 days", details=[{"field": "days"}])
    now = _now()
    since = now - timedelta(days=days)

    jobs = db.execute(
        select(
            WorkerJobRun.job,
            func.count(),
            func.count().filter(WorkerJobRun.ok.is_(False)),
            func.max(WorkerJobRun.started_at),
            func.max(WorkerJobRun.started_at).filter(WorkerJobRun.ok.is_(False)),
            func.avg(WorkerJobRun.duration_ms),
            func.max(WorkerJobRun.duration_ms),
            func.sum(WorkerJobRun.processed),
        )
        .where(WorkerJobRun.started_at >= since)
        .group_by(WorkerJobRun.job)
        .order_by(WorkerJobRun.job)
    ).all()
    recent_failures = db.execute(
        select(WorkerJobRun.job, WorkerJobRun.started_at, WorkerJobRun.error)
        .where(WorkerJobRun.ok.is_(False), WorkerJobRun.started_at >= since)
        .order_by(WorkerJobRun.started_at.desc())
        .limit(20)
    ).all()
    last_periodic = db.scalar(select(func.max(WorkerJobRun.started_at)).where(WorkerJobRun.job == "periodic"))

    with rls.elevated(db, "platform operations: aggregate counts"):
        tenant_rows = db.execute(select(Tenant.id, Tenant.name, Tenant.slug, Tenant.status).order_by(Tenant.name)).all()
        members = _counts(
            db.execute(
                select(TenantMembership.tenant_id, func.count())
                .where(TenantMembership.status == "active")
                .group_by(TenantMembership.tenant_id)
            ).all()
        )
        employees = _counts(db.execute(select(Employee.tenant_id, func.count()).group_by(Employee.tenant_id)).all())
        failed_deliveries = _counts(
            db.execute(
                select(IntegrationDelivery.tenant_id, func.count())
                .where(IntegrationDelivery.status == "failed", IntegrationDelivery.created_at >= since)
                .group_by(IntegrationDelivery.tenant_id)
            ).all()
        )
        pending_deliveries = (
            db.scalar(
                select(func.count()).select_from(IntegrationDelivery).where(IntegrationDelivery.status == "pending")
            )
            or 0
        )
        conn_status = _counts(
            db.execute(select(IntegrationConnection.status, func.count()).group_by(IntegrationConnection.status)).all()
        )
        failed_email = _counts(
            db.execute(
                select(Notification.tenant_id, func.count())
                .where(Notification.email_status == "failed", Notification.created_at >= since)
                .group_by(Notification.tenant_id)
            ).all()
        )
        failed_push = _counts(
            db.execute(
                select(Notification.tenant_id, func.count())
                .where(Notification.push_status == "failed", Notification.created_at >= since)
                .group_by(Notification.tenant_id)
            ).all()
        )
        failed_runs = _counts(
            db.execute(
                select(WorkflowExecution.tenant_id, func.count())
                .where(WorkflowExecution.status == "failed", WorkflowExecution.created_at >= since)
                .group_by(WorkflowExecution.tenant_id)
            ).all()
        )
        api: dict[Any, tuple[int, int]] = {
            tid: (int(n or 0), int(e or 0))
            for tid, n, e in db.execute(
                select(
                    ApiMetric.tenant_id,
                    func.sum(ApiMetric.count),
                    func.sum(ApiMetric.count).filter(ApiMetric.status_class == 5),
                )
                .where(ApiMetric.bucket >= since)
                .group_by(ApiMetric.tenant_id)
            ).all()
        }
        api_summary = _api_summary(db, [ApiMetric.bucket >= since], since)

    tenants = []
    for tid, name, slug, status in tenant_rows:
        requests, errors = api.get(tid, (0, 0))
        issues = failed_deliveries.get(tid, 0) + failed_email.get(tid, 0) + failed_runs.get(tid, 0)
        rate = _pct(errors, requests)
        health = "ok"
        if status != "active":
            health = "inactive"
        elif (rate or 0) >= 5 or issues >= 50:
            health = "attention"
        elif errors or issues:
            health = "warnings"
        tenants.append(
            {
                "tenant_id": tid,
                "name": name,
                "slug": slug,
                "status": status,
                "health": health,
                "active_users": members.get(tid, 0),
                "employees": employees.get(tid, 0),
                "requests": requests,
                "server_errors": errors,
                "server_error_rate": rate,
                "failed_deliveries": failed_deliveries.get(tid, 0),
                "failed_emails": failed_email.get(tid, 0),
                "failed_pushes": failed_push.get(tid, 0),
                "failed_workflow_runs": failed_runs.get(tid, 0),
            }
        )
    order = {"attention": 0, "warnings": 1, "ok": 2, "inactive": 3}
    tenants.sort(key=lambda r: (order[r["health"]], -r["requests"]))
    return {
        "generated_at": now,
        "days": days,
        "worker": {
            "last_periodic_pass": last_periodic,
            "stale": last_periodic is None or last_periodic < now - timedelta(minutes=30),
            "jobs": [
                {
                    "job": j,
                    "runs": int(n),
                    "failures": int(f),
                    "last_run_at": last,
                    "last_failure_at": last_fail,
                    "avg_ms": round(float(avg), 1) if avg is not None else None,
                    "max_ms": peak,
                    "processed": int(p or 0),
                }
                for j, n, f, last, last_fail, avg, peak, p in jobs
            ],
            "recent_failures": [{"job": j, "at": at, "error": e} for j, at, e in recent_failures],
        },
        "integrations": {"connections_by_status": conn_status, "pending_deliveries": pending_deliveries},
        "totals": {
            "failed_deliveries": sum(failed_deliveries.values()),
            "failed_emails": sum(failed_email.values()),
            "failed_pushes": sum(failed_push.values()),
            "failed_workflow_runs": sum(failed_runs.values()),
        },
        "api": api_summary,
        "tenants": tenants,
    }
