import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class TenantListItem(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    country: str
    timezone: str
    hostname: str | None
    user_count: int
    created_at: datetime


class TenantDomainOut(BaseModel):
    hostname: str
    is_primary: bool
    is_verified: bool
    created_at: datetime


class TenantDetail(TenantListItem):
    """Configuration and counts only; no employee or personal data."""

    legal_name: str | None
    business_email: str | None
    default_currency: str
    fiscal_year_start_month: int
    work_week: list[int]
    active_user_count: int
    domains: list[TenantDomainOut]
    updated_at: datetime


class TenantStatusUpdate(BaseModel):
    status: Literal["active", "inactive"]
    # Phase 17: required (privileged action). Was optional before; the platform console always
    # offered the field, so only API clients that omitted it are affected (422 with a clear message).
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("Give a reason (at least 3 characters)")
        return v


class PlatformOverview(BaseModel):
    tenants_total: int
    tenants_active: int
    tenants_inactive: int
    tenants_new_30d: int
    users_total: int
    memberships_active: int
    generated_at: datetime
