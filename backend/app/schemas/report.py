import uuid
from datetime import date

from pydantic import BaseModel

from app.schemas.dashboard import CountBucket


class HeadcountReport(BaseModel):
    total: int
    by_status: list[CountBucket]
    by_employment_type: list[CountBucket]
    accounts: list[CountBucket]
    joined_in_period: int
    exited_in_period: int
    period_from: date | None
    period_to: date | None


class GroupRow(BaseModel):
    id: uuid.UUID | None
    name: str
    employees: int
    active: int
    probation: int
    on_notice: int


class ChecklistReportRow(BaseModel):
    record_id: uuid.UUID
    employee: str
    employee_code: str
    department: str | None
    status: str
    date: date | None
    tasks_total: int
    tasks_completed: int
    tasks_overdue: int


class ChecklistReport(BaseModel):
    by_status: list[CountBucket]
    open_records: int
    overdue_tasks: int
    rows: list[ChecklistReportRow]
    total_rows: int
    page: int
    pages: int


class CategoryCompletion(BaseModel):
    category: str
    employees_with: int
    employees_missing: int


class MissingDocumentsRow(BaseModel):
    employee_id: uuid.UUID
    employee: str
    employee_code: str
    department: str | None
    missing: list[str]


class DocumentCompletionReport(BaseModel):
    employees: int
    required_categories: list[CategoryCompletion]
    complete_employees: int
    rows: list[MissingDocumentsRow]
    total_rows: int
    page: int
    pages: int
