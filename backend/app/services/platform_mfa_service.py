"""Phase 20: two-step verification for the platform console (TOTP, RFC 6238).

The platform console can suspend companies, change their entitlements, issue refunds and rotate the
encryption keys, so password-only access is never allowed:

* Every platform member needs a second factor. Sign-in on the platform host always returns a
  challenge (``verify``, or ``setup`` for a member who has not enrolled yet) and never a session; the
  session is issued only when the challenge is completed, and it records when the factor was verified.
* The factor is the member's own, kept on ``platform_memberships`` (encrypted secret) and
  ``platform_mfa_recovery_codes`` (hashes only). It is independent of company MFA: company
  administrators can neither see nor reset it, and turning company MFA off does not affect it.
* TOTP rules are shared with company MFA (``mfa_service``): 6 digits, 30-second steps, ±1 step, a
  step can be used once. Ten single-use recovery codes, shown once.
* Brute force: a challenge allows 5 attempts and lives 5 minutes; failed codes are limited per member
  (10 per 15 minutes) and per IP (60 per hour). Only failures count, so a busy office is not locked out.
* Sensitive actions also need a *recent* second factor (step-up, ``require_platform_step_up``):
  ``step_up`` verifies a fresh code inside a signed-in session.
* Recovery: a recovery code; another platform member with ``platform:security:manage`` can reset
  (reason required, never their own, sessions ended, audited); when nobody can, the operator's
  break-glass command ``python -m app.scripts.platform_mfa_reset`` on the server (also audited).
  A reset only removes the factor: the member must enrol again at the next sign-in.

Secrets and codes never appear in responses (except the one-time set-up and recovery codes shown to
the member) or logs. Platform audit events have no tenant (``tenant_id`` NULL); audit rows cannot be
changed or deleted by the application role (migration 0036).
"""

import hashlib
import secrets as pysecrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core import secrets as secret_box
from app.core.config import get_settings
from app.core.context import PlatformContext
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import incr_window, read_window
from app.core.security import hash_token, verify_password
from app.models import (
    PlatformMembership,
    PlatformMfaChallenge,
    PlatformMfaRecoveryCode,
    RefreshToken,
    User,
)
from app.services import audit_service, auth_service
from app.services.mfa_service import (
    _RECOVERY_ALPHABET,
    CHALLENGE_ATTEMPTS,
    CHALLENGE_TTL,
    INVALID_CODE,
    PENDING_SECRET_TTL,
    RECOVERY_CODES,
    MfaPending,
    SetupDetails,
    _matching_step,
    _normalize_recovery,
    new_secret,
    provisioning_uri,
    qr_svg,
)

FAILURES_PER_MEMBER = 10
MEMBER_WINDOW_SECONDS = 900
FAILURES_PER_IP = 60
IP_WINDOW_SECONDS = 3600
RESET_REASON_MIN = 10
EXPIRED = "This sign-in step has expired. Sign in again."
TOO_MANY = "Too many verification attempts. Try again later."


def _now() -> datetime:
    return datetime.now(UTC)


def _issuer() -> str:
    return f"{get_settings().app_name} platform console"


# --- brute-force limits (failures only) --------------------------------------------------------


def _member_key(membership_id: uuid.UUID) -> str:
    return f"pmfa:fail:member:{membership_id}"


def _ip_key(ip: str | None) -> str:
    return f"pmfa:fail:ip:{ip or 'unknown'}"


def _check_limits(membership_id: uuid.UUID, ip: str | None) -> None:
    member, ttl_m = read_window(_member_key(membership_id))
    if member >= FAILURES_PER_MEMBER:
        raise RateLimitedError(TOO_MANY, retry_after=ttl_m)
    by_ip, ttl_i = read_window(_ip_key(ip))
    if by_ip >= FAILURES_PER_IP:
        raise RateLimitedError(TOO_MANY, retry_after=ttl_i)


def _record_failure(membership_id: uuid.UUID, ip: str | None) -> None:
    incr_window(_member_key(membership_id), MEMBER_WINDOW_SECONDS)
    incr_window(_ip_key(ip), IP_WINDOW_SECONDS)


# --- recovery codes ----------------------------------------------------------------------------


def _recovery_hash(membership_id: uuid.UUID, code: str) -> str:
    # Salted with the membership and a platform label, so the same code can never match a company
    # recovery code.
    return hashlib.sha256(f"platform:{membership_id}:{_normalize_recovery(code)}".encode()).hexdigest()


def _new_recovery_codes(db: Session, m: PlatformMembership) -> list[str]:
    db.execute(delete(PlatformMfaRecoveryCode).where(PlatformMfaRecoveryCode.membership_id == m.id))
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(pysecrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.add(PlatformMfaRecoveryCode(membership_id=m.id, code_hash=_recovery_hash(m.id, raw)))
    return codes


def _use_recovery_code(db: Session, m: PlatformMembership, code: str) -> bool:
    normalized = _normalize_recovery(code)
    if len(normalized) != 10:
        return False
    row = db.scalar(
        select(PlatformMfaRecoveryCode)
        .where(
            PlatformMfaRecoveryCode.membership_id == m.id,
            PlatformMfaRecoveryCode.code_hash == _recovery_hash(m.id, normalized),
            PlatformMfaRecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    if row is None:
        return False
    row.used_at = _now()
    db.flush()  # counted as used by any later query in this transaction
    return True


def recovery_remaining(db: Session, membership_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(PlatformMfaRecoveryCode)
            .where(PlatformMfaRecoveryCode.membership_id == membership_id, PlatformMfaRecoveryCode.used_at.is_(None))
        )
        or 0
    )


def _check_factor(db: Session, m: PlatformMembership, code: str, *, allow_recovery: bool = True) -> str | None:
    """Verify a TOTP code (or a recovery code) of an enrolled member. The matching time step is
    recorded so it cannot be replayed. Returns the method that matched, or None."""
    if m.mfa_enabled_at is None:
        return None
    secret = secret_box.decrypt(m.mfa_secret_encrypted)
    if secret is None:
        return None  # fail closed: an unreadable secret never lets anyone in
    step = _matching_step(secret, code, m.mfa_last_step)
    if step is not None:
        m.mfa_last_step = step
        return "totp"
    if allow_recovery and _use_recovery_code(db, m, code):
        return "recovery_code"
    return None


def _audit(
    db: Session,
    action: str,
    m: PlatformMembership,
    *,
    actor: uuid.UUID | None,
    ip: str | None,
    metadata: dict | None = None,
) -> None:
    audit_service.record(
        db,
        action=action,
        resource_type="platform_membership",
        resource_id=m.id,
        tenant_id=None,
        actor_user_id=actor,
        ip_address=ip,
        metadata={"user_id": str(m.user_id), **(metadata or {})},
    )


# --- sign-in -----------------------------------------------------------------------------------


def gate(db: Session, user: User, membership: PlatformMembership, *, ip: str | None) -> MfaPending:
    """Called after a correct password on the platform host: always a challenge, never a session."""
    kind = "verify" if membership.mfa_enabled_at is not None else "setup"
    raw = pysecrets.token_urlsafe(32)
    db.add(
        PlatformMfaChallenge(
            membership_id=membership.id,
            user_id=user.id,
            kind=kind,
            token_hash=hash_token(raw),
            expires_at=_now() + CHALLENGE_TTL,
            ip_address=ip,
        )
    )
    _audit(db, "platform.mfa_challenge", membership, actor=user.id, ip=ip, metadata={"kind": kind})
    return MfaPending(challenge_token=raw, kind=kind, expires_in=int(CHALLENGE_TTL.total_seconds()))


def _open_challenge(db: Session, raw: str, kind: str) -> tuple[PlatformMfaChallenge, PlatformMembership, User]:
    c = db.scalar(
        select(PlatformMfaChallenge).where(PlatformMfaChallenge.token_hash == hash_token(raw or "")).with_for_update()
    )
    if (
        c is None
        or c.kind != kind
        or c.consumed_at is not None
        or c.expires_at <= _now()
        or c.attempts >= CHALLENGE_ATTEMPTS
    ):
        raise AuthenticationError(EXPIRED)
    m = db.get(PlatformMembership, c.membership_id)
    user = db.get(User, c.user_id)
    if m is None or user is None or not m.is_active or not user.is_active or m.user_id != user.id:
        c.consumed_at = _now()
        db.commit()
        raise AuthenticationError(EXPIRED)
    return c, m, user


def _fail(db: Session, c: PlatformMfaChallenge, m: PlatformMembership, user: User, ip: str | None) -> None:
    if c.attempts >= CHALLENGE_ATTEMPTS:
        c.consumed_at = _now()
    _record_failure(m.id, ip)
    _audit(db, "platform.mfa_failed", m, actor=user.id, ip=ip, metadata={"kind": c.kind})
    db.commit()
    raise AuthenticationError(INVALID_CODE)


def _finish(
    db: Session, c: PlatformMfaChallenge, m: PlatformMembership, user: User, ip: str | None, factor: str
) -> auth_service.IssuedTokens:
    now = _now()
    c.consumed_at = now
    user.last_login_at = now
    tokens = auth_service.issue_session(db, user, m, mfa_at=now)
    audit_service.record(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        tenant_id=None,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"method": "password", "mfa": factor, "console": "platform"},
    )
    return tokens


def verify_login(db: Session, *, challenge_token: str, code: str, ip: str | None) -> auth_service.IssuedTokens:
    c, m, user = _open_challenge(db, challenge_token, "verify")
    _check_limits(m.id, ip)
    c.attempts += 1
    factor = _check_factor(db, m, code)
    if factor is None:
        _fail(db, c, m, user, ip)
    if factor == "recovery_code":
        _audit(
            db,
            "platform.mfa_recovery_code_used",
            m,
            actor=user.id,
            ip=ip,
            metadata={"remaining": recovery_remaining(db, m.id)},  # the used code is flushed already
        )
    tokens = _finish(db, c, m, user, ip, factor or "totp")
    db.commit()
    return tokens


def _start_setup(m: PlatformMembership, email: str) -> SetupDetails:
    secret = new_secret()
    m.mfa_pending_secret_encrypted = secret_box.encrypt(secret)
    m.mfa_pending_created_at = _now()
    uri = provisioning_uri(secret, email, _issuer())
    return SetupDetails(secret=secret, otpauth_uri=uri, qr_svg=qr_svg(uri))


def _confirm_setup(db: Session, m: PlatformMembership, code: str) -> list[str] | None:
    """Activate the pending secret if ``code`` comes from it. Returns new recovery codes."""
    if m.mfa_pending_created_at is None or m.mfa_pending_created_at + PENDING_SECRET_TTL <= _now():
        raise ConflictError("Start the set-up again: the key has expired.", code="mfa_setup_expired")
    secret = secret_box.decrypt(m.mfa_pending_secret_encrypted)
    step = _matching_step(secret, code, None) if secret else None
    if step is None or secret is None:
        return None
    m.mfa_secret_encrypted = secret_box.encrypt(secret)
    m.mfa_pending_secret_encrypted = None
    m.mfa_pending_created_at = None
    m.mfa_enabled_at = _now()
    m.mfa_last_step = step
    return _new_recovery_codes(db, m)


def login_setup_start(db: Session, *, challenge_token: str, ip: str | None) -> SetupDetails:
    c, m, user = _open_challenge(db, challenge_token, "setup")
    _check_limits(m.id, ip)
    if m.mfa_enabled_at is not None:
        # Enrolled since the challenge was issued: sign in again for a verify challenge.
        c.consumed_at = _now()
        db.commit()
        raise AuthenticationError(EXPIRED)
    details = _start_setup(m, user.email)
    db.commit()
    return details


def login_setup_confirm(
    db: Session, *, challenge_token: str, code: str, ip: str | None
) -> tuple[auth_service.IssuedTokens, list[str]]:
    c, m, user = _open_challenge(db, challenge_token, "setup")
    _check_limits(m.id, ip)
    if m.mfa_enabled_at is not None:
        c.consumed_at = _now()
        db.commit()
        raise AuthenticationError(EXPIRED)
    c.attempts += 1
    codes = _confirm_setup(db, m, code)
    if codes is None:
        _fail(db, c, m, user, ip)
        raise AssertionError("unreachable")  # _fail always raises
    _audit(db, "platform.mfa_enabled", m, actor=user.id, ip=ip, metadata={"during": "sign_in"})
    tokens = _finish(db, c, m, user, ip, "totp")
    db.commit()
    return tokens, codes


# --- signed-in self service --------------------------------------------------------------------


def _mine(db: Session, ctx: PlatformContext) -> PlatformMembership:
    return db.get_one(PlatformMembership, ctx.membership_id)


def status(db: Session, ctx: PlatformContext) -> dict:
    m = _mine(db, ctx)
    return {
        "enabled": m.mfa_enabled_at is not None,
        "enabled_at": m.mfa_enabled_at,
        "recovery_codes_remaining": recovery_remaining(db, m.id) if m.mfa_enabled_at else 0,
        "required": True,
        "last_verified_at": ctx.mfa_at,
        "replacement_pending": m.mfa_pending_created_at is not None
        and m.mfa_pending_created_at + PENDING_SECRET_TTL > _now(),
    }


def _reauthenticate(db: Session, ctx: PlatformContext, m: PlatformMembership, password: str, code: str) -> str:
    """Password plus a current second factor, for changes to the factor itself."""
    _check_limits(m.id, ctx.ip_address)
    user = db.get_one(User, ctx.user_id)
    factor = _check_factor(db, m, code) if verify_password(password, user.password_hash) else None
    if factor is None:
        _record_failure(m.id, ctx.ip_address)
        _audit(db, "platform.mfa_failed", m, actor=ctx.user_id, ip=ctx.ip_address, metadata={"kind": "reauth"})
        db.commit()
        raise ValidationFailedError(
            "The password or code is not correct", details=[{"field": "code", "message": INVALID_CODE}]
        )
    return factor


def step_up(db: Session, ctx: PlatformContext, code: str) -> auth_service.IssuedTokens:
    """Verify a fresh code inside a signed-in session, for a sensitive action. The session's
    second-factor time moves forward; a new access token (and refresh token) is returned."""
    m = _mine(db, ctx)
    _check_limits(m.id, ctx.ip_address)
    factor = _check_factor(db, m, code)
    if factor is None:
        _record_failure(m.id, ctx.ip_address)
        _audit(db, "platform.mfa_failed", m, actor=ctx.user_id, ip=ctx.ip_address, metadata={"kind": "step_up"})
        db.commit()
        raise ValidationFailedError(INVALID_CODE, details=[{"field": "code", "message": INVALID_CODE}])
    now = _now()
    user = db.get_one(User, ctx.user_id)
    # The step-up continues the same session: the old refresh tokens of this session are retired
    # and a new one (same family) carries the fresh second-factor time.
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == ctx.session_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    tokens = auth_service._issue(db, user, m, family_id=ctx.session_id or uuid.uuid4(), mfa_at=now)
    _audit(db, "platform.mfa_step_up", m, actor=ctx.user_id, ip=ctx.ip_address, metadata={"factor": factor})
    db.commit()
    return tokens


def regenerate_codes(db: Session, ctx: PlatformContext, *, password: str, code: str) -> list[str]:
    m = _mine(db, ctx)
    _reauthenticate(db, ctx, m, password, code)
    codes = _new_recovery_codes(db, m)
    _audit(db, "platform.mfa_recovery_codes_regenerated", m, actor=ctx.user_id, ip=ctx.ip_address)
    db.commit()
    return codes


def replace_start(db: Session, ctx: PlatformContext, *, password: str, code: str) -> SetupDetails:
    """Move to a new authenticator (new phone): proven with the password and the current factor.
    The current factor keeps working until the new one is confirmed."""
    m = _mine(db, ctx)
    _reauthenticate(db, ctx, m, password, code)
    details = _start_setup(m, ctx.email)
    _audit(db, "platform.mfa_replacement_started", m, actor=ctx.user_id, ip=ctx.ip_address)
    db.commit()
    return details


def replace_confirm(db: Session, ctx: PlatformContext, *, code: str) -> list[str]:
    m = _mine(db, ctx)
    _check_limits(m.id, ctx.ip_address)
    codes = _confirm_setup(db, m, code)
    if codes is None:
        _record_failure(m.id, ctx.ip_address)
        db.commit()
        raise ValidationFailedError(INVALID_CODE, details=[{"field": "code", "message": INVALID_CODE}])
    _audit(db, "platform.mfa_replaced", m, actor=ctx.user_id, ip=ctx.ip_address)
    db.commit()
    return codes


# --- administration ----------------------------------------------------------------------------


def overview(db: Session, ctx: PlatformContext) -> list[dict]:
    if not ctx.has(Perm.PLATFORM_SECURITY_MANAGE):
        raise PermissionDeniedError("You do not have permission to perform this action")
    rows = db.execute(
        select(PlatformMembership, User).join(User, User.id == PlatformMembership.user_id).order_by(User.email)
    ).all()
    return [
        {
            "membership_id": m.id,
            "email": u.email,
            "full_name": u.full_name,
            "active": m.is_active,
            "enabled": m.mfa_enabled_at is not None,
            "enabled_at": m.mfa_enabled_at,
            "recovery_codes_remaining": recovery_remaining(db, m.id) if m.mfa_enabled_at else 0,
            "is_you": m.id == ctx.membership_id,
        }
        for m, u in rows
    ]


def _clear(db: Session, m: PlatformMembership) -> None:
    m.mfa_secret_encrypted = None
    m.mfa_pending_secret_encrypted = None
    m.mfa_pending_created_at = None
    m.mfa_enabled_at = None
    m.mfa_last_step = None
    db.execute(delete(PlatformMfaRecoveryCode).where(PlatformMfaRecoveryCode.membership_id == m.id))


def _end_platform_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.tenant_id.is_(None), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def admin_reset(db: Session, ctx: PlatformContext, membership_id: uuid.UUID, reason: str) -> None:
    """Another platform member's lost factor. Never your own (use a recovery code). The member signs
    in again and must enrol; every platform session of theirs ends now."""
    if not ctx.has(Perm.PLATFORM_SECURITY_MANAGE):
        raise PermissionDeniedError("You do not have permission to perform this action")
    reason = (reason or "").strip()
    if len(reason) < RESET_REASON_MIN:
        raise ValidationFailedError(
            f"Give a reason of at least {RESET_REASON_MIN} characters", details=[{"field": "reason"}]
        )
    if membership_id == ctx.membership_id:
        raise ConflictError(
            "You cannot reset your own two-step verification. Use a recovery code, or ask another administrator.",
            code="mfa_self_reset",
        )
    m = db.get(PlatformMembership, membership_id)
    if m is None:
        raise NotFoundError("Platform administrator not found")
    was_enabled = m.mfa_enabled_at is not None
    _clear(db, m)
    _end_platform_sessions(db, m.user_id)
    _audit(
        db,
        "platform.mfa_reset",
        m,
        actor=ctx.user_id,
        ip=ctx.ip_address,
        metadata={"reason": reason, "was_enabled": was_enabled, "by": "administrator"},
    )
    db.commit()


def break_glass_reset(db: Session, *, email: str, reason: str, operator: str) -> uuid.UUID:
    """Emergency access when no other platform administrator can reset (server operators only:
    ``python -m app.scripts.platform_mfa_reset``). Same effect as ``admin_reset``, audited with the
    operator's name and the reason."""
    reason, operator = (reason or "").strip(), (operator or "").strip()
    if len(reason) < RESET_REASON_MIN or not operator:
        raise ValidationFailedError(
            f"An operator name and a reason of at least {RESET_REASON_MIN} characters are needed"
        )
    user = db.scalar(select(User).where(User.normalized_email == email.strip().lower()))
    m = db.scalar(select(PlatformMembership).where(PlatformMembership.user_id == user.id)) if user else None
    if m is None:
        raise NotFoundError("No platform administrator with that e-mail")
    was_enabled = m.mfa_enabled_at is not None
    _clear(db, m)
    _end_platform_sessions(db, m.user_id)
    _audit(
        db,
        "platform.mfa_reset",
        m,
        actor=None,
        ip=None,
        metadata={"reason": reason, "was_enabled": was_enabled, "by": "break_glass", "operator": operator},
    )
    db.commit()
    return m.id


# Re-exported for the API layer.
__all__ = [
    "MfaPending",
    "SetupDetails",
    "admin_reset",
    "break_glass_reset",
    "gate",
    "login_setup_confirm",
    "login_setup_start",
    "overview",
    "recovery_remaining",
    "regenerate_codes",
    "replace_confirm",
    "replace_start",
    "status",
    "step_up",
    "verify_login",
]
