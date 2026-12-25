"""Request dependencies: database session, authentication and authorisation.

Every protected endpoint depends on ``require(...)`` (tenant APIs) or
``require_platform(...)`` (platform console). Both deny by default: the caller must
hold every listed permission, read from the database on this request.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import AuthContext, PlatformContext
from app.core.errors import (
    AuthenticationError,
    EntitlementDeniedError,
    PermissionDeniedError,
    StepUpRequiredError,
    UnknownTenantError,
)
from app.core.logging import request_id_var
from app.core.permissions import Perm
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import PlatformMembership, RefreshToken, TenantMembership, User
from app.services import audit_service
from app.tenancy.hostnames import HostKind
from app.tenancy.resolver import AnyHost, PlatformHost, ResolvedHost, TenantHost, get_tenant_host

log = logging.getLogger(__name__)

DB = Annotated[Session, Depends(get_db)]

_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def _claims(credentials: HTTPAuthorizationCredentials | None) -> tuple[dict, uuid.UUID, uuid.UUID]:
    if credentials is None:
        raise AuthenticationError("Authentication required")
    try:
        claims = decode_access_token(credentials.credentials)
        return claims, uuid.UUID(claims["sub"]), uuid.UUID(claims["mid"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise AuthenticationError("Invalid or expired token") from None


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_auth(request: Request, db: DB, host: TenantHost, credentials: Credentials) -> AuthContext:
    tenant_id = host.tenant_id
    if tenant_id is None:  # TenantHost guarantees a tenant; this narrows the type.
        raise UnknownTenantError("This endpoint is only available on a company address")
    claims, user_id, membership_id = _claims(credentials)
    if claims["scp"] != "tenant" or claims.get("tid") != str(host.tenant_id):
        # A token minted for another tenant (or the platform console) presented here.
        log.warning("cross-tenant token rejected", extra={"host_tenant": str(host.tenant_id)})
        audit_service.record(
            db,
            action="auth.cross_tenant_rejected",
            resource_type="tenant",
            resource_id=host.tenant_id,
            tenant_id=host.tenant_id,
            actor_user_id=user_id,
            ip_address=_client_ip(request),
        )
        db.commit()
        raise AuthenticationError("Invalid or expired token")

    row = db.execute(
        select(TenantMembership, User)
        .join(User, User.id == TenantMembership.user_id)
        .where(
            TenantMembership.id == membership_id,
            TenantMembership.user_id == user_id,
            TenantMembership.tenant_id == host.tenant_id,
        )
    ).first()
    if row is None:
        raise AuthenticationError("Invalid or expired token")
    membership, user = row
    # Re-checked on every request, so deactivation takes effect before the token expires.
    # (Tenant status is checked by the TenantHost dependency.)
    if not membership.is_active or not user.is_active:
        raise AuthenticationError("Account is disabled")

    return AuthContext(
        user_id=user.id,
        email=user.email,
        role=membership.role,
        permissions=frozenset(p.code for p in membership.role_ref.permissions),
        ip_address=_client_ip(request),
        request_id=request_id_var.get(),
        tenant_id=tenant_id,
        membership_id=membership.id,
        employee_id=membership.employee_id,
    )


def get_platform_auth(request: Request, db: DB, _host: PlatformHost, credentials: Credentials) -> PlatformContext:
    claims, user_id, membership_id = _claims(credentials)
    if claims["scp"] != "platform":
        raise AuthenticationError("Invalid or expired token")
    row = db.execute(
        select(PlatformMembership, User)
        .join(User, User.id == PlatformMembership.user_id)
        .where(PlatformMembership.id == membership_id, PlatformMembership.user_id == user_id)
    ).first()
    if row is None:
        raise AuthenticationError("Invalid or expired token")
    membership, user = row
    if not membership.is_active or not user.is_active:
        raise AuthenticationError("Account is disabled")
    # Phase 20: a platform token must come from a session that passed the second factor, the
    # session must still be live (revocation applies at once, not when the token expires) and the
    # member's MFA must still be in place (an MFA reset ends access immediately).
    mfa_epoch, sid = claims.get("mfa"), claims.get("sid")
    if not isinstance(mfa_epoch, int) or not isinstance(sid, str) or membership.mfa_enabled_at is None:
        raise AuthenticationError("Two-step verification is required. Sign in again.")
    try:
        session_id = uuid.UUID(sid)
    except ValueError:
        raise AuthenticationError("Invalid or expired token") from None
    live = db.scalar(
        select(RefreshToken.id)
        .where(
            RefreshToken.family_id == session_id,
            RefreshToken.user_id == user.id,
            RefreshToken.tenant_id.is_(None),
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > datetime.now(UTC),
        )
        .limit(1)
    )
    if live is None:
        raise AuthenticationError("Session expired")
    return PlatformContext(
        user_id=user.id,
        email=user.email,
        role=membership.role,
        permissions=frozenset(p.code for p in membership.role_ref.permissions),
        ip_address=_client_ip(request),
        request_id=request_id_var.get(),
        membership_id=membership.id,
        mfa_at=datetime.fromtimestamp(mfa_epoch, UTC),
        session_id=session_id,
    )


Auth = Annotated[AuthContext, Depends(get_auth)]
PlatformAuth = Annotated[PlatformContext, Depends(get_platform_auth)]


def get_principal(request: Request, db: DB, host: AnyHost, credentials: Credentials) -> AuthContext | PlatformContext:
    """The signed-in user on either a tenant host or the platform console (e.g. /auth/me)."""
    if host.kind == HostKind.PLATFORM:
        return get_platform_auth(request, db, host, credentials)
    if host.kind == HostKind.APEX:
        raise AuthenticationError("Authentication required")
    return get_auth(request, db, get_tenant_host(host), credentials)


Principal = Annotated[AuthContext | PlatformContext, Depends(get_principal)]


def require(*perms: Perm) -> Callable[[AuthContext], AuthContext]:
    """Dependency for tenant APIs: the caller must hold every listed permission."""

    def dependency(ctx: Auth) -> AuthContext:
        if not perms or not ctx.has(*perms):
            raise PermissionDeniedError("You do not have permission to perform this action")
        return ctx

    return dependency


def require_any(*perms: Perm) -> Callable[[AuthContext], AuthContext]:
    """Dependency for tenant APIs: the caller must hold at least one of the listed permissions."""

    def dependency(ctx: Auth) -> AuthContext:
        if not ctx.has_any(*perms):
            raise PermissionDeniedError("You do not have permission to perform this action")
        return ctx

    return dependency


def require_platform(*perms: Perm) -> Callable[[PlatformContext], PlatformContext]:
    """Dependency for platform-console APIs: the caller must hold every listed permission."""

    def dependency(ctx: PlatformAuth) -> PlatformContext:
        if not perms or not ctx.has(*perms):
            raise PermissionDeniedError("You do not have permission to perform this action")
        return ctx

    return dependency


# Phase 20: how recent the second factor must be for a sensitive platform action.
PLATFORM_STEP_UP_WINDOW = timedelta(minutes=10)


def require_platform_step_up(*perms: Perm) -> Callable[[PlatformContext], PlatformContext]:
    """Like ``require_platform``, and the second factor must have been verified in the last
    ``PLATFORM_STEP_UP_WINDOW`` (step-up). Used for actions that change companies' access, move
    money, or change platform security."""

    def dependency(ctx: PlatformAuth) -> PlatformContext:
        if not perms or not ctx.has(*perms):
            raise PermissionDeniedError("You do not have permission to perform this action")
        if ctx.mfa_at is None or datetime.now(UTC) - ctx.mfa_at > PLATFORM_STEP_UP_WINDOW:
            raise StepUpRequiredError("Enter a code from your authenticator app to confirm this action.")
        return ctx

    return dependency


__all__ = [
    "DB",
    "Auth",
    "AuthContext",
    "PlatformAuth",
    "PlatformContext",
    "Principal",
    "ResolvedHost",
    "require",
    "require_any",
    "require_platform",
    "require_platform_step_up",
]


def require_feature(feature_key: str, *, write: bool = False) -> Callable[..., AuthContext]:
    """Dependency for tenant APIs: the company's subscription must grant ``feature_key``.

    ``write=True`` for endpoints that change data: subscriptions in read-only states
    (grace period, cancelled, expired) may still read but not write. Combine with
    ``require(...)`` for the user's own permissions.
    """
    from app.billing import entitlements

    def dependency(ctx: Auth, db: DB) -> AuthContext:
        decision = entitlements.check_entitlement(db, ctx.tenant_id, feature_key, write=write)
        if not decision.allowed:
            raise EntitlementDeniedError(
                decision.message or "Not available on your plan", details=decision.as_details()
            )
        return ctx

    return dependency
