import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.schemas.employee import EmployeeRef, Phone

Field_ = Literal[
    "first_name",
    "middle_name",
    "last_name",
    "date_of_birth",
    "gender",
    "work_phone",
    "date_of_joining",
    "employment_type",
    "department_id",
    "designation_id",
    "location_id",
    "manager_id",
]


# --- Dashboard --------------------------------------------------------------------------


class Section(BaseModel):
    """``available`` is false with a ``reason`` when the module is not in the plan, the user
    lacks the permission, there is no employee record, or nothing is configured yet."""

    available: bool = True
    reason: Literal["not_in_plan", "no_permission", "no_employee_record", "not_configured"] | None = None


class Welcome(BaseModel):
    full_name: str | None
    employee_code: str | None
    designation: str | None
    department: str | None
    manager: EmployeeRef | None
    date_of_joining: date | None
    has_photo: bool
    profile_completion: int  # percent of the employee-maintained fields and required documents
    missing: list[str]


class AttendanceToday(Section):
    work_date: date | None = None
    status: str | None = None
    day_type: str | None = None
    first_in: datetime | None = None
    last_out: datetime | None = None
    worked_minutes: int = 0
    clocked_in: bool = False
    can_clock_in: bool = False
    can_clock_out: bool = False
    time_zone: str | None = None


class LeaveBalanceBrief(BaseModel):
    leave_type: str
    available: Decimal
    pending: Decimal


class UpcomingLeave(BaseModel):
    id: uuid.UUID
    leave_type: str
    start_date: date
    end_date: date
    days: Decimal


class LeaveSummary(Section):
    balances: list[LeaveBalanceBrief] = []
    pending_requests: int = 0
    upcoming: list[UpcomingLeave] = []


class PayrollSummary(Section):
    payslip_id: uuid.UUID | None = None
    period_name: str | None = None
    pay_date: date | None = None
    net: Decimal | None = None
    currency: str | None = None
    payment_status: str | None = None
    payslip_count: int = 0


class DocumentBrief(BaseModel):
    id: uuid.UUID
    title: str
    category: str
    uploaded_at: datetime
    review_status: str


class DocumentsSummary(Section):
    total: int = 0
    recent: list[DocumentBrief] = []
    required_total: int = 0
    required_done: int = 0
    missing_required: list[str] = []


class RequestsSummary(BaseModel):
    attendance_corrections: int = 0
    leave: int = 0
    overtime: int = 0
    expenses: int = 0
    profile_corrections: int = 0
    open_tasks: int = 0


class NotificationBrief(BaseModel):
    id: int
    title: str
    link: str | None
    read_at: datetime | None
    created_at: datetime


class NotificationsSummary(Section):
    unread: int = 0
    recent: list[NotificationBrief] = []


class AnnouncementBrief(BaseModel):
    id: uuid.UUID
    title: str
    published_at: datetime | None
    read: bool


class AnnouncementsSummary(Section):
    unread: int = 0
    recent: list[AnnouncementBrief] = []


class MyDashboard(BaseModel):
    has_employee_record: bool
    welcome: Welcome | None
    attendance: AttendanceToday
    leave: LeaveSummary
    payroll: PayrollSummary
    documents: DocumentsSummary
    requests: RequestsSummary
    notifications: NotificationsSummary
    announcements: AnnouncementsSummary
    generated_at: datetime


# --- Profile ----------------------------------------------------------------------------


class MyProfileUpdate(BaseModel):
    """Fields an employee maintains themselves. Official fields go through corrections."""

    model_config = ConfigDict(extra="forbid")

    version: int
    display_name: str | None = Field(default=None, max_length=200)
    preferred_language: str | None = Field(default=None, max_length=10, pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    personal_email: EmailStr | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, max_length=1000)


class ProfilePolicy(BaseModel):
    can_edit_display_name: bool
    editable_fields: list[str]
    correctable_fields: list[str]


class CorrectionCreate(BaseModel):
    field: Field_
    requested_value: str | None = Field(default=None, max_length=300)
    reason: str = Field(min_length=5, max_length=1000)


class CorrectionDecision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class CorrectionOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef | None
    field: str
    field_label: str
    current_value: str | None
    current_label: str | None
    requested_value: str | None
    requested_label: str | None
    reason: str
    status: str
    review_comment: str | None
    reviewed_at: datetime | None
    created_at: datetime


# --- My onboarding / offboarding --------------------------------------------------------


class MyTask(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    due_date: date | None
    status: str
    overdue: bool
    assigned_to_me: bool
    owner_label: str


class MyChecklist(BaseModel):
    kind: Literal["onboarding", "offboarding"]
    id: uuid.UUID
    status: str
    start_date: date | None
    exit_date: date | None
    total_tasks: int
    completed_tasks: int
    tasks: list[MyTask]


class MyTaskUpdate(BaseModel):
    status: Literal["pending", "completed"]
