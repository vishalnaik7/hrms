"""Single sign-on (OIDC, SAML) and mobile OTP (Strength plan: ``strength.sso``, ``strength.mobile_otp``).

Public sign-in endpoints live under ``/auth`` on the company's address; configuration under
``/company/security`` (``security:manage``); a user's own phone and SSO link under
``/me/sign-in``. Password sign-in is unchanged and always available.
"""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, Query, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.deps import DB, Auth
from app.api.v1.auth import _ip, _set_refresh_cookie, sign_in_result
from app.schemas.auth import TokenResponse
from app.schemas.mfa import MfaRequiredResponse
from app.schemas.sso import (
    LoginMethods,
    OtpChallengeOut,
    OtpSettingsIn,
    OtpSettingsOut,
    OtpVerifyIn,
    PhoneIn,
    PhoneStatus,
    SsoConfigOut,
    SsoConfigWrite,
    SsoStartOut,
    SsoStatusIn,
)
from app.services import otp_service, sso_service
from app.tenancy.resolver import TenantHost

public = APIRouter(prefix="/auth", tags=["auth"])
company = APIRouter(prefix="/company/security", tags=["sign-in security"])
me = APIRouter(prefix="/me/sign-in", tags=["sign-in security"])


# --- Public (company address) -----------------------------------------------------------


@public.get("/login-methods", response_model=LoginMethods)
def login_methods(db: DB, host: TenantHost) -> LoginMethods:
    """Which sign-in methods this company offers. Reveals nothing about accounts."""
    sso, name = sso_service.login_option(db, host.tenant_id) if host.tenant_id else (False, None)
    otp = otp_service.login_available(db, host.tenant_id) if host.tenant_id else False
    return LoginMethods(sso=sso, sso_name=name, otp=otp)


@public.post("/sso/oidc/start", response_model=SsoStartOut)
def sso_start(db: DB, host: TenantHost) -> SsoStartOut:
    return sso_service.start(db, host, "login", None)


@public.get("/sso/oidc/callback", include_in_schema=False)
def sso_callback(
    request: Request,
    db: DB,
    host: TenantHost,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=256)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> Response:
    """The identity provider redirects the browser here. Always answers with a redirect into
    the app; failures carry only a short reason code."""
    targets = {"login": "/login?sso_error=", "test": "/settings/security?sso_test=", "link": "/account?sso="}
    try:
        result = sso_service.callback(db, host, code=code, state=state, error=error, ip=_ip(request))
    except sso_service.SsoFailure as failure:
        return RedirectResponse(targets[failure.mode] + quote(failure.code), status_code=status.HTTP_303_SEE_OTHER)
    if result.mode == "login" and result.tokens:
        response = RedirectResponse("/sso/complete", status_code=status.HTTP_303_SEE_OTHER)
        # The page then calls /auth/refresh (same origin) to obtain an access token.
        _set_refresh_cookie(response, result.tokens.refresh_token, result.tokens.refresh_max_age)
        return response
    return RedirectResponse(
        targets[result.mode] + ("ok" if result.mode == "test" else "linked"), status_code=status.HTTP_303_SEE_OTHER
    )


# SAML (Phase 9). Metadata for the IdP administrator; the IdP posts signed responses to the ACS.

SSO_TARGETS = {"login": "/login?sso_error=", "test": "/settings/security?sso_test=", "link": "/account?sso="}
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@public.get("/sso/saml/metadata", include_in_schema=False)
def saml_metadata(host: TenantHost) -> Response:
    return Response(
        sso_service.saml_metadata(host),
        media_type="application/samlmetadata+xml",
        headers={"Cache-Control": "no-store"},
    )


@public.post("/sso/saml/acs", include_in_schema=False)
def saml_acs(
    request: Request,
    db: DB,
    host: TenantHost,
    saml_response: Annotated[str | None, Form(alias="SAMLResponse", max_length=200_000)] = None,
    relay_state: Annotated[str | None, Form(alias="RelayState", max_length=256)] = None,
) -> Response:
    """The IdP posts here (cross-site). Failures and test/link results redirect into the app. A
    sign-in answers with a page that moves the browser to ``/sso/saml/finish`` on this address,
    where the session cookie is set in a same-site request."""
    try:
        result = sso_service.saml_acs(db, host, saml_response=saml_response, relay_state=relay_state, ip=_ip(request))
    except sso_service.SsoFailure as failure:
        return RedirectResponse(SSO_TARGETS[failure.mode] + quote(failure.code), status_code=status.HTTP_303_SEE_OTHER)
    if result.mode == "login" and result.handoff:
        target = f"/api/v1/auth/sso/saml/finish?handoff={quote(result.handoff)}"
        page = (
            "<!doctype html><meta charset=utf-8><title>Signing in</title>"
            f'<meta http-equiv="refresh" content="0;url={target}">'
            f'<p>Signing you in… <a href="{target}">Continue</a></p>'
        )
        return HTMLResponse(
            page, headers={**NO_STORE, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"}
        )
    return RedirectResponse(
        SSO_TARGETS[result.mode] + ("ok" if result.mode == "test" else "linked"), status_code=status.HTTP_303_SEE_OTHER
    )


@public.get("/sso/saml/finish", include_in_schema=False)
def saml_finish(
    request: Request, db: DB, host: TenantHost, handoff: Annotated[str | None, Query(max_length=128)] = None
) -> Response:
    try:
        result = sso_service.saml_finish(db, host, handoff, _ip(request))
    except sso_service.SsoFailure as failure:
        return RedirectResponse(SSO_TARGETS["login"] + quote(failure.code), status_code=status.HTTP_303_SEE_OTHER)
    response = RedirectResponse("/sso/complete", status_code=status.HTTP_303_SEE_OTHER, headers=NO_STORE)
    assert result.tokens is not None
    _set_refresh_cookie(response, result.tokens.refresh_token, result.tokens.refresh_max_age)
    return response


@public.post("/otp/request", response_model=OtpChallengeOut, status_code=status.HTTP_202_ACCEPTED)
def otp_request(body: PhoneIn, request: Request, db: DB, host: TenantHost) -> OtpChallengeOut:
    """Send a sign-in code. The answer is the same whether or not the number is known."""
    return otp_service.request_login_code(db, host, body.phone, _ip(request))


@public.post("/otp/verify", response_model=TokenResponse | MfaRequiredResponse)
def otp_verify(
    body: OtpVerifyIn, request: Request, response: Response, db: DB, host: TenantHost
) -> TokenResponse | MfaRequiredResponse:
    result = otp_service.verify_login(db, host, body.challenge_id, body.code, _ip(request))
    return sign_in_result(result, response)


# --- Company configuration --------------------------------------------------------------


@company.get("/sso", response_model=SsoConfigOut)
def get_sso(db: DB, ctx: Auth, host: TenantHost):
    return sso_service.config_out(db, ctx, host.hostname)


@company.put("/sso", response_model=SsoConfigOut)
def save_sso(body: SsoConfigWrite, db: DB, ctx: Auth, host: TenantHost):
    return sso_service.save_config(db, ctx, body, host.hostname)


@company.put("/sso/status", response_model=SsoConfigOut)
def sso_status(body: SsoStatusIn, db: DB, ctx: Auth, host: TenantHost):
    return sso_service.set_status(db, ctx, body.status, host.hostname)


@company.post("/sso/test", response_model=SsoStartOut)
def sso_test(db: DB, ctx: Auth, host: TenantHost):
    """Start a test sign-in (no session is created); a success allows turning SSO on."""
    return sso_service.start(db, host, "test", ctx)


@company.get("/otp", response_model=OtpSettingsOut)
def get_otp(db: DB, ctx: Auth):
    return otp_service.settings_out(db, ctx)


@company.put("/otp", response_model=OtpSettingsOut)
def save_otp(body: OtpSettingsIn, db: DB, ctx: Auth):
    return otp_service.update_settings(db, ctx, body.otp_login_enabled)


# --- The signed-in user -----------------------------------------------------------------


@me.get("/phone", response_model=PhoneStatus)
def phone(db: DB, ctx: Auth):
    return otp_service.phone_status(db, ctx)


@me.post("/phone/code", response_model=OtpChallengeOut, status_code=status.HTTP_202_ACCEPTED)
def phone_code(body: PhoneIn, request: Request, db: DB, ctx: Auth):
    return otp_service.request_phone_code(db, ctx, body.phone, _ip(request))


@me.post("/phone/verify", response_model=PhoneStatus)
def phone_verify(body: OtpVerifyIn, db: DB, ctx: Auth):
    return otp_service.verify_phone(db, ctx, body.challenge_id, body.code)


@me.delete("/phone", response_model=PhoneStatus)
def phone_remove(db: DB, ctx: Auth):
    return otp_service.remove_phone(db, ctx)


@me.get("/sso", response_model=dict)
def my_sso(db: DB, ctx: Auth, host: TenantHost):
    available, name = sso_service.login_option(db, ctx.tenant_id)
    return {"available": available, "name": name, "linked": sso_service.my_link(db, ctx)}


@me.post("/sso/link", response_model=SsoStartOut)
def sso_link(db: DB, ctx: Auth, host: TenantHost):
    return sso_service.start(db, host, "link", ctx)


@me.delete("/sso", status_code=status.HTTP_204_NO_CONTENT)
def sso_unlink(db: DB, ctx: Auth):
    sso_service.unlink(db, ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
