"""Phase 3 request and response models: loans and advances, arrears, exits and clearances,
settlement policies, Full & Final settlements, gratuity and leave encashment."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel

Amount = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
NonNegAmount = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Reason = Annotated[str, Field(min_length=5, max_length=1000)]
Comment = Annotated[str | None, Field(default=None, max_length=1000)]
WageBase = Literal["pf", "esi", "pt", "lwf", "hra", "basic_da"]
LoanKind = Literal["loan", "advance"]
IdempotencyKey = Annotated[str | None, Field(default=None, min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")]


class EmployeeBrief(BaseModel):
    id: uuid.UUID
    name: str
    code: str


# --- Loan and advance types -----------------------------------------------------------


class ApprovalStage(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    approver: Literal["manager", "role", "permission"]
    role_ids: list[int] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _roles(self) -> Self:
        if self.approver == "role" and not self.role_ids:
            raise ValueError("A role stage needs at least one role")
        return self


class LoanTypeWrite(BaseModel):
    kind: LoanKind
    code: str = Field(min_length=2, max_length=20, pattern=r"^[A-Z0-9_-]+$")
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "inactive"] = "active"
    min_amount: NonNegAmount | None = None
    max_amount: Amount | None = None
    max_salary_multiple: Annotated[Decimal, Field(gt=0, le=100, max_digits=6, decimal_places=2)] | None = None
    min_tenure_months: int = Field(0, ge=0, le=600)
    eligible_statuses: list[Literal["probation", "active", "on_notice"]] = Field(default_factory=list)
    employment_types: list[Literal["full_time", "part_time", "contract", "intern"]] = Field(default_factory=list)
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    designation_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    max_open: int = Field(1, ge=1, le=10)
    max_installments: int = Field(12, ge=1, le=360)
    interest_method: Literal["none", "simple", "reducing"] = "none"
    annual_interest_rate: Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)] = Decimal("0")
    rounding: Literal["paise", "rupee"] = "paise"
    min_net_pay_percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)] = Decimal("0")
    shortfall_policy: Literal["partial", "defer", "manual_review"] = "defer"
    requires_document: bool = False
    approval_stages: list[ApprovalStage] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "advance" and self.interest_method != "none":
            raise ValueError("Salary advances are interest-free")
        if self.interest_method == "none" and self.annual_interest_rate:
            raise ValueError("Set an interest method to charge interest")
        if self.interest_method != "none" and not self.annual_interest_rate:
            raise ValueError("Give the annual interest rate for this method")
        if self.min_amount is not None and self.max_amount is not None and self.min_amount > self.max_amount:
            raise ValueError("The minimum amount is above the maximum")
        return self


class LoanTypeOut(ORMModel):
    id: uuid.UUID
    kind: str
    code: str
    name: str
    description: str | None
    status: str
    min_amount: Decimal | None
    max_amount: Decimal | None
    max_salary_multiple: Decimal | None
    min_tenure_months: int
    eligible_statuses: list[str]
    employment_types: list[str]
    department_ids: list[uuid.UUID]
    designation_ids: list[uuid.UUID]
    max_open: int
    max_installments: int
    interest_method: str
    annual_interest_rate: Decimal
    rounding: str
    min_net_pay_percent: Decimal
    shortfall_policy: str
    requires_document: bool
    approval_stages: list[dict[str, Any]]
    version: int


# --- Applications ---------------------------------------------------------------------


class LoanApply(BaseModel):
    loan_type_id: uuid.UUID
    employee_id: uuid.UUID | None = None  # HR on behalf of an employee; default: the caller
    requested_amount: Amount
    purpose: str = Field(min_length=3, max_length=1000)
    preferred_installments: int | None = Field(default=None, ge=1, le=360)
    preferred_installment_amount: Amount | None = None
    recovery_start: date | None = None  # advance: the recovery month
    remarks: str | None = Field(default=None, max_length=2000)


class LoanUpdate(BaseModel):
    requested_amount: Amount | None = None
    purpose: str | None = Field(default=None, min_length=3, max_length=1000)
    preferred_installments: int | None = Field(default=None, ge=1, le=360)
    preferred_installment_amount: Amount | None = None
    recovery_start: date | None = None
    remarks: str | None = Field(default=None, max_length=2000)


class LoanDecision(BaseModel):
    action: Literal["approve", "reject"]
    comment: Comment
    # At the final stage only: the amount and terms actually granted.
    approved_amount: Amount | None = None
    installments: int | None = Field(default=None, ge=1, le=360)
    recovery_start: date | None = None

    @model_validator(mode="after")
    def _reason(self) -> Self:
        if self.action == "reject" and not (self.comment and len(self.comment.strip()) >= 5):
            raise ValueError("Give a reason for the rejection (at least 5 characters)")
        return self


class Disbursement(BaseModel):
    amount: Amount
    disbursed_on: date
    method: Literal["bank_transfer", "cheque", "cash", "payroll", "other"]
    reference: str = Field(min_length=3, max_length=120)
    note: str | None = Field(default=None, max_length=1000)
    first_recovery_month: date | None = None
    idempotency_key: IdempotencyKey = None


class Repayment(BaseModel):
    amount: Amount
    paid_on: date
    reference: str = Field(min_length=3, max_length=120)
    note: str | None = Field(default=None, max_length=1000)
    # What happens to the remaining schedule after a part prepayment.
    reschedule: Literal["keep_installment", "keep_tenure"] = "keep_tenure"
    close: bool = False  # full repayment / early closure: amount must equal the closure amount
    idempotency_key: IdempotencyKey = None


class Restructure(BaseModel):
    installments: int = Field(ge=1, le=360)
    first_month: date
    annual_interest_rate: Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)] | None = None
    reason: Reason


class Reversal(BaseModel):
    transaction_id: uuid.UUID
    reason: Reason
    # For a payroll recovery: the open period in which to refund the deducted amount.
    refund_period_id: uuid.UUID | None = None


class Cancellation(BaseModel):
    reason: Reason


class EligibilityCheck(BaseModel):
    check: str
    passed: bool
    message: str


class EligibilityOut(BaseModel):
    eligible: bool
    checks: list[EligibilityCheck]
    monthly_gross: Decimal | None
    estimated_installment: Decimal | None


class InstallmentOut(ORMModel):
    id: uuid.UUID
    schedule_version: int
    seq: int
    due_month: date
    opening_principal: Decimal
    principal: Decimal
    interest: Decimal
    amount: Decimal
    recovered_principal: Decimal
    recovered_interest: Decimal
    status: str
    note: str | None


class TransactionOut(ORMModel):
    id: uuid.UUID
    kind: str
    amount: Decimal
    principal: Decimal
    interest: Decimal
    effective_date: date
    run_id: uuid.UUID | None
    reference: str | None
    note: str | None
    reverses_id: uuid.UUID | None
    reversed: bool = False
    created_at: datetime


class LoanOut(BaseModel):
    id: uuid.UUID
    number: str
    kind: str
    employee: EmployeeBrief
    loan_type: dict[str, Any]
    status: str
    requested_amount: Decimal
    purpose: str
    preferred_installments: int | None
    preferred_installment_amount: Decimal | None
    application_date: date
    recovery_start: date | None
    approved_amount: Decimal | None
    installments: int | None
    interest_method: str
    annual_interest_rate: Decimal
    eligibility: list[dict[str, Any]]
    current_stage: str | None
    stages: list[dict[str, Any]]
    rejection_reason: str | None
    disbursed_amount: Decimal | None
    disbursed_on: date | None
    disbursement_method: str | None
    disbursement_reference: str | None
    principal_outstanding: Decimal
    interest_outstanding: Decimal
    closure_amount: Decimal | None
    closed_at: datetime | None
    closure_reason: str | None
    cancel_reason: str | None
    remarks: str | None = None
    can_decide: bool = False
    version: int


class LoanDetail(LoanOut):
    schedule: list[InstallmentOut]
    transactions: list[TransactionOut]
    history: list[dict[str, Any]]
    documents: list[dict[str, Any]]


class SchedulePreviewIn(BaseModel):
    amount: Amount
    installments: int = Field(ge=1, le=360)
    interest_method: Literal["none", "simple", "reducing"] = "none"
    annual_interest_rate: Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)] = Decimal("0")
    rounding: Literal["paise", "rupee"] = "paise"
    first_month: date


# --- Arrears --------------------------------------------------------------------------


class RevisedLine(BaseModel):
    component_id: uuid.UUID
    amount: NonNegAmount | None = None
    percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)] | None = None


ArrearReason = Literal[
    "salary_revision",
    "promotion",
    "increment",
    "allowance_correction",
    "attendance_correction",
    "leave_correction",
    "calculation_error",
    "other",
]


class ArrearCreate(BaseModel):
    employee_id: uuid.UUID
    reason_type: ArrearReason
    reason: Reason
    effective_from: date
    effective_until: date | None = None
    revised_lines: list[RevisedLine] | None = Field(default=None, max_length=50)
    include_attendance: bool = False
    apply_going_forward: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.revised_lines and not self.include_attendance:
            raise ValueError("Give a revised salary structure, recalculate attendance and leave, or both")
        if self.apply_going_forward and not self.revised_lines:
            raise ValueError("Applying going forward needs a revised salary structure")
        if self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("The end date is before the start date")
        return self


class ArrearBatchCreate(BaseModel):
    employee_ids: list[uuid.UUID] = Field(min_length=1, max_length=50000)
    reason_type: ArrearReason
    reason: Reason
    effective_from: date
    effective_until: date | None = None
    include_attendance: bool = True


class ArrearAction(BaseModel):
    comment: Comment


class ArrearDecision(BaseModel):
    action: Literal["approve", "reject"]
    comment: Comment

    @model_validator(mode="after")
    def _reason(self) -> Self:
        if self.action == "reject" and not (self.comment and len(self.comment.strip()) >= 5):
            raise ValueError("Give a reason for the rejection (at least 5 characters)")
        return self


class ArrearInclude(BaseModel):
    period_id: uuid.UUID


class ArrearLineOut(ORMModel):
    id: uuid.UUID
    period_id: uuid.UUID
    period_start: date
    code: str
    name: str
    kind: str
    original_amount: Decimal
    revised_amount: Decimal
    difference: Decimal
    explanation: str
    statutory_bases: list[str]
    taxable: bool


class ArrearOut(BaseModel):
    id: uuid.UUID
    number: str
    employee: EmployeeBrief
    reason_type: str
    reason: str
    effective_from: date
    effective_until: date | None
    include_attendance: bool
    apply_going_forward: bool
    status: str
    target_period_id: uuid.UUID | None
    total_earnings: Decimal
    total_deductions: Decimal
    net: Decimal
    messages: list[dict[str, Any]]
    calculated_at: datetime | None
    approved_at: datetime | None
    rejection_reason: str | None
    created_at: datetime
    version: int


class ArrearDetail(ArrearOut):
    revised_lines: list[dict[str, Any]] | None
    lines: list[ArrearLineOut]
    periods: list[dict[str, Any]]
    history: list[dict[str, Any]]


class BatchOut(ORMModel):
    id: uuid.UUID
    kind: str
    status: str
    total: int
    processed: int
    failed_count: int
    errors: list[dict[str, Any]]
    created_at: datetime
    finished_at: datetime | None


# --- Settlement policy, exits and clearances ------------------------------------------


class NoticeRule(BaseModel):
    employment_types: list[Literal["full_time", "part_time", "contract", "intern"]] = Field(default_factory=list)
    on_probation: bool | None = None  # None = any
    required_days: int = Field(ge=0, le=365)


class ClearanceDepartment(BaseModel):
    key: str = Field(min_length=2, max_length=30, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=100)
    role_ids: list[int] = Field(default_factory=list, max_length=10)
    manager_clears: bool = False
    items: list[str] = Field(default_factory=list, max_length=20)
    # Automatic checks shown to the department: unreturned assets, open loans/advances, expenses.
    checks: list[Literal["assets", "loans", "expenses"]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _who(self) -> Self:
        if not self.role_ids and not self.manager_clears:
            raise ValueError(f"Say who clears {self.name}: roles, the manager or both")
        return self


class SettlementPolicyParams(BaseModel):
    notice_rules: list[NoticeRule] = Field(default_factory=list, max_length=20)
    default_notice_days: int = Field(ge=0, le=365)
    # Exit reasons for which a notice shortfall is recovered from the employee, and those for
    # which the company pays salary in lieu of notice. Neither applies unless listed.
    recover_notice_shortfall_for: list[Literal["resignation"]] = Field(default_factory=list)
    pay_in_lieu_for: list[Literal["termination", "mutual"]] = Field(default_factory=list)
    notice_wage_bases: list[WageBase] = Field(default_factory=lambda: ["basic_da"], min_length=1)  # type: ignore[arg-type]
    notice_divisor_kind: Literal["fixed", "calendar_days"] = "calendar_days"
    notice_divisor: Annotated[Decimal, Field(gt=0, le=31, max_digits=5, decimal_places=2)] | None = None
    clearance_departments: list[ClearanceDepartment] = Field(min_length=1, max_length=15)
    require_clearance: bool = True
    # Recoveries for unreturned assets proposed by clearances; off unless the company enables it.
    asset_recovery_allowed: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.notice_divisor_kind == "fixed" and self.notice_divisor is None:
            raise ValueError("Give the fixed notice-pay divisor")
        keys = [d.key for d in self.clearance_departments]
        if len(set(keys)) != len(keys):
            raise ValueError("Clearance department keys must be unique")
        return self


class SettlementPolicyWrite(BaseModel):
    name: str = Field(min_length=3, max_length=150)
    effective_from: date
    params: SettlementPolicyParams


class PolicyDecision(BaseModel):
    approve: bool
    note: Comment


class ExitDetails(BaseModel):
    resignation_date: date | None = None
    notice_date: date | None = None
    requested_last_day: date | None = None
    last_working_day: date | None = None  # the approved last working day (updates exit_date)
    reason_category: (
        Literal["resignation", "termination", "retirement", "contract_end", "mutual", "death", "other"] | None
    ) = None
    notice_required_days: int | None = Field(default=None, ge=0, le=365)
    notice_waived_days: int | None = Field(default=None, ge=0, le=365)
    notice_waiver_reason: str | None = Field(default=None, min_length=5, max_length=500)
    disablement: bool | None = None
    exit_comments: str | None = Field(default=None, max_length=4000)


class ClearanceDecision(BaseModel):
    action: Literal["clear", "reject", "waive", "reopen"]
    comments: Comment
    checklist: dict[str, bool] | None = None
    recovery_amount: NonNegAmount | None = None
    recovery_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _reason(self) -> Self:
        if self.action in ("reject", "waive") and not (self.comments and len(self.comments.strip()) >= 5):
            raise ValueError("Give a reason (at least 5 characters)")
        return self


# --- Settlement -----------------------------------------------------------------------


class SettlementCreate(BaseModel):
    offboarding_record_id: uuid.UUID
    payout_period_id: uuid.UUID | None = None


class SettlementCalculate(BaseModel):
    payout_period_id: uuid.UUID | None = None


class ManualItem(BaseModel):
    category: Literal["earning", "deduction"]
    code: str = Field(min_length=2, max_length=30, pattern=r"^[A-Z0-9_-]+$")
    label: str = Field(min_length=2, max_length=150)
    amount: Amount
    reason: Reason
    taxable: bool = True
    statutory_bases: list[WageBase] = Field(default_factory=list)
    kind: Literal["bonus", "incentive", "allowance", "recovery", "asset_recovery", "other"] = "other"


class ItemExemption(BaseModel):
    taxable_amount: NonNegAmount
    reason: Reason


class SettlementAction(BaseModel):
    comment: Comment
    version: int | None = None


class SettlementReject(BaseModel):
    reason: Reason


class SettlementItemOut(ORMModel):
    id: uuid.UUID
    category: str
    code: str
    label: str
    amount: Decimal
    taxable_amount: Decimal | None
    exemption_reason: str | None
    statutory_bases: list[str]
    source_type: str
    source_id: uuid.UUID | None
    formula: str
    policy: str
    period: str | None
    details: dict[str, Any]
    manual: bool
    reason: str | None


class SettlementOut(BaseModel):
    id: uuid.UUID
    number: str
    employee: EmployeeBrief
    offboarding_record_id: uuid.UUID
    status: str
    last_working_day: date
    exit_reason: str | None
    payout_period: dict[str, Any] | None
    total_earnings: Decimal
    total_deductions: Decimal
    net_before_statutory: Decimal
    final_net_pay: Decimal | None
    payment_reference: str | None
    paid_at: datetime | None
    messages: list[dict[str, Any]]
    calculated_at: datetime | None
    approved_at: datetime | None
    closed_at: datetime | None
    days_since_last_day: int
    version: int


class SettlementDetail(SettlementOut):
    items: list[SettlementItemOut]
    clearances: list[dict[str, Any]]
    gratuity: dict[str, Any] | None
    payroll_item: dict[str, Any] | None
    history: list[dict[str, Any]]
    exit: dict[str, Any]


# --- Gratuity and leave encashment ----------------------------------------------------


class GratuityRequest(BaseModel):
    employee_id: uuid.UUID
    last_working_day: date | None = None
    exit_reason: str | None = None


class GratuityApprove(BaseModel):
    exempt_amount: NonNegAmount | None = None
    exemption_reason: str | None = Field(default=None, min_length=5, max_length=500)

    @model_validator(mode="after")
    def _reason(self) -> Self:
        if self.exempt_amount and not self.exemption_reason:
            raise ValueError("Give the reason and the legal basis for the exempt amount")
        return self


class EncashmentPolicyWrite(BaseModel):
    leave_type_id: uuid.UUID
    effective_from: date
    on_exit: bool = True
    annual: bool = False
    max_days_exit: Annotated[Decimal, Field(gt=0, le=1000, max_digits=6, decimal_places=1)] | None = None
    max_days_annual: Annotated[Decimal, Field(gt=0, le=1000, max_digits=6, decimal_places=1)] | None = None
    min_balance_after_annual: Annotated[Decimal, Field(ge=0, le=1000, max_digits=6, decimal_places=1)] = Decimal("0")
    wage_bases: list[WageBase] = Field(min_length=1)
    divisor_kind: Literal["fixed", "calendar_days"] = "fixed"
    divisor: Annotated[Decimal, Field(gt=0, le=366, max_digits=6, decimal_places=2)] | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not (self.on_exit or self.annual):
            raise ValueError("Allow encashment on exit, annually or both")
        if self.divisor_kind == "fixed" and self.divisor is None:
            raise ValueError("Give the fixed divisor")
        return self


class EncashmentRequest(BaseModel):
    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    mode: Literal["exit", "annual"]
    days: Annotated[Decimal, Field(gt=0, le=1000, max_digits=6, decimal_places=1)] | None = None
    as_of: date | None = None


class EncashmentApprove(BaseModel):
    period_id: uuid.UUID | None = None  # annual encashment: pay in this open period
    exempt_amount: NonNegAmount | None = None
    exemption_reason: str | None = Field(default=None, min_length=5, max_length=500)

    @model_validator(mode="after")
    def _reason(self) -> Self:
        if self.exempt_amount and not self.exemption_reason:
            raise ValueError("Give the reason and the legal basis for the exempt amount")
        return self
