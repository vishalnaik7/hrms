import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.schemas.employee import EmployeeRef

Code = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
Color = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


def _weekdays(value: list[int]) -> list[int]:
    if any(d < 1 or d > 7 for d in value):
        raise ValueError("Weekdays are 1 (Monday) to 7 (Sunday)")
    return sorted(set(value))


# --- Attendance policy ------------------------------------------------------------------


class AttendancePolicyWrite(BaseModel):
    effective_from: date
    default_shift_start: time = time(9, 0)
    default_shift_end: time = time(18, 0)
    default_break_minutes: int = Field(60, ge=0, le=600)
    grace_minutes: int = Field(10, ge=0, le=240)
    early_departure_grace_minutes: int = Field(10, ge=0, le=240)
    half_day_minutes: int = Field(240, ge=1, le=1440)
    full_day_minutes: int = Field(420, ge=1, le=1440)
    auto_break_minutes: int = Field(60, ge=0, le=240)
    overtime_enabled: bool = True
    overtime_threshold_minutes: int = Field(30, ge=0, le=1440)
    overtime_daily_cap_minutes: int = Field(240, ge=0, le=1440)
    overtime_on_days_off: bool = True
    overtime_rate_multiplier: Decimal = Field(Decimal("1.50"), ge=1, le=10, max_digits=4, decimal_places=2)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.full_day_minutes < self.half_day_minutes:
            raise ValueError("A full day cannot be shorter than a half day")
        if self.default_shift_start == self.default_shift_end:
            raise ValueError("The default shift cannot start and end at the same time")
        return self


class AttendancePolicyOut(AttendancePolicyWrite, ORMModel):
    id: uuid.UUID | None
    is_default: bool = False
    created_at: datetime | None = None


# --- Punches and attendance -------------------------------------------------------------


class PunchRequest(BaseModel):
    source: Literal["web", "mobile"] = "web"


class PunchOut(ORMModel):
    id: int
    kind: str
    occurred_at: datetime
    work_date: date
    source: str
    voided_at: datetime | None
    correction_request_id: uuid.UUID | None


class DailyAttendanceOut(ORMModel):
    id: uuid.UUID
    employee: EmployeeRef | None = None
    work_date: date
    status: str
    is_working_day: bool
    scheduled_start: datetime | None
    scheduled_end: datetime | None
    scheduled_minutes: int
    first_in: datetime | None
    last_out: datetime | None
    is_open: bool
    worked_minutes: int
    break_minutes: int
    late_minutes: int
    early_departure_minutes: int
    overtime_eligible_minutes: int
    leave_days: Decimal
    has_correction: bool
    shift_name: str | None = None


class TodayStatus(BaseModel):
    """The caller's attendance today (company time zone)."""

    work_date: date
    clocked_in: bool
    can_clock_in: bool
    can_clock_out: bool
    summary: DailyAttendanceOut | None
    punches: list[PunchOut]
    schedule: "ScheduleDay"
    time_zone: str


class AttendanceDayDetail(BaseModel):
    summary: DailyAttendanceOut | None
    punches: list[PunchOut]
    corrections: list["CorrectionOut"]


class AttendanceDashboard(BaseModel):
    work_date: date
    headcount: int
    present: int
    late: int
    on_leave: int
    not_clocked_in: int
    clocked_in_now: int
    holiday_or_off: int
    missing_punch_yesterday: int
    pending_corrections: int
    pending_leave: int
    pending_overtime: int


# --- Corrections ------------------------------------------------------------------------


class CorrectionCreate(BaseModel):
    work_date: date
    requested_in: datetime | None = None
    requested_out: datetime | None = None
    reason: str = Field(min_length=3, max_length=1000)
    # HR may file a correction for another employee; employees always file for themselves.
    employee_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.requested_in is None and self.requested_out is None:
            raise ValueError("Give a corrected clock-in time, clock-out time or both")
        for value in (self.requested_in, self.requested_out):
            if value is not None and value.tzinfo is None:
                raise ValueError("Times must include a time zone offset")
        if self.requested_in and self.requested_out and self.requested_out <= self.requested_in:
            raise ValueError("Clock-out must be after clock-in")
        return self


class ReviewDecision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class CorrectionOut(ORMModel):
    id: uuid.UUID
    employee: EmployeeRef | None = None
    work_date: date
    requested_in: datetime | None
    requested_out: datetime | None
    reason: str
    status: str
    original: dict
    reviewed_at: datetime | None
    review_comment: str | None
    created_at: datetime


# --- Shifts and calendars ---------------------------------------------------------------


class ShiftWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Code
    start_time: time
    end_time: time
    break_minutes: int = Field(0, ge=0, le=600)
    days_of_week: list[int] = Field(default_factory=list, max_length=7)
    grace_minutes: int | None = Field(default=None, ge=0, le=240)
    color: str | None = Color

    _days = field_validator("days_of_week")(_weekdays)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.start_time == self.end_time:
            raise ValueError("A shift cannot start and end at the same time")
        if self.break_minutes >= _shift_minutes(self.start_time, self.end_time):
            raise ValueError("The break must be shorter than the shift")
        return self


class ShiftUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    break_minutes: int | None = Field(default=None, ge=0, le=600)
    grace_minutes: int | None = Field(default=None, ge=0, le=240)
    color: str | None = Color
    status: Literal["active", "inactive"] | None = None


def _shift_minutes(start: time, end: time) -> int:
    s, e = start.hour * 60 + start.minute, end.hour * 60 + end.minute
    return e - s if e > s else e + 1440 - s


class ShiftOut(ORMModel):
    id: uuid.UUID
    name: str
    code: str
    start_time: time
    end_time: time
    break_minutes: int
    days_of_week: list[int]
    grace_minutes: int | None
    color: str | None
    status: str
    overnight: bool
    duration_minutes: int


class ShiftAssignmentWrite(BaseModel):
    shift_template_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.employee_id is None) == (self.team_id is None):
            raise ValueError("Assign the shift to one employee or one team")
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("The end date is before the start date")
        return self


class RefOut(BaseModel):
    id: uuid.UUID
    name: str


class ShiftAssignmentOut(BaseModel):
    id: uuid.UUID
    shift: RefOut
    employee: EmployeeRef | None
    team: RefOut | None
    effective_from: date
    effective_to: date | None


class CalendarWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    work_week: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5], min_length=1, max_length=7)
    is_default: bool = False

    _days = field_validator("work_week")(_weekdays)


class CalendarUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    work_week: list[int] | None = Field(default=None, min_length=1, max_length=7)
    is_default: bool | None = None
    status: Literal["active", "inactive"] | None = None

    @field_validator("work_week")
    @classmethod
    def _days(cls, value: list[int] | None) -> list[int] | None:
        return _weekdays(value) if value is not None else None


class CalendarOut(ORMModel):
    id: uuid.UUID
    name: str
    work_week: list[int]
    is_default: bool
    status: str
    holiday_count: int = 0


class HolidayWrite(BaseModel):
    holiday_date: date
    name: str = Field(min_length=1, max_length=120)


class HolidayOut(ORMModel):
    id: uuid.UUID
    calendar_id: uuid.UUID
    holiday_date: date
    name: str


class CalendarAssignmentWrite(BaseModel):
    calendar_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.employee_id is None) == (self.location_id is None):
            raise ValueError("Assign the calendar to one employee or one location")
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("The end date is before the start date")
        return self


class CalendarAssignmentOut(BaseModel):
    id: uuid.UUID
    calendar: RefOut
    employee: EmployeeRef | None
    location: RefOut | None
    effective_from: date
    effective_to: date | None


class ScheduleDay(BaseModel):
    work_date: date
    is_working_day: bool
    day_type: Literal["working", "weekly_off", "holiday"]
    holiday_name: str | None = None
    shift_id: uuid.UUID | None = None
    shift_name: str | None = None
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    scheduled_minutes: int = 0
    calendar_name: str | None = None


# --- Overtime ---------------------------------------------------------------------------


class OvertimeCreate(BaseModel):
    work_date: date
    claimed_minutes: int = Field(gt=0, le=1440)
    reason: str = Field(min_length=3, max_length=1000)


class OvertimeDecision(BaseModel):
    approve: bool
    approved_minutes: int | None = Field(default=None, ge=0, le=1440)
    comment: str | None = Field(default=None, max_length=1000)


class OvertimeCorrection(BaseModel):
    approved_minutes: int = Field(ge=0, le=1440)
    reason: str = Field(min_length=3, max_length=1000)


class OvertimeOut(ORMModel):
    id: uuid.UUID
    employee: EmployeeRef | None = None
    work_date: date
    claimed_minutes: int
    eligible_minutes: int
    approved_minutes: int | None
    status: str
    reason: str
    reviewed_at: datetime | None
    review_comment: str | None
    supersedes_id: uuid.UUID | None
    payroll_run_id: uuid.UUID | None
    created_at: datetime


class OvertimeEligibility(BaseModel):
    work_date: date
    eligible_minutes: int
    already_claimed: bool
    reason: str | None = None


class OvertimeSummaryRow(BaseModel):
    employee: EmployeeRef
    approved_minutes: int
    pending_minutes: int
    requests: int


class ApprovalOut(ORMModel):
    action: str
    actor_user_id: uuid.UUID | None
    comment: str | None
    data: dict | None
    created_at: datetime


TodayStatus.model_rebuild()
AttendanceDayDetail.model_rebuild()
