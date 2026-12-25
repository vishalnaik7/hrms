"""Phase 19: two-step verification (TOTP)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.auth import TokenResponse


class MfaRequiredResponse(BaseModel):
    """Sign-in succeeded on the first factor; a second factor is needed before a session."""

    mfa_required: Literal[True] = True
    kind: Literal["verify", "setup"]
    challenge_token: str
    expires_in: int


class MfaChallengeIn(BaseModel):
    challenge_token: str = Field(min_length=10, max_length=200)


class MfaVerifyIn(MfaChallengeIn):
    code: str = Field(min_length=6, max_length=20)


class MfaCodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class MfaReauthIn(MfaCodeIn):
    password: str = Field(min_length=1, max_length=200)


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str
    qr_svg: str


class MfaEnabledOut(BaseModel):
    """Recovery codes are shown exactly once."""

    recovery_codes: list[str]
    session: TokenResponse


class MfaRecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


class MfaStatusOut(BaseModel):
    enabled: bool
    enabled_at: datetime | None
    recovery_codes_remaining: int
    policy: str
    required: bool
    setup_pending: bool


class MfaMemberOut(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: str
    role: str
    privileged: bool
    required: bool
    enabled: bool
    enabled_at: datetime | None


class MfaAdminOut(BaseModel):
    policy: str
    members: int
    enrolled: int
    required_not_enrolled: int
    users: list[MfaMemberOut]


class MfaPolicyIn(BaseModel):
    policy: Literal["optional", "privileged", "all"]


class MfaResetIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


# --- Phase 20: platform console ------------------------------------------------------------------


class PlatformMfaStatusOut(BaseModel):
    enabled: bool
    enabled_at: datetime | None
    recovery_codes_remaining: int
    required: bool
    last_verified_at: datetime | None
    replacement_pending: bool


class PlatformMfaMemberOut(BaseModel):
    membership_id: uuid.UUID
    email: str
    full_name: str
    active: bool
    enabled: bool
    enabled_at: datetime | None
    recovery_codes_remaining: int
    is_you: bool


class PlatformMfaResetIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)
