import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


EmploymentType = Literal["full_time", "part_time", "contract", "intern"]


class RecordCreate(_Strict):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    personal_email: EmailStr
    phone: str | None = Field(default=None, max_length=30)
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    employment_type: EmploymentType = "full_time"
    planned_joining_date: date
    hr_owner_user_id: uuid.UUID | None = None
    manager_employee_id: uuid.UUID | None = None
    position_id: uuid.UUID | None = None
    joining_instructions: str | None = Field(default=None, max_length=5000)
    internal_notes: str | None = Field(default=None, max_length=5000)
    # A pre-boarding template; when omitted the best matching active one is used, if any.
    template_id: uuid.UUID | None = None
    use_template: bool = True


class RecordUpdate(_Strict):
    version: int
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    personal_email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    employment_type: EmploymentType | None = None
    planned_joining_date: date | None = None
    hr_owner_user_id: uuid.UUID | None = None
    manager_employee_id: uuid.UUID | None = None
    joining_instructions: str | None = Field(default=None, max_length=5000)
    internal_notes: str | None = Field(default=None, max_length=5000)


class TaskCreate(_Strict):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    owner: Literal["candidate", "hr"]
    kind: Literal["task", "document", "information"] = "task"
    assignee_user_id: uuid.UUID | None = None
    document_category_id: uuid.UUID | None = None
    due_date: date | None = None


class TaskUpdate(_Strict):
    action: Literal["complete", "reopen", "exception", "cancel", "reassign"]
    note: str | None = Field(default=None, max_length=1000)
    assignee_user_id: uuid.UUID | None = None
    due_date: date | None = None


class JoinIn(_Strict):
    """The explicit joining transition. ``create`` makes a new employee record; ``link`` uses an
    existing one (e.g. a rehire). Nothing happens automatically on the joining date."""

    mode: Literal["create", "link"]
    employee_id: uuid.UUID | None = None
    employee_code: str | None = Field(default=None, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    work_email: EmailStr | None = None
    date_of_joining: date | None = None
    start_onboarding: bool = True
    onboarding_template_id: uuid.UUID | None = None
    # Required when tasks are still open, so leaving them unfinished is a deliberate choice.
    confirm_open_tasks: bool = False


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    owner: str
    kind: str
    assignee_user_id: uuid.UUID | None
    assignee: str | None
    document_category_id: uuid.UUID | None
    document_category: str | None
    due_date: date | None
    overdue: bool
    status: str
    response_text: str | None
    has_file: bool
    exception_note: str | None
    completed_at: datetime | None
    completed_by_candidate: bool


class InvitationOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    active: bool


class DuplicateOut(BaseModel):
    employee_id: uuid.UUID
    employee_code: str
    name: str
    reason: str


class RecordOut(BaseModel):
    id: uuid.UUID
    first_name: str
    last_name: str
    personal_email: str
    phone: str | None
    department_id: uuid.UUID | None
    department: str | None
    location_id: uuid.UUID | None
    location: str | None
    designation_id: uuid.UUID | None
    designation: str | None
    employment_type: str
    planned_joining_date: date
    hr_owner_user_id: uuid.UUID | None
    hr_owner: str | None
    manager_employee_id: uuid.UUID | None
    manager: str | None
    position_id: uuid.UUID | None
    status: str
    employee_id: uuid.UUID | None
    joined_at: datetime | None
    version: int
    tasks_total: int
    tasks_done: int
    tasks_overdue: int
    exceptions: int
    created_at: datetime


class RecordDetail(RecordOut):
    joining_instructions: str | None
    # Null for readers without preboarding:manage.
    internal_notes: str | None
    tasks: list[TaskOut]
    invitations: list[InvitationOut]
    possible_duplicates: list[DuplicateOut]
    template_version_id: uuid.UUID | None


class JoinOut(BaseModel):
    record: RecordDetail
    employee_id: uuid.UUID
    documents_moved: int
    onboarding_id: uuid.UUID | None
    onboarding_error: str | None


# --- Candidate portal ---------------------------------------------------------------------


class PortalSessionIn(_Strict):
    token: str = Field(min_length=20, max_length=200)


class PortalSessionOut(BaseModel):
    access_token: str
    expires_in: int


class PortalTaskOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    kind: str
    document_category: str | None
    due_date: date | None
    status: str
    response_text: str | None
    has_file: bool


class PortalOut(BaseModel):
    first_name: str
    company: str
    planned_joining_date: date
    department: str | None
    location: str | None
    designation: str | None
    joining_instructions: str | None
    hr_contact: str | None
    status: str
    tasks: list[PortalTaskOut]


class PortalCompleteIn(_Strict):
    response_text: str | None = Field(default=None, max_length=2000)
