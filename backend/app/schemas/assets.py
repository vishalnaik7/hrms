import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.employee import EmployeeRef

Condition = Literal["new", "good", "fair", "poor", "damaged"]
AssetStatus = Literal["available", "assigned", "in_maintenance", "lost", "retired"]


class AssetCategoryWrite(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    status: Literal["active", "inactive"] = "active"


class AssetCategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    status: str
    asset_count: int = 0


class AssetWrite(BaseModel):
    asset_tag: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    category_id: uuid.UUID
    make: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=120)
    condition: Condition = "good"
    location_id: uuid.UUID | None = None
    purchase_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("serial_number", "make", "model")
    @classmethod
    def _blank(cls, v: str | None) -> str | None:
        return v.strip() or None if v else None


class AssetUpdate(AssetWrite):
    version: int


class StatusChange(BaseModel):
    status: Literal["available", "in_maintenance", "lost", "retired"]
    note: str | None = Field(default=None, max_length=1000)
    version: int


class AssignIn(BaseModel):
    employee_id: uuid.UUID
    expected_return_date: date | None = None
    condition: Condition | None = None
    notes: str | None = Field(default=None, max_length=1000)


class ReturnIn(BaseModel):
    condition: Condition
    notes: str | None = Field(default=None, max_length=1000)
    next_status: Literal["available", "in_maintenance"] = "available"


class TransferIn(AssignIn):
    return_condition: Condition | None = None


class AssignmentOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    assigned_at: datetime
    assigned_by: str | None
    expected_return_date: date | None
    condition_at_assignment: str
    assignment_notes: str | None
    returned_at: datetime | None
    received_by: str | None
    condition_at_return: str | None
    return_notes: str | None
    end_reason: str | None
    overdue: bool


class AssetOut(BaseModel):
    id: uuid.UUID
    asset_tag: str
    category_id: uuid.UUID
    category: str
    make: str | None
    model: str | None
    serial_number: str | None
    status: str
    condition: str
    location_id: uuid.UUID | None
    location: str | None
    purchase_date: date | None
    notes: str | None
    version: int
    holder: EmployeeRef | None
    assigned_at: datetime | None
    expected_return_date: date | None
    created_at: datetime
    updated_at: datetime


class AssetEventOut(BaseModel):
    id: int
    event: str
    employee: str | None
    actor: str | None
    details: dict | None
    occurred_at: datetime


class AssetDetail(AssetOut):
    assignments: list[AssignmentOut]


class MyAssetOut(BaseModel):
    asset_tag: str
    category: str
    make: str | None
    model: str | None
    serial_number: str | None
    assigned_at: datetime
    expected_return_date: date | None
    returned_at: datetime | None
    condition_at_assignment: str


class AssetSummary(BaseModel):
    by_status: dict[str, int]
    by_category: list[dict]
    overdue_returns: int
    assigned_employees: int


class AssetTasksResult(BaseModel):
    created: int
    open_assignments: int
