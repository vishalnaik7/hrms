"""Payroll: settings, pay components, effective-dated salary configurations, pay periods,
payroll runs and their items, adjustments, payment records and payslips.

All money is ``Numeric`` and handled as ``Decimal``. A run item stores the exact inputs it
was calculated from (``input_snapshot`` and its hash) and the line-by-line breakdown, so an
approved figure can be reproduced and explained. Approved runs are locked: changes after
approval are adjustments carried into a later period.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

MONEY = Numeric(16, 2)
ADJUSTMENT_SOURCES = (
    "manual",
    "correction",
    "reversal",
    "expense",
    # Phase 3.
    "arrears",
    "settlement",
    "leave_encashment",
    "loan",
)


class PayrollSettings(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "payroll_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint("pay_frequency IN ('monthly')", name="frequency"),
        CheckConstraint("proration_basis IN ('calendar_days', 'working_days', 'fixed_days')", name="proration"),
        CheckConstraint("fixed_days IS NULL OR fixed_days BETWEEN 1 AND 31", name="fixed_days"),
        CheckConstraint("rounding IN ('half_up', 'half_even')", name="rounding"),
        CheckConstraint("pay_day BETWEEN 1 AND 31", name="pay_day"),
        CheckConstraint("statutory_mode IN ('external', 'calculated')", name="statutory_mode"),
    )

    currency: Mapped[str] = mapped_column(String(3), default="INR")
    pay_frequency: Mapped[str] = mapped_column(String(10), default="monthly")
    pay_day: Mapped[int] = mapped_column(Integer, default=28)
    proration_basis: Mapped[str] = mapped_column(String(20), default="calendar_days")
    fixed_days: Mapped[int | None] = mapped_column(Integer)
    rounding: Mapped[str] = mapped_column(String(10), default="half_up")
    # Deduct unpaid leave and absences ("loss of pay") from prorated components.
    deduct_unpaid_absence: Mapped[bool] = mapped_column(Boolean, default=True)
    # Pay approved overtime at hourly rate × the policy multiplier.
    pay_overtime: Mapped[bool] = mapped_column(Boolean, default=True)
    # Basis for the hourly rate: (monthly basic + allowances that are prorated) / hours.
    standard_monthly_hours: Mapped[int] = mapped_column(Integer, default=208)
    # Phase 9: optional sequential approval stages, e.g. [{"name": "HR review", "role_ids": [3]},
    # {"name": "Finance", "role_ids": [7]}]. Empty = one approval by anyone with payroll:approve.
    approval_stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    # Phase 2: ``external`` (default; statutory deductions declared as handled outside the product) or
    # ``calculated`` (PF, ESI, PT, LWF and TDS from approved statutory rule versions).
    statutory_mode: Mapped[str] = mapped_column(String(10), default="external", server_default="external")
    employer_tan: Mapped[str | None] = mapped_column(String(10))
    employer_pan: Mapped[str | None] = mapped_column(String(10))
    pf_establishment_code: Mapped[str | None] = mapped_column(String(30))
    esi_employer_code: Mapped[str | None] = mapped_column(String(30))
    default_work_state: Mapped[str | None] = mapped_column(String(2))
    # Phase 18: calculated statutory figures count as production figures only after a person with
    # ``payroll:compliance:validate`` confirmed every rule in force was validated by a compliance
    # expert. Until then calculated runs are labelled "unvalidated" (nothing is blocked or changed).
    statutory_production_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    statutory_production_enabled_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    statutory_production_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    statutory_production_note: Mapped[str | None] = mapped_column(String(1000))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class PayrollRunApproval(UUIDPrimaryKey, TenantScoped, Base):
    """One stage approved for a payroll run (Phase 9). Cleared when the run is resubmitted."""

    __tablename__ = "payroll_run_approvals"
    __table_args__ = (UniqueConstraint("run_id", "stage_index"), UniqueConstraint("run_id", "approver_user_id"))

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"), index=True)
    stage_index: Mapped[int] = mapped_column(Integer)
    stage_name: Mapped[str] = mapped_column(String(60))
    approver_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"))
    comment: Mapped[str | None] = mapped_column(String(1000))
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayComponent(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An earning or deduction. ``is_statutory`` components (tax, social security...) have no
    verified calculation in ConnectHiveCRM, so any run that uses one cannot be approved."""

    __tablename__ = "pay_components"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint("kind IN ('earning', 'deduction')", name="kind"),
        CheckConstraint("calculation IN ('fixed', 'percent_of_basic', 'percent_of_gross')", name="calculation"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("default_percent IS NULL OR (default_percent >= 0 AND default_percent <= 100)", name="percent"),
    )

    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(10))
    calculation: Mapped[str] = mapped_column(String(20), default="fixed")
    default_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    # Reduced pro rata for unpaid days.
    prorated: Mapped[bool] = mapped_column(Boolean, default=True)
    is_basic: Mapped[bool] = mapped_column(Boolean, default=False)
    is_statutory: Mapped[bool] = mapped_column(Boolean, default=False)
    taxable: Mapped[bool] = mapped_column(Boolean, default=True)
    # Phase 2: wage bases this component counts towards: pf, esi, pt, lwf, hra, basic_da.
    statutory_bases: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    display_order: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(String(20), default="active")


class SalaryConfiguration(UUIDPrimaryKey, TenantScoped, Base):
    """An employee's monthly pay from ``effective_from`` until the next configuration starts.
    Configurations are never edited once used by an approved run; a change is a new row."""

    __tablename__ = "salary_configurations"
    __table_args__ = (
        UniqueConstraint("employee_id", "effective_from"),
        Index("ix_salary_configurations_employee", "tenant_id", "employee_id", "effective_from"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SalaryComponentLine(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "salary_component_lines"
    __table_args__ = (
        UniqueConstraint("salary_configuration_id", "component_id"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount"),
        CheckConstraint("percent IS NULL OR (percent >= 0 AND percent <= 100)", name="percent"),
        CheckConstraint("amount IS NOT NULL OR percent IS NOT NULL", name="value"),
    )

    salary_configuration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("salary_configurations.id", ondelete="CASCADE"), index=True
    )
    component_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_components.id"))
    # Monthly amount for fixed components; percent for percentage components.
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))


class PayrollPeriod(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "payroll_periods"
    __table_args__ = (
        UniqueConstraint("tenant_id", "start_date"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("status IN ('open', 'closed')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(40))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    pay_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open")
    # Explicit, audited declaration that statutory deductions for this period are
    # calculated and filed outside ConnectHiveCRM. Without it approval is blocked.
    statutory_external: Mapped[bool] = mapped_column(Boolean, default=False)
    statutory_declared_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    statutory_declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    statutory_note: Mapped[str | None] = mapped_column(String(1000))


class RunStatus:
    DRAFT = "draft"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    PAYMENT_PROCESSING = "payment_processing"
    PAID = "paid"
    FAILED = "failed"
    CANCELLED = "cancelled"


RUN_STATUSES = (
    "draft",
    "processing",
    "needs_review",
    "pending_approval",
    "approved",
    "payment_processing",
    "paid",
    "failed",
    "cancelled",
)


class PayrollRun(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "payroll_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="status"),
        # One live run per period: a new run needs the previous one cancelled or failed.
        Index(
            "uq_payroll_runs_live",
            "period_id",
            unique=True,
            postgresql_where=text("status NOT IN ('cancelled', 'failed')"),
        ),
        Index("ix_payroll_runs_tenant_status", "tenant_id", "status"),
        CheckConstraint(
            "statutory_validation IS NULL OR statutory_validation IN ('validated', 'unvalidated')",
            name="statutory_validation",
        ),
    )

    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    currency: Mapped[str] = mapped_column(String(3))
    calc_version: Mapped[str] = mapped_column(String(20))
    employee_count: Mapped[int] = mapped_column(Integer, default=0)
    processed_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    total_gross: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    total_deductions: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    total_net: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    # Statutory handling at approval time ("external" when declared for the period).
    statutory_mode: Mapped[str | None] = mapped_column(String(20))
    # Phase 18: for calculated runs, whether statutory rules were expert-validated when calculated.
    statutory_validation: Mapped[str | None] = mapped_column(String(12))
    failure_reason: Mapped[str | None] = mapped_column(String(1000))
    # Per-section fingerprints of every input (taken when calculation starts); approval is
    # refused if any differs, so nothing changed between calculation and approval.
    inputs_fingerprint: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    processed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class PayrollRunItem(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "payroll_run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "employee_id"),
        CheckConstraint("status IN ('ok', 'warning', 'error')", name="status"),
        CheckConstraint("payment_status IN ('unpaid', 'paid', 'failed')", name="payment_status"),
        Index("ix_payroll_run_items_employee", "tenant_id", "employee_id"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"))
    salary_configuration_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("salary_configurations.id"))
    status: Mapped[str] = mapped_column(String(10), default="ok")
    currency: Mapped[str] = mapped_column(String(3))
    period_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    payable_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    unpaid_days: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    overtime_minutes: Mapped[int] = mapped_column(Integer, default=0)
    gross: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    deductions: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    net: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    # [{"code", "name", "kind", "amount", "basis"}] — amounts as decimal strings.
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    input_hash: Mapped[str] = mapped_column(String(64))
    # Phase 2: employer contributions (never part of net pay) and the statutory breakdown.
    employer_contributions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    statutory: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    payment_status: Mapped[str] = mapped_column(String(10), default="unpaid")
    payment_reference: Mapped[str | None] = mapped_column(String(120))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayrollAdjustment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A one-off earning or deduction (bonus, recovery, correction of an approved payroll,
    expense reimbursement) applied in the next run of ``period_id``."""

    __tablename__ = "payroll_adjustments"
    __table_args__ = (
        CheckConstraint("kind IN ('earning', 'deduction')", name="kind"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("status IN ('pending', 'applied', 'cancelled')", name="status"),
        CheckConstraint(f"source IN {ADJUSTMENT_SOURCES}", name="source"),
        Index("ix_payroll_adjustments_period", "tenant_id", "period_id", "status"),
        Index(
            "uq_payroll_adjustments_expense",
            "expense_claim_id",
            unique=True,
            postgresql_where=text("expense_claim_id IS NOT NULL AND status <> 'cancelled'"),
        ),
        # Phase 3: an adjustment created from a source (arrears, settlement, encashment, loan refund)
        # is created once per key, so retried operations never pay twice.
        Index(
            "uq_payroll_adjustments_source_key",
            "tenant_id",
            "source_key",
            unique=True,
            postgresql_where=text("source_key IS NOT NULL AND status <> 'cancelled'"),
        ),
        Index("ix_payroll_adjustments_source", "tenant_id", "source", "source_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    kind: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(20), default="manual")
    # Phase 3: the arrear, settlement, encashment or loan the adjustment comes from.
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    source_key: Mapped[str | None] = mapped_column(String(80))
    label: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    # Phase 2: arrears and corrections that count towards wage bases (pf, esi, pt, lwf, basic_da, hra),
    # and whether an earning is taxable salary (expense reimbursements are not).
    statutory_bases: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    taxable: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    related_run_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payroll_run_items.id", ondelete="SET NULL")
    )
    expense_claim_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_claims.id", ondelete="SET NULL")
    )
    applied_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class PayrollPayment(UUIDPrimaryKey, TenantScoped, Base):
    """A manually recorded payment outcome. ConnectHiveCRM does not move money: these rows
    record what the company's finance team reports after paying outside the product."""

    __tablename__ = "payroll_payments"
    __table_args__ = (
        CheckConstraint("status IN ('processing', 'paid', 'failed')", name="status"),
        Index("ix_payroll_payments_run", "tenant_id", "run_id", "created_at"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"))
    run_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(12))
    method: Mapped[str] = mapped_column(String(20), default="manual")
    reference: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(500))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Payslip(UUIDPrimaryKey, TenantScoped, Base):
    """Issued only for approved payroll. ``content`` is a frozen copy of the figures."""

    __tablename__ = "payslips"
    __table_args__ = (
        UniqueConstraint("run_item_id"),
        UniqueConstraint("tenant_id", "number"),
        Index("ix_payslips_employee", "tenant_id", "employee_id", "issued_at"),
    )

    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_run_items.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id"))
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"))
    number: Mapped[str] = mapped_column(String(40))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    statutory_note: Mapped[str | None] = mapped_column(Text)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
