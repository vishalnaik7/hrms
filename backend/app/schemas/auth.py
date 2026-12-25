import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMModel


def validate_password_strength(value: str) -> str:
    if len(value) < 10:
        raise ValueError("must be at least 10 characters")
    if not (re.search(r"[a-z]", value) and re.search(r"[A-Z]", value) and re.search(r"\d", value)):
        raise ValueError("must contain upper-case, lower-case and a digit")
    return value


def normalize_email(value: str) -> str:
    return value.strip().lower()


class _EmailIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def _normalise(cls, v: str) -> str:
        return normalize_email(v)


class LoginRequest(_EmailIn):
    password: str = Field(min_length=1, max_length=256)


class ForgotPasswordRequest(_EmailIn):
    pass


class ResendVerificationRequest(_EmailIn):
    pass


class _NewPassword(BaseModel):
    new_password: str = Field(max_length=256)

    @field_validator("new_password")
    @classmethod
    def _strength(cls, v: str) -> str:
        return validate_password_strength(v)


class ChangePasswordRequest(_NewPassword):
    current_password: str = Field(min_length=1, max_length=256)


class ResetPasswordRequest(_NewPassword):
    token: str = Field(min_length=20, max_length=200)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class MessageResponse(BaseModel):
    message: str


class RoleOut(ORMModel):
    code: str
    name: str


class MeTenant(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    hostname: str | None
    timezone: str
    default_currency: str


class MeEmployee(BaseModel):
    id: uuid.UUID
    employee_code: str
    full_name: str
    department: str | None
    designation: str | None


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    email_verified: bool
    # "tenant" for company users, "platform" for the platform-owner console.
    scope: Literal["tenant", "platform"]
    role: RoleOut
    permissions: list[str]
    tenant: MeTenant | None
    employee: MeEmployee | None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: MeOut


class HostInfo(BaseModel):
    """What the browser's current host resolves to; public, used before sign-in."""

    kind: Literal["apex", "platform", "tenant_subdomain", "custom_domain"]
    hostname: str
    tenant_name: str | None = None
    tenant_status: str | None = None
    # The company's own uploaded logo (Phase 9 branding), only when it passed its malware scan.
    tenant_logo_url: str | None = None
    # Sign-in methods this company offers besides passwords (Phase 7); never about accounts.
    sso: bool = False
    sso_name: str | None = None
    otp: bool = False
