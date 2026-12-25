"""Phase 17 platform tenant administration: per-company usage, health indicators and the
platform administration history for one company.

Platform administrators never see a company's employee data. Everything here is a count, a
sum, a status or a timestamp, read in one named, elevated statement block. No names, e-mails,
payloads or messages leave this module. The administration history lists platform audit
entries, which are written by the platform console itself, about this company or its
subscription.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.billing import entitlements, usage
from app.core.context import PlatformContext
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.db import rls
from app.models import (
    ApiMetric,
    AuditLog,
    Employee,
    IntegrationDelivery,
    MembershipStatus,
    PayrollRun,
    Plan,
    PlanVersion,
    ReportRun,
    StoredFile,
    Subscription,
    Tenant,
    TenantMembership,
    User,
    WorkflowExecution,
)
from app.schemas.common import Page
from app.schemas.dashboard import AuditLogOut
from app.services import audit_service

WINDOW_DAYS = 30
API_WINDOW_DAYS = 7


def _require(ctx: PlatformContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You are not allowed to do this")


def _by_status(db: Session, model: Any, tenant_id: uuid.UUID, since: datetime) -> dict[str, int]:
    rows = db.execute(
        select(model.status, func.count())
        .where(model.tenant_id == tenant_id, model.created_at >= since)
        .group_by(model.status)
    ).all()
    return {status: n for status, n in rows}


def usage_report(db: Session, ctx: PlatformContext, tenant_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx, Perm.PLATFORM_TENANTS_READ)
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFoundError("Company not found")
    now = datetime.now(UTC)
    since = now - timedelta(days=WINDOW_DAYS)
    api_since = now - timedelta(days=API_WINDOW_DAYS)
    with rls.elevated(db, "platform tenant usage: counts only"):
        employees = (
            db.scalar(
                select(func.count())
                .select_from(Employee)
                .where(Employee.tenant_id == tenant_id, Employee.archived_at.is_(None))
            )
            or 0
        )
        users = (
            db.scalar(
                select(func.count())
                .select_from(TenantMembership)
                .where(TenantMembership.tenant_id == tenant_id, TenantMembership.status == MembershipStatus.ACTIVE)
            )
            or 0
        )
        files, storage_bytes = db.execute(
            select(func.count(), func.coalesce(func.sum(StoredFile.size_bytes), 0)).where(
                StoredFile.tenant_id == tenant_id
            )
        ).one()
        api = db.execute(
            select(
                func.coalesce(func.sum(ApiMetric.count), 0),
                func.coalesce(func.sum(ApiMetric.count).filter(ApiMetric.status_class == 5), 0),
                func.coalesce(func.sum(ApiMetric.count).filter(ApiMetric.status_class == 4), 0),
                func.coalesce(func.sum(ApiMetric.total_ms), 0),
                func.max(ApiMetric.bucket),
            ).where(ApiMetric.tenant_id == tenant_id, ApiMetric.bucket >= api_since)
        ).one()
        workflows = _by_status(db, WorkflowExecution, tenant_id, since)
        reports = _by_status(db, ReportRun, tenant_id, since)
        payroll = _by_status(db, PayrollRun, tenant_id, since)
        deliveries = _by_status(db, IntegrationDelivery, tenant_id, since)
        sub_row = db.execute(
            select(Subscription.id, Subscription.status, Plan.name, Plan.code, Subscription.current_period_end)
            .join(PlanVersion, PlanVersion.id == Subscription.plan_version_id)
            .join(Plan, Plan.id == PlanVersion.plan_id)
            .where(Subscription.tenant_id == tenant_id)
        ).first()
        ents = entitlements.load(db, tenant_id, now=now)
        lines = usage.report(db, tenant_id, now=now)

    requests, server_errors, client_errors, total_ms, last_request = api
    requests = int(requests)
    server_error_rate = round(int(server_errors) * 100 / requests, 2) if requests else None
    limits = [
        {
            "key": line.key,
            "used": line.used,
            "limit": line.limit,
            "enforced": line.enforced,
            "overridden": line.overridden,
            "warning": line.warning,
        }
        for line in lines
    ]

    # Health indicators: each is a fact with a threshold, not a score.
    indicators: list[dict[str, Any]] = []

    def flag(key: str, status: str, detail: str) -> None:
        indicators.append({"key": key, "status": status, "detail": detail})

    flag(
        "tenant_status",
        "ok" if tenant.status == "active" else "critical",
        f"Company is {tenant.status}",
    )
    sub_status = sub_row.status if sub_row else None
    flag(
        "subscription",
        "ok" if sub_status in ("active", "trialing") else ("warning" if sub_status else "critical"),
        f"Subscription is {sub_status or 'missing'}",
    )
    flag(
        "api_errors",
        "ok"
        if server_error_rate is None or server_error_rate < 1
        else ("warning" if server_error_rate < 5 else "critical"),
        f"Server errors: {server_error_rate or 0}% of {requests} requests in {API_WINDOW_DAYS} days",
    )
    failed_runs = workflows.get("failed", 0)
    flag(
        "workflows",
        "ok" if failed_runs == 0 else "warning",
        f"{failed_runs} failed workflow run(s) in {WINDOW_DAYS} days",
    )
    failed_deliveries = deliveries.get("failed", 0)
    flag(
        "integrations",
        "ok" if failed_deliveries == 0 else "warning",
        f"{failed_deliveries} failed integration deliveries in {WINDOW_DAYS} days",
    )
    pressure = [line for line in limits if line["warning"] != "ok"]
    flag(
        "limits",
        "ok" if not pressure else ("critical" if any(p["warning"] == "over" for p in pressure) else "warning"),
        ", ".join(f"{p['key']}: {p['used']}/{p['limit']}" for p in pressure) or "All usage below 80 % of limits",
    )

    return {
        "tenant_id": tenant.id,
        "generated_at": now,
        "window_days": WINDOW_DAYS,
        "api_window_days": API_WINDOW_DAYS,
        "employees": int(employees),
        "active_users": int(users),
        "storage": {"files": int(files), "bytes": int(storage_bytes)},
        "api": {
            "requests": requests,
            "server_errors": int(server_errors),
            "client_errors": int(client_errors),
            "server_error_rate_pct": server_error_rate,
            "avg_ms": round(int(total_ms) / requests, 1) if requests else None,
            "last_request_at": last_request,
        },
        "jobs": {
            "workflow_runs": workflows,
            "report_runs": reports,
            "payroll_runs": payroll,
            "integration_deliveries": deliveries,
        },
        "subscription": {
            "status": sub_status,
            "plan": sub_row.name if sub_row else None,
            "plan_code": sub_row.code if sub_row else None,
            "current_period_end": sub_row.current_period_end if sub_row else None,
        },
        "entitlements": {
            "features": sorted(ents.features),
            "granted_by_override": sorted(ents.granted_overrides),
            "removed_by_override": sorted(ents.revoked_overrides),
        },
        "limits": limits,
        "health": {
            "status": "critical"
            if any(i["status"] == "critical" for i in indicators)
            else ("warning" if any(i["status"] == "warning" for i in indicators) else "ok"),
            "indicators": indicators,
        },
    }


def admin_history(
    db: Session, ctx: PlatformContext, tenant_id: uuid.UUID, *, page: int = 1, page_size: int = 25
) -> Page[AuditLogOut]:
    """Platform audit entries about this company or its subscription (status changes, plan
    changes, overrides, suspensions, notes), newest first."""
    _require(ctx, Perm.PLATFORM_AUDIT_READ)
    if db.get(Tenant, tenant_id) is None:
        raise NotFoundError("Company not found")
    sub_id = db.scalar(select(Subscription.id).where(Subscription.tenant_id == tenant_id))
    keys = [str(tenant_id), *([str(sub_id)] if sub_id else [])]
    condition = (
        AuditLog.tenant_id.is_(None),
        or_(AuditLog.resource_id.in_(keys), AuditLog.meta["tenant_id"].astext == str(tenant_id)),
    )
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*condition)) or 0
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(*condition)
        .order_by(AuditLog.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return Page.build([audit_service._out(log, email) for log, email in rows], total, page, page_size)
