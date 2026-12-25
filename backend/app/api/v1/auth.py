from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Header, Request, Response, status

from app.api.deps import DB, Principal
from app.core.config import get_settings
from app.core.errors import AuthenticationError, RateLimitedError
from app.core.redis import incr_window
from app.db import rls
from app.integrations.email import deliver
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    HostInfo,
    LoginRequest,
    MeOut,
    MessageResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    TokenResponse,
    VerifyEmailRequest,
)
from app.schemas.mfa import MfaRequiredResponse
from app.schemas.registration import RegisterCompanyRequest, RegisterCompanyResponse
from app.schemas.user import AcceptInvitation, InvitationInfo, InvitationLookup
from app.services import auth_service, invitation_service, mfa_service, registration_service
from app.tenancy.resolver import AnyHost, TenantHost

router = APIRouter(prefix="/auth", tags=["auth"])

settings = get_settings()
COOKIE_PATH = "/api/v1/auth"

GENERIC_RESET_MESSAGE = "If an account exists for that address, we have sent a link to reset the password."
GENERIC_VERIFY_MESSAGE = "If that address needs verifying, we have sent a new verification link."


def _set_refresh_cookie(response: Response, token: str, max_age: int) -> None:
    # Host-only (no Domain attribute): a session on acme.example.com is never sent to
    # another tenant's subdomain.
    response.set_cookie(
        settings.refresh_cookie_name,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )


def _require_csrf_header(value: str | None) -> None:
    # Cookie-authenticated endpoints require a custom header, which a cross-site
    # form post cannot send and a cross-origin fetch cannot send without CORS approval.
    if value != "XMLHttpRequest":
        raise AuthenticationError("Missing X-Requested-With header")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


RefreshCookie = Annotated[str | None, Cookie(alias=settings.refresh_cookie_name)]
CsrfHeader = Annotated[str | None, Header(alias="X-Requested-With")]


@router.get("/host", response_model=HostInfo)
def host_info(host: AnyHost, db: DB) -> HostInfo:
    """What this hostname is: the public apex, the platform console, or a company, and which
    sign-in methods the company offers. Public."""
    from app.services import company_service, otp_service, sso_service

    sso, sso_name, otp, logo = False, None, False, None
    if host.tenant_id is not None and host.tenant_status == "active":
        sso, sso_name = sso_service.login_option(db, host.tenant_id)
        otp = otp_service.login_available(db, host.tenant_id)
        logo = company_service.public_logo_url(db, host.tenant_id)
    return HostInfo(
        kind=host.kind.value,
        hostname=host.hostname,
        tenant_name=host.tenant_name,
        tenant_status=host.tenant_status,
        tenant_logo_url=logo,
        sso=sso,
        sso_name=sso_name,
        otp=otp,
    )


@router.post("/register-company", response_model=RegisterCompanyResponse, status_code=status.HTTP_201_CREATED)
def register_company(
    body: RegisterCompanyRequest, request: Request, db: DB, background: BackgroundTasks
) -> RegisterCompanyResponse:
    # Creates a new company (rows of a tenant that does not exist yet): system scope.
    rls.set_system(db, "company registration")
    result, message = registration_service.register_company(db, body, ip=_ip(request))
    if message:
        background.add_task(deliver, message)
    return result


def sign_in_result(
    result: "auth_service.IssuedTokens | mfa_service.MfaPending", response: Response
) -> TokenResponse | MfaRequiredResponse:
    """A finished sign-in sets the refresh cookie; one waiting for a second factor (Phase 19)
    returns only the short-lived challenge."""
    if isinstance(result, mfa_service.MfaPending):
        return MfaRequiredResponse(
            kind=result.kind,
            challenge_token=result.challenge_token,
            expires_in=result.expires_in,
        )
    _set_refresh_cookie(response, result.refresh_token, result.refresh_max_age)
    return result.response


@router.post("/login", response_model=TokenResponse | MfaRequiredResponse)
def login(
    body: LoginRequest, request: Request, response: Response, db: DB, host: AnyHost
) -> TokenResponse | MfaRequiredResponse:
    result = auth_service.login(db, host, email=body.email, password=body.password, ip=_ip(request))
    return sign_in_result(result, response)


@router.post("/invitation/lookup", response_model=InvitationInfo)
def invitation_lookup(body: InvitationLookup, request: Request, db: DB, host: TenantHost) -> InvitationInfo:
    """What a pending invitation is for, shown before accepting. Public, on the company host.
    The token travels in the body, never in a URL that could be logged."""
    _rate_limit_invitation_ip(_ip(request))
    return invitation_service.lookup(db, host, body.token)


@router.post("/invitation/accept", response_model=TokenResponse)
def invitation_accept(
    body: AcceptInvitation, request: Request, response: Response, db: DB, host: TenantHost
) -> TokenResponse:
    """Accept an invitation: choose a password (new account) or confirm the existing
    account's password, then sign in."""
    _rate_limit_invitation_ip(_ip(request))
    tokens = invitation_service.accept(db, host, body, ip=_ip(request))
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return tokens.response


def _rate_limit_invitation_ip(ip: str | None) -> None:
    # Tokens are 256-bit, so guessing is futile; this only bounds request volume.
    count, _ = incr_window(f"rl:invitation:ip:{ip or 'unknown'}", 3600)
    if count > 300:
        raise RateLimitedError("Too many requests. Try again later.", retry_after=3600)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    response: Response, db: DB, host: AnyHost, refresh_token: RefreshCookie = None, x_requested_with: CsrfHeader = None
) -> TokenResponse:
    _require_csrf_header(x_requested_with)
    tokens = auth_service.refresh(db, host, refresh_token)
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_max_age)
    return tokens.response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response, db: DB, refresh_token: RefreshCookie = None, x_requested_with: CsrfHeader = None
) -> Response:
    _require_csrf_header(x_requested_with)
    # The cookie identifies one session (by hash) on any host: revoke exactly that token.
    rls.set_system(db, "logout")
    auth_service.logout(db, refresh_token)
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(settings.refresh_cookie_name, path=COOKIE_PATH)
    return response


@router.get("/me", response_model=MeOut)
def me(principal: Principal, db: DB) -> MeOut:
    return auth_service.me(db, principal)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordRequest, principal: Principal, db: DB, response: Response, background: BackgroundTasks
) -> Response:
    message = auth_service.change_password(
        db, principal, current_password=body.current_password, new_password=body.new_password
    )
    background.add_task(deliver, message)
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(settings.refresh_cookie_name, path=COOKIE_PATH)
    return response


@router.post("/forgot-password", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def forgot_password(
    body: ForgotPasswordRequest, request: Request, db: DB, host: AnyHost, background: BackgroundTasks
) -> MessageResponse:
    message = auth_service.request_password_reset(db, host, email=body.email, ip=_ip(request))
    if message:
        background.add_task(deliver, message)
    return MessageResponse(message=GENERIC_RESET_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(
    body: ResetPasswordRequest, request: Request, db: DB, _host: AnyHost, background: BackgroundTasks
) -> MessageResponse:
    message = auth_service.reset_password(db, token=body.token, new_password=body.new_password, ip=_ip(request))
    background.add_task(deliver, message)
    return MessageResponse(message="Your password has been reset. You can now sign in.")


@router.post("/verify-email", response_model=MessageResponse)
def verify_email(body: VerifyEmailRequest, request: Request, db: DB, _host: AnyHost) -> MessageResponse:
    auth_service.verify_email(db, token=body.token, ip=_ip(request))
    return MessageResponse(message="Your e-mail address is verified. You can now sign in.")


@router.post("/resend-verification", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def resend_verification(
    body: ResendVerificationRequest, request: Request, db: DB, host: AnyHost, background: BackgroundTasks
) -> MessageResponse:
    message = auth_service.resend_verification(db, host, email=body.email, ip=_ip(request))
    if message:
        background.add_task(deliver, message)
    return MessageResponse(message=GENERIC_VERIFY_MESSAGE)
