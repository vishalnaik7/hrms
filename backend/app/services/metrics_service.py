"""Phase 16: machine-readable operational metrics (Prometheus text exposition format 0.0.4).

Served by ``GET /health/metrics`` behind METRICS_TOKEN. The numbers are platform-wide aggregates
read in system scope:

- request counts and latency from the Phase 15 ``api_metrics`` table;
- queue depths and oldest-item ages;
- worker job health from ``worker_job_runs``;
- database connection, size and readiness figures.

No metric carries a company id, a name, an e-mail address or any record content. Labels are fixed
strings (status class, queue name, job name). Prometheus scrapes this endpoint; the alert rules in
``infra/monitoring/alerts.yml`` are written against these names.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis import get_redis
from app.db import rls

# Queue name -> (count SQL, oldest-item timestamp SQL). Fixed statements, no user input.
_QUEUES: dict[str, tuple[str, str | None]] = {
    "domain_events": (
        "SELECT count(*) FROM domain_events WHERE status = 'pending'",
        "SELECT min(occurred_at) FROM domain_events WHERE status = 'pending'",
    ),
    "workflow_executions": (
        "SELECT count(*) FROM workflow_executions WHERE status = 'queued'",
        "SELECT min(created_at) FROM workflow_executions WHERE status = 'queued'",
    ),
    "integration_deliveries": (
        "SELECT count(*) FROM integration_deliveries WHERE status = 'pending'",
        "SELECT min(created_at) FROM integration_deliveries WHERE status = 'pending'",
    ),
    "notification_email": (
        "SELECT count(*) FROM notifications WHERE email_status = 'pending'",
        "SELECT min(created_at) FROM notifications WHERE email_status = 'pending'",
    ),
    "notification_push": (
        "SELECT count(*) FROM notifications WHERE push_status = 'pending'",
        "SELECT min(created_at) FROM notifications WHERE push_status = 'pending'",
    ),
    "user_imports": (
        "SELECT count(*) FROM user_imports WHERE status IN ('queued', 'processing')",
        "SELECT min(created_at) FROM user_imports WHERE status IN ('queued', 'processing')",
    ),
    "payroll_runs": ("SELECT count(*) FROM payroll_runs WHERE status = 'processing'", None),
}


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class _Writer:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self._declared: set[str] = set()

    def metric(self, name: str, kind: str, help_text: str, samples: Iterable[tuple[dict[str, str], float]]) -> None:
        if name not in self._declared:
            self.lines.append(f"# HELP {name} {help_text}")
            self.lines.append(f"# TYPE {name} {kind}")
            self._declared.add(name)
        for labels, value in samples:
            label_text = ",".join(f'{k}="{_esc(v)}"' for k, v in sorted(labels.items()))
            rendered = repr(float(value)) if not float(value).is_integer() else str(int(value))
            self.lines.append(f"{name}{{{label_text}}} {rendered}" if label_text else f"{name} {rendered}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _age(now: datetime, ts: Any) -> float:
    if ts is None:
        return 0.0
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return max(0.0, (now - ts).total_seconds())


def collect(db: Session | None = None) -> str:
    """Render all metrics. ``db`` is for tests; normally a system-scope session is opened."""
    if db is not None:
        return _collect(db)
    with rls.system_session("metrics endpoint: aggregate counts") as session:
        return _collect(session)


def _collect(db: Session) -> str:
    s = get_settings()
    w = _Writer()
    now = datetime.now(UTC)
    started = time.perf_counter()

    w.metric(
        "hrms_build_info",
        "gauge",
        "Release and environment of the API serving this scrape.",
        [({"version": s.app_version, "environment": s.environment}, 1)],
    )

    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - reported as a metric
        db_ok = False
        db.rollback()
    w.metric("hrms_db_up", "gauge", "1 when PostgreSQL answers.", [({}, 1 if db_ok else 0)])

    client = get_redis()
    if client is not None:
        try:
            client.ping()
            redis_up = 1
        except Exception:  # noqa: BLE001
            redis_up = 0
        w.metric(
            "hrms_redis_up",
            "gauge",
            "1 when Redis answers (0 = rate limits and caches fall back).",
            [({}, redis_up)],
        )

    if not db_ok:
        return w.text()

    # Connections to this database by state. Rows of other roles show a NULL state unless the
    # application role has pg_read_all_stats; they are counted as "other".
    conns = db.execute(
        text(
            "SELECT coalesce(state, 'other') AS state, count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() GROUP BY 1"
        )
    ).all()
    w.metric(
        "hrms_db_connections",
        "gauge",
        "Connections to the application database by state.",
        [({"state": str(st)}, int(n)) for st, n in conns],
    )
    max_conn = db.scalar(text("SELECT setting::int FROM pg_settings WHERE name = 'max_connections'"))
    w.metric("hrms_db_max_connections", "gauge", "PostgreSQL max_connections.", [({}, int(max_conn or 0))])
    size = db.scalar(text("SELECT pg_database_size(current_database())"))
    w.metric("hrms_db_size_bytes", "gauge", "Size of the application database.", [({}, int(size or 0))])

    # API traffic over the last five complete minutes (api_metrics buckets are per minute).
    since = now - timedelta(minutes=5)
    rows = db.execute(
        text(
            "SELECT status_class, coalesce(sum(count), 0), coalesce(sum(total_ms), 0), coalesce(max(max_ms), 0) "
            "FROM api_metrics WHERE bucket >= :since GROUP BY status_class ORDER BY status_class"
        ),
        {"since": since},
    ).all()
    by_class = {int(c): (int(n), int(t), int(m)) for c, n, t, m in rows}
    w.metric(
        "hrms_api_requests_5m",
        "gauge",
        "API requests in the last 5 minutes by status class (from api_metrics).",
        [({"status_class": f"{c}xx"}, by_class.get(c, (0, 0, 0))[0]) for c in (2, 3, 4, 5)],
    )
    total = sum(v[0] for v in by_class.values())
    total_ms = sum(v[1] for v in by_class.values())
    w.metric(
        "hrms_api_request_avg_ms_5m",
        "gauge",
        "Mean API latency in milliseconds over the last 5 minutes.",
        [({}, round(total_ms / total, 1) if total else 0)],
    )
    w.metric(
        "hrms_api_request_max_ms_5m",
        "gauge",
        "Slowest API request in milliseconds over the last 5 minutes.",
        [({}, max((v[2] for v in by_class.values()), default=0))],
    )

    depth: list[tuple[dict[str, str], float]] = []
    oldest: list[tuple[dict[str, str], float]] = []
    for name, (count_sql, oldest_sql) in _QUEUES.items():
        depth.append(({"queue": name}, int(db.scalar(text(count_sql)) or 0)))
        if oldest_sql:
            oldest.append(({"queue": name}, round(_age(now, db.scalar(text(oldest_sql))), 1)))
    w.metric("hrms_queue_depth", "gauge", "Items waiting for the worker, per queue.", depth)
    w.metric("hrms_queue_oldest_age_seconds", "gauge", "Age of the oldest waiting item, per queue (0 = empty).", oldest)

    jobs = db.execute(
        text(
            "SELECT job, max(started_at) FILTER (WHERE ok), "
            "count(*) FILTER (WHERE NOT ok AND started_at >= :hour), "
            "coalesce(avg(duration_ms) FILTER (WHERE started_at >= :hour), 0) "
            "FROM worker_job_runs WHERE started_at >= :day GROUP BY job ORDER BY job"
        ),
        {"hour": now - timedelta(hours=1), "day": now - timedelta(days=1)},
    ).all()
    w.metric(
        "hrms_worker_last_success_age_seconds",
        "gauge",
        "Seconds since each worker job last finished successfully (jobs seen in the last day).",
        [({"job": str(j)}, round(_age(now, last), 1) if last else 86400) for j, last, _f, _a in jobs],
    )
    w.metric(
        "hrms_worker_failures_1h",
        "gauge",
        "Failed worker job runs in the last hour.",
        [({"job": str(j)}, int(f)) for j, _l, f, _a in jobs],
    )
    w.metric(
        "hrms_worker_avg_duration_ms_1h",
        "gauge",
        "Mean worker job duration over the last hour.",
        [({"job": str(j)}, round(float(a), 1)) for j, _l, _f, a in jobs],
    )
    w.metric(
        "hrms_metrics_scrape_ms",
        "gauge",
        "Time spent collecting these metrics.",
        [({}, round((time.perf_counter() - started) * 1000, 1))],
    )
    return w.text()
