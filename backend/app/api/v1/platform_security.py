"""Phase 20: platform-console security.

* ``/platform/me/mfa``: a platform member's own second factor: status, step-up for sensitive
  actions, new recovery codes, moving to a new authenticator. (Enrolment happens at sign-in, where
  it is mandatory; there is no way to turn it off.)
* ``/platform/security/mfa``: platform administrators' enrolment and resets
  (``platform:security:manage``; a reset needs a recent second factor and a reason).
* ``/platform/security/encryption``: encryption keys (ids, fingerprints, usage), integrity checks,
  rotation runs, rollback and key retirement (``platform:security:manage``; changes need a recent
  second factor and a reason).
"""

import uuid

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import DB, PlatformAuth, PlatformContext, require_platform, require_platform_step_up
from app.api.v1.auth import _set_refresh_cookie
from app.core.permissions import Perm
from app.schemas.auth import TokenResponse
from app.schemas.encryption import EncryptionOverviewOut, EncryptionReasonIn, RotationRunDetailOut, RotationRunOut
from app.schemas.mfa import (
    MfaCodeIn,
    MfaReauthIn,
    MfaRecoveryCodesOut,
    MfaSetupOut,
    PlatformMfaMemberOut,
    PlatformMfaResetIn,
    PlatformMfaStatusOut,
)
from app.services import encryption_rotation_service, platform_mfa_service

me = APIRouter(prefix="/platform/me/mfa", tags=["platform security"])
admin = APIRouter(prefix="/platform/security/mfa", tags=["platform security"])
encryption = APIRouter(prefix="/platform/security/encryption", tags=["platform security"])

SecurityRead = Depends(require_platform(Perm.PLATFORM_SECURITY_MANAGE))
SecurityChange = Depends(require_platform_step_up(Perm.PLATFORM_SECURITY_MANAGE))


@me.get("", response_model=PlatformMfaStatusOut)
def my_status(db: DB, ctx: PlatformAuth):
    return platform_mfa_service.status(db, ctx)


@me.post("/step-up", response_model=TokenResponse)
def step_up(body: MfaCodeIn, response: Response, db: DB, ctx: PlatformAuth) -> TokenResponse:
    tokens = platform_mfa_service.step_up(db, ctx, body.code)
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return tokens.response


@me.post("/recovery-codes", response_model=MfaRecoveryCodesOut)
def my_recovery_codes(body: MfaReauthIn, db: DB, ctx: PlatformAuth):
    return MfaRecoveryCodesOut(
        recovery_codes=platform_mfa_service.regenerate_codes(db, ctx, password=body.password, code=body.code)
    )


@me.post("/replace", response_model=MfaSetupOut)
def replace_start(body: MfaReauthIn, db: DB, ctx: PlatformAuth):
    d = platform_mfa_service.replace_start(db, ctx, password=body.password, code=body.code)
    return MfaSetupOut(secret=d.secret, otpauth_uri=d.otpauth_uri, qr_svg=d.qr_svg)


@me.post("/replace/confirm", response_model=MfaRecoveryCodesOut)
def replace_confirm(body: MfaCodeIn, db: DB, ctx: PlatformAuth):
    return MfaRecoveryCodesOut(recovery_codes=platform_mfa_service.replace_confirm(db, ctx, code=body.code))


@admin.get("", response_model=list[PlatformMfaMemberOut])
def overview(db: DB, ctx: PlatformContext = Depends(require_platform(Perm.PLATFORM_SECURITY_MANAGE))):
    return platform_mfa_service.overview(db, ctx)


@admin.post("/{membership_id}/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset(
    membership_id: uuid.UUID,
    body: PlatformMfaResetIn,
    db: DB,
    ctx: PlatformContext = Depends(require_platform_step_up(Perm.PLATFORM_SECURITY_MANAGE)),
) -> None:
    platform_mfa_service.admin_reset(db, ctx, membership_id, body.reason)


@encryption.get("", response_model=EncryptionOverviewOut)
def encryption_overview(db: DB, ctx: PlatformContext = SecurityRead):
    return encryption_rotation_service.overview(db, ctx)


@encryption.post("/verify", response_model=dict[str, dict[str, int]])
def encryption_verify(db: DB, ctx: PlatformContext = SecurityRead):
    """Decrypt every stored value in memory and count failures per location (no values returned)."""
    return encryption_rotation_service.verify(db, ctx)


@encryption.post("/rotations", response_model=RotationRunOut, status_code=status.HTTP_201_CREATED)
def start_rotation(body: EncryptionReasonIn, db: DB, ctx: PlatformContext = SecurityChange):
    return encryption_rotation_service.run_out(encryption_rotation_service.start(db, ctx, body.reason))


@encryption.get("/rotations/{run_id}", response_model=RotationRunDetailOut)
def rotation_detail(run_id: uuid.UUID, db: DB, ctx: PlatformContext = SecurityRead):
    return encryption_rotation_service.run_detail(db, ctx, run_id)


@encryption.post("/rotations/{run_id}/cancel", response_model=RotationRunOut)
def cancel_rotation(run_id: uuid.UUID, db: DB, ctx: PlatformContext = SecurityChange):
    return encryption_rotation_service.run_out(encryption_rotation_service.cancel(db, ctx, run_id))


@encryption.post("/rotations/{run_id}/rollback", response_model=RotationRunOut, status_code=status.HTTP_201_CREATED)
def rollback_rotation(run_id: uuid.UUID, body: EncryptionReasonIn, db: DB, ctx: PlatformContext = SecurityChange):
    return encryption_rotation_service.run_out(encryption_rotation_service.rollback(db, ctx, run_id, body.reason))


@encryption.post("/keys/{key_id}/retire", status_code=status.HTTP_204_NO_CONTENT)
def retire_key(key_id: str, body: EncryptionReasonIn, db: DB, ctx: PlatformContext = SecurityChange) -> None:
    encryption_rotation_service.retire(db, ctx, key_id, body.reason)
