import uuid
from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.models.employee import EmploymentType
from app.schemas.auth import validate_password_strength
from app.schemas.employee import EmployeeRef, NamedRef


class AccountStatus(StrEnum):
    """What an administrator sees for a user in this company (derived, not stored)."""

    INVITED = "invited"  # invitation sent, not accepted
    PENDING_VERIFICATION = "pending_verification"  # active but e-mail not verified yet
    ACTIVE = "active"
    LOCKED = "locked"  # too many failed sign-ins; unlocks automatically or by an admin
    DEACTIVATED = "deactivated"


class UserSort(StrEnum):
    NAME = "name"
    EMAIL = "email"
    LAST_LOGIN = "last_login"
    CREATED = "created"


class RoleRef(BaseModel):
    id: int
    code: str
    name: str
    is_system: bool


class UserListItem(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: RoleRef
    status: AccountStatus
    email_verified: bool
    employee: EmployeeRef | None
    department: NamedRef | None
    location: NamedRef | None
    last_login_at: datetime | None
    created_at: datetime
    # Whether the caller may change this user's role or status.
    can_manage: bool


class InvitationSummary(BaseModel):
    id: uuid.UUID
    status: str
    expires_at: datetime
    last_sent_at: datetime
    send_count: int


class UserActivity(BaseModel):
    action: str
    actor: str | None
    created_at: datetime
    metadata: dict | None


class UserDetail(UserListItem):
    designation: str | None
    locked_until: datetime | None
    deactivated_at: datetime | None
    invitation: InvitationSummary | None
    teams: list[NamedRef]
    activity: list[UserActivity]


class RoleChange(BaseModel):
    role_id: int


class DeactivateRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


# --- Invitations ------------------------------------------------------------------------


class NewEmployee(BaseModel):
    """Minimal employee record created with an invitation (reserves an employee slot)."""

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    employee_code: str | None = Field(default=None, min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    date_of_joining: date | None = None
    employment_type: EmploymentType = EmploymentType.FULL_TIME

    @field_validator("first_name", "last_name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class InvitationCreate(BaseModel):
    email: EmailStr = Field(max_length=255)
    role_id: int
    # Link to an existing employee, create a minimal one, or neither (e.g. an external accountant).
    employee_id: uuid.UUID | None = None
    new_employee: NewEmployee | None = None
    full_name: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _one_employee(self) -> "InvitationCreate":
        if self.employee_id and self.new_employee:
            raise ValueError("give either employee_id or new_employee, not both")
        return self


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    status: str
    role: RoleRef
    employee: EmployeeRef | None
    invited_by: str | None
    expires_at: datetime
    last_sent_at: datetime
    send_count: int
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    can_manage: bool


class InvitationLookup(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class InvitationInfo(BaseModel):
    """What the invitee sees before accepting. Contains nothing about other users."""

    company: str
    email: str
    role: str
    invited_by: str | None
    expires_at: datetime
    # True when the address already has a ConnectHiveCRM account: the invitee confirms
    # with that account's password instead of choosing a new one.
    existing_account: bool


class AcceptInvitation(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(max_length=256)
    full_name: str | None = Field(default=None, min_length=1, max_length=200)


def validate_new_password(password: str) -> str:
    return validate_password_strength(password)
