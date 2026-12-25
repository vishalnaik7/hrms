"""Plans, subscriptions, invoices, payments, webhooks, usage and entitlement overrides.

Money is always an integer number of minor units (paise, cents) plus an ISO 4217
currency on the same row. Nothing here is ever hard-deleted by the application:
plans are archived, subscriptions change status, invoices are voided.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

_CURRENCY = "currency ~ '^[A-Z]{3}$'"


class Feature(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "features"
    __table_args__ = (CheckConstraint("status IN ('active', 'deprecated')", name="status"),)

    key: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    # Copied from app.billing.features; not editable through the API.
    implemented: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Plan(UUIDPrimaryKey, Timestamps, Base):
    """A product in the catalogue. Commercial terms live on its versions."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'active', 'archived')", name="status"),
        CheckConstraint("code ~ '^[a-z0-9][a-z0-9_-]{1,39}$'", name="code_format"),
    )

    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Product line. A subscription holds at most one plan per category: one HRMS base plan
    # (category "hrms") plus optional add-on lines such as "recruitment" or "projects".
    category: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    display_order: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    # The published version new subscriptions get. NULL until first published.
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("plan_versions.id", use_alter=True, name="fk_plans_current_version_id_plan_versions")
    )


class PlanVersion(UUIDPrimaryKey, Base):
    """Commercial terms of a plan at a point in time. Immutable once published."""

    __tablename__ = "plan_versions"
    __table_args__ = (
        UniqueConstraint("plan_id", "version"),
        CheckConstraint("status IN ('draft', 'published', 'superseded')", name="status"),
        CheckConstraint("billing_interval IN ('monthly', 'yearly', 'one_time')", name="interval"),
        CheckConstraint(_CURRENCY, name="currency"),
        CheckConstraint("price_minor >= 0", name="price"),
        CheckConstraint("trial_days BETWEEN 0 AND 365", name="trial_days"),
        CheckConstraint(
            "coalesce(employee_limit, 0) >= 0 AND coalesce(admin_limit, 1) >= 1 AND coalesce(user_limit, 1) >= 1 "
            "AND coalesce(storage_limit_mb, 0) >= 0 AND coalesce(api_requests_monthly, 0) >= 0",
            name="limits",
        ),
        CheckConstraint(
            "admin_limit IS NULL OR user_limit IS NULL OR admin_limit <= user_limit", name="admins_le_users"
        ),
        # At most one editable draft per plan.
        Index("uq_plan_versions_one_draft", "plan_id", unique=True, postgresql_where=text("status = 'draft'")),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plans.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    billing_interval: Mapped[str] = mapped_column(String(20))
    currency: Mapped[str] = mapped_column(String(3))
    price_minor: Mapped[int] = mapped_column(BigInteger)
    trial_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # NULL = unlimited.
    employee_limit: Mapped[int | None] = mapped_column(Integer)
    admin_limit: Mapped[int | None] = mapped_column(Integer)
    user_limit: Mapped[int | None] = mapped_column(Integer)
    storage_limit_mb: Mapped[int | None] = mapped_column(Integer)
    api_requests_monthly: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    plan: Mapped[Plan] = relationship(foreign_keys=[plan_id], lazy="joined")

    def limit(self, key: str) -> int | None:
        return {
            "employees": self.employee_limit,
            "admins": self.admin_limit,
            "users": self.user_limit,
            "storage_mb": self.storage_limit_mb,
            "api_requests_monthly": self.api_requests_monthly,
        }[key]


class PlanFeature(Base):
    __tablename__ = "plan_features"
    __table_args__ = (CheckConstraint("limit_value IS NULL OR limit_value >= 0", name="limit_value"),)

    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("plan_versions.id", ondelete="CASCADE"), primary_key=True
    )
    feature_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("features.id"), primary_key=True, index=True)
    # Optional per-feature quantity (e.g. AI requests); NULL = no feature-specific limit.
    limit_value: Mapped[int | None] = mapped_column(Integer)


class Subscription(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A tenant's current subscription. History lives in subscription_events."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'grace_period', 'cancel_at_period_end', "
            "'cancelled', 'expired', 'suspended')",
            name="status",
        ),
        CheckConstraint("billing_mode IN ('manual', 'provider')", name="billing_mode"),
        Index("ix_subscriptions_status", "status"),
        Index("ix_subscriptions_period_end", "current_period_end"),
    )

    status: Mapped[str] = mapped_column(String(30))
    # The status to restore when a suspension is lifted.
    status_before_suspension: Mapped[str | None] = mapped_column(String(30))
    # Base (HRMS) plan version currently in force; add-ons are in subscription_items.
    plan_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    # "manual": managed by the platform owner, no invoices or charges.
    # "provider": charged through the payment provider.
    billing_mode: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual")
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    past_due_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    grace_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A change scheduled for the end of the current period (downgrades).
    pending_plan_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    # Newest provider event applied; older events cannot roll the state back.
    last_provider_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    plan_version: Mapped[PlanVersion] = relationship(foreign_keys=[plan_version_id], lazy="joined")
    pending_plan_version: Mapped[PlanVersion | None] = relationship(
        foreign_keys=[pending_plan_version_id], lazy="joined"
    )

    __mapper_args__ = {"version_id_col": version}


class SubscriptionItem(UUIDPrimaryKey, Base):
    """A plan (base or add-on) on a subscription, with the price agreed when it was added."""

    __tablename__ = "subscription_items"
    __table_args__ = (
        CheckConstraint("kind IN ('base', 'addon')", name="kind"),
        CheckConstraint("quantity >= 1", name="quantity"),
        CheckConstraint("unit_price_minor >= 0", name="price"),
        CheckConstraint(_CURRENCY, name="currency"),
        # One live item per product line (e.g. a single HRMS plan, a single recruitment tier).
        Index(
            "uq_subscription_items_live_category",
            "subscription_id",
            "category",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    subscription_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True
    )
    plan_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    kind: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(40))
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    plan_version: Mapped[PlanVersion] = relationship(lazy="joined")


class SubscriptionEvent(Base):
    """Append-only lifecycle history: status changes, plan changes, notes."""

    __tablename__ = "subscription_events"
    __table_args__ = (
        Index("ix_subscription_events_sub_created", "subscription_id", "created_at"),
        Index("ix_subscription_events_created", "created_at"),
        Index(
            "uq_subscription_events_idempotency",
            "subscription_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    subscription_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("subscriptions.id", ondelete="CASCADE"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str | None] = mapped_column(String(30))
    from_plan_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    to_plan_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    # platform | tenant | system | webhook
    source: Mapped[str] = mapped_column(String(20))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB)
    # Client-supplied Idempotency-Key, scoped to the subscription; a repeat returns the
    # first result instead of applying the change twice.
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillingCustomer(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "billing_customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider"),
        UniqueConstraint("provider", "provider_customer_id"),
    )

    provider: Mapped[str] = mapped_column(String(30))
    provider_customer_id: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invoice(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'open', 'paid', 'void', 'uncollectible')", name="status"),
        CheckConstraint(_CURRENCY, name="currency"),
        CheckConstraint(
            "subtotal_minor >= 0 AND tax_minor >= 0 AND total_minor = subtotal_minor + tax_minor", name="totals"
        ),
        CheckConstraint("amount_paid_minor >= 0 AND amount_paid_minor <= total_minor", name="paid"),
        Index("ix_invoices_tenant_issued", "tenant_id", "issued_at"),
    )

    number: Mapped[str] = mapped_column(String(30), unique=True)
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("subscriptions.id"))
    currency: Mapped[str] = mapped_column(String(3))
    subtotal_minor: Mapped[int] = mapped_column(BigInteger)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    total_minor: Mapped[int] = mapped_column(BigInteger)
    amount_paid_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20))
    # What the invoice is for: "checkout" (new or upgraded plan) or "renewal".
    purpose: Mapped[str] = mapped_column(String(20))
    # The plan version this invoice pays for (applied when it is paid).
    target_plan_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(String(30))
    provider_reference: Mapped[str | None] = mapped_column(String(120))
    # True when created by the development mock provider: never real revenue.
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Phase 9 snapshots, frozen at issue: tax components applied, seller and customer billing
    # details, and a note on how tax was determined. Later rate or profile changes never alter them.
    tax_lines: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    seller_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    customer_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tax_note: Mapped[str | None] = mapped_column(String(300))

    lines: Mapped[list["InvoiceLine"]] = relationship(
        lazy="selectin", order_by="InvoiceLine.position", cascade="all, delete-orphan"
    )


TAX_APPLIES_TO = ("any", "same_region", "other_region", "cross_border")


class TaxRate(UUIDPrimaryKey, Base):
    """One tax component (e.g. "CGST") for the seller's country, effective for a date range
    (Phase 9). Entered by the platform owner from rules validated by a tax professional; the
    application ships with none. ``applies_to`` picks the component by where the customer is."""

    __tablename__ = "tax_rates"
    __table_args__ = (
        CheckConstraint(f"applies_to IN {TAX_APPLIES_TO}", name="applies_to"),
        CheckConstraint("rate_bp BETWEEN 0 AND 10000", name="rate"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country"),
        CheckConstraint("effective_to IS NULL OR effective_to > effective_from", name="period"),
        Index("ix_tax_rates_lookup", "country", "effective_from"),
    )

    country: Mapped[str] = mapped_column(String(2))
    component: Mapped[str] = mapped_column(String(20))
    rate_bp: Mapped[int] = mapped_column(Integer)
    applies_to: Mapped[str] = mapped_column(String(20), default="any")
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    # Who validated the rule and on what basis (e.g. "per CA opinion ref 2026-14").
    approval_note: Mapped[str] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillingTaxProfile(TenantScoped, Base):
    """A company's billing identity for tax (Phase 9): legal name, tax registration id (e.g.
    GSTIN), country and region (state). Copied into each invoice when it is issued."""

    __tablename__ = "billing_tax_profiles"
    __table_args__ = (CheckConstraint("country ~ '^[A-Z]{2}$'", name="country"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    legal_name: Mapped[str] = mapped_column(String(200))
    tax_id: Mapped[str | None] = mapped_column(String(30))
    country: Mapped[str] = mapped_column(String(2))
    region: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(String(500))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class InvoiceLine(UUIDPrimaryKey, Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="quantity"),
        CheckConstraint("amount_minor = quantity * unit_amount_minor", name="amount"),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    # Text frozen at issue time, so later plan renames do not change issued invoices.
    description: Mapped[str] = mapped_column(String(300))
    plan_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plan_versions.id"))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    # May be negative for credits (unused time on a replaced plan).
    unit_amount_minor: Mapped[int] = mapped_column(BigInteger)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Payment(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'succeeded', 'failed', 'refunded')", name="status"),
        CheckConstraint(_CURRENCY, name="currency"),
        CheckConstraint("amount_minor >= 0", name="amount"),
        UniqueConstraint("provider", "provider_reference"),
        Index("ix_payments_tenant_created", "tenant_id", "created_at"),
        Index(
            "uq_payments_provider_order",
            "provider",
            "provider_order_id",
            unique=True,
            postgresql_where=text("provider_order_id IS NOT NULL"),
        ),
        Index(
            "uq_payments_provider_payment",
            "provider",
            "provider_payment_id",
            unique=True,
            postgresql_where=text("provider_payment_id IS NOT NULL"),
        ),
    )

    invoice_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("invoices.id"), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    # Checkout session / payment intent id at the provider.
    provider_reference: Mapped[str] = mapped_column(String(120))
    # The provider's own payment id (e.g. Razorpay "pay_…"), recorded from the verified webhook;
    # needed for refunds.
    provider_payment_id: Mapped[str | None] = mapped_column(String(120))
    # Razorpay order id (Phase 12): the checkout is bound to it; unique per provider.
    provider_order_id: Mapped[str | None] = mapped_column(String(64))
    # Sum of succeeded refunds; the payment becomes "refunded" when it reaches amount_minor.
    refunded_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


REFUND_STATUSES = ("requested", "pending", "succeeded", "failed")


class Refund(UUIDPrimaryKey, TenantScoped, Base):
    """An authorised refund of (part of) a payment (Phase 9). ``succeeded`` is set only from the
    provider's verified webhook, never from the request that asked for it."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint(f"status IN {REFUND_STATUSES}", name="status"),
        CheckConstraint("amount_minor > 0", name="amount"),
        CheckConstraint(_CURRENCY, name="currency"),
        UniqueConstraint("payment_id", "idempotency_key"),
        Index("ix_refunds_payment", "payment_id", "created_at"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payments.id", ondelete="RESTRICT"))
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    reason: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="requested", server_default="requested")
    provider_refund_id: Mapped[str | None] = mapped_column(String(120))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentWebhookEvent(UUIDPrimaryKey, Base):
    """Every webhook delivery received, verified or not, for audit and idempotency."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        CheckConstraint("status IN ('received', 'processed', 'ignored', 'failed', 'rejected')", name="status"),
        # Unique per provider; NULL ids (rejected, unparseable deliveries) are not deduplicated.
        UniqueConstraint("provider", "event_id"),
        Index("ix_payment_webhook_events_status", "status"),
    )

    provider: Mapped[str] = mapped_column(String(30))
    event_id: Mapped[str | None] = mapped_column(String(120))
    event_type: Mapped[str | None] = mapped_column(String(80))
    signature_valid: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(500))
    # The normalised event (never raw card data; providers do not send it and we do not keep it).
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Period value for gauges that are not per-period (e.g. current employee count).
GAUGE_PERIOD = date(1970, 1, 1)


class UsageCounter(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "usage_counters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "usage_key", "period_start"),
        CheckConstraint("quantity >= 0", name="quantity"),
    )

    usage_key: Mapped[str] = mapped_column(String(40))
    period_start: Mapped[date] = mapped_column(Date)
    quantity: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TenantEntitlementOverride(UUIDPrimaryKey, TenantScoped, Base):
    """A platform-owner exception for one tenant: grant/deny a feature or change a limit."""

    __tablename__ = "tenant_entitlement_overrides"
    __table_args__ = (
        CheckConstraint("(feature_id IS NULL) <> (limit_key IS NULL)", name="one_target"),
        CheckConstraint("feature_id IS NULL OR enabled IS NOT NULL", name="feature_flag"),
        CheckConstraint("limit_key IS NULL OR limit_value IS NULL OR limit_value >= 0", name="limit_value"),
    )

    feature_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("features.id"))
    enabled: Mapped[bool | None] = mapped_column(Boolean)
    limit_key: Mapped[str | None] = mapped_column(String(40))
    # NULL with a limit_key = unlimited.
    limit_value: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
