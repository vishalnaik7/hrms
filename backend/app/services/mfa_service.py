"""Multi-factor authentication with time-based one-time passwords (RFC 6238).

* The shared secret is generated on the server, shown once (QR code and manual key) and stored
  only Fernet-encrypted. A pending secret becomes active only after the person proves their
  authenticator app produces a valid code.
* Codes are 6 digits, 30-second steps, SHA-1 (what every authenticator app supports), accepted one
  step either side for clock drift. A step once used can never be used again (replay protection).
* Ten single-use recovery codes are issued on enrolment and on regeneration; only their SHA-256
  hashes are kept.
* Sign-in: after a correct password (or SMS code) a user with MFA, or one the company policy
  requires to have it, gets a short-lived single-use challenge instead of a session. The session
  is issued only when the challenge is completed.
* Company policy: ``optional``, ``privileged`` (roles holding administrative, security or payroll
  permissions) or ``all``.
* Single sign-on users are authenticated by their identity provider, whose MFA applies; the
  platform console is outside this company-level feature.
"""

import base64
import hashlib
import hmac
import secrets as pysecrets
import struct
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

import segno
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import secrets as fernet
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import incr_window
from app.core.security import hash_token, verify_password
from app.db import rls
from app.models import (
    MembershipStatus,
    MfaChallenge,
    PlatformMembership,
    TenantAuthSettings,
    TenantMembership,
    User,
    UserMfaRecoveryCode,
)
from app.services import audit_service, auth_service
from app.tenancy.resolver import ResolvedHost

DIGITS = 6
PERIOD = 30
DRIFT_STEPS = 1
RECOVERY_CODES = 10
CHALLENGE_TTL = timedelta(minutes=5)
CHALLENGE_ATTEMPTS = 5
PENDING_SECRET_TTL = timedelta(minutes=15)
USER_ATTEMPTS_PER_WINDOW = 10
USER_WINDOW_SECONDS = 900
IP_ATTEMPTS_PER_HOUR = 60
POLICIES = ("optional", "privileged", "all")
INVALID_CODE = "The code is not valid. Check your authenticator app and try again."

# Holding any of these makes a role "privileged" for the ``privileged`` policy.
PRIVILEGED_PERMISSIONS = frozenset(
    {
        Perm.SECURITY_MANAGE,
        Perm.ROLES_MANAGE,
        Perm.USERS_UPDATE,
        Perm.USERS_DEACTIVATE,
        Perm.BILLING_MANAGE,
        Perm.ORG_SETTINGS_MANAGE,
        Perm.INTEGRATIONS_MANAGE,
        Perm.AUDIT_MANAGE,
        Perm.PAYROLL_APPROVE,
        Perm.PAYROLL_PROCESS,
    }
)


def _now() -> datetime:
    return datetime.now(UTC)


# --- TOTP --------------------------------------------------------------------------------------


def new_secret() -> str:
    """160 random bits, base32 without padding (what authenticator apps expect)."""
    return base64.b32encode(pysecrets.token_bytes(20)).decode().rstrip("=")


def current_step(at: float | None = None) -> int:
    return int((time.time() if at is None else at) // PERIOD)


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def _matching_step(secret: str, code: str, last_step: int | None) -> int | None:
    """The time step ``code`` belongs to, if it is valid now and was not used before."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = current_step()
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        if last_step is not None and step <= last_step:
            continue  # replay, or an older code than one already used
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def provisioning_uri(secret: str, account: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}")
    query = urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1", "digits": DIGITS, "period": PERIOD})
    return f"otpauth://totp/{label}?{query}"


def qr_svg(uri: str) -> str:
    return segno.make(uri, error="m").svg_inline(scale=4, border=2, dark="#111827", light="#ffffff")


# --- recovery codes ----------------------------------------------------------------------------

_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def _normalize_recovery(code: str) -> str:
    return code.strip().lower().replace("-", "").replace(" ", "")


def _recovery_hash(user_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{user_id}:{_normalize_recovery(code)}".encode()).hexdigest()


def _new_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user.id))
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(pysecrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.add(UserMfaRecoveryCode(user_id=user.id, code_hash=_recovery_hash(user.id, raw)))
    return codes


def _use_recovery_code(db: Session, user: User, code: str) -> bool:
    normalized = _normalize_recovery(code)
    if len(normalized) != 10:
        return False
    row = db.scalar(
        select(UserMfaRecoveryCode)
        .where(
            UserMfaRecoveryCode.user_id == user.id,
            UserMfaRecoveryCode.code_hash == _recovery_hash(user.id, normalized),
            UserMfaRecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    if row is None:
        return False
    row.used_at = _now()
    return True


def _recovery_remaining(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(UserMfaRecoveryCode)
            .where(UserMfaRecoveryCode.user_id == user_id, UserMfaRecoveryCode.used_at.is_(None))
        )
        or 0
    )


def _check_second_factor(db: Session, user: User, code: str, *, allow_recovery: bool = True) -> str | None:
    """Verify a TOTP code (or, if allowed, a recovery code) for an enrolled user. Returns the
    method that matched, or None. A matching TOTP step is recorded so it cannot be replayed."""
    secret = fernet.decrypt(user.mfa_secret_encrypted)
    if secret is None:
        return None
    step = _matching_step(secret, code, user.mfa_last_step)
    if step is not None:
        user.mfa_last_step = step
        return "totp"
    if allow_recovery and _use_recovery_code(db, user, code):
        return "recovery_code"
    return None


def _limit_user(user_id: uuid.UUID) -> None:
    count, ttl = incr_window(f"mfa:attempts:user:{user_id}", USER_WINDOW_SECONDS)
    if count > USER_ATTEMPTS_PER_WINDOW:
        raise RateLimitedError("Too many verification attempts. Try again later.", retry_after=ttl)


def _limit_ip(ip: str | None) -> None:
    count, ttl = incr_window(f"mfa:attempts:ip:{ip or 'unknown'}", 3600)
    if count > IP_ATTEMPTS_PER_HOUR:
        raise RateLimitedError("Too many verification attempts. Try again later.", retry_after=ttl)


# --- policy ------------------------------------------------------------------------------------


def policy_for(db: Session, tenant_id: uuid.UUID) -> str:
    row = db.get(TenantAuthSettings, tenant_id)
    return row.mfa_policy if row else "optional"


def is_privileged(membership: TenantMembership) -> bool:
    return any(p.code in PRIVILEGED_PERMISSIONS for p in membership.role_ref.permissions)


def required_for(db: Session, membership: TenantMembership) -> bool:
    policy = policy_for(db, membership.tenant_id)
    return policy == "all" or (policy == "privileged" and is_privileged(membership))


# --- sign-in -----------------------------------------------------------------------------------


@dataclass
class MfaPending:
    """Returned by sign-in instead of tokens when a second factor is needed."""

    challenge_token: str
    kind: str  # verify: enter a code; setup: enrol now (the company requires MFA)
    expires_in: int


def gate(
    db: Session, host: ResolvedHost, user: User, membership: object, *, method: str, ip: str | None
) -> MfaPending | None:
    """Called after a correct first factor. None means a session may be issued now."""
    if not isinstance(membership, TenantMembership) or host.tenant_id is None:
        return None  # the platform console is outside company MFA
    if user.mfa_enabled_at is not None:
        kind = "verify"
    elif required_for(db, membership):
        kind = "setup"
    else:
        return None
    raw = pysecrets.token_urlsafe(32)
    db.add(
        MfaChallenge(
            tenant_id=host.tenant_id,
            user_id=user.id,
            kind=kind,
            method=method,
            token_hash=hash_token(raw),
            expires_at=_now() + CHALLENGE_TTL,
            ip_address=ip,
        )
    )
    audit_service.record(
        db,
        action="auth.mfa_challenge",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"kind": kind, "method": method},
    )
    return MfaPending(challenge_token=raw, kind=kind, expires_in=int(CHALLENGE_TTL.total_seconds()))


def _open_challenge(db: Session, host: ResolvedHost, raw: str, kind: str) -> MfaChallenge:
    if host.tenant_id is None:
        raise AuthenticationError("This sign-in step has expired. Sign in again.")
    c = db.scalar(select(MfaChallenge).where(MfaChallenge.token_hash == hash_token(raw or "")).with_for_update())
    if (
        c is None
        or c.tenant_id != host.tenant_id
        or c.kind != kind
        or c.consumed_at is not None
        or c.expires_at <= _now()
        or c.attempts >= CHALLENGE_ATTEMPTS
    ):
        raise AuthenticationError("This sign-in step has expired. Sign in again.")
    return c


def _membership(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> TenantMembership | None:
    return db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


def _finish_login(
    db: Session, host: ResolvedHost, c: MfaChallenge, user: User, ip: str | None, factor: str
) -> auth_service.IssuedTokens:
    membership = _membership(db, c.tenant_id, user.id)
    if membership is None or not user.is_active:
        c.consumed_at = _now()
        db.commit()
        raise AuthenticationError("This sign-in step has expired. Sign in again.")
    c.consumed_at = _now()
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
        metadata={"method": c.method, "mfa": factor},
    )
    return tokens


def verify_login(db: Session, host: ResolvedHost, *, challenge_token: str, code: str, ip: str | None):
    _limit_ip(ip)
    c = _open_challenge(db, host, challenge_token, "verify")
    user = db.get_one(User, c.user_id)
    _limit_user(user.id)
    c.attempts += 1
    factor = _check_second_factor(db, user, code)
    if factor is None:
        if c.attempts >= CHALLENGE_ATTEMPTS:
            c.consumed_at = _now()
        audit_service.record(
            db,
            action="auth.mfa_failed",
            resource_type="user",
            resource_id=user.id,
            tenant_id=host.tenant_id,
            actor_user_id=user.id,
            ip_address=ip,
        )
        db.commit()
        raise AuthenticationError(INVALID_CODE)
    if factor == "recovery_code":
        audit_service.record(
            db,
            action="mfa.recovery_code_used",
            resource_type="user",
            resource_id=user.id,
            tenant_id=host.tenant_id,
            actor_user_id=user.id,
            ip_address=ip,
            metadata={"remaining": _recovery_remaining(db, user.id) - 1},
        )
    tokens = _finish_login(db, host, c, user, ip, factor)
    db.commit()
    return tokens


@dataclass
class SetupDetails:
    secret: str
    otpauth_uri: str
    qr_svg: str


def _start_setup(db: Session, user: User, issuer: str) -> SetupDetails:
    secret = new_secret()
    user.mfa_pending_secret_encrypted = fernet.encrypt(secret)
    user.mfa_pending_created_at = _now()
    uri = provisioning_uri(secret, user.email, issuer)
    return SetupDetails(secret=secret, otpauth_uri=uri, qr_svg=qr_svg(uri))


def _confirm_setup(db: Session, user: User, code: str) -> list[str] | None:
    """Activate the pending secret if ``code`` comes from it. Returns the new recovery codes."""
    if user.mfa_pending_created_at is None or user.mfa_pending_created_at + PENDING_SECRET_TTL <= _now():
        raise ConflictError("Start the set-up again: the key has expired.", code="mfa_setup_expired")
    secret = fernet.decrypt(user.mfa_pending_secret_encrypted)
    step = _matching_step(secret, code, None) if secret else None
    if step is None or secret is None:
        return None
    user.mfa_secret_encrypted = fernet.encrypt(secret)
    user.mfa_pending_secret_encrypted = None
    user.mfa_pending_created_at = None
    user.mfa_enabled_at = _now()
    user.mfa_last_step = step
    return _new_recovery_codes(db, user)


def _issuer(host: ResolvedHost | None) -> str:
    name = get_settings().app_name
    return f"{name} ({host.tenant_name})" if host and host.tenant_name else name


def login_setup_start(db: Session, host: ResolvedHost, *, challenge_token: str, ip: str | None) -> SetupDetails:
    _limit_ip(ip)
    c = _open_challenge(db, host, challenge_token, "setup")
    user = db.get_one(User, c.user_id)
    details = _start_setup(db, user, _issuer(host))
    db.commit()
    return details


def login_setup_confirm(db: Session, host: ResolvedHost, *, challenge_token: str, code: str, ip: str | None):
    _limit_ip(ip)
    c = _open_challenge(db, host, challenge_token, "setup")
    user = db.get_one(User, c.user_id)
    _limit_user(user.id)
    c.attempts += 1
    codes = _confirm_setup(db, user, code)
    if codes is None:
        if c.attempts >= CHALLENGE_ATTEMPTS:
            c.consumed_at = _now()
        db.commit()
        raise AuthenticationError(INVALID_CODE)
    audit_service.record(
        db,
        action="mfa.enabled",
        resource_type="user",
        resource_id=user.id,
        tenant_id=host.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"during": "sign_in"},
    )
    tokens = _finish_login(db, host, c, user, ip, "totp")
    db.commit()
    return tokens, codes


# --- signed-in self service --------------------------------------------------------------------


def status(db: Session, ctx: AuthContext) -> dict:
    user = db.get_one(User, ctx.user_id)
    membership = db.get_one(TenantMembership, ctx.membership_id)
    return {
        "enabled": user.mfa_enabled_at is not None,
        "enabled_at": user.mfa_enabled_at,
        "recovery_codes_remaining": _recovery_remaining(db, user.id) if user.mfa_enabled_at else 0,
        "policy": policy_for(db, ctx.tenant_id),
        "required": required_for(db, membership),
        "setup_pending": user.mfa_pending_created_at is not None
        and user.mfa_pending_created_at + PENDING_SECRET_TTL > _now(),
    }


def setup_start(db: Session, ctx: AuthContext, host: ResolvedHost) -> SetupDetails:
    user = db.get_one(User, ctx.user_id)
    if user.mfa_enabled_at is not None:
        raise ConflictError("Two-step verification is already on.", code="mfa_enabled")
    _limit_user(user.id)
    details = _start_setup(db, user, _issuer(host))
    db.commit()
    return details


def _new_session(db: Session, ctx: AuthContext, user: User) -> auth_service.IssuedTokens:
    """End every other session (anyone holding an old refresh token) and start a fresh one here."""
    auth_service.revoke_all_sessions(db, user.id)
    return auth_service.issue_session(db, user, db.get_one(TenantMembership, ctx.membership_id))


def setup_confirm(db: Session, ctx: AuthContext, code: str):
    user = db.get_one(User, ctx.user_id)
    if user.mfa_enabled_at is not None:
        raise ConflictError("Two-step verification is already on.", code="mfa_enabled")
    _limit_user(user.id)
    codes = _confirm_setup(db, user, code)
    if codes is None:
        db.commit()
        raise ValidationFailedError(INVALID_CODE, details=[{"field": "code"}])
    audit_service.record(db, ctx=ctx, action="mfa.enabled", resource_type="user", resource_id=user.id)
    tokens = _new_session(db, ctx, user)
    db.commit()
    return tokens, codes


def _reauthenticate(db: Session, user: User, password: str, code: str) -> str:
    _limit_user(user.id)
    if user.mfa_enabled_at is None:
        raise ConflictError("Two-step verification is not on.", code="mfa_disabled")
    if not verify_password(password, user.password_hash):
        raise ValidationFailedError("Password is incorrect", details=[{"field": "password"}])
    factor = _check_second_factor(db, user, code)
    if factor is None:
        db.commit()
        raise ValidationFailedError(INVALID_CODE, details=[{"field": "code"}])
    return factor


def _clear(db: Session, user: User) -> None:
    user.mfa_secret_encrypted = None
    user.mfa_pending_secret_encrypted = None
    user.mfa_pending_created_at = None
    user.mfa_enabled_at = None
    user.mfa_last_step = None
    db.execute(delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user.id))


def disable(db: Session, ctx: AuthContext, *, password: str, code: str) -> auth_service.IssuedTokens:
    user = db.get_one(User, ctx.user_id)
    if required_for(db, db.get_one(TenantMembership, ctx.membership_id)):
        raise ConflictError("Your company requires two-step verification for your role.", code="mfa_required")
    factor = _reauthenticate(db, user, password, code)
    _clear(db, user)
    audit_service.record(
        db, ctx=ctx, action="mfa.disabled", resource_type="user", resource_id=user.id, metadata={"factor": factor}
    )
    tokens = _new_session(db, ctx, user)
    db.commit()
    return tokens


def regenerate_codes(db: Session, ctx: AuthContext, *, password: str, code: str) -> list[str]:
    user = db.get_one(User, ctx.user_id)
    factor = _reauthenticate(db, user, password, code)
    codes = _new_recovery_codes(db, user)
    audit_service.record(
        db,
        ctx=ctx,
        action="mfa.recovery_codes_regenerated",
        resource_type="user",
        resource_id=user.id,
        metadata={"factor": factor},
    )
    db.commit()
    return codes


# --- administration ----------------------------------------------------------------------------


def _require_admin(ctx: AuthContext) -> None:
    if not ctx.has(Perm.SECURITY_MANAGE):
        raise PermissionDeniedError("You cannot manage sign-in security")


def admin_overview(db: Session, ctx: AuthContext) -> dict:
    _require_admin(ctx)
    members = db.scalars(
        select(TenantMembership).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.status == MembershipStatus.ACTIVE
        )
    ).all()
    policy = policy_for(db, ctx.tenant_id)
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_([m.user_id for m in members])))}
    rows = []
    for m in members:
        u = users.get(m.user_id)
        if u is None:
            continue
        privileged = is_privileged(m)
        rows.append(
            {
                "user_id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "role": m.role_ref.name,
                "privileged": privileged,
                "required": policy == "all" or (policy == "privileged" and privileged),
                "enabled": u.mfa_enabled_at is not None,
                "enabled_at": u.mfa_enabled_at,
            }
        )
    rows.sort(key=lambda r: (bool(r["enabled"]), not r["required"], str(r["full_name"]).lower()))
    return {
        "policy": policy,
        "members": len(rows),
        "enrolled": sum(1 for r in rows if r["enabled"]),
        "required_not_enrolled": sum(1 for r in rows if r["required"] and not r["enabled"]),
        "users": rows,
    }


def set_policy(db: Session, ctx: AuthContext, policy: str) -> dict:
    _require_admin(ctx)
    if policy not in POLICIES:
        raise ValidationFailedError("Unknown policy", details=[{"field": "policy"}])
    row = db.get(TenantAuthSettings, ctx.tenant_id)
    if row is None:
        row = TenantAuthSettings(tenant_id=ctx.tenant_id)
        db.add(row)
    previous = row.mfa_policy or "optional"
    row.mfa_policy, row.updated_by = policy, ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="mfa.policy_changed",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"from": previous, "to": policy},
    )
    db.commit()
    return admin_overview(db, ctx)


def admin_reset(db: Session, ctx: AuthContext, user_id: uuid.UUID, reason: str) -> None:
    """Turn off a member's MFA (lost phone and recovery codes). The person must enrol again at
    their next sign-in if the policy requires it. Refused for one's own account and for anyone who
    also belongs to another company or the platform console, whose security this company does not
    govern."""
    _require_admin(ctx)
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValidationFailedError("Give a reason", details=[{"field": "reason"}])
    if user_id == ctx.user_id:
        raise ConflictError("Use your own security settings to change your two-step verification.")
    member = _membership(db, ctx.tenant_id, user_id)
    if member is None:
        raise NotFoundError("User not found")
    with rls.elevated(db, "check a user's other memberships before an MFA reset"):
        elsewhere = db.scalar(
            select(func.count())
            .select_from(TenantMembership)
            .where(TenantMembership.user_id == user_id, TenantMembership.tenant_id != ctx.tenant_id)
        ) or db.scalar(
            select(func.count()).select_from(PlatformMembership).where(PlatformMembership.user_id == user_id)
        )
    if elsewhere:
        raise ConflictError(
            "This person also signs in to another account; ask platform support to reset it.",
            code="mfa_reset_shared_user",
        )
    user = db.get_one(User, user_id)
    if user.mfa_enabled_at is None:
        raise ConflictError("Two-step verification is not on for this person.", code="mfa_disabled")
    _clear(db, user)
    auth_service.revoke_all_sessions(db, user.id)
    audit_service.record(
        db, ctx=ctx, action="mfa.admin_reset", resource_type="user", resource_id=user.id, metadata={"reason": reason}
    )
    db.commit()
