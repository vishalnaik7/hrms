"""Public company registration.

Creates the tenant, its primary hostname, company profile, the first user and their
Company Admin membership in one transaction. Uniqueness is enforced by database
constraints (case-insensitive by construction: slugs, hostnames and normalized e-mails
are stored lower-case), so concurrent duplicate sign-ups cannot both succeed; the
pre-checks only exist to give friendlier errors.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import subscription_service
from app.core.config import get_settings
from app.core.errors import ConflictError, RateLimitedError
from app.core.permissions import RoleCode
from app.core.redis import incr_window
from app.core.security import hash_password
from app.integrations.email import EmailMessage
from app.models import CompanyProfile, Tenant, TenantDomain, TenantMembership, User
from app.schemas.auth import normalize_email
from app.schemas.registration import RegisterCompanyRequest, RegisterCompanyResponse
from app.services import audit_service, role_service
from app.services.auth_service import verification_email

_SUBDOMAIN_TAKEN = {"field": "company.subdomain", "message": "This subdomain is already taken"}
_EMAIL_TAKEN = {"field": "admin.email", "message": "An account with this e-mail already exists. Sign in instead."}

# Which unique constraint failed -> which field to blame.
_CONSTRAINT_ERRORS = {
    "uq_tenants_slug": _SUBDOMAIN_TAKEN,
    "uq_tenant_domains_hostname": _SUBDOMAIN_TAKEN,
    "uq_users_normalized_email": _EMAIL_TAKEN,
}


def _conflict(detail: dict) -> ConflictError:
    return ConflictError(detail["message"], details=[detail])


def register_company(
    db: Session, data: RegisterCompanyRequest, *, ip: str | None
) -> tuple[RegisterCompanyResponse, EmailMessage | None]:
    settings = get_settings()
    count, retry_after = incr_window(f"rl:register:ip:{ip or 'unknown'}", settings.registration_rate_window_seconds)
    if count > settings.registration_rate_limit:
        raise RateLimitedError("Too many sign-ups from this network. Try again later.", retry_after=retry_after)

    slug = data.company.subdomain
    hostname = f"{slug}.{settings.primary_base_domain}"
    email = normalize_email(data.admin.email)

    if db.scalar(select(Tenant.id).where(Tenant.slug == slug)) or db.scalar(
        select(TenantDomain.id).where(TenantDomain.hostname == hostname)
    ):
        raise _conflict(_SUBDOMAIN_TAKEN)
    if db.scalar(select(User.id).where(User.normalized_email == email)):
        raise _conflict(_EMAIL_TAKEN)

    verify = settings.require_email_verification
    try:
        tenant = Tenant(name=data.company.name, slug=slug, country=data.company.country, timezone=data.company.timezone)
        db.add(tenant)
        db.flush()
        db.add(TenantDomain(tenant_id=tenant.id, hostname=hostname, is_primary=True, is_verified=True))
        db.add(
            CompanyProfile(
                tenant_id=tenant.id,
                display_name=data.company.name,
                legal_name=data.company.name,
                business_email=str(data.company.business_email),
                country=data.company.country,
                timezone=data.company.timezone,
            )
        )
        user = User(
            email=str(data.admin.email).strip(),
            normalized_email=email,
            password_hash=hash_password(data.admin.password),
            full_name=data.admin.full_name,
            email_verified_at=None if verify else datetime.now(UTC),
        )
        db.add(user)
        db.flush()
        db.add(
            TenantMembership(
                tenant_id=tenant.id,
                user_id=user.id,
                role_id=role_service.system_role_id(db, RoleCode.COMPANY_ADMIN),
                activated_at=datetime.now(UTC),
            )
        )
        # New companies start a free trial on the default plan (self-service billing).
        subscription_service.start_trial_for_new_tenant(db, tenant.id, actor_id=user.id)
        audit_service.record(
            db,
            action="tenant.registered",
            resource_type="tenant",
            resource_id=tenant.id,
            tenant_id=tenant.id,
            actor_user_id=user.id,
            ip_address=ip,
            metadata={"slug": slug, "country": data.company.country},
        )
        message = verification_email(db, user, hostname=hostname, company=tenant.name) if verify else None
        db.flush()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        detail = _CONSTRAINT_ERRORS.get(constraint or "")
        if detail is None:
            raise
        raise _conflict(detail) from None
    except Exception:
        # Never leave a partially registered company behind.
        db.rollback()
        raise

    return (
        RegisterCompanyResponse(
            tenant_id=tenant.id,
            slug=slug,
            hostname=hostname,
            login_url=settings.public_url(hostname, "/login"),
            email_verification_required=verify,
            message=(
                f"{tenant.name} is registered. We sent a verification link to {user.email}; "
                "open it, then sign in at your company address."
                if verify
                else f"{tenant.name} is registered. Sign in at your company address."
            ),
        ),
        message,
    )
