import uuid
from datetime import date, datetime
from zoneinfo import available_timezones

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.schemas.employee import EmployeeRef, NamedRef

CODE_PATTERN = r"^[A-Za-z0-9_-]+$"
STATUS_PATTERN = r"^(active|inactive)$"


class _Clean(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _strip_strings(cls, v):
        return v.strip() if isinstance(v, str) else v


def _required(model: BaseModel, fields: set[str]) -> None:
    for name in model.model_fields_set & fields:
        if getattr(model, name) is None:
            raise ValueError(f"{name} cannot be null")


# --- Departments ------------------------------------------------------------------------


class DepartmentCreate(_Clean):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=20, pattern=CODE_PATTERN)
    description: str | None = Field(default=None, max_length=2000)
    parent_department_id: uuid.UUID | None = None
    head_employee_id: uuid.UUID | None = None


class DepartmentUpdate(_Clean):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    code: str | None = Field(default=None, min_length=1, max_length=20, pattern=CODE_PATTERN)
    description: str | None = Field(default=None, max_length=2000)
    parent_department_id: uuid.UUID | None = None
    head_employee_id: uuid.UUID | None = None
    status: str | None = Field(default=None, pattern=STATUS_PATTERN)

    @model_validator(mode="after")
    def _no_nulls(self) -> "DepartmentUpdate":
        _required(self, {"name", "code", "status"})
        return self


class DepartmentOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    description: str | None
    parent_department_id: uuid.UUID | None
    parent: NamedRef | None
    head: EmployeeRef | None
    status: str
    employee_count: int
    child_count: int
    created_at: datetime
    updated_at: datetime


# --- Locations --------------------------------------------------------------------------


class LocationCreate(_Clean):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=20, pattern=CODE_PATTERN)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=80)
    timezone: str | None = Field(default=None, max_length=64)
    is_primary: bool = False

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, v: str | None) -> str | None:
        if v is not None and v not in available_timezones():
            raise ValueError("must be a valid IANA timezone, e.g. Asia/Kolkata")
        return v


class LocationUpdate(LocationCreate):
    name: str | None = Field(default=None, min_length=1, max_length=120)  # type: ignore[assignment]
    code: str | None = Field(default=None, min_length=1, max_length=20, pattern=CODE_PATTERN)  # type: ignore[assignment]
    is_primary: bool | None = None  # type: ignore[assignment]
    status: str | None = Field(default=None, pattern=STATUS_PATTERN)

    @model_validator(mode="after")
    def _no_nulls(self) -> "LocationUpdate":
        _required(self, {"name", "code", "status", "is_primary"})
        return self


class LocationOut(ORMModel):
    id: uuid.UUID
    name: str
    code: str
    address: str | None
    city: str | None
    region: str | None
    postal_code: str | None
    country: str | None
    timezone: str | None
    is_primary: bool
    status: str
    employee_count: int = 0
    created_at: datetime
    updated_at: datetime


# --- Teams ------------------------------------------------------------------------------


class TeamCreate(_Clean):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    department_id: uuid.UUID | None = None
    lead_employee_id: uuid.UUID | None = None


class TeamUpdate(TeamCreate):
    name: str | None = Field(default=None, min_length=1, max_length=120)  # type: ignore[assignment]
    status: str | None = Field(default=None, pattern=STATUS_PATTERN)

    @model_validator(mode="after")
    def _no_nulls(self) -> "TeamUpdate":
        _required(self, {"name", "status"})
        return self


class TeamOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    department: NamedRef | None
    lead: EmployeeRef | None
    status: str
    member_count: int
    created_at: datetime
    updated_at: datetime


class TeamMembersAdd(BaseModel):
    employee_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class TeamMemberOut(BaseModel):
    employee: EmployeeRef
    designation: str | None
    joined_at: datetime


# --- Designations -----------------------------------------------------------------------


class DesignationIn(_Clean):
    title: str = Field(min_length=1, max_length=120)
    level: int = Field(default=1, ge=1, le=20)


class DesignationUpdate(_Clean):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    level: int | None = Field(default=None, ge=1, le=20)


class DesignationOut(ORMModel):
    id: uuid.UUID
    title: str
    level: int


# --- Reporting --------------------------------------------------------------------------


class OrgChartNode(BaseModel):
    employee: EmployeeRef
    designation: str | None
    department: str | None
    direct_report_count: int


class AssignmentOut(BaseModel):
    department: NamedRef | None
    location: NamedRef | None
    manager: EmployeeRef | None
    effective_from: date
    effective_to: date | None
