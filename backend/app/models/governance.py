"""Phase 17: cost centres, dated organisation changes, privacy requests and legal holds.

Nothing here is deleted by the application. Cost centres are deactivated. Organisation changes
are cancelled, never removed. Privacy requests are closed, and legal holds are released, with
a recorded reason. Every change is written to the audit trail by the services.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class CostCenter(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "cost_centers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


ORG_CHANGE_STATUSES = ("scheduled", "applied", "cancelled", "failed")


class OrgChangeRequest(UUIDPrimaryKey, TenantScoped, Base):
    """A transfer of one employee (department, location and/or manager) taking effect on a date.

    ``changes`` holds only the fields being changed, e.g. ``{"department_id": "…"}``. A value of
    ``null`` clears the field. Changes dated today or earlier are applied at once; later ones
    are applied by the worker on their date and validated again then.
    """

    __tablename__ = "org_change_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {ORG_CHANGE_STATUSES}", name="status"),
        Index("ix_org_change_requests_due", "tenant_id", "status", "effective_date"),
        Index("ix_org_change_requests_employee", "tenant_id", "employee_id", "effective_date"),
        Index("ix_org_change_requests_batch", "batch_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The values before the change, recorded when it is applied.
    previous: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    effective_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="scheduled", server_default="scheduled")
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


PRIVACY_TYPES = ("access", "correction", "erasure", "export", "restriction", "objection")
PRIVACY_STATUSES = ("received", "in_progress", "completed", "rejected")


class PrivacyRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A data-subject request tracked to a due date. Tracking only: completing an erasure request
    does not delete anything by itself. HR carries out the request in the relevant modules, and
    a legal hold blocks completion of erasure."""

    __tablename__ = "privacy_requests"
    __table_args__ = (
        CheckConstraint(f"request_type IN {PRIVACY_TYPES}", name="request_type"),
        CheckConstraint(f"status IN {PRIVACY_STATUSES}", name="status"),
        CheckConstraint("due_on >= received_on", name="due_after_received"),
        UniqueConstraint("tenant_id", "reference"),
        Index("ix_privacy_requests_open", "tenant_id", "status", "due_on"),
    )

    reference: Mapped[str] = mapped_column(String(20))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    # For a requester who is not (or no longer) an employee record. Kept minimal.
    requester_name: Mapped[str | None] = mapped_column(String(200))
    request_type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="received", server_default="received")
    received_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LegalHold(UUIDPrimaryKey, TenantScoped, Base):
    """Preserves an employee's records. While a hold is active, automatic retention jobs skip
    the employee (attendance verification evidence is not erased) and erasure requests about
    them cannot be completed. Documents and employee records are only ever archived, never
    deleted, by the application, so they are preserved in any case."""

    __tablename__ = "legal_holds"
    __table_args__ = (
        Index(
            "ix_legal_holds_active",
            "tenant_id",
            "employee_id",
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    matter: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(String(500))
    placed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    released_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_reason: Mapped[str | None] = mapped_column(String(500))
