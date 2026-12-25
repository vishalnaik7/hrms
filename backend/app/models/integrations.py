"""External integrations of the Strength plan (Phase 7): e-signature, single sign-on (OIDC)
and mobile OTP.

Credentials are stored only encrypted (``app.core.secrets``) and are never returned by the
API. Webhook deliveries are recorded by provider event id, which makes processing idempotent
and rejects replays. One-time codes are stored only as keyed hashes.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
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

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

# --- E-signature ------------------------------------------------------------------------


class ESignatureConfig(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """The company's e-signature provider. ``status`` is ``active`` only after a successful
    connection test; secrets are encrypted."""

    __tablename__ = "esignature_configs"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint("status IN ('unconfigured', 'configured', 'active', 'disabled')", name="status"),
    )

    provider: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="configured", server_default="configured")
    account_id: Mapped[str | None] = mapped_column(String(200))
    api_key_encrypted: Mapped[str | None] = mapped_column(Text)
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_message: Mapped[str | None] = mapped_column(String(300))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


SIGNATURE_STATUSES = ("sent", "partially_signed", "completed", "declined", "expired", "cancelled", "failed")


class SignatureRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "signature_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {SIGNATURE_STATUSES}", name="status"),
        UniqueConstraint("provider", "provider_request_id"),
        Index("ix_signature_requests_tenant", "tenant_id", "status", "created_at"),
        Index("ix_signature_requests_employee", "tenant_id", "employee_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employee_documents.id", ondelete="RESTRICT"))
    # SHA-256 of the file sent, so the signed copy can be tied to exactly what was sent.
    document_sha256: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(40))
    provider_request_id: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(200))
    message: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="sent", server_default="sent")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employee_documents.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class SignatureRecipient(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "signature_recipients"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'signed', 'declined')", name="status"),
        UniqueConstraint("request_id", "position"),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("signature_requests.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    provider_recipient_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SignatureEvent(Base):
    """Insert-only status history of a signature request."""

    __tablename__ = "signature_events"
    __table_args__ = (Index("ix_signature_events_request", "request_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("signature_requests.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(20))  # "user", "webhook", "system"
    provider_event_id: Mapped[str | None] = mapped_column(String(200))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IntegrationWebhookEvent(Base):
    """Every accepted webhook delivery, keyed by the provider's event id. A second delivery
    of the same event is acknowledged without processing it again."""

    __tablename__ = "integration_webhook_events"
    __table_args__ = (UniqueConstraint("integration", "provider", "event_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    integration: Mapped[str] = mapped_column(String(30))  # "esignature"
    provider: Mapped[str] = mapped_column(String(40))
    event_id: Mapped[str] = mapped_column(String(200))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(60))
    outcome: Mapped[str] = mapped_column(String(30))  # processed, ignored
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Single sign-on (OpenID Connect) ----------------------------------------------------


class SsoConfig(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One identity provider per company, OpenID Connect or (Phase 9) SAML 2.0. Sign-in through it
    is offered only when ``status = 'active'``, which requires a successful test sign-in after the
    last change. For SAML, ``issuer`` holds the IdP entity ID and ``client_id`` is unused."""

    __tablename__ = "sso_configs"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint("protocol IN ('oidc', 'saml')", name="protocol"),
        CheckConstraint("status IN ('draft', 'tested', 'active', 'disabled')", name="status"),
    )

    protocol: Mapped[str] = mapped_column(String(10), default="oidc", server_default="oidc")
    display_name: Mapped[str] = mapped_column(String(80))
    issuer: Mapped[str] = mapped_column(String(300))
    client_id: Mapped[str | None] = mapped_column(String(300))
    client_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[str] = mapped_column(String(200), default="openid email profile")
    # Discovered from <issuer>/.well-known/openid-configuration during the test.
    authorization_endpoint: Mapped[str | None] = mapped_column(String(500))
    token_endpoint: Mapped[str | None] = mapped_column(String(500))
    jwks_uri: Mapped[str | None] = mapped_column(String(500))
    # SAML: where the browser is sent to sign in, and the IdP's signing certificate (public, PEM).
    saml_sso_url: Mapped[str | None] = mapped_column(String(500))
    saml_certificate: Mapped[str | None] = mapped_column(Text)
    # First sign-in may link an existing member by e-mail only if the provider asserts the
    # e-mail is verified and this is on. A domain match alone never grants access, and SSO
    # never creates users or memberships.
    link_by_verified_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_message: Mapped[str | None] = mapped_column(String(300))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class SsoLoginState(UUIDPrimaryKey, Base):
    """A pending sign-in: state (hashed), nonce and PKCE verifier (OIDC) or the AuthnRequest ID in
    ``nonce`` (SAML). Single use, short-lived, bound to the tenant the flow started on. A SAML
    sign-in that passed validation leaves a hashed one-time handoff code (60 seconds) that the
    browser exchanges on the company's own address for the session cookie."""

    __tablename__ = "sso_login_states"
    __table_args__ = (CheckConstraint("mode IN ('login', 'test', 'link')", name="mode"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    nonce: Mapped[str] = mapped_column(String(100))
    code_verifier: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(10))
    # For "link" and "test": the signed-in user who started the flow.
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    handoff_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserIdentity(UUIDPrimaryKey, Base):
    """A link between a user and an external identity (issuer + subject) in one company."""

    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer", "subject"),
        UniqueConstraint("tenant_id", "user_id", "issuer"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    issuer: Mapped[str] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(255))
    email_at_link: Mapped[str | None] = mapped_column(String(255))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Mobile OTP -------------------------------------------------------------------------


class TenantAuthSettings(Base):
    __tablename__ = "tenant_auth_settings"
    __table_args__ = (CheckConstraint("mfa_policy IN ('optional', 'privileged', 'all')", name="mfa_policy"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    otp_login_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Phase 19: who must use a TOTP second factor: optional, privileged (administrators) or all.
    mfa_policy: Mapped[str] = mapped_column(String(12), default="optional", server_default="optional")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class OtpChallenge(UUIDPrimaryKey, Base):
    """A one-time code sent by SMS. Only an HMAC of the code is stored. ``delivery_status`` is
    what the SMS adapter reported (``accepted`` means the provider accepted the message, not
    that it was delivered)."""

    __tablename__ = "otp_challenges"
    __table_args__ = (
        CheckConstraint("purpose IN ('phone_verification', 'login')", name="purpose"),
        Index("ix_otp_challenges_phone", "phone_e164", "created_at"),
    )

    purpose: Mapped[str] = mapped_column(String(30))
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    phone_e164: Mapped[str] = mapped_column(String(20))
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    provider_message_id: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Integration framework (Phase 11) -------------------------------------------------------

CONNECTION_STATUSES = ("unverified", "ok", "failing", "suspended")


class IntegrationConnection(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A company-configured connection to an external service through a provider adapter
    (``app.integrations.hub``): outbound signed webhooks, Slack incoming webhooks, inbound signed
    webhooks. ``config`` holds non-secret settings only; the secret is encrypted. ``status`` is
    ``ok`` only after a successful test or delivery, never assumed."""

    __tablename__ = "integration_connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "name"),
        CheckConstraint(f"status IN {CONNECTION_STATUSES}", name="status"),
    )

    provider: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="unverified", server_default="unverified")
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_message: Mapped[str | None] = mapped_column(String(300))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


DELIVERY_STATUSES = ("pending", "succeeded", "failed")


class IntegrationDelivery(Base):
    """One event to one connection: outbound attempts with retry state, or an accepted inbound
    delivery. ``event_key`` makes each event-connection pair unique, so a re-dispatched event is
    never delivered twice. Payloads carry identifiers and enums only."""

    __tablename__ = "integration_deliveries"
    __table_args__ = (
        UniqueConstraint("connection_id", "event_key"),
        CheckConstraint(f"status IN {DELIVERY_STATUSES}", name="status"),
        CheckConstraint("direction IN ('outbound', 'inbound')", name="direction"),
        Index("ix_integration_deliveries_due", "next_attempt_at", postgresql_where=text("status = 'pending'")),
        Index("ix_integration_deliveries_connection", "connection_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("integration_connections.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(10), default="outbound", server_default="outbound")
    event_type: Mapped[str] = mapped_column(String(60))
    event_key: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
