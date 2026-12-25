"""Compensation revision cycles (Phase 18).

A cycle names an effective date and who is eligible; proposals hold one employee's change (a
percentage or a fixed monthly amount). A proposal is decided by someone with
``compensation:approve`` who neither proposed it nor is its subject. Applying an approved
proposal adds a new effective-dated ``salary_configurations`` row (existing salary history is
never edited) and freezes the letter content.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

MONEY = Numeric(16, 2)
CYCLE_STATUSES = ("draft", "open", "closed", "applied", "cancelled")
PROPOSAL_STATUSES = ("draft", "submitted", "approved", "rejected", "applied", "withdrawn")


class CompensationCycle(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "compensation_cycles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(f"status IN {CYCLE_STATUSES}", name="status"),
        CheckConstraint("budget_percent IS NULL OR (budget_percent >= 0 AND budget_percent <= 100)", name="budget"),
        CheckConstraint("min_service_months IS NULL OR min_service_months >= 0", name="service"),
    )

    name: Mapped[str] = mapped_column(String(150))
    effective_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    # Eligibility filters (empty list = everyone).
    department_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    designation_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    employment_types: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    min_service_months: Mapped[int | None] = mapped_column(Integer)
    # Guidance only: the share of the eligible monthly payroll the cycle may add.
    budget_percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    note: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    applied_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class CompensationProposal(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "compensation_proposals"
    __table_args__ = (
        UniqueConstraint("cycle_id", "employee_id"),
        CheckConstraint(f"status IN {PROPOSAL_STATUSES}", name="status"),
        CheckConstraint("change_type IN ('percent', 'fixed')", name="change_type"),
        CheckConstraint("proposed_monthly >= 0", name="proposed"),
        CheckConstraint("decided_by IS NULL OR decided_by <> proposed_by", name="four_eyes"),
        Index("ix_compensation_proposals_status", "tenant_id", "cycle_id", "status"),
        Index("ix_compensation_proposals_employee", "tenant_id", "employee_id"),
    )

    cycle_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("compensation_cycles.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    current_monthly: Mapped[Decimal] = mapped_column(MONEY)
    current_annual_ctc: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    change_type: Mapped[str] = mapped_column(String(10))
    change_value: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    proposed_monthly: Mapped[Decimal] = mapped_column(MONEY)
    proposed_annual_ctc: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3))
    justification: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    proposed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    applied_salary_configuration_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("salary_configurations.id", ondelete="SET NULL")
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Frozen when applied: the letter is always rendered from this, never from current data.
    letter_content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class CompensationEvent(Base):
    """Insert-only history of a cycle and its proposals."""

    __tablename__ = "compensation_events"
    __table_args__ = (Index("ix_compensation_events_cycle", "tenant_id", "cycle_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    cycle_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("compensation_cycles.id", ondelete="CASCADE"))
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("compensation_proposals.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_status: Mapped[str | None] = mapped_column(String(10))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
