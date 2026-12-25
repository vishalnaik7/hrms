"""Phase 19: two-step verification (TOTP).

* ``/auth/mfa/*``: the sign-in step after a correct password or SMS code (public, company host;
  Phase 20: also the platform console, where it completes a platform challenge).
* ``/me/mfa``: a user's own enrolment, recovery codes and turning it off.
* ``/company/security/mfa``: the company policy and resets (``security:manage``).
"""

import uuid

from fastapi import APIRouter, Request, Response, status

from app.api.deps import DB, Auth
from app.api.v1.auth import _ip, _set_refresh_cookie
from app.schemas.auth import TokenResponse
from app.schemas.mfa import (
    MfaAdminOut,
    MfaChallengeIn,
    MfaCodeIn,
    MfaEnabledOut,
    MfaPolicyIn,
    MfaReauthIn,
    MfaRecoveryCodesOut,
    MfaResetIn,
    MfaSetupOut,
    MfaStatusOut,
    MfaVerifyIn,
)
from app.services import mfa_service, platform_mfa_service
from app.tenancy.hostnames import HostKind
from app.tenancy.resolver import AnyHost, TenantHost, get_tenant_host

public = APIRouter(prefix="/auth/mfa", tags=["two-step verification"])
me = APIRouter(prefix="/me/mfa", tags=["two-step verification"])
company = APIRouter(prefix="/company/security/mfa", tags=["two-step verification"])


# Phase 20: the same sign-in step serves the platform console. On the platform host the challenge
# is a platform one (platform_mfa_service); company challenges are never accepted there, and
# platform challenges are never accepted on a company host.


@public.post("/verify", response_model=TokenResponse)
def verify(body: MfaVerifyIn, request: Request, response: Response, db: DB, host: AnyHost) -> TokenResponse:
    if host.kind == HostKind.PLATFORM:
        tokens = platform_mfa_service.verify_login(
            db, challenge_token=body.challenge_token, code=body.code, ip=_ip(request)
        )
    else:
        tokens = mfa_service.verify_login(
            db, get_tenant_host(host), challenge_token=body.challenge_token, code=body.code, ip=_ip(request)
        )
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return tokens.response


@public.post("/setup", response_model=MfaSetupOut)
def login_setup(body: MfaChallengeIn, request: Request, db: DB, host: AnyHost):
    if host.kind == HostKind.PLATFORM:
        d = platform_mfa_service.login_setup_start(db, challenge_token=body.challenge_token, ip=_ip(request))
    else:
        d = mfa_service.login_setup_start(
            db, get_tenant_host(host), challenge_token=body.challenge_token, ip=_ip(request)
        )
    return MfaSetupOut(secret=d.secret, otpauth_uri=d.otpauth_uri, qr_svg=d.qr_svg)


@public.post("/setup/confirm", response_model=MfaEnabledOut)
def login_setup_confirm(body: MfaVerifyIn, request: Request, response: Response, db: DB, host: AnyHost):
    if host.kind == HostKind.PLATFORM:
        tokens, codes = platform_mfa_service.login_setup_confirm(
            db, challenge_token=body.challenge_token, code=body.code, ip=_ip(request)
        )
    else:
        tokens, codes = mfa_service.login_setup_confirm(
            db, get_tenant_host(host), challenge_token=body.challenge_token, code=body.code, ip=_ip(request)
        )
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return MfaEnabledOut(recovery_codes=codes, session=tokens.response)


@me.get("", response_model=MfaStatusOut)
def my_status(db: DB, ctx: Auth):
    return mfa_service.status(db, ctx)


@me.post("/setup", response_model=MfaSetupOut)
def my_setup(db: DB, ctx: Auth, host: TenantHost):
    d = mfa_service.setup_start(db, ctx, host)
    return MfaSetupOut(secret=d.secret, otpauth_uri=d.otpauth_uri, qr_svg=d.qr_svg)


@me.post("/enable", response_model=MfaEnabledOut)
def my_enable(body: MfaCodeIn, response: Response, db: DB, ctx: Auth):
    tokens, codes = mfa_service.setup_confirm(db, ctx, body.code)
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return MfaEnabledOut(recovery_codes=codes, session=tokens.response)


@me.post("/disable", response_model=TokenResponse)
def my_disable(body: MfaReauthIn, response: Response, db: DB, ctx: Auth):
    tokens = mfa_service.disable(db, ctx, password=body.password, code=body.code)
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return tokens.response


@me.post("/recovery-codes", response_model=MfaRecoveryCodesOut)
def my_recovery_codes(body: MfaReauthIn, db: DB, ctx: Auth):
    return MfaRecoveryCodesOut(
        recovery_codes=mfa_service.regenerate_codes(db, ctx, password=body.password, code=body.code)
    )


@company.get("", response_model=MfaAdminOut)
def overview(db: DB, ctx: Auth):
    return mfa_service.admin_overview(db, ctx)


@company.put("/policy", response_model=MfaAdminOut)
def set_policy(body: MfaPolicyIn, db: DB, ctx: Auth):
    return mfa_service.set_policy(db, ctx, body.policy)


@company.post("/users/{user_id}/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset(user_id: uuid.UUID, body: MfaResetIn, db: DB, ctx: Auth) -> None:
    mfa_service.admin_reset(db, ctx, user_id, body.reason)
