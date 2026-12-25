import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel
from app.schemas.employee import EmployeeRef

Session = Literal["full", "first_half", "second_half"]
Days = Field(max_digits=5, decimal_places=1)


class LeaveTypeWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    description: str | None = Field(default=None, max_length=500)
    is_paid: bool = True
    allow_half_day: bool = True
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


class LeaveTypeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    allow_half_day: bool | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    status: Literal["active", "inactive"] | None = None


class LeavePolicyWrite(BaseModel):
    effective_from: date
    annual_entitlement: Decimal = Field(Decimal("0"), ge=0, le=366, max_digits=5, decimal_places=1)
    accrual_frequency: Literal["annual", "quarterly", "monthly", "none"] = "annual"
    # Phase 18: credit per leave year or per year of service; joiner proration; balance cap.
    accrual_basis: Literal["leave_year", "joining_date"] = "leave_year"
    proration: Literal["joining_month", "days", "none"] = "joining_month"
    max_balance: Decimal | None = Field(default=None, gt=0, le=999, max_digits=5, decimal_places=1)
    carry_forward_max: Decimal = Field(Decimal("0"), ge=0, le=366, max_digits=5, decimal_places=1)
    carry_forward_expiry_months: int | None = Field(default=None, ge=1, le=24)
    max_consecutive_days: Decimal | None = Field(default=None, gt=0, le=366, max_digits=5, decimal_places=1)
    min_notice_days: int = Field(0, ge=0, le=365)
    allow_negative_balance: bool = False
    employment_types: list[Literal["full_time", "part_time", "contract", "intern"]] = Field(default_factory=list)
    available_during_probation: bool = True
    count_non_working_days: bool = False
    attachment_required_over_days: Decimal | None = Field(default=None, gt=0, le=366, max_digits=5, decimal_places=1)


class LeavePolicyOut(LeavePolicyWrite, ORMModel):
    id: uuid.UUID
    leave_type_id: uuid.UUID
    created_at: datetime


class LeaveTypeOut(ORMModel):
    id: uuid.UUID
    name: str
    code: str
    description: str | None
    is_paid: bool
    allow_half_day: bool
    color: str | None
    status: str
    current_policy: LeavePolicyOut | None = None


class LeaveRequestCreate(BaseModel):
    leave_type_id: uuid.UUID
    start_date: date
    end_date: date
    start_session: Session = "full"
    end_session: Session = "full"
    reason: str | None = Field(default=None, max_length=1000)
    # HR (leave:manage) may record leave for another employee.
    employee_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.end_date < self.start_date:
            raise ValueError("The end date is before the start date")
        if (self.end_date - self.start_date).days > 366:
            raise ValueError("A leave request can cover at most one year")
        if self.start_date == self.end_date and self.start_session != self.end_session:
            raise ValueError("A one-day request has one session: full day, first half or second half")
        if self.start_date != self.end_date:
            if self.start_session == "first_half":
                raise ValueError("A multi-day request can start in the second half of the first day, not the first")
            if self.end_session == "second_half":
                raise ValueError("A multi-day request can end after the first half of the last day, not the second")
        return self


class LeavePreview(BaseModel):
    days: Decimal
    working_days: list[date]
    excluded: list[dict]
    balance_before: Decimal | None
    balance_after: Decimal | None
    problems: list[str]


class LeaveRequestOut(ORMModel):
    id: uuid.UUID
    employee: EmployeeRef | None = None
    leave_type: "LeaveTypeRef | None" = None
    start_date: date
    end_date: date
    start_session: str
    end_session: str
    days: Decimal
    reason: str | None
    status: str
    reviewed_at: datetime | None
    review_comment: str | None
    cancelled_at: datetime | None
    created_at: datetime
    has_attachment: bool = False
    attachment_required: bool = False


class LeaveTypeRef(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    color: str | None
    is_paid: bool


class LeaveDecision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class BalanceOut(BaseModel):
    leave_type: LeaveTypeRef
    balance: Decimal
    pending: Decimal
    available: Decimal
    taken_this_year: Decimal
    allow_negative: bool


class LedgerEntry(ORMModel):
    id: int
    kind: str
    days: Decimal
    effective_date: date
    period_key: str | None
    leave_request_id: uuid.UUID | None
    note: str | None
    created_at: datetime


class BalanceAdjustment(BaseModel):
    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    kind: Literal["opening", "adjustment"] = "adjustment"
    days: Decimal = Field(max_digits=6, decimal_places=1)
    effective_date: date
    note: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.days == 0:
            raise ValueError("Give a non-zero number of days")
        return self


class CalendarEntry(BaseModel):
    request_id: uuid.UUID
    employee: EmployeeRef
    leave_type: LeaveTypeRef
    start_date: date
    end_date: date
    start_session: str
    end_session: str
    status: str


class TeamCalendar(BaseModel):
    start: date
    end: date
    entries: list[CalendarEntry]
    holidays: list[dict]


LeaveRequestOut.model_rebuild()
