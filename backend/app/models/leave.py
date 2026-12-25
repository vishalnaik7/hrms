"""Leave management: leave types, effective-dated policy versions, requests and the
balance ledger.

A balance is never stored as a mutable number: it is the sum of ``leave_balance_transactions``
rows (opening, accrual, consumption, adjustment, carry-forward, expiry, reversal), so every
figure can be explained. Approvals lock the employee's ledger with an advisory lock.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class LeaveType(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "leave_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(String(500))
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_half_day: Mapped[bool] = mapped_column(Boolean, default=True)
    color: Mapped[str | None] = mapped_column(String(7))
    status: Mapped[str] = mapped_column(String(20), default="active")


class LeavePolicy(UUIDPrimaryKey, TenantScoped, Base):
    """Rules for one leave type from ``effective_from`` until the next version starts.
    Versions are append-only so a past request can always be explained by the rules in
    force when it was made."""

    __tablename__ = "leave_policies"
    __table_args__ = (
        UniqueConstraint("leave_type_id", "effective_from"),
        CheckConstraint("annual_entitlement >= 0", name="entitlement"),
        CheckConstraint("accrual_frequency IN ('annual', 'quarterly', 'monthly', 'none')", name="accrual"),
        CheckConstraint("accrual_basis IN ('leave_year', 'joining_date')", name="accrual_basis"),
        CheckConstraint("proration IN ('joining_month', 'days', 'none')", name="proration"),
        CheckConstraint("max_balance IS NULL OR max_balance > 0", name="max_balance"),
        CheckConstraint("carry_forward_max >= 0", name="carry_forward"),
        CheckConstraint("max_consecutive_days IS NULL OR max_consecutive_days > 0", name="consecutive"),
        CheckConstraint("min_notice_days >= 0", name="notice"),
    )

    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)
    # Days granted per leave year (the company's configured leave year, Phase 18; calendar year
    # by default), credited by the accrual job.
    annual_entitlement: Mapped[Decimal] = mapped_column(Numeric(5, 1), default=Decimal("0"))
    accrual_frequency: Mapped[str] = mapped_column(String(10), default="annual")
    # Phase 18: credit per leave year, or per year of service counted from the joining date.
    accrual_basis: Mapped[str] = mapped_column(String(12), default="leave_year", server_default="leave_year")
    # Joiners in the middle of a period: whole months from the joining month (the original rule),
    # exact days, or no proration (full credit).
    proration: Mapped[str] = mapped_column(String(14), default="joining_month", server_default="joining_month")
    # Accrual stops crediting above this balance (NULL = no limit); the capped part is recorded.
    max_balance: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    # Unused days moved into the next year (0 = none); they expire after N months (NULL = never).
    carry_forward_max: Mapped[Decimal] = mapped_column(Numeric(5, 1), default=Decimal("0"))
    carry_forward_expiry_months: Mapped[int | None] = mapped_column(Integer)
    max_consecutive_days: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    min_notice_days: Mapped[int] = mapped_column(Integer, default=0)
    allow_negative_balance: Mapped[bool] = mapped_column(Boolean, default=False)
    # Empty = every employment type.
    employment_types: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list, server_default="{}")
    available_during_probation: Mapped[bool] = mapped_column(Boolean, default=True)
    # Weekly offs and holidays inside a request are counted as leave ("sandwich" rule).
    count_non_working_days: Mapped[bool] = mapped_column(Boolean, default=False)
    # Requests longer than this many days need a supporting attachment before approval.
    attachment_required_over_days: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LeaveYearConfig(UUIDPrimaryKey, TenantScoped, Base):
    """The company's leave year from ``effective_from`` until the next configuration (Phase 18).
    ``start_month`` 1 is the calendar year, 4 the Indian financial year (April–March). A change
    takes effect on the first day of the new start month; the year running at that moment ends
    the day before (a shorter transition year)."""

    __tablename__ = "leave_year_configs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "effective_from"),
        CheckConstraint("start_month BETWEEN 1 AND 12", name="start_month"),
        CheckConstraint("EXTRACT(DAY FROM effective_from) = 1", name="first_of_month"),
    )

    start_month: Mapped[int] = mapped_column(Integer)
    effective_from: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LeaveYear(UUIDPrimaryKey, TenantScoped, Base):
    """A leave year as it actually ran (history). Created when first used, closed by the year-end
    job once its carry-forward and expiry entries are written."""

    __tablename__ = "leave_years"
    __table_args__ = (
        UniqueConstraint("tenant_id", "start_date"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("status IN ('open', 'closed')", name="status"),
    )

    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    label: Mapped[str] = mapped_column(String(20))
    start_month: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="open", server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LeaveAccrualRun(UUIDPrimaryKey, TenantScoped, Base):
    """One pass of the leave jobs for a company (scheduled daily or started by an admin)."""

    __tablename__ = "leave_accrual_runs"
    __table_args__ = (
        CheckConstraint("trigger IN ('scheduled', 'manual')", name="trigger"),
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="status"),
        Index("ix_leave_accrual_runs_recent", "tenant_id", "started_at"),
    )

    as_of: Mapped[date] = mapped_column(Date)
    trigger: Mapped[str] = mapped_column(String(10))
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="running")
    credited: Mapped[int] = mapped_column(Integer, default=0)
    capped: Mapped[int] = mapped_column(Integer, default=0)
    year_end_entries: Mapped[int] = mapped_column(Integer, default=0)
    expired: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LeaveAccrualEvent(Base):
    """Accrual history: what one period entitled an employee to and what was credited (less when
    the policy's maximum balance was reached). The unique key makes retried jobs harmless."""

    __tablename__ = "leave_accrual_events"
    __table_args__ = (
        UniqueConstraint("employee_id", "leave_type_id", "period_key"),
        Index("ix_leave_accrual_events_employee", "tenant_id", "employee_id", "leave_type_id", "period_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="CASCADE"))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_policies.id", ondelete="SET NULL"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leave_accrual_runs.id", ondelete="SET NULL"), index=True
    )
    period_key: Mapped[str] = mapped_column(String(20))
    period_start: Mapped[date] = mapped_column(Date)
    basis: Mapped[str] = mapped_column(String(40))
    entitled: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    credited: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    capped: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LeaveRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "leave_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="status"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("days > 0", name="days"),
        CheckConstraint("start_session IN ('full', 'first_half', 'second_half')", name="start_session"),
        CheckConstraint("end_session IN ('full', 'first_half', 'second_half')", name="end_session"),
        Index("ix_leave_requests_employee", "tenant_id", "employee_id", "start_date"),
        Index("ix_leave_requests_status", "tenant_id", "status", "start_date"),
        Index("ix_leave_requests_range", "tenant_id", "start_date", "end_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id"))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_policies.id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    start_session: Mapped[str] = mapped_column(String(12), default="full")
    end_session: Mapped[str] = mapped_column(String(12), default="full")
    days: Mapped[Decimal] = mapped_column(Numeric(5, 1))
    reason: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attachment_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("stored_files.id", ondelete="SET NULL")
    )


class LeaveTransactionKind:
    OPENING = "opening"
    ACCRUAL = "accrual"
    CONSUMPTION = "consumption"
    ADJUSTMENT = "adjustment"
    CARRY_FORWARD = "carry_forward"
    EXPIRY = "expiry"
    REVERSAL = "reversal"


class LeaveBalanceTransaction(Base):
    """One signed movement in an employee's leave balance. Rows are only inserted."""

    __tablename__ = "leave_balance_transactions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('opening', 'accrual', 'consumption', 'adjustment', 'carry_forward', 'expiry', 'reversal', "
            "'encashment')",
            name="kind",
        ),
        CheckConstraint("days <> 0", name="non_zero"),
        # Scheduled jobs (accrual, carry-forward, expiry) are idempotent per period.
        Index(
            "uq_leave_balance_transactions_period",
            "employee_id",
            "leave_type_id",
            "kind",
            "period_key",
            unique=True,
            postgresql_where=text("period_key IS NOT NULL"),
        ),
        Index("ix_leave_balance_transactions_employee", "tenant_id", "employee_id", "leave_type_id", "effective_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    days: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    effective_date: Mapped[date] = mapped_column(Date)
    period_key: Mapped[str | None] = mapped_column(String(20))
    leave_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leave_requests.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
