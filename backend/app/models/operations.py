"""Phase 15: operations, audit integrity and platform controls.

- ``audit_seals`` / ``audit_purges``: tamper evidence for ``audit_logs``. The application role may
  only insert into these tables and into ``audit_logs``; it cannot update or delete them. Each
  seal hashes a closed range of one scope's audit rows and chains to the previous seal, so a
  changed, removed or back-dated row is detected by re-computing the chain. Retention removes only
  whole sealed ranges, through one database function, and leaves a purge record.
- ``worker_job_runs``: one row per background job pass (platform-level; no company data).
- ``api_metrics``: per-minute request counts and latency per route template and status class.
- ``platform_feature_flags`` / ``platform_incidents``: global kill switches and incident notices,
  managed from the platform console.
- ``notification_category_settings``: a company's channel switches and e-mail wording per
  notification category.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKey

PLATFORM_SCOPE = "platform"


class AuditSeal(Base):
    """A hash over the audit rows of one scope (a company, or ``platform``) with ids in
    ``(from_id, to_id]``, chained to the previous seal of the same scope."""

    __tablename__ = "audit_seals"
    __table_args__ = (
        UniqueConstraint("scope", "seq"),
        CheckConstraint("to_id > from_id", name="range"),
        CheckConstraint("row_count >= 0", name="row_count"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(36))
    seq: Mapped[int] = mapped_column(Integer)
    from_id: Mapped[int] = mapped_column(BigInteger)
    to_id: Mapped[int] = mapped_column(BigInteger)
    row_count: Mapped[int] = mapped_column(Integer)
    rows_digest: Mapped[str] = mapped_column(String(64))
    prev_digest: Mapped[str | None] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditPurge(Base):
    """Audit rows of a scope with ids up to ``through_id`` were removed under the retention setting."""

    __tablename__ = "audit_purges"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(36))
    through_id: Mapped[int] = mapped_column(BigInteger)
    through_seq: Mapped[int] = mapped_column(Integer)
    row_count: Mapped[int] = mapped_column(Integer)
    retention_days: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkerJobRun(Base):
    __tablename__ = "worker_job_runs"
    __table_args__ = (Index("ix_worker_job_runs_job_started", "job", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    duration_ms: Mapped[int] = mapped_column(Integer)
    ok: Mapped[bool] = mapped_column(Boolean)
    processed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Exception class name only: messages can contain data.
    error: Mapped[str | None] = mapped_column(String(120))


class ApiMetric(Base):
    """Requests in one minute for one route template, method and status class (2xx … 5xx) in one
    scope (a company id, or ``-`` for requests without a company)."""

    __tablename__ = "api_metrics"
    __table_args__ = (
        UniqueConstraint("bucket", "scope", "method", "route", "status_class"),
        Index("ix_api_metrics_tenant_bucket", "tenant_id", "bucket"),
        Index("ix_api_metrics_bucket", "bucket"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(36))
    method: Mapped[str] = mapped_column(String(7))
    route: Mapped[str] = mapped_column(String(200))
    status_class: Mapped[int] = mapped_column(SmallInteger)
    count: Mapped[int] = mapped_column(Integer)
    total_ms: Mapped[int] = mapped_column(BigInteger)
    max_ms: Mapped[int] = mapped_column(Integer)


class PlatformFeatureFlag(Base):
    """A global switch. No row means the flag's default (on)."""

    __tablename__ = "platform_feature_flags"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(String(300))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("investigating", "identified", "monitoring", "resolved")


class PlatformIncident(UUIDPrimaryKey, Base):
    __tablename__ = "platform_incidents"
    __table_args__ = (
        CheckConstraint(f"severity IN {INCIDENT_SEVERITIES}", name="severity"),
        CheckConstraint(f"status IN {INCIDENT_STATUSES}", name="status"),
        Index("ix_platform_incidents_status", "status", "started_at"),
    )

    title: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))
    components: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Shown to companies: no internal detail.
    public_message: Mapped[str] = mapped_column(String(1000))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PlatformIncidentUpdate(Base):
    __tablename__ = "platform_incident_updates"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("platform_incidents.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationCategorySetting(Base):
    """A company's rules for one notification category: whether e-mail and push may be sent at all
    (in-app always stays on), and optional e-mail wording."""

    __tablename__ = "notification_category_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    category: Mapped[str] = mapped_column(String(40), primary_key=True)
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    push_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    email_subject: Mapped[str | None] = mapped_column(String(200))
    email_intro: Mapped[str | None] = mapped_column(String(1000))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
