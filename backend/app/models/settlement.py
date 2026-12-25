"""Phase 3: employee loans and salary advances, salary arrears, exit clearances, settlement
policies, Full & Final settlements, gratuity calculations, leave encashment and batch jobs.

Money is ``Numeric`` / ``Decimal`` throughout. Financial history is never deleted: every table
that records money refers to employees with ``ON DELETE RESTRICT``, ledgers are insert-only and
corrections are new rows (reversals, superseded schedules, adjustments in a later payroll).

Loans and salary advances share one recovery ledger (``kind`` = ``loan`` | ``advance``) so that
there is exactly one payroll deduction path; their types, permissions, endpoints and screens are
separate.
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
DAYS = Numeric(6, 1)

LOAN_STATUSES = (
    "draft",
    "submitted",
    "under_approval",
    "approved",
    "rejected",
    "ready_for_disbursement",
    "disbursed",
    "closed",
    "cancelled",
)
INSTALLMENT_STATUSES = ("due", "partially_recovered", "recovered", "deferred", "superseded", "waived")
LOAN_TXN_KINDS = (
    "disbursement",
    "payroll_recovery",
    "manual_repayment",
    "early_closure",
    "settlement_recovery",
    "reversal",
)
ARREAR_STATUSES = (
    "draft",
    "calculated",
    "validated",
    "pending_approval",
    "approved",
    "rejected",
    "included_in_payroll",
    "paid",
    "cancelled",
    "reversed",
)
ARREAR_REASONS = (
    "salary_revision",
    "promotion",
    "increment",
    "allowance_correction",
    "attendance_correction",
    "leave_correction",
    "calculation_error",
    "other",
)
POLICY_STATUSES = ("draft", "awaiting_approval", "approved", "rejected", "retired")
SETTLEMENT_STATUSES = (
    "draft",
    "calculated",
    "hr_reviewed",
    "finance_approved",
    "approved",
    "payment_processing",
    "paid",
    "payment_failed",
    "closed",
    "cancelled",
)


# --- Loans and salary advances ---------------------------------------------------------


class LoanType(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A loan or salary-advance product offered by the company with its eligibility, interest,
    recovery and approval policy. Terms are copied onto each application when it is submitted,
    so later changes apply to new applications only."""

    __tablename__ = "loan_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint("kind IN ('loan', 'advance')", name="kind"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("interest_method IN ('none', 'simple', 'reducing')", name="interest_method"),
        CheckConstraint("rounding IN ('paise', 'rupee')", name="rounding"),
        CheckConstraint("shortfall_policy IN ('partial', 'defer', 'manual_review')", name="shortfall"),
        CheckConstraint("annual_interest_rate >= 0 AND annual_interest_rate <= 100", name="rate"),
        CheckConstraint("min_net_pay_percent >= 0 AND min_net_pay_percent <= 100", name="min_net"),
        CheckConstraint("max_installments >= 1 AND max_installments <= 360", name="installments"),
        CheckConstraint("kind = 'loan' OR interest_method = 'none'", name="advance_interest"),
    )

    kind: Mapped[str] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    min_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    max_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    # Limit as a multiple of the employee's contractual monthly gross.
    max_salary_multiple: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    min_tenure_months: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Empty = active and probation employees; never on_notice or exited unless listed.
    eligible_statuses: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list, server_default="{}")
    employment_types: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list, server_default="{}")
    department_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list, server_default="{}")
    designation_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list, server_default="{}")
    # Open (not closed/cancelled/rejected) items of this kind an employee may hold at once.
    max_open: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    max_installments: Mapped[int] = mapped_column(Integer, default=12, server_default="12")
    interest_method: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    annual_interest_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=Decimal("0"), server_default="0")
    rounding: Mapped[str] = mapped_column(String(6), default="paise", server_default="paise")
    # Net pay after the recovery must stay at or above this share of the month's gross.
    min_net_pay_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"), server_default="0")
    shortfall_policy: Mapped[str] = mapped_column(String(15), default="defer", server_default="defer")
    requires_document: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # [{"name": "Manager", "approver": "manager"} | {"name": "Finance", "approver": "role", "role_ids": [7]}
    #  | {"name": "HR", "approver": "permission"}]; empty = one approval by a holder of the approve permission.
    approval_stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class EmployeeLoan(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "employee_loans"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint("kind IN ('loan', 'advance')", name="kind"),
        CheckConstraint(f"status IN {LOAN_STATUSES}", name="status"),
        CheckConstraint("requested_amount > 0", name="requested"),
        CheckConstraint("approved_amount IS NULL OR approved_amount > 0", name="approved"),
        CheckConstraint("disbursed_amount IS NULL OR disbursed_amount > 0", name="disbursed"),
        CheckConstraint("principal_outstanding >= 0 AND interest_outstanding >= 0", name="outstanding"),
        CheckConstraint("status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejection_reason"),
        CheckConstraint(
            "status NOT IN ('disbursed', 'closed') OR disbursement_reference IS NOT NULL OR cancelled_at IS NOT NULL",
            name="disbursement_confirmed",
        ),
        Index("ix_employee_loans_employee", "tenant_id", "employee_id", "kind", "status"),
        Index("ix_employee_loans_status", "tenant_id", "kind", "status", "created_at"),
        Index(
            "ix_employee_loans_recovering",
            "tenant_id",
            "employee_id",
            postgresql_where=text("status = 'disbursed'"),
        ),
    )

    number: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(10))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    loan_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("loan_types.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(25), default="draft", server_default="draft")
    requested_amount: Mapped[Decimal] = mapped_column(MONEY)
    purpose: Mapped[str] = mapped_column(String(1000))
    preferred_installments: Mapped[int | None] = mapped_column(Integer)
    preferred_installment_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    remarks: Mapped[str | None] = mapped_column(Text)
    application_date: Mapped[date] = mapped_column(Date)
    # First month of recovery (first day of the month). For an advance: the recovery month.
    recovery_start: Mapped[date | None] = mapped_column(Date)
    approved_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    installments: Mapped[int | None] = mapped_column(Integer)
    interest_method: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    annual_interest_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=Decimal("0"), server_default="0")
    rounding: Mapped[str] = mapped_column(String(6), default="paise", server_default="paise")
    # The loan type's policy as it was when the application was submitted.
    terms: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # [{"check", "passed", "message"}] — why the application is (in)eligible.
    eligibility: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    stage_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    disbursed_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    disbursed_on: Mapped[date | None] = mapped_column(Date)
    disbursement_method: Mapped[str | None] = mapped_column(String(20))
    disbursement_reference: Mapped[str | None] = mapped_column(String(120))
    disbursement_note: Mapped[str | None] = mapped_column(String(1000))
    disbursed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    # Cached from the ledger (recomputed on every ledger change).
    principal_outstanding: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    interest_outstanding: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    schedule_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Set by an approved Full & Final settlement: recover the whole outstanding balance in this period.
    recover_in_full_period_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payroll_periods.id", ondelete="SET NULL")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closure_reason: Mapped[str | None] = mapped_column(String(30))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class LoanInstallment(UUIDPrimaryKey, TenantScoped, Base):
    """One scheduled recovery. A restructure supersedes the remaining rows and adds a new
    schedule version; recovered rows are never changed by a restructure."""

    __tablename__ = "employee_loan_installments"
    __table_args__ = (
        UniqueConstraint("loan_id", "schedule_version", "seq"),
        CheckConstraint(f"status IN {INSTALLMENT_STATUSES}", name="status"),
        CheckConstraint("principal >= 0 AND interest >= 0", name="amounts"),
        CheckConstraint(
            "recovered_principal >= 0 AND recovered_interest >= 0 AND recovered_principal <= principal "
            "AND recovered_interest <= interest",
            name="recovered",
        ),
        Index("ix_employee_loan_installments_loan", "loan_id", "due_month"),
        Index("ix_employee_loan_installments_due", "tenant_id", "status", "due_month"),
    )

    loan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employee_loans.id", ondelete="RESTRICT"))
    schedule_version: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    due_month: Mapped[date] = mapped_column(Date)  # first day of the payroll month
    opening_principal: Mapped[Decimal] = mapped_column(MONEY)
    principal: Mapped[Decimal] = mapped_column(MONEY)
    interest: Mapped[Decimal] = mapped_column(MONEY)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    recovered_principal: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    recovered_interest: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="due", server_default="due")
    note: Mapped[str | None] = mapped_column(String(500))


class LoanTransaction(UUIDPrimaryKey, TenantScoped, Base):
    """Insert-only ledger. Outstanding balances are the disbursed principal minus recovered
    principal; a reversal is a new row pointing at the transaction it undoes."""

    __tablename__ = "employee_loan_transactions"
    __table_args__ = (
        CheckConstraint(f"kind IN {LOAN_TXN_KINDS}", name="kind"),
        CheckConstraint("amount > 0 AND principal >= 0 AND interest >= 0", name="amounts"),
        CheckConstraint("amount = principal + interest", name="split"),
        CheckConstraint("kind <> 'reversal' OR reverses_id IS NOT NULL", name="reversal_target"),
        Index("ix_employee_loan_transactions_loan", "loan_id", "created_at"),
        Index("ix_employee_loan_transactions_run", "tenant_id", "run_id"),
        # One payroll recovery per loan and run: a retried or re-approved run never deducts twice.
        Index(
            "uq_employee_loan_transactions_run",
            "loan_id",
            "run_id",
            unique=True,
            postgresql_where=text("kind = 'payroll_recovery'"),
        ),
        Index(
            "uq_employee_loan_transactions_idempotency",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_employee_loan_transactions_reverses",
            "reverses_id",
            unique=True,
            postgresql_where=text("reverses_id IS NOT NULL"),
        ),
    )

    loan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employee_loans.id", ondelete="RESTRICT"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(25))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    principal: Mapped[Decimal] = mapped_column(MONEY)
    interest: Mapped[Decimal] = mapped_column(MONEY)
    effective_date: Mapped[date] = mapped_column(Date)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))
    run_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="RESTRICT"))
    reference: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(1000))
    # [{"installment_id", "principal", "interest"}]
    allocation: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employee_loan_transactions.id", ondelete="RESTRICT")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Salary arrears --------------------------------------------------------------------


class SalaryArrear(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Retroactive differences for one employee, recalculated period by period from the locked
    payroll items' stored inputs. Locked payroll is never changed: approved arrears are paid as
    tagged adjustments in an open period."""

    __tablename__ = "salary_arrears"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {ARREAR_STATUSES}", name="status"),
        CheckConstraint(f"reason_type IN {ARREAR_REASONS}", name="reason_type"),
        CheckConstraint("effective_until IS NULL OR effective_until >= effective_from", name="dates"),
        CheckConstraint("approved_by IS NULL OR approved_by <> calculated_by", name="four_eyes"),
        CheckConstraint("status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejection_reason"),
        Index("ix_salary_arrears_status", "tenant_id", "status", "created_at"),
        Index("ix_salary_arrears_employee", "tenant_id", "employee_id", "effective_from"),
    )

    number: Mapped[str] = mapped_column(String(30))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    reason_type: Mapped[str] = mapped_column(String(25))
    reason: Mapped[str] = mapped_column(String(1000))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_until: Mapped[date | None] = mapped_column(Date)
    # Revised structure: [{"component_id", "code", "amount", "percent"}]; null = keep the original structure.
    revised_lines: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # Recompute unpaid days (leave and attendance corrections) from current data.
    include_attendance: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Also create the revised salary configuration from the first unlocked day.
    apply_going_forward: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    going_forward_config_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("salary_configurations.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(25), default="draft", server_default="draft")
    target_period_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    total_earnings: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    total_deductions: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    net: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_batch_jobs.id", ondelete="SET NULL"))
    calculated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    calculated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    included_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversal_reason: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class SalaryArrearLine(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "salary_arrear_lines"
    __table_args__ = (
        CheckConstraint("kind IN ('earning', 'deduction')", name="kind"),
        Index("ix_salary_arrear_lines_arrear", "arrear_id", "period_start"),
    )

    arrear_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("salary_arrears.id", ondelete="CASCADE"))
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    period_start: Mapped[date] = mapped_column(Date)
    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(150))
    kind: Mapped[str] = mapped_column(String(10))
    original_amount: Mapped[Decimal] = mapped_column(MONEY)
    revised_amount: Mapped[Decimal] = mapped_column(MONEY)
    difference: Mapped[Decimal] = mapped_column(MONEY)
    explanation: Mapped[str] = mapped_column(String(500))
    statutory_bases: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    taxable: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class PayrollBatchJob(UUIDPrimaryKey, TenantScoped, Base):
    """A large Phase 3 operation (arrears for many employees) processed by the worker in chunks."""

    __tablename__ = "payroll_batch_jobs"
    __table_args__ = (
        CheckConstraint("kind IN ('arrears')", name="kind"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="status"),
        Index("ix_payroll_batch_jobs_status", "status", "created_at"),
    )

    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="queued", server_default="queued")
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    processed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # [{"employee_id", "error"}] (capped).
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Exit, clearance and settlement policy ---------------------------------------------


class SettlementPolicy(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Company exit and settlement policy (notice periods, notice pay basis, clearance
    departments, permitted recoveries) as an effective-dated version with four-eyes approval.
    Company policy, not law: statutory rules (gratuity) live in ``statutory_rule_sets``."""

    __tablename__ = "settlement_policies"
    __table_args__ = (
        CheckConstraint(f"status IN {POLICY_STATUSES}", name="status"),
        CheckConstraint("approved_by IS NULL OR approved_by <> created_by", name="four_eyes"),
        Index(
            "uq_settlement_policies_approved",
            "tenant_id",
            "effective_from",
            unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )

    name: Mapped[str] = mapped_column(String(150))
    effective_from: Mapped[date] = mapped_column(Date)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(1000))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class ExitClearance(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """No-dues clearance of one department for one exit (offboarding record)."""

    __tablename__ = "exit_clearances"
    __table_args__ = (
        UniqueConstraint("record_id", "department_key"),
        CheckConstraint("status IN ('pending', 'cleared', 'rejected', 'waived')", name="status"),
        CheckConstraint("recovery_amount IS NULL OR recovery_amount >= 0", name="recovery"),
        CheckConstraint("status NOT IN ('rejected', 'waived') OR comments IS NOT NULL", name="comment_required"),
        Index("ix_exit_clearances_pending", "tenant_id", "status", "department_key"),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("offboarding_records.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    department_key: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(100))
    # Who may decide: holders of one of these roles, the employee's manager (``manager``), or both.
    approver_role_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list, server_default="{}")
    manager_clears: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # [{"key", "label", "done"}]
    checklist: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    # A recovery proposed by the department (used only when the settlement policy allows it).
    recovery_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    recovery_note: Mapped[str | None] = mapped_column(String(500))
    comments: Mapped[str | None] = mapped_column(String(1000))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")


class PayrollCaseFile(UUIDPrimaryKey, TenantScoped, Base):
    """A supporting document attached to a loan or advance, an exit, a clearance or a settlement."""

    __tablename__ = "payroll_case_files"
    __table_args__ = (
        CheckConstraint(
            "subject_type IN ('employee_loan', 'offboarding', 'exit_clearance', 'fnf_settlement')", name="subject_type"
        ),
        Index("ix_payroll_case_files_subject", "tenant_id", "subject_type", "subject_id"),
    )

    subject_type: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="RESTRICT"))
    note: Mapped[str | None] = mapped_column(String(500))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Full & Final settlement -----------------------------------------------------------


class FnfSettlement(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "fnf_settlements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {SETTLEMENT_STATUSES}", name="status"),
        # HR review, finance approval and final approval are three different people, none the calculator.
        CheckConstraint("hr_reviewed_by IS NULL OR hr_reviewed_by <> calculated_by", name="hr_four_eyes"),
        CheckConstraint(
            "approved_by IS NULL OR (approved_by <> calculated_by AND approved_by <> finance_approved_by)",
            name="final_four_eyes",
        ),
        Index(
            "uq_fnf_settlements_open",
            "offboarding_record_id",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index("ix_fnf_settlements_status", "tenant_id", "status", "last_working_day"),
        Index("ix_fnf_settlements_employee", "tenant_id", "employee_id"),
    )

    number: Mapped[str] = mapped_column(String(30))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    offboarding_record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("offboarding_records.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    last_working_day: Mapped[date] = mapped_column(Date)
    payout_period_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("settlement_policies.id"))
    total_earnings: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    total_deductions: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    # Before PF/ESI/PT/LWF/TDS, which the payout run calculates.
    net_before_statutory: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), server_default="0")
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    calculated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    calculated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hr_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    hr_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finance_approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    finance_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The payroll item that paid the settlement (set when the payout run is approved).
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))
    run_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="RESTRICT"))
    final_net_pay: Mapped[Decimal | None] = mapped_column(MONEY)
    payment_reference: Mapped[str | None] = mapped_column(String(120))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reopen_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class FnfSettlementItem(UUIDPrimaryKey, TenantScoped, Base):
    """One line of a settlement statement with its source, formula, policy and period."""

    __tablename__ = "fnf_settlement_items"
    __table_args__ = (
        CheckConstraint("category IN ('earning', 'deduction', 'info')", name="category"),
        CheckConstraint("amount >= 0", name="amount"),
        CheckConstraint("taxable_amount IS NULL OR (taxable_amount >= 0 AND taxable_amount <= amount)", name="taxable"),
        CheckConstraint("NOT manual OR reason IS NOT NULL", name="manual_reason"),
        Index("ix_fnf_settlement_items_settlement", "settlement_id", "position"),
    )

    settlement_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("fnf_settlements.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(30))
    label: Mapped[str] = mapped_column(String(150))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    # Taxable part (null = whole amount); an exempt part needs an approver's reason.
    taxable_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    exemption_reason: Mapped[str | None] = mapped_column(String(500))
    statutory_bases: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    source_type: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    formula: Mapped[str] = mapped_column(String(500))
    policy: Mapped[str] = mapped_column(String(200))
    period: Mapped[str | None] = mapped_column(String(60))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    reason: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class GratuityCalculation(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "gratuity_calculations"
    __table_args__ = (
        CheckConstraint("status IN ('calculated', 'unavailable', 'approved', 'superseded')", name="status"),
        CheckConstraint("exempt_amount IS NULL OR exempt_amount >= 0", name="exempt"),
        Index("ix_gratuity_calculations_employee", "tenant_id", "employee_id", "created_at"),
        Index("ix_gratuity_calculations_settlement", "settlement_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    settlement_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("fnf_settlements.id", ondelete="SET NULL"))
    rule_set_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("statutory_rule_sets.id"))
    status: Mapped[str] = mapped_column(String(12))
    service_start: Mapped[date] = mapped_column(Date)
    service_end: Mapped[date] = mapped_column(Date)
    service_years: Mapped[int] = mapped_column(Integer, default=0)
    service_months: Mapped[int] = mapped_column(Integer, default=0)
    service_days: Mapped[int] = mapped_column(Integer, default=0)
    eligible_years: Mapped[int] = mapped_column(Integer, default=0)
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    wage_base: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    formula: Mapped[str] = mapped_column(String(300), default="")
    calculated_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    ceiling: Mapped[Decimal | None] = mapped_column(MONEY)
    final_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    exempt_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    explanation: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    calculated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Leave encashment ------------------------------------------------------------------


class LeaveEncashmentPolicy(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Which leave type may be encashed, how much and on what salary basis, from a date.
    Company policy with four-eyes approval; nothing is encashable without an approved version."""

    __tablename__ = "leave_encashment_policies"
    __table_args__ = (
        CheckConstraint(f"status IN {POLICY_STATUSES}", name="status"),
        CheckConstraint("approved_by IS NULL OR approved_by <> created_by", name="four_eyes"),
        CheckConstraint("divisor_kind IN ('fixed', 'calendar_days')", name="divisor_kind"),
        CheckConstraint("divisor_kind <> 'fixed' OR (divisor IS NOT NULL AND divisor > 0)", name="divisor"),
        CheckConstraint("on_exit OR annual", name="usage"),
        Index("ix_leave_encashment_policies_type", "tenant_id", "leave_type_id", "status", "effective_from"),
    )

    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"))
    effective_from: Mapped[date] = mapped_column(Date)
    on_exit: Mapped[bool] = mapped_column(Boolean, default=True)
    annual: Mapped[bool] = mapped_column(Boolean, default=False)
    max_days_exit: Mapped[Decimal | None] = mapped_column(DAYS)
    max_days_annual: Mapped[Decimal | None] = mapped_column(DAYS)
    min_balance_after_annual: Mapped[Decimal] = mapped_column(DAYS, default=Decimal("0"), server_default="0")
    # Wage-base tags of the pay components that form the salary basis (Phase 2 tags).
    wage_bases: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    divisor_kind: Mapped[str] = mapped_column(String(15), default="fixed")
    divisor: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    notes: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(1000))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class LeaveEncashment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "leave_encashments"
    __table_args__ = (
        CheckConstraint("mode IN ('exit', 'annual')", name="mode"),
        CheckConstraint(
            "status IN ('calculated', 'approved', 'scheduled', 'paid', 'reversed', 'cancelled')", name="status"
        ),
        CheckConstraint("encash_days > 0 AND gross >= 0", name="amounts"),
        CheckConstraint("mode <> 'annual' OR year IS NOT NULL", name="year"),
        CheckConstraint("approved_by IS NULL OR approved_by <> calculated_by", name="four_eyes"),
        # The same balance is never encashed twice: one live exit encashment per leave type, one per year.
        Index(
            "uq_leave_encashments_exit",
            "employee_id",
            "leave_type_id",
            unique=True,
            postgresql_where=text("mode = 'exit' AND status NOT IN ('reversed', 'cancelled')"),
        ),
        Index(
            "uq_leave_encashments_annual",
            "employee_id",
            "leave_type_id",
            "year",
            unique=True,
            postgresql_where=text("mode = 'annual' AND status NOT IN ('reversed', 'cancelled')"),
        ),
        Index("ix_leave_encashments_status", "tenant_id", "status", "created_at"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"))
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_encashment_policies.id"))
    mode: Mapped[str] = mapped_column(String(10))
    year: Mapped[int | None] = mapped_column(Integer)
    as_of: Mapped[date] = mapped_column(Date)
    balance_days: Mapped[Decimal] = mapped_column(DAYS)
    encash_days: Mapped[Decimal] = mapped_column(DAYS)
    wage_basis: Mapped[Decimal] = mapped_column(MONEY)
    divisor: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    per_day_rate: Mapped[Decimal] = mapped_column(Numeric(16, 4))
    gross: Mapped[Decimal] = mapped_column(MONEY)
    exempt_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    exemption_reason: Mapped[str | None] = mapped_column(String(500))
    explanation: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(12), default="calculated", server_default="calculated")
    settlement_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("fnf_settlements.id", ondelete="SET NULL"))
    period_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_periods.id"))
    adjustment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payroll_adjustments.id", ondelete="SET NULL")
    )
    calculated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversal_reason: Mapped[str | None] = mapped_column(String(1000))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}
