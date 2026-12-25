"""Sign-in, sessions, password reset and e-mail verification.

Sessions are bound to where they started: a tenant host (one company) or the platform
console. Login on a tenant host requires an active membership in that tenant; login on
the platform console requires an active platform membership. All credential failures
return the same generic error.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.context import AuthContext, PlatformContext
from app.core.errors import (
    AccountLockedError,
    AuthenticationError,
    EmailNotVerifiedError,
    RateLimitedError,
    TenantInactiveError,
    UnknownTenantError,
    ValidationFailedError,
)
from app.core.redis import incr_window, read_window, reset_key
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_one_time_token,
    new_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.db import rls
from app.integrations.email import EmailMessage
from app.integrations.email import templates as email_templates
from app.models import (
    CompanyProfile,
    EmailVerificationToken,
    Employee,
    PasswordResetToken,
    PlatformMembership,
    RefreshToken,
    Tenant,
    TenantDomain,
    TenantMembership,
    TenantStatus,
    User,
)
from app.schemas.auth import MeEmployee, MeOut, MeTenant, RoleOut, TokenResponse
from app.services import audit_service
from app.tenancy.hostnames import HostKind
from app.tenancy.resolver import ResolvedHost

if TYPE_CHECKING:
    from app.services.mfa_service import MfaPending

INVALID_CREDENTIALS = "Invalid email or password"

Membership = TenantMembership | PlatformMembership


@dataclass
class IssuedTokens:
    response: TokenResponse
    refresh_token: str
    refresh_max_age: int


# --- rate limiting ------------------------------------------------------------------------


def _failure_counters(email: str, ip: str | None) -> list[tuple[str, int]]:
    # Only failed attempts count, so many colleagues signing in from one office IP are not blocked.
    limit = get_settings().login_rate_limit
    return [(f"rl:login:email:{email}", limit), (f"rl:login:ip:{ip or 'unknown'}", limit * 10)]


def _check_rate_limit(email: str, ip: str | None) -> None:
    for key, limit in _failure_counters(email, ip):
        count, retry_after = read_window(key)
        if count >= limit:
            raise RateLimitedError("Too many failed login attempts. Try again later.", retry_after=retry_after)


def _record_failure(email: str, ip: str | None) -> None:
    window = get_settings().login_rate_window_seconds
    for key, _ in _failure_counters(email, ip):
        incr_window(key, window)


# Public names for flows outside sign-in that also verify a password (invitation acceptance).
check_login_rate_limit = _check_rate_limit
record_login_failure = _record_failure


def _within_limit(key: str, limit: int, window: int) -> bool:
    count, _ = incr_window(key, window)
    return count <= limit


# --- current user -------------------------------------------------------------------------


def _tenant_info(db: Session, tenant_id: uuid.UUID) -> MeTenant:
    tenant, currency = db.execute(
        select(Tenant, CompanyProfile.default_currency)
        .outerjoin(CompanyProfile, CompanyProfile.tenant_id == Tenant.id)
        .where(Tenant.id == tenant_id)
    ).one()
    hostname = db.scalar(
        select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant_id, TenantDomain.is_primary.is_(True))
    )
    return MeTenant(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        status=tenant.status,
        hostname=hostname,
        timezone=tenant.timezone,
        default_currency=currency or "INR",
    )


def build_me(db: Session, user: User, membership: Membership) -> MeOut:
    tenant = employee = None
    if isinstance(membership, TenantMembership):
        tenant = _tenant_info(db, membership.tenant_id)
        if membership.employee_id:
            emp = db.scalar(
                select(Employee)
                .options(joinedload(Employee.department), joinedload(Employee.designation))
                .where(Employee.id == membership.employee_id, Employee.tenant_id == membership.tenant_id)
            )
            if emp:
                employee = MeEmployee(
                    id=emp.id,
                    employee_code=emp.employee_code,
                    full_name=emp.full_name,
                    department=emp.department.name if emp.department else None,
                    designation=emp.designation.title if emp.designation else None,
                )
    return MeOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        email_verified=user.email_verified_at is not None,
        scope="tenant" if tenant else "platform",
        role=RoleOut.model_validate(membership.role_ref),
        permissions=sorted(p.code for p in membership.role_ref.permissions),
        tenant=tenant,
        employee=employee,
    )


def me(db: Session, principal: AuthContext | PlatformContext) -> MeOut:
    user = db.get_one(User, principal.user_id)
    membership: Membership
    if isinstance(principal, AuthContext):
        membership = db.get_one(TenantMembership, principal.membership_id)
    else:
        membership = db.get_one(PlatformMembership, principal.membership_id)
    return build_me(db, user, membership)


# --- sessions -----------------------------------------------------------------------------


def _membership_for(db: Session, host: ResolvedHost, user_id: uuid.UUID) -> Membership | None:
    if host.kind == HostKind.PLATFORM:
        return db.scalar(select(PlatformMembership).where(PlatformMembership.user_id == user_id))
    return db.scalar(
        select(TenantMembership).where(
            TenantMembership.user_id == user_id, TenantMembership.tenant_id == host.tenant_id
        )
    )


def _issue(
    db: Session, user: User, membership: Membership, family_id: uuid.UUID, *, mfa_at: datetime | None = None
) -> IssuedTokens:
    settings = get_settings()
    tenant_id = membership.tenant_id if isinstance(membership, TenantMembership) else None
    platform = tenant_id is None
    if platform and mfa_at is None:
        # Phase 20, defence in depth: no code path may mint a platform token without the factor.
        raise AuthenticationError("Two-step verification is required for the platform console.")
    access, expires_in = create_access_token(
        user_id=user.id,
        membership_id=membership.id,
        tenant_id=tenant_id,
        # Phase 20: platform tokens carry the time of the second factor and their session.
        mfa_at=mfa_at if platform else None,
        session_id=family_id if platform else None,
    )
    raw_refresh = new_refresh_token()
    max_age = settings.refresh_token_ttl_days * 86400
    db.add(
        RefreshToken(
            user_id=user.id,
            tenant_id=tenant_id,
            token_hash=hash_token(raw_refresh),
            family_id=family_id,
            expires_at=datetime.now(UTC) + timedelta(seconds=max_age),
            mfa_at=mfa_at,
        )
    )
    return IssuedTokens(
        response=TokenResponse(access_token=access, expires_in=expires_in, user=build_me(db, user, membership)),
        refresh_token=raw_refresh,
        refresh_max_age=max_age,
    )


def issue_session(db: Session, user: User, membership: Membership, *, mfa_at: datetime | None = None) -> IssuedTokens:
    """Start a new session (new refresh-token family) for an authenticated user.

    A platform-console session must have passed the second factor (``mfa_at``); without it no
    platform token is issued (Phase 20).
    """
    if isinstance(membership, PlatformMembership) and mfa_at is None:
        raise AuthenticationError("Two-step verification is required for the platform console.")
    return _issue(db, user, membership, family_id=uuid.uuid4(), mfa_at=mfa_at)


def _count_wrong_password(db: Session, user: User, host: ResolvedHost, ip: str | None, now: datetime) -> None:
    """Per-account lockout, complementing the Redis rate limits: after
    ``ACCOUNT_LOCK_THRESHOLD`` consecutive wrong passwords the account is locked for
    ``ACCOUNT_LOCK_MINUTES`` (or until an administrator unlocks it)."""
    settings = get_settings()
    user.failed_login_count += 1
    if user.failed_login_count >= settings.account_lock_threshold:
        user.locked_until = now + timedelta(minutes=settings.account_lock_minutes)
        user.failed_login_count = 0
        audit_service.record(
            db,
            action="user.locked",
            resource_type="user",
            resource_id=user.id,
            tenant_id=host.tenant_id,
            actor_user_id=user.id,
            ip_address=ip,
            metadata={"minutes": settings.account_lock_minutes},
        )


def _require_login_host(host: ResolvedHost) -> None:
    """Sign-in flows run on a company host or the platform console, never on the apex,
    and never for a deactivated company."""
    if host.kind == HostKind.APEX:
        raise UnknownTenantError("Sign in at your company's address, e.g. yourcompany.connecthivecrm.com")
    if host.is_tenant and host.tenant_status != TenantStatus.ACTIVE:
        raise TenantInactiveError("This company account is not active. Contact your administrator.")


def login(db: Session, host: ResolvedHost, *, email: str, password: str, ip: str | None) -> "IssuedTokens | MfaPending":
    _require_login_host(host)
    _check_rate_limit(email, ip)

    user = db.scalar(select(User).where(User.normalized_email == email))
    password_ok = verify_password(password, user.password_hash if user else None)
    membership = _membership_for(db, host, user.id) if user else None
    now = datetime.now(UTC)
    locked = user is not None and user.locked_until is not None and user.locked_until > now

    if user is not None and not password_ok and not locked:
        _count_wrong_password(db, user, host, ip, now)

    if not user or not password_ok or not user.is_active or membership is None or not membership.is_active:
        _record_failure(email, ip)
        if user:
            audit_service.record(
                db,
                action="auth.login_failed",
                resource_type="user",
                resource_id=user.id,
                tenant_id=host.tenant_id,
                actor_user_id=user.id,
                ip_address=ip,
            )
            db.commit()
        raise AuthenticationError(INVALID_CREDENTIALS)

    # The password is correct, so reporting the lock (or an unverified address) reveals nothing new.
    if locked:
        raise AccountLockedError(
            "Too many failed sign-in attempts. Try again later or ask your administrator to unlock your account."
        )
    if get_settings().require_email_verification and user.email_verified_at is None:
        raise EmailNotVerifiedError("Verify your e-mail address before signing in. Check your inbox for the link.")

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = now
    user.failed_login_count = 0
    user.locked_until = None
    reset_key(f"rl:login:email:{email}")

    # Phase 20: the platform console always needs its own second factor (never password-only).
    if isinstance(membership, PlatformMembership):
        from app.services import platform_mfa_service

        platform_pending = platform_mfa_service.gate(db, user, membership, ip=ip)
        db.commit()
        return platform_pending

    # Phase 19: a second factor, when the user has one or the company requires it.
    from app.services import mfa_service

    pending = mfa_service.gate(db, host, user, membership, method="password", ip=ip)
    if pending is not None:
        db.commit()
        return pending

    tokens = _issue(db, user, membership, family_id=uuid.uuid4())
    audit_service.record(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
    )
    db.commit()
    return tokens


def refresh(db: Session, host: ResolvedHost, raw_token: str | None) -> IssuedTokens:
    _require_login_host(host)
    if not raw_token:
        raise AuthenticationError("Session expired")
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token)).with_for_update())
    if token is None:
        raise AuthenticationError("Session expired")

    now = datetime.now(UTC)
    if token.revoked_at is not None:
        # A rotated token was presented again: assume theft and end every session in the family.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
        raise AuthenticationError("Session expired")
    if token.expires_at <= now:
        raise AuthenticationError("Session expired")
    # A session only continues on the host it was started for.
    if token.tenant_id != host.tenant_id or (token.tenant_id is None and host.kind != HostKind.PLATFORM):
        raise AuthenticationError("Session expired")

    user = db.get(User, token.user_id)
    membership = _membership_for(db, host, token.user_id) if user else None
    if user is None or not user.is_active or membership is None or not membership.is_active:
        raise AuthenticationError("Account is disabled")
    if isinstance(membership, PlatformMembership) and (token.mfa_at is None or membership.mfa_enabled_at is None):
        # Phase 20: a platform session that never passed the second factor (started before platform
        # MFA existed), or whose MFA was reset, cannot continue. Sign in again.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
        raise AuthenticationError("Session expired")

    token.revoked_at = now
    tokens = _issue(db, user, membership, family_id=token.family_id, mfa_at=token.mfa_at)
    db.commit()
    return tokens


def logout(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token)))
    if token and token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        db.commit()


def revoke_all_sessions(db: Session, user_id: uuid.UUID, *, tenant_id: uuid.UUID | None = None) -> None:
    """End a user's sessions everywhere, or only in one tenant when ``tenant_id`` is given."""
    stmt = update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    if tenant_id is not None:
        stmt = stmt.where(RefreshToken.tenant_id == tenant_id)
    # A person's sessions span companies (and the platform console): revoking them must reach
    # every one, whatever the scope of the current request.
    with rls.elevated(db, "revoke a user's sessions"):
        db.execute(stmt.values(revoked_at=datetime.now(UTC)))


def revoke_tenant_sessions(db: Session, tenant_id: uuid.UUID) -> None:
    # Called from the platform console when a company is deactivated.
    with rls.tenant_scope(db, tenant_id):
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.tenant_id == tenant_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )


def change_password(
    db: Session, principal: AuthContext | PlatformContext, *, current_password: str, new_password: str
) -> EmailMessage:
    user = db.get_one(User, principal.user_id)
    if not verify_password(current_password, user.password_hash):
        raise ValidationFailedError("Current password is incorrect", details=[{"field": "current_password"}])
    if current_password == new_password:
        raise ValidationFailedError(
            "New password must differ from the current one", details=[{"field": "new_password"}]
        )
    user.password_hash = hash_password(new_password)
    revoke_all_sessions(db, user.id)
    audit_service.record(db, ctx=principal, action="auth.password_changed", resource_type="user", resource_id=user.id)
    db.commit()
    return email_templates.password_changed(to=user.email, name=user.full_name)


# --- one-time tokens ----------------------------------------------------------------------


def _new_one_time_token(db: Session, model: type[PasswordResetToken | EmailVerificationToken], user_id, ttl) -> str:
    now = datetime.now(UTC)
    # Only the newest link works: older unused tokens of the same kind are retired.
    db.execute(update(model).where(model.user_id == user_id, model.used_at.is_(None)).values(used_at=now))
    raw = new_one_time_token()
    db.add(model(user_id=user_id, token_hash=hash_token(raw), expires_at=now + ttl))
    return raw


def _consume(db: Session, model: type[PasswordResetToken | EmailVerificationToken], raw: str) -> uuid.UUID | None:
    """Atomically mark a valid token used. Concurrent attempts: exactly one succeeds."""
    now = datetime.now(UTC)
    return db.scalar(
        update(model)
        .where(model.token_hash == hash_token(raw), model.used_at.is_(None), model.expires_at > now)
        .values(used_at=now)
        .returning(model.user_id)
    )


def verification_email(db: Session, user: User, *, hostname: str, company: str | None) -> EmailMessage:
    """Create a verification token (in the caller's transaction) and the e-mail to send after commit."""
    settings = get_settings()
    raw = _new_one_time_token(
        db, EmailVerificationToken, user.id, timedelta(hours=settings.email_verification_ttl_hours)
    )
    return email_templates.verify_email(
        to=user.email,
        name=user.full_name,
        company=company,
        link=settings.public_url(hostname, f"/verify-email?token={raw}"),
        ttl_hours=settings.email_verification_ttl_hours,
    )


def request_password_reset(db: Session, host: ResolvedHost, *, email: str, ip: str | None) -> EmailMessage | None:
    """Returns the e-mail to send, or None. The caller always responds identically."""
    _require_login_host(host)
    settings = get_settings()
    if not _within_limit(f"rl:forgot:ip:{ip or 'unknown'}", settings.forgot_password_rate_limit * 10, 3600):
        raise RateLimitedError("Too many requests. Try again later.", retry_after=3600)
    # Per-address limit is silent, so it does not reveal whether the address exists.
    if not _within_limit(f"rl:forgot:email:{email}", settings.forgot_password_rate_limit, 3600):
        return None

    user = db.scalar(select(User).where(User.normalized_email == email))
    membership = _membership_for(db, host, user.id) if user else None
    if user is None or not user.is_active or membership is None or not membership.is_active:
        return None

    raw = _new_one_time_token(db, PasswordResetToken, user.id, timedelta(minutes=settings.password_reset_ttl_minutes))
    audit_service.record(
        db,
        action="auth.password_reset_requested",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
    )
    db.commit()
    return email_templates.reset_password(
        to=user.email,
        name=user.full_name,
        link=settings.public_url(host.hostname, f"/reset-password?token={raw}"),
        ttl_minutes=settings.password_reset_ttl_minutes,
    )


def reset_password(db: Session, *, token: str, new_password: str, ip: str | None) -> EmailMessage:
    user_id = _consume(db, PasswordResetToken, token)
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        db.rollback()
        raise ValidationFailedError(
            "This reset link is invalid or has expired. Request a new one.", details=[{"field": "token"}]
        )
    user.password_hash = hash_password(new_password)
    # Receiving the link proves control of the inbox.
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
    revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        action="auth.password_reset",
        resource_type="user",
        resource_id=user.id,
        actor_user_id=user.id,
        ip_address=ip,
    )
    db.commit()
    return email_templates.password_changed(to=user.email, name=user.full_name)


def verify_email(db: Session, *, token: str, ip: str | None) -> None:
    user_id = _consume(db, EmailVerificationToken, token)
    user = db.get(User, user_id) if user_id else None
    if user is None:
        db.rollback()
        raise ValidationFailedError(
            "This verification link is invalid or has expired. Request a new one.", details=[{"field": "token"}]
        )
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
        audit_service.record(
            db,
            action="auth.email_verified",
            resource_type="user",
            resource_id=user.id,
            actor_user_id=user.id,
            ip_address=ip,
        )
    db.commit()


def resend_verification(db: Session, host: ResolvedHost, *, email: str, ip: str | None) -> EmailMessage | None:
    _require_login_host(host)
    settings = get_settings()
    if not _within_limit(f"rl:verify:ip:{ip or 'unknown'}", settings.forgot_password_rate_limit * 10, 3600):
        raise RateLimitedError("Too many requests. Try again later.", retry_after=3600)
    if not _within_limit(f"rl:verify:email:{email}", settings.forgot_password_rate_limit, 3600):
        return None
    user = db.scalar(select(User).where(User.normalized_email == email))
    membership = _membership_for(db, host, user.id) if user else None
    if user is None or user.email_verified_at is not None or membership is None:
        return None
    message = verification_email(db, user, hostname=host.hostname, company=host.tenant_name)
    db.commit()
    return message
