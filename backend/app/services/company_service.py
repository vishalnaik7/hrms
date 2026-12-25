"""The signed-in company's profile, settings and logo."""

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import NotFoundError, PayloadTooLargeError, ValidationFailedError
from app.integrations.files import detect_image
from app.integrations.storage import get_storage, new_key
from app.models import CompanyProfile, CompanySetting, StoredFile, Tenant, TenantDomain
from app.schemas.company import CompanyProfileOut, CompanyProfileUpdate, CompanySettings, CompanySettingsUpdate
from app.services import audit_service, file_service

# Profile fields copied onto the tenant row, which platform listings read.
_MIRRORED = {"display_name": "name", "country": "country", "timezone": "timezone"}

LOGO_PURPOSE = "company_logo"


def logo_url(profile: CompanyProfile) -> str | None:
    return f"/api/v1/company/logo?v={profile.logo_file_id}" if profile.logo_file_id else None


def public_logo_url(db: Session, tenant_id: uuid.UUID) -> str | None:
    """Logo URL for the sign-in page and app shell, or None when there is no logo or it has not
    passed its scan (the company name is shown instead)."""
    row = db.execute(
        select(StoredFile)
        .join(CompanyProfile, CompanyProfile.logo_file_id == StoredFile.id)
        .where(CompanyProfile.tenant_id == tenant_id, StoredFile.tenant_id == tenant_id)
    ).scalar_one_or_none()
    return f"/api/v1/company/logo?v={row.id}" if row is not None and file_service.is_servable(row) else None


def _profile(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> CompanyProfile:
    stmt = select(CompanyProfile).where(CompanyProfile.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).one()


def _out(db: Session, tenant: Tenant, profile: CompanyProfile) -> CompanyProfileOut:
    hostname = db.scalar(
        select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant.id, TenantDomain.is_primary.is_(True))
    )
    return CompanyProfileOut(
        tenant_id=tenant.id,
        slug=tenant.slug,
        hostname=hostname,
        status=tenant.status,
        display_name=profile.display_name,
        legal_name=profile.legal_name,
        business_email=profile.business_email,
        country=profile.country,
        timezone=profile.timezone,
        default_currency=profile.default_currency,
        fiscal_year_start_month=profile.fiscal_year_start_month,
        work_week=profile.work_week,
        website=profile.website,
        phone=profile.phone,
        address_line1=profile.address_line1,
        address_line2=profile.address_line2,
        city=profile.city,
        region=profile.region,
        postal_code=profile.postal_code,
        logo_url=logo_url(profile),
        created_at=tenant.created_at,
        updated_at=profile.updated_at,
    )


def get_profile(db: Session, ctx: AuthContext) -> CompanyProfileOut:
    tenant = db.get_one(Tenant, ctx.tenant_id)
    return _out(db, tenant, _profile(db, ctx.tenant_id))


def update_profile(db: Session, ctx: AuthContext, data: CompanyProfileUpdate) -> CompanyProfileOut:
    tenant = db.get_one(Tenant, ctx.tenant_id, with_for_update=True)
    profile = _profile(db, ctx.tenant_id, lock=True)
    values = data.model_dump(exclude_unset=True, mode="json")
    # Blank optional text is stored as NULL.
    values = {k: (None if v == "" else v) for k, v in values.items()}
    changes = audit_service.diff({k: getattr(profile, k) for k in values}, values)
    if changes:
        for key, value in values.items():
            setattr(profile, key, value)
            if key in _MIRRORED:
                setattr(tenant, _MIRRORED[key], value)
        audit_service.record(
            db, ctx=ctx, action="company.updated", resource_type="company", resource_id=tenant.id, metadata=changes
        )
        db.commit()
        db.refresh(profile)
    return _out(db, tenant, profile)


# --- Settings ---------------------------------------------------------------------------


def load_settings(db: Session, tenant_id: uuid.UUID) -> CompanySettings:
    stored = {
        key: value.get("v")
        for key, value in db.execute(
            select(CompanySetting.key, CompanySetting.value).where(CompanySetting.tenant_id == tenant_id)
        ).tuples()
    }
    known = {k: v for k, v in stored.items() if k in CompanySettings.model_fields}
    try:
        return CompanySettings(**known)
    except ValueError:
        # A value made invalid by a later change of allowed options falls back to defaults.
        return CompanySettings()


def update_settings(db: Session, ctx: AuthContext, data: CompanySettingsUpdate) -> CompanySettings:
    current = load_settings(db, ctx.tenant_id)
    values = data.model_dump(exclude_unset=True)
    changes = {k: {"from": getattr(current, k), "to": v} for k, v in values.items() if getattr(current, k) != v}
    for key in changes:
        stmt = insert(CompanySetting).values(
            tenant_id=ctx.tenant_id, key=key, value={"v": values[key]}, updated_by=ctx.user_id
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "key"],
                set_={"value": stmt.excluded.value, "updated_by": ctx.user_id, "updated_at": stmt.excluded.updated_at},
            )
        )
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="company.settings_updated",
            resource_type="company",
            resource_id=ctx.tenant_id,
            metadata=changes,
        )
        db.commit()
    return load_settings(db, ctx.tenant_id)


# --- Logo -------------------------------------------------------------------------------


def upload_logo(db: Session, ctx: AuthContext, data: bytes, filename: str | None) -> CompanyProfileOut:
    limit = get_settings().logo_max_bytes
    if len(data) > limit:
        raise PayloadTooLargeError(f"The logo must be at most {limit // 1024} KB")
    if not data:
        raise ValidationFailedError("The file is empty")
    detected = detect_image(data)
    if detected is None:
        raise ValidationFailedError("The logo must be a PNG, JPEG or WebP image", code="unsupported_file_type")
    content_type, ext = detected.content_type, detected.extension
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=LOGO_PURPOSE, actor=ctx.user_id)
    key = new_key(ctx.tenant_id, LOGO_PURPOSE, ext)
    storage = get_storage()
    storage.put(key, data, content_type)
    try:
        stored = StoredFile(
            tenant_id=ctx.tenant_id,
            purpose=LOGO_PURPOSE,
            storage_key=key,
            content_type=content_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            original_name=(filename or "")[:255] or None,
            uploaded_by=ctx.user_id,
            **scan,
        )
        db.add(stored)
        db.flush()
        profile = _profile(db, ctx.tenant_id, lock=True)
        previous = profile.logo_file_id
        profile.logo_file_id = stored.id
        audit_service.record(
            db,
            ctx=ctx,
            action="company.logo_updated",
            resource_type="company",
            resource_id=ctx.tenant_id,
            metadata={
                "logo_file_id": {"from": str(previous) if previous else None, "to": str(stored.id)},
                "content_type": content_type,
                "size_bytes": len(data),
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    # Old logo files are kept (metadata and bytes) so the audit trail can refer to them.
    return get_profile(db, ctx)


def remove_logo(db: Session, ctx: AuthContext) -> CompanyProfileOut:
    profile = _profile(db, ctx.tenant_id, lock=True)
    if profile.logo_file_id is not None:
        previous = profile.logo_file_id
        profile.logo_file_id = None
        audit_service.record(
            db,
            ctx=ctx,
            action="company.logo_removed",
            resource_type="company",
            resource_id=ctx.tenant_id,
            metadata={"logo_file_id": {"from": str(previous), "to": None}},
        )
        db.commit()
    return get_profile(db, ctx)


def read_logo(db: Session, tenant_id: uuid.UUID) -> tuple[bytes, str, str]:
    """The current logo of a company: (bytes, content type, ETag)."""
    row = db.execute(
        select(StoredFile)
        .join(CompanyProfile, CompanyProfile.logo_file_id == StoredFile.id)
        .where(CompanyProfile.tenant_id == tenant_id, StoredFile.tenant_id == tenant_id)
    ).scalar_one_or_none()
    # A logo that has not passed its scan is not shown (the company name is shown instead).
    if row is None or not file_service.is_servable(row):
        raise NotFoundError("No logo")
    data = get_storage().get(row.storage_key)
    if data is None:
        raise NotFoundError("No logo")
    return data, row.content_type, row.sha256
