"""Phase 17 schemas: cost centres, dated organisation changes, privacy requests, legal holds
and data classification."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.models.governance import PRIVACY_STATUSES, PRIVACY_TYPES

ORG_FIELDS = ("department_id", "location_id", "manager_id")


class CostCenterWrite(BaseModel):
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class CostCenterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "inactive"] | None = None


class CostCenterOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    status: str
    departments: list[dict[str, Any]]
    created_at: datetime


class DepartmentCostCenter(BaseModel):
    cost_center_id: uuid.UUID | None


class OrgChangeItem(BaseModel):
    """Only the fields present are changed; ``null`` clears one (e.g. no manager)."""

    employee_id: uuid.UUID
    effective_date: date
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _some_change(self) -> "OrgChangeItem":
        if not set(ORG_FIELDS) & self.model_fields_set:
            raise ValueError("Give at least one of department_id, location_id or manager_id")
        if "department_id" in self.model_fields_set and self.department_id is None:
            raise ValueError("An employee must keep a department")
        return self

    def changes(self) -> dict[str, str | None]:
        return {
            f: (str(getattr(self, f)) if getattr(self, f) is not None else None)
            for f in ORG_FIELDS
            if f in self.model_fields_set
        }


class OrgChangeBatch(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    items: list[OrgChangeItem] = Field(min_length=1, max_length=500)


class OrgChangeOut(BaseModel):
    id: uuid.UUID
    batch_id: uuid.UUID | None
    employee_id: uuid.UUID
    employee_name: str
    employee_code: str
    changes: dict[str, Any]
    previous: dict[str, Any] | None
    effective_date: date
    reason: str
    status: str
    failure_reason: str | None
    created_by_email: str | None
    created_at: datetime
    applied_at: datetime | None
    cancelled_at: datetime | None


class OrgChangeBatchOut(BaseModel):
    batch_id: uuid.UUID
    applied: int
    scheduled: int
    items: list[OrgChangeOut]


class PrivacyRequestWrite(BaseModel):
    request_type: Literal[PRIVACY_TYPES]  # type: ignore[valid-type]
    employee_id: uuid.UUID | None = None
    requester_name: str | None = Field(default=None, max_length=200)
    received_on: date
    due_on: date | None = None
    description: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def _who(self) -> "PrivacyRequestWrite":
        if self.employee_id is None and not (self.requester_name or "").strip():
            raise ValueError("Link an employee or give the requester's name")
        if self.due_on is not None and self.due_on < self.received_on:
            raise ValueError("The due date is before the received date")
        return self


class PrivacyRequestUpdate(BaseModel):
    status: Literal[PRIVACY_STATUSES]  # type: ignore[valid-type]
    resolution: str | None = Field(default=None, max_length=5000)
    assigned_to: uuid.UUID | None = None


class PrivacyRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    request_type: str
    status: str
    employee_id: uuid.UUID | None
    employee_name: str | None
    requester_name: str | None
    received_on: date
    due_on: date
    overdue: bool
    description: str | None
    resolution: str | None
    assigned_to: uuid.UUID | None
    legal_hold: bool
    created_at: datetime
    closed_at: datetime | None


class LegalHoldWrite(BaseModel):
    employee_id: uuid.UUID
    matter: str = Field(min_length=2, max_length=200)
    reason: str = Field(min_length=3, max_length=500)


class LegalHoldRelease(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class LegalHoldOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    employee_name: str
    matter: str
    reason: str
    placed_at: datetime
    placed_by_email: str | None
    released_at: datetime | None
    release_reason: str | None


class AccessHistoryEntry(BaseModel):
    at: datetime
    action: str
    resource_type: str
    actor_email: str | None
    request_id: str | None


class ClassifiedField(BaseModel):
    area: str
    field: str
    classification: Literal["public", "internal", "confidential", "restricted"]
    access: str
    notes: str | None = None
