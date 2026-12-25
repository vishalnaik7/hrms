import uuid
from datetime import date, datetime
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Interval = Literal["monthly", "yearly", "one_time"]
PLAN_CODE = r"^[a-z0-9][a-z0-9_-]{1,39}$"
CATEGORY = r"^[a-z][a-z0-9_]{1,39}$"
MAX_PRICE_MINOR = 10**12  # 10 billion major units; guards against typos and overflow


# --- features ---------------------------------------------------------------------------


class FeatureOut(BaseModel):
    key: str
    name: str
    category: str
    description: str
    implemented: bool


class PlanFeatureIn(BaseModel):
    feature_key: str = Field(min_length=3, max_length=80)
    limit_value: int | None = Field(default=None, ge=0)


class PlanFeatureOut(FeatureOut):
    limit_value: int | None


class FeatureMatrixRow(FeatureOut):
    status: str
    # Plan codes whose current published version includes the feature.
    included_in: list[str]
    active_overrides: int


# --- plans ------------------------------------------------------------------------------


class _Terms(BaseModel):
    """Commercial terms of a plan version. Limits: None = unlimited."""

    billing_interval: Interval
    currency: str = Field(pattern=r"^[A-Z]{3}$", description="ISO 4217")
    price_minor: int = Field(ge=0, le=MAX_PRICE_MINOR, description="Price in minor units (paise, cents)")
    trial_days: int = Field(default=0, ge=0, le=365)
    employee_limit: int | None = Field(default=None, ge=0)
    admin_limit: int | None = Field(default=None, ge=1)
    user_limit: int | None = Field(default=None, ge=1)
    storage_limit_mb: int | None = Field(default=None, ge=0)
    api_requests_monthly: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> "_Terms":
        if self.admin_limit is not None and self.user_limit is not None and self.admin_limit > self.user_limit:
            raise ValueError("admin_limit cannot exceed user_limit")
        if self.billing_interval == "one_time" and self.trial_days:
            raise ValueError("one-time plans cannot have a trial")
        return self


class PlanCreate(_Terms):
    code: str = Field(pattern=PLAN_CODE)
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    category: str = Field(pattern=CATEGORY)
    is_public: bool = False
    display_order: int = Field(default=100, ge=0, le=10000)
    features: list[PlanFeatureIn] = Field(default_factory=list, max_length=200)

    @field_validator("features")
    @classmethod
    def _unique(cls, v: list[PlanFeatureIn]) -> list[PlanFeatureIn]:
        keys = [f.feature_key for f in v]
        if len(keys) != len(set(keys)):
            raise ValueError("features must not repeat")
        return v


class PlanUpdate(BaseModel):
    """Partial update. Catalogue fields apply at once; commercial terms and features go to the
    plan's draft version (created from the published one if needed) and take effect on publish."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    is_public: bool | None = None
    display_order: int | None = Field(default=None, ge=0, le=10000)
    billing_interval: Interval | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    price_minor: int | None = Field(default=None, ge=0, le=MAX_PRICE_MINOR)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    employee_limit: int | None = Field(default=None, ge=0)
    admin_limit: int | None = Field(default=None, ge=1)
    user_limit: int | None = Field(default=None, ge=1)
    storage_limit_mb: int | None = Field(default=None, ge=0)
    api_requests_monthly: int | None = Field(default=None, ge=0)
    features: list[PlanFeatureIn] | None = Field(default=None, max_length=200)

    CATALOGUE_FIELDS: ClassVar[frozenset[str]] = frozenset({"name", "description", "is_public", "display_order"})
    NULLABLE_TERMS: ClassVar[frozenset[str]] = frozenset(
        {"employee_limit", "admin_limit", "user_limit", "storage_limit_mb", "api_requests_monthly"}
    )

    @model_validator(mode="after")
    def _no_nulls(self) -> "PlanUpdate":
        for name in self.model_fields_set - self.NULLABLE_TERMS - {"features"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class PlanVersionOut(BaseModel):
    id: uuid.UUID
    version: int
    status: str
    billing_interval: str
    currency: str
    price_minor: int
    trial_days: int
    employee_limit: int | None
    admin_limit: int | None
    user_limit: int | None
    storage_limit_mb: int | None
    api_requests_monthly: int | None
    created_at: datetime
    published_at: datetime | None
    features: list[PlanFeatureOut]
    subscriber_count: int = 0


class PlanSummary(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str
    category: str
    status: str
    is_public: bool
    display_order: int
    current_version: PlanVersionOut | None
    has_draft: bool
    subscriber_count: int


class PlanDetail(PlanSummary):
    versions: list[PlanVersionOut]
    created_at: datetime
    updated_at: datetime


class PublicPlan(BaseModel):
    code: str
    name: str
    description: str
    category: str
    billing_interval: str
    currency: str
    price_minor: int
    trial_days: int
    employee_limit: int | None
    admin_limit: int | None
    user_limit: int | None
    storage_limit_mb: int | None
    features: list[FeatureOut]


class SetVersionFeatures(BaseModel):
    features: list[PlanFeatureIn] = Field(max_length=200)

    @field_validator("features")
    @classmethod
    def _unique(cls, v: list[PlanFeatureIn]) -> list[PlanFeatureIn]:
        keys = [f.feature_key for f in v]
        if len(keys) != len(set(keys)):
            raise ValueError("features must not repeat")
        return v


# --- subscriptions ------------------------------------------------------------------------


class PlanRef(BaseModel):
    plan_id: uuid.UUID
    plan_version_id: uuid.UUID
    code: str
    name: str
    category: str
    version: int
    billing_interval: str
    currency: str
    price_minor: int


class SubscriptionItemOut(BaseModel):
    id: uuid.UUID
    kind: str
    category: str
    plan: PlanRef
    quantity: int
    unit_price_minor: int
    currency: str
    started_at: datetime
    ended_at: datetime | None


class SubscriptionOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    status: str
    access: str
    billing_mode: str
    plan: PlanRef
    items: list[SubscriptionItemOut]
    trial_ends_at: datetime | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    past_due_since: datetime | None
    grace_ends_at: datetime | None
    cancelled_at: datetime | None
    suspended_at: datetime | None
    pending_plan: PlanRef | None
    # True when payments run through the development simulator.
    simulated_billing: bool
    provider_configured: bool
    cancellation_policy: str
    version: int


class SubscriptionEventOut(BaseModel):
    id: int
    event_type: str
    from_status: str | None
    to_status: str | None
    from_plan: str | None
    to_plan: str | None
    source: str
    actor_email: str | None
    reason: str | None
    metadata: dict | None
    created_at: datetime


class TenantSubscriptionRow(BaseModel):
    subscription_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    tenant_slug: str
    tenant_status: str
    status: str
    billing_mode: str
    plan_code: str
    plan_name: str
    price_minor: int
    currency: str
    billing_interval: str
    trial_ends_at: datetime | None
    current_period_end: datetime | None
    updated_at: datetime


class OverrideOut(BaseModel):
    id: uuid.UUID
    feature_key: str | None
    enabled: bool | None
    limit_key: str | None
    limit_value: int | None
    reason: str
    expires_at: datetime | None
    created_by_email: str | None
    created_at: datetime
    revoked_at: datetime | None


class OverrideCreate(BaseModel):
    feature_key: str | None = Field(default=None, max_length=80)
    enabled: bool | None = None
    limit_key: str | None = Field(default=None, max_length=40)
    limit_value: int | None = Field(default=None, ge=0)
    reason: str = Field(min_length=5, max_length=500)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def _one_target(self) -> "OverrideCreate":
        if (self.feature_key is None) == (self.limit_key is None):
            raise ValueError("give exactly one of feature_key or limit_key")
        if self.feature_key is not None and self.enabled is None:
            raise ValueError("enabled is required for a feature override")
        return self


class UsageLineOut(BaseModel):
    key: str
    description: str
    used: int
    limit: int | None
    enforced: bool
    overridden: bool
    over_limit: bool
    # Phase 17: ok | near (>= 80 %) | at_limit | over
    warning: str = "ok"


class SubscriptionDetail(BaseModel):
    subscription: SubscriptionOut
    tenant_name: str
    tenant_slug: str
    tenant_status: str
    events: list[SubscriptionEventOut]
    overrides: list[OverrideOut]
    usage: list[UsageLineOut]


class Reason(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class PlatformChangePlan(Reason):
    plan_version_id: uuid.UUID
    effective: Literal["now", "period_end"] = "now"
    billing_mode: Literal["manual", "provider"] | None = None
    acknowledge_over_limit: bool = False


class PlatformCancel(Reason):
    at_period_end: bool = False


class ExtendTrial(Reason):
    days: int = Field(ge=1, le=90)


class Note(BaseModel):
    note: str = Field(min_length=2, max_length=500)


class TenantChangePlan(BaseModel):
    plan_code: str = Field(pattern=PLAN_CODE)
    acknowledge_over_limit: bool = False


class TenantCheckout(BaseModel):
    plan_code: str = Field(pattern=PLAN_CODE)


class TenantCancel(BaseModel):
    at_period_end: bool = True
    reason: str | None = Field(default=None, max_length=500)


class SimulatedOutcome(BaseModel):
    outcome: Literal["succeeded", "failed"]


# --- billing ------------------------------------------------------------------------------


class QuoteLineOut(BaseModel):
    description: str
    quantity: int
    unit_amount_minor: int
    amount_minor: int


class ChangePreview(BaseModel):
    plan_code: str
    plan_name: str
    direction: Literal["upgrade", "downgrade", "same", "new"]
    # "checkout": payment needed now; "scheduled": applies at period end; "immediate": no charge.
    action: Literal["checkout", "scheduled", "immediate"]
    effective_at: datetime | None
    currency: str
    lines: list[QuoteLineOut]
    subtotal_minor: int
    tax_minor: int
    total_minor: int
    over_limit: list[dict]
    message: str


class CheckoutOptions(BaseModel):
    """What the browser needs to open Razorpay Checkout (Phase 12). Public values only: the key id
    is public by design; the key secret never leaves the backend."""

    provider: str
    key_id: str
    order_id: str
    amount_minor: int
    currency: str
    name: str
    description: str
    invoice_id: uuid.UUID
    invoice_number: str
    payment_id: uuid.UUID
    prefill_email: str | None = None
    # Shown before paying: plan, period and tax breakdown from the invoice.
    plan_name: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    subtotal_minor: int
    tax_minor: int
    total_minor: int


class ChangeResult(BaseModel):
    action: Literal["checkout", "scheduled", "applied", "cancelled", "resumed"]
    message: str
    checkout_url: str | None = None
    checkout: CheckoutOptions | None = None
    invoice_id: uuid.UUID | None = None
    subscription: SubscriptionOut


class CheckoutVerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=6, max_length=64)
    razorpay_payment_id: str = Field(min_length=6, max_length=64)
    razorpay_signature: str = Field(min_length=64, max_length=128)


class CheckoutFailureIn(BaseModel):
    """What Razorpay Checkout reported to the browser (informational; never settles anything)."""

    reason: Literal["cancelled", "failed"]
    description: str | None = Field(default=None, max_length=300)


class VerifyResult(BaseModel):
    status: Literal["succeeded", "pending", "failed"]
    message: str
    subscription: SubscriptionOut


class TenantPaymentOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    status: str
    amount_minor: int
    currency: str
    refunded_minor: int
    invoice_id: uuid.UUID | None
    invoice_number: str | None
    provider: str
    provider_order_id: str | None
    provider_payment_id: str | None
    failure_reason: str | None
    is_simulated: bool
    can_retry: bool
    refunds: list[dict]


class InvoiceLineOut(BaseModel):
    description: str
    quantity: int
    unit_amount_minor: int
    amount_minor: int
    period_start: datetime | None
    period_end: datetime | None


class InvoiceOut(BaseModel):
    id: uuid.UUID
    number: str
    status: str
    purpose: str
    currency: str
    subtotal_minor: int
    tax_minor: int
    total_minor: int
    amount_paid_minor: int
    issued_at: datetime
    due_at: datetime | None
    paid_at: datetime | None
    period_start: datetime | None
    period_end: datetime | None
    is_simulated: bool
    lines: list[InvoiceLineOut]
    payment_status: str | None
    payment_id: uuid.UUID | None = None
    refunded_minor: int = 0
    # Frozen tax components (Phase 9); None for invoices issued before.
    tax_lines: list[dict] | None = None


class MoneyByCurrency(BaseModel):
    currency: str
    amount_minor: int


class BillingOverview(BaseModel):
    tenants_total: int
    tenants_inactive: int
    by_status: dict[str, int]
    # Estimate: monthly equivalent of the agreed price of paying, provider-billed
    # subscriptions whose payments were real. Excludes trials, manual and simulated billing.
    mrr_estimate: list[MoneyByCurrency]
    arr_estimate: list[MoneyByCurrency]
    # Actual money: succeeded real payments in the last 30 days.
    collected_30d: list[MoneyByCurrency]
    # Development simulator totals, shown separately and never counted as revenue.
    simulated_collected_30d: list[MoneyByCurrency]
    simulated_billing: bool
    recent_events: list[dict]
    generated_at: datetime


class EntitlementOut(BaseModel):
    feature_key: str
    name: str
    category: str
    allowed: bool
    reason: str | None
    message: str | None
    implemented: bool
    included: bool
    upgrade_plans: list[str]
    access: str | None


class RefundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_minor: int = Field(gt=0)
    reason: str = Field(min_length=5, max_length=300)
    # Must be true: refunds move real money and are never issued by accident.
    confirm: Literal[True]


class RefundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    amount_minor: int
    currency: str
    reason: str
    status: str
    provider_refund_id: str | None
    failure_reason: str | None
    is_simulated: bool
    created_at: datetime
    completed_at: datetime | None


class TaxRateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: str = Field(pattern=r"^[A-Z]{2}$")
    component: str = Field(min_length=1, max_length=20)
    rate_bp: int = Field(ge=0, le=10000)
    applies_to: Literal["any", "same_region", "other_region", "cross_border"] = "any"
    effective_from: date
    effective_to: date | None = None
    # Who validated this rule and on what basis; required.
    approval_note: str = Field(min_length=10, max_length=300)


class TaxRateOut(TaxRateIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime


class TaxRateEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_to: date


class TaxProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str = Field(min_length=2, max_length=200)
    tax_id: str | None = Field(default=None, max_length=30, pattern=r"^[A-Za-z0-9-]*$")
    country: str = Field(pattern=r"^[A-Z]{2}$")
    region: str | None = Field(default=None, max_length=10, pattern=r"^[A-Za-z0-9-]*$")
    address: str | None = Field(default=None, max_length=500)


class TaxProfileOut(TaxProfileIn):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime
