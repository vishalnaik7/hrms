"""Single sign-on with OpenID Connect (Phase 7) or SAML 2.0 (Phase 9), feature ``strength.sso``.

Flow (authorisation code with PKCE): ``start`` creates a single-use login state (state stored
hashed, nonce, PKCE verifier, 10-minute expiry, bound to the company of the host) and returns
the provider's authorisation URL. ``callback`` consumes the state (a replay finds it used),
exchanges the code, and validates the ID token: signature against the provider's JWKS with an
asymmetric algorithm only, issuer, audience (and ``azp`` when several audiences), expiry,
issued-at and the nonce.

Account rules:
- SSO never creates users or memberships; it signs in existing, active members of *this*
  company only, never to the platform console.
- A person is recognised by the (issuer, subject) pair linked to their account. Linking happens
  while signed in ("link" mode), or — only if the company turned it on — on first sign-in when
  the provider says the e-mail is verified and it matches an existing active member exactly. An
  e-mail domain alone never grants anything.
- Sign-in through SSO is offered only when the configuration is ``active``, which requires a
  successful test sign-in after the last change. Password sign-in keeps working.
- Tokens and the client secret are never logged, stored (except the encrypted secret) or
  returned.

SAML (Phase 9, ``app.integrations.saml``): ``start`` sends the browser to the IdP with an
AuthnRequest whose ID is kept in the single-use login state (RelayState carries the state). The
IdP posts the signed response to our ACS; the response must answer that request (``InResponseTo``),
so IdP-initiated and replayed responses fail. Account rules are the same; SAML has no
"e-mail verified" claim, so linking by e-mail never happens for SAML: people link while signed in.
Because the ACS is a cross-site POST, it does not set the session cookie itself: it leaves a
one-time 60-second handoff code that the browser exchanges on the company's own address.
"""

import base64
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import jwt
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import SSO
from app.core import secrets as secret_store
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.integrations import oidc, safe_http
from app.integrations import saml as saml_adapter
from app.models import (
    MembershipStatus,
    SsoConfig,
    SsoLoginState,
    TenantMembership,
    User,
    UserIdentity,
)
from app.schemas.sso import SsoConfigOut, SsoConfigWrite, SsoStartOut
from app.services import audit_service, auth_service
from app.tenancy.resolver import ResolvedHost

ALLOWED_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
CALLBACK_PATH = "/api/v1/auth/sso/oidc/callback"
LEEWAY_SECONDS = 60
HANDOFF_SECONDS = 60


class SsoFailure(Exception):
    """Ends the callback with a redirect carrying ``code`` (never details or tokens)."""

    def __init__(self, code: str, tenant_id: uuid.UUID | None = None):
        super().__init__(code)
        self.code = code
        self.tenant_id = tenant_id
        self.mode = "login"


@dataclass
class CallbackResult:
    mode: str
    tokens: auth_service.IssuedTokens | None = None
    handoff: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def redirect_uri(hostname: str) -> str:
    return get_settings().public_url(hostname, CALLBACK_PATH)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _check_issuer(issuer: str) -> None:
    """https, public host (local http issuers only with OUTBOUND_ALLOW_PRIVATE_NETWORKS in development)."""
    parsed = urlparse(issuer)
    try:
        if parsed.query or parsed.fragment:
            raise safe_http.UnsafeDestination("The issuer cannot contain a query or fragment.")
        safe_http.check_url(issuer)
    except safe_http.UnsafeDestination as exc:
        raise ValidationFailedError(
            "The issuer must be an https URL",
            details=[{"field": "issuer", "message": f"Use the provider's https issuer URL. {exc.reason}"}],
        ) from None


# --- Configuration ----------------------------------------------------------------------


def _require_manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.SECURITY_MANAGE):
        raise PermissionDeniedError("You cannot manage sign-in settings")


def _config(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> SsoConfig | None:
    stmt = select(SsoConfig).where(SsoConfig.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def config_out(db: Session, ctx: AuthContext, hostname: str) -> SsoConfigOut:
    _require_manage(ctx)
    c = _config(db, ctx.tenant_id)
    linked = db.scalar(select(func.count()).select_from(UserIdentity).where(UserIdentity.tenant_id == ctx.tenant_id))
    sp_entity_id, acs_url = saml_adapter.sp_urls(hostname)
    base = {
        "feature_available": entitlements.allowed(db, ctx.tenant_id, SSO),
        "redirect_uri": redirect_uri(hostname),
        "linked_users": linked or 0,
        "saml_sp_entity_id": sp_entity_id,
        "saml_acs_url": acs_url,
    }
    if c is None:
        return SsoConfigOut(configured=False, **base)
    cert = saml_adapter.parse_certificate(c.saml_certificate) if c.saml_certificate else None
    secret = secret_store.decrypt(c.client_secret_encrypted) if c.client_secret_encrypted else None
    return SsoConfigOut(
        configured=True,
        protocol=c.protocol,
        saml_sso_url=c.saml_sso_url,
        saml_certificate_sha256=cert.sha256 if cert else None,
        saml_certificate_expires_at=cert.not_after if cert else None,
        display_name=c.display_name,
        issuer=c.issuer,
        client_id=c.client_id,
        client_secret_hint=secret_store.hint(secret) if secret else None,
        scopes=c.scopes,
        link_by_verified_email=c.link_by_verified_email,
        status=c.status,
        last_test_at=c.last_test_at,
        last_test_message=c.last_test_message,
        **base,
    )


def save_config(db: Session, ctx: AuthContext, data: SsoConfigWrite, hostname: str) -> SsoConfigOut:
    _require_manage(ctx)
    entitlements.ensure(db, ctx.tenant_id, SSO, write=True)
    if data.protocol == "saml":
        return _save_saml(db, ctx, data, hostname)
    _check_issuer(data.issuer)
    c = _config(db, ctx.tenant_id, lock=True)
    if c is None or c.protocol != "oidc":
        if not data.client_secret:
            raise ValidationFailedError(
                "Enter the client secret", details=[{"field": "client_secret", "message": "Required"}]
            )
        if c is None:
            c = SsoConfig(tenant_id=ctx.tenant_id, protocol="oidc")
            db.add(c)
    client_id = (data.client_id or "").strip()
    identity_changed = (c.protocol, c.issuer, c.client_id) != ("oidc", data.issuer, client_id) or bool(
        data.client_secret
    )
    c.protocol = "oidc"
    c.saml_sso_url = c.saml_certificate = None
    c.display_name = data.display_name.strip()
    c.issuer = data.issuer
    c.client_id = client_id
    if data.client_secret:
        c.client_secret_encrypted = secret_store.encrypt(data.client_secret)
    c.scopes = data.scopes
    c.link_by_verified_email = data.link_by_verified_email
    c.updated_by = ctx.user_id
    if identity_changed or c.status is None:
        # A changed provider must be tested again before anyone can use it.
        c.status = "draft"
        c.authorization_endpoint = c.token_endpoint = c.jwks_uri = None
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="sso.config_saved",
        resource_type="sso_config",
        resource_id=c.id,
        metadata={
            "issuer": c.issuer,
            "client_id": c.client_id,
            "secret_changed": bool(data.client_secret),
            "link_by_verified_email": c.link_by_verified_email,
            "status": c.status,
        },
    )
    db.commit()
    return config_out(db, ctx, hostname)


def _save_saml(db: Session, ctx: AuthContext, data: SsoConfigWrite, hostname: str) -> SsoConfigOut:
    """SAML settings. Nothing here is fetched by the server (the SSO URL is a browser redirect),
    so the entity ID may be any identifier; the SSO URL must be https."""
    sso_url = (data.saml_sso_url or "").strip()
    if not saml_adapter.check_sso_url(sso_url):
        raise ValidationFailedError(
            "The sign-in URL must be an https address",
            details=[{"field": "saml_sso_url", "message": "Use the identity provider's https sign-in URL"}],
        )
    try:
        cert = saml_adapter.parse_certificate(data.saml_certificate or "")
    except saml_adapter.SamlError:
        raise ValidationFailedError(
            "The certificate could not be read",
            details=[{"field": "saml_certificate", "message": "Paste the IdP's X.509 signing certificate (PEM)"}],
        ) from None
    if cert.not_after <= _now():
        raise ValidationFailedError(
            "The certificate has expired",
            details=[{"field": "saml_certificate", "message": "Paste the IdP's current signing certificate"}],
        )
    c = _config(db, ctx.tenant_id, lock=True)
    if c is None:
        c = SsoConfig(tenant_id=ctx.tenant_id, protocol="saml")
        db.add(c)
    identity_changed = (c.protocol, c.issuer, c.saml_sso_url, c.saml_certificate) != (
        "saml",
        data.issuer,
        sso_url,
        cert.pem,
    )
    c.protocol = "saml"
    c.display_name = data.display_name.strip()
    c.issuer = data.issuer
    c.saml_sso_url = sso_url
    c.saml_certificate = cert.pem
    c.client_id = None
    c.client_secret_encrypted = None
    c.authorization_endpoint = c.token_endpoint = c.jwks_uri = None
    c.link_by_verified_email = False  # SAML asserts no "e-mail verified" claim
    c.updated_by = ctx.user_id
    if identity_changed or c.status is None:
        c.status = "draft"
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="sso.config_saved",
        resource_type="sso_config",
        resource_id=c.id,
        metadata={
            "protocol": "saml",
            "issuer": c.issuer,
            "sso_url": sso_url,
            "certificate_sha256": cert.sha256,
            "status": c.status,
        },
    )
    db.commit()
    return config_out(db, ctx, hostname)


def _idp(c: SsoConfig) -> saml_adapter.SamlIdp:
    return saml_adapter.SamlIdp(entity_id=c.issuer, sso_url=c.saml_sso_url or "", certificate=c.saml_certificate or "")


def set_status(db: Session, ctx: AuthContext, status: str, hostname: str) -> SsoConfigOut:
    _require_manage(ctx)
    entitlements.ensure(db, ctx.tenant_id, SSO, write=True)
    c = _config(db, ctx.tenant_id, lock=True)
    if c is None:
        raise NotFoundError("Single sign-on is not configured")
    if status == "active" and c.status not in ("tested", "active", "disabled"):
        raise ConflictError("Run a successful test sign-in before turning single sign-on on", code="not_tested")
    if status == "active" and c.last_test_message != "ok":
        raise ConflictError("The last test sign-in did not succeed", code="not_tested")
    c.status = status
    audit_service.record(db, ctx=ctx, action=f"sso.{status}", resource_type="sso_config", resource_id=c.id)
    db.commit()
    return config_out(db, ctx, hostname)


def login_option(db: Session, tenant_id: uuid.UUID) -> tuple[bool, str | None]:
    c = _config(db, tenant_id)
    if c is None or c.status != "active" or not entitlements.allowed(db, tenant_id, SSO):
        return False, None
    return True, c.display_name


# --- Flow -------------------------------------------------------------------------------


def _discover(c: SsoConfig) -> None:
    doc = oidc.get_json(f"{c.issuer}/.well-known/openid-configuration")
    if str(doc.get("issuer", "")).rstrip("/") != c.issuer:
        raise oidc.OidcError("issuer_mismatch")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        value = doc.get(key)
        if not isinstance(value, str):
            raise oidc.OidcError("discovery_incomplete")
        try:
            safe_http.check_url(value)
        except safe_http.UnsafeDestination:
            raise oidc.OidcError("discovery_unsafe_endpoint") from None
    c.authorization_endpoint = doc["authorization_endpoint"]
    c.token_endpoint = doc["token_endpoint"]
    c.jwks_uri = doc["jwks_uri"]


def start(db: Session, host: ResolvedHost, mode: str, ctx: AuthContext | None) -> SsoStartOut:
    if host.tenant_id is None:
        raise NotFoundError("Single sign-on is not available here")
    entitlements.ensure(db, host.tenant_id, SSO)
    c = _config(db, host.tenant_id, lock=True)
    if c is None:
        raise NotFoundError("Single sign-on is not configured for this company")
    if mode == "test":
        if ctx is None or not ctx.has(Perm.SECURITY_MANAGE):
            raise PermissionDeniedError("Only sign-in administrators can test single sign-on")
    elif c.status != "active":
        raise NotFoundError("Single sign-on is not turned on for this company")
    if mode == "link" and ctx is None:
        raise PermissionDeniedError("Sign in first to link your account")
    if c.protocol == "saml":
        return _start_saml(db, host, c, mode, ctx)
    try:
        if mode == "test" or not c.authorization_endpoint:
            _discover(c)
    except oidc.OidcError as exc:
        c.last_test_at, c.last_test_message = _now(), exc.code
        db.commit()
        raise ConflictError(
            "The identity provider could not be reached or its settings do not match", code=exc.code
        ) from None
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    db.add(
        SsoLoginState(
            tenant_id=host.tenant_id,
            state_hash=_hash(state),
            nonce=nonce,
            code_verifier=verifier,
            mode=mode,
            user_id=ctx.user_id if ctx else None,
            expires_at=_now() + timedelta(seconds=get_settings().sso_state_ttl_seconds),
        )
    )
    db.commit()
    params = {
        "response_type": "code",
        "client_id": c.client_id,
        "redirect_uri": redirect_uri(host.hostname),
        "scope": c.scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    sep = "&" if "?" in (c.authorization_endpoint or "") else "?"
    return SsoStartOut(authorization_url=f"{c.authorization_endpoint}{sep}{urlencode(params)}")


def _start_saml(db: Session, host: ResolvedHost, c: SsoConfig, mode: str, ctx: AuthContext | None) -> SsoStartOut:
    assert host.tenant_id is not None
    state = secrets.token_urlsafe(32)
    url, request_id = saml_adapter.login_url(host.hostname, _idp(c), relay_state=state)
    db.add(
        SsoLoginState(
            tenant_id=host.tenant_id,
            state_hash=_hash(state),
            nonce=request_id,
            code_verifier="",
            mode=mode,
            user_id=ctx.user_id if ctx else None,
            expires_at=_now() + timedelta(seconds=get_settings().sso_state_ttl_seconds),
        )
    )
    db.commit()
    return SsoStartOut(authorization_url=url)


def _validate_id_token(c: SsoConfig, id_token: str, nonce: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise SsoFailure("invalid_token") from None
    alg = header.get("alg")
    if alg not in ALLOWED_ALGS:  # rejects "none" and shared-secret algorithms
        raise SsoFailure("invalid_token")
    jwks = oidc.get_json(c.jwks_uri or "")
    keys = [k for k in jwks.get("keys", []) if isinstance(k, dict)]
    kid = header.get("kid")
    candidates = [k for k in keys if kid is None or k.get("kid") == kid]
    if not candidates:
        raise SsoFailure("unknown_signing_key")
    claims: dict[str, Any] | None = None
    for jwk in candidates:
        try:
            key = jwt.PyJWK.from_dict(jwk, algorithm=alg)
            claims = jwt.decode(
                id_token,
                key=key.key,
                algorithms=[alg],
                audience=c.client_id,
                issuer=c.issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["iss", "aud", "sub", "exp", "iat"]},
            )
            break
        except jwt.InvalidAudienceError:
            raise SsoFailure("wrong_audience") from None
        except jwt.InvalidIssuerError:
            raise SsoFailure("wrong_issuer") from None
        except jwt.ExpiredSignatureError:
            raise SsoFailure("token_expired") from None
        except (jwt.PyJWTError, ValueError):
            continue
    if claims is None:
        raise SsoFailure("invalid_signature")
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != c.client_id:
        raise SsoFailure("wrong_audience")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SsoFailure("nonce_mismatch")
    return claims


def _consume_state(db: Session, host: ResolvedHost, state: str | None) -> SsoLoginState:
    if host.tenant_id is None or not state:
        raise SsoFailure("invalid_state")
    tenant_id = host.tenant_id
    login_state = db.scalar(select(SsoLoginState).where(SsoLoginState.state_hash == _hash(state)).with_for_update())
    # Unknown, already used (replay), expired, or started on another company's address.
    if (
        login_state is None
        or login_state.used_at is not None
        or login_state.expires_at <= _now()
        or login_state.tenant_id != tenant_id
    ):
        raise SsoFailure("invalid_state", tenant_id)
    login_state.used_at = _now()
    db.commit()
    return login_state


def callback(
    db: Session, host: ResolvedHost, *, code: str | None, state: str | None, error: str | None, ip: str | None
) -> CallbackResult:
    login_state = _consume_state(db, host, state)
    try:
        return _finish(db, host, login_state, code=code, error=error, ip=ip)
    except SsoFailure as failure:
        failure.mode = login_state.mode
        raise


def _finish(
    db: Session, host: ResolvedHost, login_state: SsoLoginState, *, code: str | None, error: str | None, ip: str | None
) -> CallbackResult:
    tenant_id = login_state.tenant_id
    mode = login_state.mode
    c = _config(db, tenant_id, lock=True)
    try:
        if c is None or not entitlements.allowed(db, tenant_id, SSO):
            raise SsoFailure("not_configured", tenant_id)
        if mode != "test" and c.status != "active":
            raise SsoFailure("not_configured", tenant_id)
        if c.protocol != "oidc":
            raise SsoFailure("not_configured", tenant_id)
        if error or not code:
            raise SsoFailure("provider_denied", tenant_id)
        secret = secret_store.decrypt(c.client_secret_encrypted)
        if not secret:
            raise SsoFailure("not_configured", tenant_id)
        try:
            tokens = oidc.post_form(
                c.token_endpoint or "",
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri(host.hostname),
                    "client_id": c.client_id or "",
                    "client_secret": secret,
                    "code_verifier": login_state.code_verifier,
                },
            )
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str):
                raise SsoFailure("no_id_token", tenant_id)
            claims = _validate_id_token(c, id_token, login_state.nonce)
        except oidc.OidcError as exc:
            raise SsoFailure(exc.code, tenant_id) from None
    except SsoFailure as failure:
        if c is not None and mode == "test":
            c.last_test_at, c.last_test_message = _now(), failure.code
        audit_service.record(
            db,
            action="sso.failed",
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            ip_address=ip,
            metadata={"mode": mode, "reason": failure.code},
        )
        db.commit()
        failure.tenant_id = tenant_id
        raise
    assert c is not None
    subject = str(claims["sub"])
    if mode == "test":
        c.last_test_at, c.last_test_message = _now(), "ok"
        if c.status == "draft":
            c.status = "tested"
        audit_service.record(
            db,
            action="sso.tested",
            resource_type="sso_config",
            resource_id=c.id,
            tenant_id=tenant_id,
            actor_user_id=login_state.user_id,
            ip_address=ip,
        )
        db.commit()
        return CallbackResult(mode)
    if mode == "link":
        return _link(db, c, tenant_id, login_state.user_id, subject, claims, ip)
    return _login(db, host, c, subject, claims, ip)


def _active_member(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> TenantMembership | None:
    return db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


def _link(
    db: Session,
    c: SsoConfig,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    subject: str,
    claims: dict,
    ip: str | None,
) -> CallbackResult:
    if user_id is None or _active_member(db, tenant_id, user_id) is None:
        raise SsoFailure("not_member", tenant_id)
    db.execute(
        delete(UserIdentity).where(
            UserIdentity.tenant_id == tenant_id, UserIdentity.user_id == user_id, UserIdentity.issuer == c.issuer
        )
    )
    try:
        with db.begin_nested():
            db.add(
                UserIdentity(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    issuer=c.issuer,
                    subject=subject,
                    email_at_link=str(claims.get("email", ""))[:255] or None,
                )
            )
            db.flush()
    except IntegrityError:
        db.commit()
        raise SsoFailure("identity_in_use", tenant_id) from None
    audit_service.record(
        db,
        action="sso.linked",
        resource_type="user",
        resource_id=user_id,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        ip_address=ip,
    )
    db.commit()
    return CallbackResult("link")


def _login(db: Session, host: ResolvedHost, c: SsoConfig, subject: str, claims: dict, ip: str | None) -> CallbackResult:
    user, identity = _resolve_login(db, c, subject, claims, ip)
    return _issue_login(db, c.tenant_id, user, identity, ip)


def _resolve_login(
    db: Session, c: SsoConfig, subject: str, claims: dict, ip: str | None
) -> tuple[User, UserIdentity | None]:
    tenant_id = c.tenant_id
    identity = db.scalar(
        select(UserIdentity).where(
            UserIdentity.tenant_id == tenant_id, UserIdentity.issuer == c.issuer, UserIdentity.subject == subject
        )
    )
    user: User | None = db.get(User, identity.user_id) if identity else None
    if identity is None and c.link_by_verified_email and claims.get("email_verified") is True:
        email = str(claims.get("email", "")).strip().lower()
        candidate = db.scalar(select(User).where(User.normalized_email == email)) if email else None
        if candidate and _active_member(db, tenant_id, candidate.id):
            identity = UserIdentity(
                tenant_id=tenant_id, user_id=candidate.id, issuer=c.issuer, subject=subject, email_at_link=email[:255]
            )
            try:
                with db.begin_nested():
                    db.add(identity)
                    db.flush()
            except IntegrityError:
                raise SsoFailure("identity_in_use", tenant_id) from None
            audit_service.record(
                db,
                action="sso.linked_by_verified_email",
                resource_type="user",
                resource_id=candidate.id,
                tenant_id=tenant_id,
                actor_user_id=candidate.id,
                ip_address=ip,
            )
            user = candidate
    if user is None:
        raise SsoFailure("not_linked", tenant_id)
    _check_can_sign_in(db, tenant_id, user)
    return user, identity


def _check_can_sign_in(db: Session, tenant_id: uuid.UUID, user: User) -> TenantMembership:
    membership = _active_member(db, tenant_id, user.id)
    if membership is None or not user.is_active:
        raise SsoFailure("not_member", tenant_id)
    if user.locked_until and user.locked_until > _now():
        raise SsoFailure("account_locked", tenant_id)
    if get_settings().require_email_verification and user.email_verified_at is None:
        raise SsoFailure("email_not_verified", tenant_id)
    return membership


def _issue_login(
    db: Session, tenant_id: uuid.UUID, user: User, identity: UserIdentity | None, ip: str | None, method: str = "sso"
) -> CallbackResult:
    membership = _check_can_sign_in(db, tenant_id, user)
    if identity is not None:
        identity.last_used_at = _now()
    user.last_login_at = _now()
    tokens = auth_service.issue_session(db, user, membership)
    audit_service.record(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        tenant_id=tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"method": method},
    )
    db.commit()
    return CallbackResult("login", tokens)


# --- SAML -------------------------------------------------------------------------------


def saml_metadata(host: ResolvedHost) -> str:
    if host.tenant_id is None:
        raise NotFoundError("Single sign-on is not available here")
    return saml_adapter.metadata(host.hostname)


def saml_acs(
    db: Session, host: ResolvedHost, *, saml_response: str | None, relay_state: str | None, ip: str | None
) -> CallbackResult:
    """Validate the IdP's POST. Test and link finish here; a sign-in returns a one-time handoff
    code instead of tokens (see the module notes)."""
    login_state = _consume_state(db, host, relay_state)
    tenant_id, mode = login_state.tenant_id, login_state.mode
    c = _config(db, tenant_id, lock=True)
    try:
        if c is None or c.protocol != "saml" or not entitlements.allowed(db, tenant_id, SSO):
            raise SsoFailure("not_configured", tenant_id)
        if mode != "test" and c.status != "active":
            raise SsoFailure("not_configured", tenant_id)
        if not saml_response:
            raise SsoFailure("provider_denied", tenant_id)
        try:
            result = saml_adapter.process_response(host.hostname, _idp(c), saml_response, login_state.nonce)
        except saml_adapter.SamlError as exc:
            raise SsoFailure(exc.code, tenant_id) from None
        claims = {"email": _first(result.attributes, "email", "mail", "emailaddress")}
        if mode == "test":
            c.last_test_at, c.last_test_message = _now(), "ok"
            if c.status == "draft":
                c.status = "tested"
            audit_service.record(
                db,
                action="sso.tested",
                resource_type="sso_config",
                resource_id=c.id,
                tenant_id=tenant_id,
                actor_user_id=login_state.user_id,
                ip_address=ip,
                metadata={"protocol": "saml"},
            )
            db.commit()
            return CallbackResult("test")
        if mode == "link":
            return _link(db, c, tenant_id, login_state.user_id, result.name_id, claims, ip)
        user, _identity = _resolve_login(db, c, result.name_id, claims, ip)
    except SsoFailure as failure:
        failure.mode = mode
        failure.tenant_id = tenant_id
        if c is not None and mode == "test":
            c.last_test_at, c.last_test_message = _now(), failure.code
        audit_service.record(
            db,
            action="sso.failed",
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            ip_address=ip,
            metadata={"mode": mode, "reason": failure.code, "protocol": "saml"},
        )
        db.commit()
        raise
    code = secrets.token_urlsafe(32)
    login_state.user_id = user.id
    login_state.handoff_hash = _hash(code)
    login_state.handoff_expires_at = _now() + timedelta(seconds=HANDOFF_SECONDS)
    db.commit()
    return CallbackResult("login", handoff=code)


def saml_finish(db: Session, host: ResolvedHost, code: str | None, ip: str | None) -> CallbackResult:
    """Exchange the one-time handoff code (same company address, within 60 seconds, once)."""
    if host.tenant_id is None or not code:
        raise SsoFailure("invalid_state")
    login_state = db.scalar(select(SsoLoginState).where(SsoLoginState.handoff_hash == _hash(code)).with_for_update())
    if (
        login_state is None
        or login_state.tenant_id != host.tenant_id
        or login_state.user_id is None
        or login_state.handoff_expires_at is None
        or login_state.handoff_expires_at <= _now()
    ):
        raise SsoFailure("invalid_state", host.tenant_id)
    login_state.handoff_hash = None  # single use
    db.commit()
    c = _config(db, host.tenant_id)
    if c is None or c.protocol != "saml" or c.status != "active":
        raise SsoFailure("not_configured", host.tenant_id)
    user = db.get(User, login_state.user_id)
    if user is None:
        raise SsoFailure("not_member", host.tenant_id)
    identity = db.scalar(
        select(UserIdentity).where(
            UserIdentity.tenant_id == host.tenant_id, UserIdentity.user_id == user.id, UserIdentity.issuer == c.issuer
        )
    )
    return _issue_login(db, host.tenant_id, user, identity, ip, method="sso_saml")


def _first(attributes: dict[str, list[str]], *names: str) -> str:
    lowered = {k.lower().rsplit("/", 1)[-1]: v for k, v in attributes.items()}
    for n in names:
        values = lowered.get(n)
        if values:
            return str(values[0])
    return ""


def unlink(db: Session, ctx: AuthContext) -> None:
    db.execute(delete(UserIdentity).where(UserIdentity.tenant_id == ctx.tenant_id, UserIdentity.user_id == ctx.user_id))
    audit_service.record(db, ctx=ctx, action="sso.unlinked", resource_type="user", resource_id=ctx.user_id)
    db.commit()


def my_link(db: Session, ctx: AuthContext) -> bool:
    return (
        db.scalar(
            select(UserIdentity.id).where(UserIdentity.tenant_id == ctx.tenant_id, UserIdentity.user_id == ctx.user_id)
        )
        is not None
    )


def purge_states(db: Session) -> int:
    result = db.execute(delete(SsoLoginState).where(SsoLoginState.expires_at < _now() - timedelta(days=1)))
    db.commit()
    return result.rowcount or 0  # type: ignore[attr-defined]
