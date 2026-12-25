import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator

from app.models.employee import EmployeeStatus, EmploymentType, Gender
from app.schemas.common import ORMModel

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ()-]{6,20}$")]
EmployeeCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{2,30}$")]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Language = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-[A-Z]{2})?$")]


class _DateRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _check_dates(self):
        dob = getattr(self, "date_of_birth", None)
        doj = getattr(self, "date_of_joining", None)
        if dob and dob >= date.today():
            raise ValueError("date_of_birth must be in the past")
        if dob and doj and (doj.year - dob.year) < 14:
            raise ValueError("employee must be at least 14 years old on the joining date")
        return self


class EmployeeCreate(_DateRules):
    employee_code: EmployeeCode
    first_name: Name
    middle_name: Name | None = None
    last_name: Name
    display_name: DisplayName | None = None
    work_email: EmailStr
    work_phone: Phone | None = None
    preferred_language: Language | None = None
    personal_email: EmailStr | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, max_length=1000)
    date_of_birth: date | None = None
    gender: Gender | None = None
    date_of_joining: date
    employment_type: EmploymentType = EmploymentType.FULL_TIME
    status: EmployeeStatus = EmployeeStatus.PROBATION
    department_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    annual_ctc: Money | None = None
    currency: Currency = "INR"


class EmployeeUpdate(_DateRules):
    """Partial update. ``version`` must match the stored row (optimistic locking)."""

    version: int
    employee_code: EmployeeCode | None = None
    first_name: Name | None = None
    middle_name: Name | None = None
    last_name: Name | None = None
    display_name: DisplayName | None = None
    work_email: EmailStr | None = None
    work_phone: Phone | None = None
    preferred_language: Language | None = None
    personal_email: EmailStr | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, max_length=1000)
    date_of_birth: date | None = None
    gender: Gender | None = None
    date_of_joining: date | None = None
    employment_type: EmploymentType | None = None
    status: EmployeeStatus | None = None
    department_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    annual_ctc: Money | None = None
    currency: Currency | None = None


class EmployeeSelfUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    personal_email: EmailStr | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, max_length=1000)


class NamedRef(BaseModel):
    id: uuid.UUID
    name: str


class EmployeeRef(ORMModel):
    id: uuid.UUID
    employee_code: str
    full_name: str


class EmployeeListItem(BaseModel):
    id: uuid.UUID
    employee_code: str
    first_name: str
    last_name: str
    full_name: str
    work_email: str
    status: EmployeeStatus
    employment_type: EmploymentType
    date_of_joining: date
    department: NamedRef | None
    designation: NamedRef | None
    location: NamedRef | None
    manager: EmployeeRef | None


class EmployeeOut(EmployeeListItem):
    middle_name: str | None
    display_name: str | None
    work_phone: str | None
    preferred_language: str | None
    has_photo: bool
    # The employee's user account in this company, for users who may manage accounts.
    user_id: uuid.UUID | None = None
    personal_email: str | None
    phone: str | None
    address: str | None
    date_of_birth: date | None
    gender: Gender | None
    annual_ctc: Decimal | None
    currency: str | None
    compensation_visible: bool
    login_role: str | None
    login_status: str | None = None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int
    can_edit: bool


class EmployeeSort(StrEnum):
    NAME = "name"
    EMPLOYEE_CODE = "employee_code"
    DATE_OF_JOINING = "date_of_joining"
    CREATED_AT = "created_at"
    STATUS = "status"


class EmployeeFilters(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    department_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    status: EmployeeStatus | None = None
    employment_type: EmploymentType | None = None
    include_archived: bool = False
    sort: EmployeeSort = EmployeeSort.NAME
    order: str = Field(default="asc", pattern="^(asc|desc)$")
    page: int = Field(default=1, ge=1, le=10_000)
    page_size: int = Field(default=25, ge=1, le=100)


class ActivityEntry(BaseModel):
    action: str
    actor: str | None
    created_at: datetime
    # Names of the fields that changed (values are not repeated here).
    fields: list[str]
