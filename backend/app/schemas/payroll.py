import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel
from app.schemas.employee import EmployeeRef

Currency = Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
# Phase 2: wage bases a pay component or adjustment counts towards.
StatutoryBase = Literal["pf", "esi", "pt", "lwf", "hra", "basic_da"]


class PayrollSettingsWrite(BaseModel):
    currency: str = Currency
    pay_day: int = Field(28, ge=1, le=31)
    proration_basis: Literal["calendar_days", "working_days", "fixed_days"] = "calendar_days"
    fixed_days: int | None = Field(default=None, ge=1, le=31)
    rounding: Literal["half_up", "half_even"] = "half_up"
    deduct_unpaid_absence: bool = True
    pay_overtime: bool = True
    standard_monthly_hours: int = Field(208, ge=1, le=744)
    # Sequential approval stages (Phase 9); empty = a single approval.
    approval_stages: list["ApprovalStage"] = Field(default_factory=list, max_length=3)
    # Phase 2: statutory deductions declared as handled outside the product, or calculated here
    # from approved statutory rule versions. Employer registration numbers are not secret.
    statutory_mode: Literal["external", "calculated"] = "external"
    employer_tan: str | None = Field(default=None, pattern=r"^[A-Z]{4}[0-9]{5}[A-Z]$")
    employer_pan: str | None = Field(default=None, pattern=r"^[A-Z]{5}[0-9]{4}[A-Z]$")
    pf_establishment_code: str | None = Field(default=None, min_length=3, max_length=30, pattern=r"^[A-Z0-9/]+$")
    esi_employer_code: str | None = Field(default=None, min_length=3, max_length=30, pattern=r"^[0-9A-Z]+$")
    default_work_state: str | None = Field(default=None, min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.proration_basis == "fixed_days" and self.fixed_days is None:
            raise ValueError("Give the fixed number of days per month")
        from app.statutory.rules import STATES  # noqa: PLC0415

        if self.default_work_state is not None and self.default_work_state not in STATES:
            raise ValueError("default_work_state must be a state code such as MH")
        return self


class ApprovalStage(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    role_ids: list[int] = Field(min_length=1, max_length=10)


class StageApprovalOut(BaseModel):
    stage_index: int
    stage_name: str
    approved_by: str | None
    approved_at: datetime
    comment: str | None


class PayrollSettingsOut(PayrollSettingsWrite, ORMModel):
    pay_frequency: str
    # Phase 18 (read-only here; changed through /payroll/compliance/validation/production).
    statutory_production_enabled: bool = False
    statutory_production_enabled_at: datetime | None = None
    statutory_production_note: str | None = None
    updated_at: datetime | None = None


class PayComponentWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Z0-9_]+$")
    kind: Literal["earning", "deduction"]
    calculation: Literal["fixed", "percent_of_basic", "percent_of_gross"] = "fixed"
    default_percent: Decimal | None = Field(default=None, ge=0, le=100, max_digits=7, decimal_places=4)
    prorated: bool = True
    is_basic: bool = False
    is_statutory: bool = False
    taxable: bool = True
    display_order: int = Field(100, ge=0, le=10000)
    statutory_bases: list[StatutoryBase] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.is_basic and (self.kind != "earning" or self.calculation != "fixed"):
            raise ValueError("The basic component must be a fixed earning")
        return self


class PayComponentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    default_percent: Decimal | None = Field(default=None, ge=0, le=100, max_digits=7, decimal_places=4)
    prorated: bool | None = None
    taxable: bool | None = None
    display_order: int | None = Field(default=None, ge=0, le=10000)
    status: Literal["active", "inactive"] | None = None
    statutory_bases: list[StatutoryBase] | None = Field(default=None, max_length=6)


class PayComponentOut(ORMModel):
    id: uuid.UUID
    name: str
    code: str
    kind: str
    calculation: str
    default_percent: Decimal | None
    prorated: bool
    is_basic: bool
    is_statutory: bool
    taxable: bool
    display_order: int
    status: str
    statutory_bases: list[str] = []


class SalaryLineWrite(BaseModel):
    component_id: uuid.UUID
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    percent: Decimal | None = Field(default=None, ge=0, le=100, max_digits=7, decimal_places=4)


class SalaryConfigurationWrite(BaseModel):
    employee_id: uuid.UUID
    effective_from: date
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    note: str | None = Field(default=None, max_length=500)
    lines: list[SalaryLineWrite] = Field(min_length=1, max_length=50)


class ComponentRef(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    kind: str
    calculation: str
    is_statutory: bool


class SalaryLineOut(BaseModel):
    component: ComponentRef
    amount: Decimal | None
    percent: Decimal | None


class SalaryConfigurationOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    effective_from: date
    currency: str
    note: str | None
    lines: list[SalaryLineOut]
    monthly_fixed_earnings: Decimal
    used_in_approved_run: bool
    created_at: datetime


class PeriodCreate(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class StatutoryDeclaration(BaseModel):
    external: bool
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.external and not (self.note and len(self.note.strip()) >= 10):
            raise ValueError("Describe how statutory deductions are handled outside ConnectHiveCRM")
        return self


class PeriodOut(ORMModel):
    id: uuid.UUID
    name: str
    start_date: date
    end_date: date
    pay_date: date
    status: str
    statutory_external: bool
    statutory_declared_at: datetime | None
    statutory_note: str | None
    run_id: uuid.UUID | None = None
    run_status: str | None = None


class UserRef(BaseModel):
    id: uuid.UUID
    email: str


class RunOut(BaseModel):
    id: uuid.UUID
    period: PeriodOut
    status: str
    currency: str
    calc_version: str
    employee_count: int
    processed_count: int
    error_count: int
    warning_count: int
    total_gross: Decimal
    total_deductions: Decimal
    total_net: Decimal
    statutory_mode: str | None
    # Phase 18: validated | unvalidated (calculated runs only), set when the run was calculated.
    statutory_validation: str | None = None
    failure_reason: str | None
    created_by: UserRef | None
    processed_by: UserRef | None
    submitted_by: UserRef | None
    approved_by: UserRef | None
    # Phase 9: approvals of earlier stages and the stage now awaited (None = single approval).
    stage_approvals: list[StageApprovalOut] = []
    awaiting_stage: str | None = None
    stages_total: int = 0
    processed_at: datetime | None
    approved_at: datetime | None
    locked_at: datetime | None
    paid_at: datetime | None
    created_at: datetime
    approval_blockers: list[str] = []
    version: int


class RunItemOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    status: str
    currency: str
    period_days: Decimal
    payable_days: Decimal
    unpaid_days: Decimal
    overtime_minutes: int
    gross: Decimal
    deductions: Decimal
    net: Decimal
    lines: list[dict]
    messages: list[dict]
    payment_status: str
    payment_reference: str | None
    paid_at: datetime | None
    input_hash: str


class RunItemDetail(RunItemOut):
    input_snapshot: dict
    # Phase 2: employer statutory contributions (never part of net pay) and the statutory breakdown.
    employer_contributions: list[dict] = []
    statutory: dict = {}


class RunAction(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class PaymentRecord(BaseModel):
    status: Literal["processing", "paid", "failed"]
    item_ids: list[uuid.UUID] | None = Field(default=None, max_length=50000)
    reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.status == "paid" and not (self.reference and self.reference.strip()):
            raise ValueError("Give the payment reference reported by your bank or payment provider")
        return self


class AdjustmentWrite(BaseModel):
    employee_id: uuid.UUID
    period_id: uuid.UUID
    kind: Literal["earning", "deduction"]
    source: Literal["manual", "correction", "reversal"] = "manual"
    label: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    reason: str = Field(min_length=3, max_length=1000)
    related_run_item_id: uuid.UUID | None = None
    # Phase 2: e.g. arrears of basic count towards PF wages: ["pf", "esi", "basic_da"].
    statutory_bases: list[StatutoryBase] = Field(default_factory=list, max_length=6)
    taxable: bool = True


class AdjustmentOut(ORMModel):
    id: uuid.UUID
    employee: EmployeeRef | None = None
    period_id: uuid.UUID
    kind: str
    source: str
    label: str
    amount: Decimal
    reason: str
    status: str
    related_run_item_id: uuid.UUID | None
    expense_claim_id: uuid.UUID | None
    applied_run_id: uuid.UUID | None
    created_at: datetime
    statutory_bases: list[str] = []
    taxable: bool = True


class PayslipSummary(BaseModel):
    id: uuid.UUID
    number: str
    employee: EmployeeRef
    period_name: str
    pay_date: date
    currency: str
    net: Decimal
    issued_at: datetime
    payment_status: str


class PayslipOut(BaseModel):
    id: uuid.UUID
    number: str
    employee: EmployeeRef
    issued_at: datetime
    content: dict
    statutory_note: str | None
    payment_status: str


PayrollSettingsWrite.model_rebuild()
