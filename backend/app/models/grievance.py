"""Grievance management (Phase 18).

Cases are visible to the complainant (their own cases, without internal notes) and to case
handlers: ``grievances:manage`` for ordinary cases; confidential cases only to holders of
``grievances:confidential`` and the handler assigned to the case. Managers have no access through
the reporting line. Audit entries record identifiers and status changes, never the narrative.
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
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

GRIEVANCE_STATUSES = ("submitted", "acknowledged", "investigating", "resolved", "closed", "withdrawn", "rejected")
GRIEVANCE_PRIORITIES = ("low", "normal", "high", "urgent")


class GrievanceCategory(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "grievance_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("sla_days BETWEEN 1 AND 365", name="sla"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(500))
    sla_days: Mapped[int] = mapped_column(Integer, default=15)
    # Cases in a sensitive category (e.g. harassment) are always confidential.
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GrievanceCase(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "grievance_cases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "reference"),
        CheckConstraint(f"status IN {GRIEVANCE_STATUSES}", name="status"),
        CheckConstraint(f"priority IN {GRIEVANCE_PRIORITIES}", name="priority"),
        CheckConstraint("escalation_level BETWEEN 0 AND 3", name="escalation"),
        CheckConstraint(
            "respondent_employee_id IS NULL OR respondent_employee_id <> complainant_employee_id", name="respondent"
        ),
        Index("ix_grievance_cases_status", "tenant_id", "status", "due_at"),
        Index("ix_grievance_cases_complainant", "tenant_id", "complainant_employee_id"),
        Index("ix_grievance_cases_assignee", "tenant_id", "assigned_to"),
    )

    reference: Mapped[str] = mapped_column(String(20))
    complainant_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    complainant_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("grievance_categories.id", ondelete="RESTRICT"))
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    respondent_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL")
    )
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(14), default="submitted", server_default="submitted")
    priority: Mapped[str] = mapped_column(String(10), default="normal", server_default="normal")
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    escalation_level: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class GrievanceEvent(Base):
    """Insert-only case history. ``visible_to_complainant`` marks entries the complainant sees."""

    __tablename__ = "grievance_events"
    __table_args__ = (Index("ix_grievance_events_case", "case_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("grievance_cases.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(14))
    to_status: Mapped[str | None] = mapped_column(String(14))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(String(1000))
    visible_to_complainant: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GrievanceMessage(UUIDPrimaryKey, TenantScoped, Base):
    """A message on a case: ``internal`` ones are for handlers only."""

    __tablename__ = "grievance_messages"
    __table_args__ = (
        CheckConstraint("char_length(body) BETWEEN 1 AND 5000", name="body"),
        Index("ix_grievance_messages_case", "case_id", "created_at"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("grievance_cases.id", ondelete="CASCADE"))
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    internal: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
