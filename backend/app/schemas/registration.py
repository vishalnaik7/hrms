import uuid
from zoneinfo import available_timezones

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.core.config import get_settings
from app.schemas.auth import validate_password_strength
from app.tenancy.hostnames import SubdomainError, normalize_subdomain


class CompanyStep(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    subdomain: str = Field(min_length=1, max_length=63)
    business_email: EmailStr = Field(max_length=255)
    country: str = Field(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2")
    timezone: str = Field(max_length=64, description="IANA timezone, e.g. Asia/Kolkata")

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("must be at least 2 characters")
        return v

    @field_validator("subdomain")
    @classmethod
    def _subdomain(cls, v: str) -> str:
        try:
            return normalize_subdomain(v, extra_reserved=frozenset(get_settings().reserved_subdomains))
        except SubdomainError as e:
            raise ValueError(str(e)) from None

    @field_validator("country")
    @classmethod
    def _country(cls, v: str) -> str:
        return v.upper()

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, v: str) -> str:
        if v not in available_timezones():
            raise ValueError("must be a valid IANA timezone, e.g. Asia/Kolkata")
        return v


class AdminStep(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr = Field(max_length=255)
    password: str = Field(max_length=256)
    confirm_password: str = Field(max_length=256)

    @field_validator("full_name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("must be at least 2 characters")
        return v

    @field_validator("password")
    @classmethod
    def _strength(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def _match(self) -> "AdminStep":
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


class RegisterCompanyRequest(BaseModel):
    """Public company sign-up. There is deliberately no role field: the creator always
    becomes the new company's Company Admin, never a platform role."""

    company: CompanyStep
    admin: AdminStep


class RegisterCompanyResponse(BaseModel):
    tenant_id: uuid.UUID
    slug: str
    hostname: str
    login_url: str
    email_verification_required: bool
    message: str
