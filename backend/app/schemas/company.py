import re
import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

OPTIONAL_PROFILE_FIELDS = {
    "legal_name",
    "business_email",
    "website",
    "phone",
    "address_line1",
    "address_line2",
    "city",
    "region",
    "postal_code",
}


class CompanyProfileOut(BaseModel):
    tenant_id: uuid.UUID
    slug: str
    hostname: str | None
    status: str
    display_name: str
    legal_name: str | None
    business_email: str | None
    country: str
    timezone: str
    default_currency: str
    fiscal_year_start_month: int
    work_week: list[int]
    website: str | None
    phone: str | None
    address_line1: str | None
    address_line2: str | None
    city: str | None
    region: str | None
    postal_code: str | None
    # Public URL of the current logo (versioned, so it can be cached), or None.
    logo_url: str | None
    created_at: datetime
    updated_at: datetime


class CompanyProfileUpdate(BaseModel):
    """Partial update; omitted fields are left unchanged. The subdomain cannot be changed here."""

    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    business_email: EmailStr | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2")
    timezone: str | None = Field(default=None, max_length=64, description="IANA timezone, e.g. Asia/Kolkata")
    default_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$", description="ISO 4217")
    fiscal_year_start_month: int | None = Field(default=None, ge=1, le=12)
    work_week: list[int] | None = Field(
        default=None, min_length=1, max_length=7, description="ISO weekdays, 1 = Monday"
    )
    website: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+()\-. ]*$")
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=20)

    @field_validator(
        "display_name",
        "legal_name",
        "website",
        "phone",
        "address_line1",
        "address_line2",
        "city",
        "region",
        "postal_code",
    )
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None

    @field_validator("website")
    @classmethod
    def _website(cls, v: str | None) -> str | None:
        if not v:
            return v or None
        if not re.match(r"^https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:\d+)?(/[^\s]*)?$", v):
            raise ValueError("must be a web address starting with http:// or https://")
        return v

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, v: str | None) -> str | None:
        if v is not None and v not in available_timezones():
            raise ValueError("must be a valid IANA timezone, e.g. Asia/Kolkata")
        return v

    @field_validator("work_week")
    @classmethod
    def _work_week(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return None
        if any(d < 1 or d > 7 for d in v):
            raise ValueError("days must be ISO weekdays between 1 (Monday) and 7 (Sunday)")
        if len(set(v)) != len(v):
            raise ValueError("days must not repeat")
        return sorted(v)

    @model_validator(mode="after")
    def _no_nulls(self) -> "CompanyProfileUpdate":
        # Optional details may be cleared; the rest are required columns.
        for name in self.model_fields_set - OPTIONAL_PROFILE_FIELDS:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class CompanySettings(BaseModel):
    """Typed company settings. Every key has a default, so a company with no stored rows
    gets sensible values; only keys declared here can be stored."""

    default_language: Literal["en-IN", "en-US", "en-GB"] = "en-IN"
    date_format: Literal["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD", "DD MMM YYYY"] = "DD/MM/YYYY"
    time_format: Literal["24h", "12h"] = "24h"
    week_starts_on: Literal["monday", "sunday"] = "monday"
    # Prefix for generated employee codes (invitations and imports without a code).
    employee_code_prefix: str = Field(default="EMP", pattern=r"^[A-Z]{1,6}$")
    # Employees may change their own display (preferred) name.
    ess_allow_display_name_edit: bool = True
    # People analytics: groups smaller than this are not shown separately (Phase 7).
    analytics_min_group_size: int = Field(default=5, ge=3, le=50)
    # Probation length in months after the date of joining (Phase 15). Used only to raise the
    # "Probation ending" workflow event; 0 = no probation events. A company policy, not a legal rule.
    probation_months: int = Field(default=0, ge=0, le=24)


class CompanySettingsUpdate(BaseModel):
    """Partial update; omitted keys are left unchanged."""

    model_config = ConfigDict(extra="forbid")

    default_language: Literal["en-IN", "en-US", "en-GB"] | None = None
    date_format: Literal["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD", "DD MMM YYYY"] | None = None
    time_format: Literal["24h", "12h"] | None = None
    week_starts_on: Literal["monday", "sunday"] | None = None
    employee_code_prefix: str | None = Field(default=None, pattern=r"^[A-Z]{1,6}$")
    ess_allow_display_name_edit: bool | None = None
    analytics_min_group_size: int | None = Field(default=None, ge=3, le=50)
    probation_months: int | None = Field(default=None, ge=0, le=24)

    @model_validator(mode="after")
    def _no_nulls(self) -> "CompanySettingsUpdate":
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self
