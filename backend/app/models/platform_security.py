"""Phase 20: platform-console two-step verification, and encryption key rotation.

Platform members are not company users, so their second factor is kept apart from company MFA
(``users.mfa_*``, ``mfa_challenges``, ``user_mfa_recovery_codes``): a company administrator can never
reset or weaken it, and turning company MFA off never touches the platform console. These tables hold
platform rows only, so they carry no row-level security (like ``platform_memberships``).

Key rotation (batch 1, module 2): ``encryption_keys`` lists key ids and fingerprints, never key
material (the keys stay in the deployment's secret store); rotation runs and their failures record
locations and row ids only, never values. Platform-level rows, no row-level security.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKey

PLATFORM_MFA_CHALLENGE_KINDS = ("verify", "setup")


class PlatformMfaRecoveryCode(UUIDPrimaryKey, Base):
    """A single-use recovery code of a platform member (only its SHA-256 hash)."""

    __tablename__ = "platform_mfa_recovery_codes"
    __table_args__ = (UniqueConstraint("membership_id", "code_hash"),)

    membership_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("platform_memberships.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlatformMfaChallenge(UUIDPrimaryKey, Base):
    """The step between a correct password and a platform session. Only the token's hash is stored;
    it is single-use, short-lived and allows a few attempts."""

    __tablename__ = "platform_mfa_challenges"
    __table_args__ = (
        CheckConstraint(f"kind IN {PLATFORM_MFA_CHALLENGE_KINDS}", name="kind"),
        UniqueConstraint("token_hash"),
    )

    membership_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("platform_memberships.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    token_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ENCRYPTION_KEY_STATUSES = ("active", "decrypt_only", "retired")
ROTATION_KINDS = ("rotate", "rollback")
ROTATION_STATUSES = ("running", "completed", "completed_with_failures", "cancelled", "failed")
ROTATION_OPEN = ("running",)


class EncryptionKey(Base):
    """A key id the deployment has used, with a fingerprint of its material (an HMAC, never the
    key). ``status`` mirrors the configuration (active / decrypt_only) until the key is retired."""

    __tablename__ = "encryption_keys"
    __table_args__ = (CheckConstraint(f"status IN {ENCRYPTION_KEY_STATUSES}", name="status"),)

    key_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    algorithm: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(15))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class EncryptionRotationRun(UUIDPrimaryKey, Base):
    """Re-encryption of every stored value under ``target_key_id``. Processed in batches by the
    worker; ``cursor`` (last row id per location) and the totals are committed with each batch, so
    an interrupted run resumes where it stopped. At most one run is open at a time."""

    __tablename__ = "encryption_rotation_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {ROTATION_STATUSES}", name="status"),
        CheckConstraint(f"kind IN {ROTATION_KINDS}", name="kind"),
        Index(
            "uq_encryption_rotation_runs_open",
            text("(true)"),
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(10), default="rotate", server_default="rotate")
    target_key_id: Mapped[str] = mapped_column(String(32), ForeignKey("encryption_keys.key_id"))
    status: Mapped[str] = mapped_column(String(25), default="running", server_default="running", index=True)
    rollback_of: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("encryption_rotation_runs.id"))
    reason: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    cursor: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    current_location: Mapped[str | None] = mapped_column(String(80))
    scanned: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    reencrypted: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    already_current: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    conflicts: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    failed: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EncryptionRotationFailure(Base):
    """A value a run could not re-encrypt (left unchanged). Location and row only, never the value."""

    __tablename__ = "encryption_rotation_failures"
    __table_args__ = (UniqueConstraint("run_id", "location", "row_ref"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("encryption_rotation_runs.id", ondelete="CASCADE"), index=True
    )
    location: Mapped[str] = mapped_column(String(80))
    row_ref: Mapped[str] = mapped_column(String(120))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    key_id: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
