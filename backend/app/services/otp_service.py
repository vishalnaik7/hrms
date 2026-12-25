"""Mobile OTP (Phase 7, feature ``strength.mobile_otp``): verifying a user's mobile number and,
when the company turns it on, signing in with a code sent by SMS.

- Codes are 6 random digits, valid for ``OTP_TTL_SECONDS``; only an HMAC (keyed with the server
  secret and bound to the challenge id) is stored. Codes are never logged.
- ``OTP_MAX_ATTEMPTS`` wrong guesses use up a challenge. A resend cooldown applies per number,
  and requests are rate-limited per number and per IP address.
- Sign-in requests get the same response whether or not the number belongs to a member (no
  account enumeration); only numbers verified by their owner can be used.
- The stored delivery status is what the SMS adapter reported. Without a configured SMS
  provider nothing is sent and the feature reports that setup is required.
"""

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import MOBILE_OTP
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import incr_window, read_window
from app.integrations.sms import SmsMessage, get_sms_sender
from app.models import MembershipStatus, OtpChallenge, TenantAuthSettings, TenantMembership, User
from app.schemas.sso import OtpChallengeOut, OtpSettingsOut, PhoneStatus
from app.services import audit_service, auth_service
from app.tenancy.resolver import ResolvedHost

if TYPE_CHECKING:
    from app.services.mfa_service import MfaPending

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
GENERIC_SENT = "If this number can be used, we have sent a code to it."
INVALID_CODE = "Invalid or expired code"


def _now() -> datetime:
    return datetime.now(UTC)


def normalize(phone: str) -> str:
    cleaned = re.sub(r"[\s().-]", "", phone)
    if not E164.match(cleaned):
        raise ValidationFailedError(
            "Enter the number in international format, e.g. +91 98765 43210",
            details=[{"field": "phone", "message": "Invalid number"}],
        )
    return cleaned


def _code_hash(challenge_id: uuid.UUID, code: str) -> str:
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, f"{challenge_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _require_sms() -> None:
    if get_sms_sender() is None:
        raise ConflictError(
            "SMS is not set up for this installation, so codes cannot be sent. An administrator must "
            "configure an SMS provider first.",
            code="sms_not_configured",
        )


def _rate_limit(phone: str, ip: str | None) -> None:
    s = get_settings()
    for key, limit in (
        (f"otp:phone:{phone}", s.otp_requests_per_phone_per_hour),
        (f"otp:ip:{ip or 'unknown'}", s.otp_requests_per_ip_per_hour),
    ):
        count, ttl = incr_window(key, 3600)
        if count > limit:
            raise RateLimitedError("Too many code requests. Try again later.", retry_after=ttl)


def _cooldown(tenant_id: uuid.UUID, purpose: str, phone: str) -> None:
    """Applied per number whether or not it belongs to anyone, so it reveals nothing."""
    key = f"otp:cooldown:{tenant_id}:{purpose}:{phone}"
    count, ttl = read_window(key)
    if count:
        raise RateLimitedError(f"Wait {ttl} seconds before asking for another code.", retry_after=ttl)
    incr_window(key, get_settings().otp_resend_cooldown_seconds)


def _send(db: Session, *, purpose: str, tenant_id: uuid.UUID, user_id: uuid.UUID, phone: str) -> uuid.UUID:
    s = get_settings()
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = OtpChallenge(
        id=uuid.uuid4(),
        purpose=purpose,
        tenant_id=tenant_id,
        user_id=user_id,
        phone_e164=phone,
        expires_at=_now() + timedelta(seconds=s.otp_ttl_seconds),
        code_hash="",
    )
    challenge.code_hash = _code_hash(challenge.id, code)
    db.add(challenge)
    db.flush()
    sender = get_sms_sender()
    assert sender is not None
    minutes = max(1, s.otp_ttl_seconds // 60)
    result = sender.send(
        SmsMessage(
            to=phone, text=f"Your ConnectHiveCRM code is {code}. It expires in {minutes} minutes. Do not share it."
        )
    )
    challenge.delivery_status = result.status
    challenge.provider_message_id = result.provider_message_id
    return challenge.id


def _challenge_out(challenge_id: uuid.UUID | str) -> OtpChallengeOut:
    s = get_settings()
    return OtpChallengeOut(
        challenge_id=str(challenge_id),
        expires_in=s.otp_ttl_seconds,
        resend_after=s.otp_resend_cooldown_seconds,
        message=GENERIC_SENT,
    )


def _consume(db: Session, challenge_id: str, code: str, purpose: str, tenant_id: uuid.UUID) -> OtpChallenge | None:
    """Check a code. Counts the attempt; returns the challenge on success, None otherwise."""
    try:
        cid = uuid.UUID(challenge_id)
    except ValueError:
        return None
    c = db.scalar(select(OtpChallenge).where(OtpChallenge.id == cid).with_for_update())
    if c is None or c.purpose != purpose or c.tenant_id != tenant_id:
        return None
    if c.consumed_at is not None or c.expires_at <= _now() or c.attempts >= get_settings().otp_max_attempts:
        return None
    c.attempts += 1
    if not hmac.compare_digest(c.code_hash, _code_hash(c.id, code)):
        if c.attempts >= get_settings().otp_max_attempts:
            c.consumed_at = _now()  # used up
        db.commit()
        return None
    c.consumed_at = _now()
    return c


# --- Phone verification (signed in) -----------------------------------------------------


def phone_status(db: Session, ctx: AuthContext) -> PhoneStatus:
    user = db.get_one(User, ctx.user_id)
    return PhoneStatus(
        phone=user.phone_e164,
        verified=user.phone_verified_at is not None,
        otp_available=entitlements.allowed(db, ctx.tenant_id, MOBILE_OTP) and get_sms_sender() is not None,
    )


def request_phone_code(db: Session, ctx: AuthContext, phone: str, ip: str | None) -> OtpChallengeOut:
    entitlements.ensure(db, ctx.tenant_id, MOBILE_OTP, write=True)
    _require_sms()
    number = normalize(phone)
    _rate_limit(number, ip)
    _cooldown(ctx.tenant_id, "phone_verification", number)
    taken = db.scalar(
        select(User.id).where(User.phone_e164 == number, User.phone_verified_at.is_not(None), User.id != ctx.user_id)
    )
    if taken:  # same response, nothing sent: does not reveal that the number is in use
        return _challenge_out(uuid.uuid4())
    challenge_id = _send(db, purpose="phone_verification", tenant_id=ctx.tenant_id, user_id=ctx.user_id, phone=number)
    audit_service.record(db, ctx=ctx, action="otp.phone_code_sent", resource_type="user", resource_id=ctx.user_id)
    db.commit()
    return _challenge_out(challenge_id)


def verify_phone(db: Session, ctx: AuthContext, challenge_id: str, code: str) -> PhoneStatus:
    entitlements.ensure(db, ctx.tenant_id, MOBILE_OTP, write=True)
    c = _consume(db, challenge_id, code, "phone_verification", ctx.tenant_id)
    if c is None or c.user_id != ctx.user_id:
        db.rollback()
        raise ValidationFailedError(INVALID_CODE, code="invalid_code")
    user = db.get_one(User, ctx.user_id, with_for_update=True)
    user.phone_e164, user.phone_verified_at = c.phone_e164, _now()
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        db.rollback()
        raise ValidationFailedError(INVALID_CODE, code="invalid_code") from None
    audit_service.record(db, ctx=ctx, action="otp.phone_verified", resource_type="user", resource_id=ctx.user_id)
    db.commit()
    return phone_status(db, ctx)


def remove_phone(db: Session, ctx: AuthContext) -> PhoneStatus:
    user = db.get_one(User, ctx.user_id)
    user.phone_e164, user.phone_verified_at = None, None
    audit_service.record(db, ctx=ctx, action="otp.phone_removed", resource_type="user", resource_id=ctx.user_id)
    db.commit()
    return phone_status(db, ctx)


# --- Company setting --------------------------------------------------------------------


def settings_out(db: Session, ctx: AuthContext) -> OtpSettingsOut:
    if not ctx.has(Perm.SECURITY_MANAGE):
        raise PermissionDeniedError("You cannot manage sign-in settings")
    row = db.get(TenantAuthSettings, ctx.tenant_id)
    verified = db.scalar(
        select(func.count())
        .select_from(TenantMembership)
        .join(User, User.id == TenantMembership.user_id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
            User.phone_verified_at.is_not(None),
        )
    )
    return OtpSettingsOut(
        otp_login_enabled=bool(row and row.otp_login_enabled),
        feature_available=entitlements.allowed(db, ctx.tenant_id, MOBILE_OTP),
        sms_configured=get_sms_sender() is not None,
        verified_users=verified or 0,
    )


def update_settings(db: Session, ctx: AuthContext, enabled: bool) -> OtpSettingsOut:
    if not ctx.has(Perm.SECURITY_MANAGE):
        raise PermissionDeniedError("You cannot manage sign-in settings")
    entitlements.ensure(db, ctx.tenant_id, MOBILE_OTP, write=True)
    if enabled:
        _require_sms()
    row = db.get(TenantAuthSettings, ctx.tenant_id)
    if row is None:
        row = TenantAuthSettings(tenant_id=ctx.tenant_id)
        db.add(row)
    row.otp_login_enabled, row.updated_by = enabled, ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="otp.login_setting_changed",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"otp_login_enabled": enabled},
    )
    db.commit()
    return settings_out(db, ctx)


def login_available(db: Session, tenant_id: uuid.UUID) -> bool:
    row = db.get(TenantAuthSettings, tenant_id)
    return bool(
        row
        and row.otp_login_enabled
        and get_sms_sender() is not None
        and entitlements.allowed(db, tenant_id, MOBILE_OTP)
    )


# --- Sign-in ----------------------------------------------------------------------------


def request_login_code(db: Session, host: ResolvedHost, phone: str, ip: str | None) -> OtpChallengeOut:
    if host.tenant_id is None or not login_available(db, host.tenant_id):
        raise ConflictError("Sign-in with a mobile code is not available for this company", code="otp_unavailable")
    number = normalize(phone)
    _rate_limit(number, ip)
    _cooldown(host.tenant_id, "login", number)
    user = db.scalar(select(User).where(User.phone_e164 == number, User.phone_verified_at.is_not(None)))
    member = (
        db.scalar(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == host.tenant_id,
                TenantMembership.user_id == user.id,
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
        if user and user.is_active
        else None
    )
    if user is None or member is None:
        return _challenge_out(uuid.uuid4())  # nothing sent, same answer
    challenge_id = _send(db, purpose="login", tenant_id=host.tenant_id, user_id=user.id, phone=number)
    audit_service.record(
        db,
        action="otp.login_code_sent",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
    )
    db.commit()
    return _challenge_out(challenge_id)


def verify_login(
    db: Session, host: ResolvedHost, challenge_id: str, code: str, ip: str | None
) -> "auth_service.IssuedTokens | MfaPending":
    if host.tenant_id is None or not login_available(db, host.tenant_id):
        raise ConflictError("Sign-in with a mobile code is not available for this company", code="otp_unavailable")
    count, ttl = incr_window(f"otp:verify:ip:{ip or 'unknown'}", 3600)
    if count > get_settings().otp_requests_per_ip_per_hour * 5:
        raise RateLimitedError("Too many attempts. Try again later.", retry_after=ttl)
    c = _consume(db, challenge_id, code, "login", host.tenant_id)
    if c is None:
        db.rollback()
        raise AuthenticationError(INVALID_CODE)
    user = db.get_one(User, c.user_id)
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == host.tenant_id,
            TenantMembership.user_id == user.id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if membership is None or not user.is_active or user.phone_verified_at is None or user.phone_e164 != c.phone_e164:
        db.commit()
        raise AuthenticationError(INVALID_CODE)
    if user.locked_until and user.locked_until > _now():
        db.commit()
        raise AuthenticationError(INVALID_CODE)
    from app.services import mfa_service

    pending = mfa_service.gate(db, host, user, membership, method="otp", ip=ip)
    if pending is not None:
        db.commit()
        return pending
    user.last_login_at = _now()
    tokens = auth_service.issue_session(db, user, membership)
    audit_service.record(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"method": "otp"},
    )
    db.commit()
    return tokens
