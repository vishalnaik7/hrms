import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings

_hasher = PasswordHasher()
# Verified against when the e-mail is unknown, so response time does not reveal
# whether an account exists.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def create_access_token(
    *,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mfa_at: datetime | None = None,
    session_id: uuid.UUID | None = None,
) -> tuple[str, int]:
    """Short-lived access token. ``tenant_id`` None means a platform-console token.

    The claims only identify the caller; permissions are re-read from the database on
    every request, and the tenant must match the tenant the request host resolves to.
    Phase 20: ``mfa`` (epoch seconds) records when the second factor was verified in this session
    and ``sid`` the session (refresh-token family); platform-console tokens must carry both.
    """
    settings = get_settings()
    ttl = settings.access_token_ttl_minutes * 60
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "mid": str(membership_id),
        "tid": str(tenant_id) if tenant_id else None,
        "scp": "tenant" if tenant_id else "platform",
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
        "jti": uuid.uuid4().hex,
    }
    if mfa_at is not None:
        payload["mfa"] = int(mfa_at.timestamp())
    if session_id is not None:
        payload["sid"] = str(session_id)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), ttl


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "mid", "scp", "exp", "typ"]},
    )
    if payload.get("typ") != "access" or payload.get("scp") not in ("tenant", "platform"):
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def new_one_time_token() -> str:
    """Value e-mailed for password reset and e-mail verification (256 bits)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    # Refresh, reset and verification tokens are high-entropy random strings, so a fast
    # hash is sufficient; only the hash is stored.
    return hashlib.sha256(token.encode()).hexdigest()
