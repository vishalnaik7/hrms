"""Phase 20, batch 1: encryption key rotation (platform console). Key ids, fingerprints (a short
prefix of an HMAC) and counts only: no key material and no stored values ever appear here."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class EncryptionReasonIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


class EncryptionKeyOut(BaseModel):
    key_id: str
    fingerprint: str
    algorithm: str
    status: str
    configured: bool
    values: int
    first_seen_at: datetime | None
    activated_at: datetime | None
    retired_at: datetime | None


class EncryptionLocationOut(BaseModel):
    location: str
    by_key: dict[str, int]


class RotationRunOut(BaseModel):
    id: uuid.UUID
    kind: str
    target_key_id: str
    status: str
    rollback_of: uuid.UUID | None
    reason: str
    current_location: str | None
    locations_done: int
    locations_total: int
    scanned: int
    reencrypted: int
    already_current: int
    conflicts: int
    failed: int
    error: str | None
    created_at: datetime | None
    heartbeat_at: datetime | None
    finished_at: datetime | None


class RotationFailureOut(BaseModel):
    location: str
    row_ref: str
    tenant_id: uuid.UUID | None
    key_id: str | None
    reason: str
    created_at: datetime | None


class RotationRunDetailOut(RotationRunOut):
    failures: list[RotationFailureOut]


class EncryptionOverviewOut(BaseModel):
    active_key_id: str
    provider: str
    problems: list[str]
    keys: list[EncryptionKeyOut]
    unrecognised_values: int
    missing_files: int
    locations: list[EncryptionLocationOut]
    runs: list[RotationRunOut]
