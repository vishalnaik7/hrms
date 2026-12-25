import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.employee import EmployeeRef

REASONS = r"^(resignation|termination|retirement|contract_end|mutual|other)$"


class TaskWrite(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    assignee_user_id: uuid.UUID | None = None
    due_date: date | None = None
    # Shown to the employee in self-service (tasks assigned to them are always shown).
    employee_visible: bool = False

    @field_validator("title")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    assignee_user_id: uuid.UUID | None = None
    due_date: date | None = None
    status: str | None = Field(default=None, pattern=r"^(pending|completed|cancelled)$")
    employee_visible: bool | None = None


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    assignee: "UserRef | None"
    due_date: date | None
    status: str
    overdue: bool
    completed_at: datetime | None
    completed_by: str | None
    can_complete: bool
    employee_visible: bool = False
    category: str | None = None
    document_category_id: uuid.UUID | None = None
    from_template: bool = False


class UserRef(BaseModel):
    id: uuid.UUID
    full_name: str


class OnboardingCreate(BaseModel):
    employee_id: uuid.UUID
    start_date: date | None = None
    target_date: date | None = None
    notes: str | None = Field(default=None, max_length=5000)
    use_default_tasks: bool = True
    # Generate the tasks from this template instead of the defaults (Strength plan).
    template_id: uuid.UUID | None = None


class OffboardingCreate(BaseModel):
    employee_id: uuid.UUID
    exit_date: date
    reason_category: str | None = Field(default=None, pattern=REASONS)
    reason_notes: str | None = Field(default=None, max_length=5000)
    notes: str | None = Field(default=None, max_length=5000)
    use_default_tasks: bool = True
    template_id: uuid.UUID | None = None


class RecordUpdate(BaseModel):
    """Partial update. ``status`` accepts ``cancelled`` (any open record) or ``completed``
    (when no task is pending)."""

    notes: str | None = Field(default=None, max_length=5000)
    start_date: date | None = None
    target_date: date | None = None
    exit_date: date | None = None
    reason_category: str | None = Field(default=None, pattern=REASONS)
    reason_notes: str | None = Field(default=None, max_length=5000)
    status: str | None = Field(default=None, pattern=r"^(completed|cancelled)$")


class FinalizeRequest(BaseModel):
    """Explicit, confirmed end of an offboarding."""

    confirm: bool
    deactivate_account: bool = False


class Progress(BaseModel):
    total: int
    completed: int
    overdue: int


class RecordSummary(BaseModel):
    id: uuid.UUID
    kind: str
    employee: EmployeeRef
    department: str | None
    status: str
    start_date: date | None = None
    target_date: date | None = None
    exit_date: date | None = None
    progress: Progress
    created_at: datetime
    completed_at: datetime | None


class RecordDetail(RecordSummary):
    notes: str | None
    reason_category: str | None = None
    reason_notes: str | None = None
    finalized_at: datetime | None = None
    account_deactivated: bool | None = None
    tasks: list[TaskOut]
    can_manage: bool
    can_finalize: bool = False
    template: "TemplateRef | None" = None


class TemplateRef(BaseModel):
    id: uuid.UUID
    name: str
    version: int


class MyTask(TaskOut):
    kind: str
    record_id: uuid.UUID
    employee: EmployeeRef


TaskOut.model_rebuild()
RecordDetail.model_rebuild()
