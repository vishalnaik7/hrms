import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class PermissionOut(BaseModel):
    code: str
    description: str
    module: str


class PermissionModule(BaseModel):
    module: str
    label: str
    permissions: list[PermissionOut]


class RoleSummary(BaseModel):
    id: int
    code: str
    name: str
    description: str
    is_system: bool
    status: str
    permission_count: int
    member_count: int
    # Whether the caller may assign this role / edit it (custom roles only).
    can_assign: bool
    can_edit: bool


class RoleDetail(RoleSummary):
    permissions: list[str]
    created_at: datetime
    updated_at: datetime


def _clean_permissions(v: list[str] | None) -> list[str] | None:
    if v is None:
        return None
    return sorted(set(v))


class RoleCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    permissions: list[str] = Field(default_factory=list, max_length=200)

    _perms = field_validator("permissions")(_clean_permissions)

    @field_validator("name", "description")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    permissions: list[str] | None = Field(default=None, max_length=200)

    _perms = field_validator("permissions")(_clean_permissions)

    @field_validator("name", "description")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None


class RoleClone(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)


class RoleStatusUpdate(BaseModel):
    status: str = Field(pattern=r"^(active|inactive)$")


class RoleMember(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: str
    status: str
    employee_code: str | None
