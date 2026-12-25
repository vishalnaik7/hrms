import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPrimaryKey


class TenantStatus(StrEnum):
    ACTIVE = "active"
    # Deactivated by the platform owner: no logins, no API access, data retained.
    INACTIVE = "inactive"


class Tenant(UUIDPrimaryKey, Timestamps, Base):
    """A customer company. Every tenant-owned row carries its ``tenant_id``."""

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        Index("ix_tenants_created_at", "created_at"),
    )

    name: Mapped[str] = mapped_column(String(200))
    # The registered subdomain; lower-case, unique, never reused while the tenant exists.
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    status: Mapped[str] = mapped_column(String(20), default=TenantStatus.ACTIVE, server_default="active")
    country: Mapped[str] = mapped_column(String(2), default="IN", server_default="IN")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", server_default="Asia/Kolkata")

    @property
    def is_active(self) -> bool:
        return self.status == TenantStatus.ACTIVE


class TenantDomain(UUIDPrimaryKey, Base):
    """Hostnames that resolve to a tenant. A hostname can belong to only one tenant.

    Phase 9: a company can claim its own domain (``kind = 'custom'``). It routes only after a DNS
    TXT record proves control (``status = 'verified'``, ``is_verified``); verified custom domains
    are re-checked daily and stop routing after repeated failures. Unverified claims expire."""

    __tablename__ = "tenant_domains"
    __table_args__ = (
        # At most one primary hostname per tenant.
        Index("uq_tenant_domains_primary", "tenant_id", unique=True, postgresql_where=text("is_primary")),
        CheckConstraint("hostname = lower(hostname)", name="hostname_lowercase"),
        CheckConstraint("kind IN ('subdomain', 'custom')", name="kind"),
        CheckConstraint("status IN ('pending', 'verified', 'failed')", name="status"),
        CheckConstraint("NOT is_verified OR status = 'verified'", name="verified_status"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    hostname: Mapped[str] = mapped_column(String(253), unique=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Subdomains of a platform base domain are verified on creation; custom domains
    # will need DNS verification before they resolve.
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    kind: Mapped[str] = mapped_column(String(10), default="subdomain", server_default="subdomain")
    status: Mapped[str] = mapped_column(String(10), default="verified", server_default="verified")
    # Value expected in the TXT record (public by design: it is published in DNS).
    verification_token: Mapped[str | None] = mapped_column(String(64))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_result: Mapped[str | None] = mapped_column(String(40))
    check_failures: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CompanyProfile(UUIDPrimaryKey, Timestamps, Base):
    """Company details and settings edited by the Company Admin.

    ``display_name``, ``country`` and ``timezone`` are mirrored onto ``tenants`` in the
    same transaction, so platform listings do not need this table.
    """

    __tablename__ = "company_profiles"
    __table_args__ = (CheckConstraint("fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_month"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    business_email: Mapped[str | None] = mapped_column(String(255))
    country: Mapped[str] = mapped_column(String(2), default="IN", server_default="IN")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", server_default="Asia/Kolkata")
    default_currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    fiscal_year_start_month: Mapped[int] = mapped_column(SmallInteger, default=4, server_default="4")
    # ISO weekdays (1 = Monday ... 7 = Sunday) that are normal working days.
    work_week: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), default=lambda: [1, 2, 3, 4, 5], server_default="{1,2,3,4,5}"
    )
    website: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(30))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    # Current logo; the file row is kept when replaced so history stays auditable.
    logo_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))


class CompanySetting(Base):
    """One typed company setting. Keys and value types are declared in
    ``app.services.company_settings.SETTINGS``; unknown keys are refused by the service."""

    __tablename__ = "company_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
