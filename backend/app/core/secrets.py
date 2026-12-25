"""Encryption of secrets and sensitive identifiers stored in the database (SSO client secrets,
e-signature and integration credentials, webhook secrets, MFA secrets, PAN/UAN/ESI numbers, bank
account numbers, encrypted bank salary files).

Phase 20: versioned keys and rotation.

* New values: AES-256-GCM under the *active* key, stored as ``ench1:<key id>:<base64url(nonce ||
  ciphertext || tag)>``. The key id travels with the value, and is bound to it as associated data,
  so a value can always be routed to its key and a value moved to another key id fails to decrypt.
* Keys come from the deployment (``SECRETS_ENCRYPTION_KEYS`` / ``SECRETS_ACTIVE_KEY_ID``, or the
  NAME_FILE convention), never from the database: the database only holds key ids and fingerprints.
  Without explicit keys, one key ("k0") is derived from ``SECRETS_ENCRYPTION_KEY`` with HKDF.
* Values written before Phase 20 are Fernet tokens (key id "legacy", derived from
  ``SECRETS_ENCRYPTION_KEY`` as before) and stay readable.
* Rotation (``encryption_rotation_service``) re-encrypts stored values under the active key; old
  keys stay configured, decrypt-only, until no value uses them and they are retired.

Decrypted values are used in memory only: they are never returned by the API or logged, and no
error or log line here contains a value or key material.
"""

import base64
import binascii
import hashlib
import hmac
import logging
import os
from dataclasses import dataclass
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import DERIVED_KEY_ID, LEGACY_KEY_ID, get_settings, parse_encryption_keys

log = logging.getLogger(__name__)

PREFIX = "ench1"
ALGORITHM = "aes-256-gcm"
LEGACY_ALGORITHM = "fernet"
_NONCE = 12
_FERNET_PREFIX = "gAAAAA"  # every Fernet token (version byte 0x80 + timestamp) starts like this


class CipherError(Exception):
    """A stored value that cannot be decrypted. ``reason`` is one of ``malformed`` (not a value this
    module wrote), ``unknown_key`` (its key is not configured) or ``tampered`` (authentication
    failed: changed, truncated, or moved to another key id)."""

    def __init__(self, reason: str, key_id: str | None = None):
        super().__init__(f"Encrypted value cannot be decrypted: {reason}" + (f" (key {key_id})" if key_id else ""))
        self.reason = reason
        self.key_id = key_id


@dataclass(frozen=True)
class Keyring:
    active: str
    aead: dict[str, bytes]  # key id -> 32-byte key
    legacy: Fernet

    def ids(self) -> list[str]:
        return [*self.aead, LEGACY_KEY_ID]


def _derive(secret: str, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"connecthive-secrets", info=info).derive(secret.encode())


@lru_cache
def keyring() -> Keyring:
    settings = get_settings()
    legacy = Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.secrets_encryption_key.encode()).digest()))
    # The derived key stays readable (decrypt-only) after explicit keys are configured, so values
    # written before the switch are never lost; rotation moves them and it can then be retired.
    derived = _derive(settings.secrets_encryption_key, b"aes-256-gcm:" + DERIVED_KEY_ID.encode())
    keys = parse_encryption_keys(settings.secrets_encryption_keys)
    if keys:
        return Keyring(active=settings.secrets_active_key_id, aead={DERIVED_KEY_ID: derived, **keys}, legacy=legacy)
    return Keyring(active=DERIVED_KEY_ID, aead={DERIVED_KEY_ID: derived}, legacy=legacy)


def reset_keyring() -> None:
    """Forget the cached keys (after settings change; tests)."""
    keyring.cache_clear()


def active_key_id() -> str:
    return keyring().active


def configured_key_ids() -> list[str]:
    return keyring().ids()


def fingerprint(key_id: str) -> str:
    """A stable, non-reversible identifier of a key's material (to detect a key id whose material
    changed). Never the key itself."""
    ring = keyring()
    if key_id == LEGACY_KEY_ID:
        material = hashlib.sha256(get_settings().secrets_encryption_key.encode()).digest()
    elif key_id in ring.aead:
        material = ring.aead[key_id]
    else:
        raise CipherError("unknown_key", key_id)
    return hmac.new(material, b"connecthive key fingerprint v1", hashlib.sha256).hexdigest()[:32]


def algorithm_of(key_id: str) -> str:
    return LEGACY_ALGORITHM if key_id == LEGACY_KEY_ID else ALGORITHM


def _aad(key_id: str) -> bytes:
    return f"{PREFIX}:{key_id}".encode()


def encrypt_with(value: str, key_id: str) -> str:
    ring = keyring()
    if key_id not in ring.aead:
        raise CipherError("unknown_key", key_id)
    nonce = os.urandom(_NONCE)
    sealed = AESGCM(ring.aead[key_id]).encrypt(nonce, value.encode(), _aad(key_id))
    return f"{PREFIX}:{key_id}:{base64.urlsafe_b64encode(nonce + sealed).decode().rstrip('=')}"


def encrypt(value: str) -> str:
    """Encrypt under the active key."""
    return encrypt_with(value, keyring().active)


def key_id_of(token: str | None) -> str | None:
    """The key id a stored value was written with ("legacy" for Fernet), or None if it is not a
    value this module wrote. Reads only the envelope; nothing is decrypted."""
    if not token:
        return None
    if token.startswith(_FERNET_PREFIX):
        return LEGACY_KEY_ID
    parts = token.split(":", 2)
    if len(parts) == 3 and parts[0] == PREFIX and parts[1] and parts[2]:
        return parts[1]
    return None


def decrypt_strict(token: str) -> str:
    """Decrypt or raise ``CipherError`` (never returns a partial or unauthenticated value)."""
    key_id = key_id_of(token)
    if key_id is None:
        raise CipherError("malformed")
    ring = keyring()
    if key_id == LEGACY_KEY_ID:
        try:
            return ring.legacy.decrypt(token.encode()).decode()
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise CipherError("tampered", key_id) from exc
    if key_id not in ring.aead:
        raise CipherError("unknown_key", key_id)
    body = token.split(":", 2)[2]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (binascii.Error, ValueError) as exc:
        raise CipherError("malformed", key_id) from exc
    if len(raw) < _NONCE + 16:
        raise CipherError("malformed", key_id)
    try:
        return AESGCM(ring.aead[key_id]).decrypt(raw[:_NONCE], raw[_NONCE:], _aad(key_id)).decode()
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise CipherError("tampered", key_id) from exc


def decrypt(token: str | None) -> str | None:
    """Decrypt, or None when there is no value or it cannot be decrypted (callers treat that as
    "not configured"; they never act on an unauthenticated value). The failure is logged with its
    reason and key id only."""
    if not token:
        return None
    try:
        return decrypt_strict(token)
    except CipherError as e:
        log.warning("stored secret could not be decrypted", extra={"reason": e.reason, "key_id": e.key_id})
        return None


def reencrypt(token: str, key_id: str) -> str:
    """The same plaintext under ``key_id``, verified by decrypting the result before it is returned.
    Raises ``CipherError`` if the source cannot be decrypted."""
    plain = decrypt_strict(token)
    out = encrypt_with(plain, key_id)
    if decrypt_strict(out) != plain:  # pragma: no cover - would mean a broken cipher implementation
        raise CipherError("verification_failed", key_id)
    return out


def hint(value: str | None) -> str | None:
    """A non-reversible hint for the UI, e.g. "••••3f9a"."""
    return f"••••{value[-4:]}" if value and len(value) >= 8 else ("••••" if value else None)
