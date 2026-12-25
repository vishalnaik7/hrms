"""Onboarding/offboarding templates (Phase 7)."""

import uuid
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.employee import EmployeeRef

TaskCategory = Literal["hr", "it", "finance", "facilities", "manager", "employee", "compliance", "other"]
OwnerType = Literal["employee", "manager", "record_creator", "user"]
EmploymentTypeName = Literal["full_time", "part_time", "contract", "intern"]


class TaskConditions(BaseModel):
    """Every given list must contain the employee's value; omitted lists match everyone."""

    model_config = ConfigDict(extra="forbid")

    employment_types: list[EmploymentTypeName] | None = Field(default=None, max_length=4)
    department_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    location_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    designation_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)

    def is_empty(self) -> bool:
        return not any((self.employment_types, self.department_ids, self.location_ids, self.designation_ids))


class TemplateTaskWrite(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category: TaskCategory = "hr"
    owner_type: OwnerType = "record_creator"
    owner_user_id: uuid.UUID | None = None
    due_offset_days: int = Field(default=0, ge=-365, le=365)
    employee_visible: bool = False
    document_category_id: uuid.UUID | None = None
    conditions: TaskConditions | None = None

    @field_validator("title")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _owner(self) -> Self:
        if self.owner_type == "user" and self.owner_user_id is None:
            raise ValueError("Choose the user who owns this task")
        if self.owner_type != "user":
            self.owner_user_id = None
        return self


class TemplateCriteria(BaseModel):
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    employment_type: EmploymentTypeName | None = None


class TemplateCreate(TemplateCriteria):
    kind: Literal["onboarding", "offboarding", "preboarding"] = "onboarding"
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    tasks: list[TemplateTaskWrite] = Field(min_length=1, max_length=100)


class TemplateUpdate(TemplateCriteria):
    """Name, description, matching criteria and status. Tasks change through a new version."""

    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    status: Literal["active", "archived"] = "active"


class VersionCreate(BaseModel):
    tasks: list[TemplateTaskWrite] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=300)


class TemplateTaskOut(BaseModel):
    id: uuid.UUID
    position: int
    title: str
    description: str | None
    category: str
    owner_type: str
    owner_user_id: uuid.UUID | None
    owner_name: str | None
    due_offset_days: int
    employee_visible: bool
    document_category_id: uuid.UUID | None
    document_category: str | None
    conditions: dict | None


class VersionOut(BaseModel):
    id: uuid.UUID
    version: int
    note: str | None
    created_at: datetime
    created_by: str | None
    task_count: int
    records_using: int


class TemplateSummary(TemplateCriteria):
    id: uuid.UUID
    kind: str
    name: str
    description: str | None
    status: str
    department: str | None
    location: str | None
    designation: str | None
    current_version: int | None
    task_count: int
    updated_at: datetime


class TemplateDetail(TemplateSummary):
    tasks: list[TemplateTaskOut]
    versions: list[VersionOut]


class GenerateRequest(BaseModel):
    """Generate tasks for a checklist from a template (its current version). Without
    ``template_id`` the best matching active template is used."""

    template_id: uuid.UUID | None = None


class GenerateResult(BaseModel):
    template_id: uuid.UUID
    template_name: str
    version: int
    created: int
    skipped_existing: int
    skipped_by_condition: int


class TemplateMatch(BaseModel):
    template: TemplateSummary | None


class OnboardingDashboard(BaseModel):
    kind: str
    open_records: int
    not_started: int
    in_progress: int
    completed_last_30_days: int
    overdue_tasks: int
    records_with_overdue: int
    average_completion_percent: float | None
    by_department: list[dict]
    overdue_by_category: list[dict]


class OverdueTaskRow(BaseModel):
    task_id: uuid.UUID
    record_id: uuid.UUID
    title: str
    category: str | None
    employee: EmployeeRef
    department: str | None
    assignee: str | None
    due_date: date
    days_overdue: int


class ActivityItem(BaseModel):
    action: str
    actor: str | None
    at: datetime
    fields: list[str]
