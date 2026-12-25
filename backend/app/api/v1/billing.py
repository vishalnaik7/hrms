"""Plans, subscriptions, billing, entitlements and payment webhooks.

- ``GET /plans``: public catalogue (no authentication, any host).
- ``/platform/...``: platform-owner console (platform hosts, platform permissions).
- ``/company/subscription``, ``/company/entitlements``: the signed-in company only.
- ``POST /webhooks/billing/{provider}``: signed provider callbacks (no session, any host).
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select

from app.api.deps import DB, AuthContext, PlatformContext, require, require_platform, require_platform_step_up
from app.billing import billing_service, entitlements, invoice_pdf, plans_service, usage, webhook_service
from app.billing import subscription_service as subs
from app.billing.features import FEATURES, IMPLEMENTED_FEATURES
from app.billing.providers import get_provider
from app.billing.providers.mock import signed_event
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.http import file_response
from app.core.permissions import Perm
from app.db import rls
from app.models import BillingTaxProfile, Invoice, Payment, Plan, PlanVersion, Refund, Subscription, TaxRate, Tenant
from app.repositories.employee_repository import escape_like
from app.schemas.billing import (
    BillingOverview,
    ChangePreview,
    ChangeResult,
    CheckoutFailureIn,
    CheckoutOptions,
    CheckoutVerifyIn,
    EntitlementOut,
    ExtendTrial,
    FeatureMatrixRow,
    InvoiceOut,
    Note,
    OverrideCreate,
    PlanCreate,
    PlanDetail,
    PlanSummary,
    PlanUpdate,
    PlatformCancel,
    PlatformChangePlan,
    PublicPlan,
    Reason,
    RefundIn,
    RefundOut,
    SetVersionFeatures,
    SimulatedOutcome,
    SubscriptionDetail,
    SubscriptionOut,
    TaxProfileIn,
    TaxProfileOut,
    TaxRateEnd,
    TaxRateIn,
    TaxRateOut,
    TenantCancel,
    TenantChangePlan,
    TenantCheckout,
    TenantPaymentOut,
    TenantSubscriptionRow,
    UsageLineOut,
    VerifyResult,
)
from app.schemas.common import Page
from app.services import audit_service
from app.tenancy.resolver import TenantHost

router = APIRouter(tags=["billing"])

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=100)]

PlanManager = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_PLANS_MANAGE))]
SubsManager = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_SUBSCRIPTIONS_MANAGE))]
BillingReader = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_BILLING_READ))]
# Phase 20: actions that change what companies can use or move money need a recent second factor.
PlanManagerStepUp = Annotated[PlatformContext, Depends(require_platform_step_up(Perm.PLATFORM_PLANS_MANAGE))]
SubsManagerStepUp = Annotated[PlatformContext, Depends(require_platform_step_up(Perm.PLATFORM_SUBSCRIPTIONS_MANAGE))]
CompanyBillingReader = Annotated[AuthContext, Depends(require(Perm.BILLING_READ))]
CompanyBillingManager = Annotated[AuthContext, Depends(require(Perm.BILLING_MANAGE))]


# --- public ---------------------------------------------------------------------------------


@router.get("/plans", response_model=list[PublicPlan], tags=["plans"])
def public_plans(db: DB):
    """Plans that are active, public and purchasable. No authentication."""
    return plans_service.public_catalog(db)


# --- platform: plans and features ---------------------------------------------------------------


@router.get("/platform/plans", response_model=list[PlanSummary], tags=["platform"])
def list_plans(
    db: DB,
    _: PlanManager,
    status: Literal["draft", "active", "archived"] | None = None,
    category: Annotated[str | None, Query(max_length=40)] = None,
):
    return plans_service.list_plans(db, status=status, category=category)


@router.post("/platform/plans", response_model=PlanDetail, status_code=201, tags=["platform"])
def create_plan(body: PlanCreate, db: DB, ctx: PlanManager):
    """Create a plan with a draft version 1. It is not purchasable until published."""
    return plans_service.create_plan(db, ctx, body)


@router.get("/platform/plans/{plan_id}", response_model=PlanDetail, tags=["platform"])
def get_plan(plan_id: uuid.UUID, db: DB, _: PlanManager):
    return plans_service.get_plan(db, plan_id)


@router.patch("/platform/plans/{plan_id}", response_model=PlanDetail, tags=["platform"])
def update_plan(plan_id: uuid.UUID, body: PlanUpdate, db: DB, ctx: PlanManager):
    """Catalogue fields apply at once; terms and features go to the draft version."""
    return plans_service.update_plan(db, ctx, plan_id, body)


@router.post("/platform/plans/{plan_id}/publish", response_model=PlanDetail, tags=["platform"])
def publish_plan(plan_id: uuid.UUID, db: DB, ctx: PlanManagerStepUp):
    """Publish the draft version for new subscriptions. Existing subscriptions keep their version."""
    return plans_service.publish_plan(db, ctx, plan_id)


@router.post("/platform/plans/{plan_id}/archive", response_model=PlanDetail, tags=["platform"])
def archive_plan(plan_id: uuid.UUID, db: DB, ctx: PlanManagerStepUp):
    """Hide the plan and stop new subscriptions. Existing subscriptions and invoices are kept."""
    return plans_service.archive_plan(db, ctx, plan_id)


@router.patch("/platform/plan-versions/{version_id}/features", response_model=PlanDetail, tags=["platform"])
def set_version_features(version_id: uuid.UUID, body: SetVersionFeatures, db: DB, ctx: PlanManagerStepUp):
    """Replace a draft version's features. Published versions are immutable (409)."""
    return plans_service.set_version_features(db, ctx, version_id, body.features)


@router.get("/platform/features", response_model=list[FeatureMatrixRow], tags=["platform"])
def feature_matrix(db: DB, _: PlanManager):
    return plans_service.feature_matrix(db)


# --- platform: subscriptions --------------------------------------------------------------------


@router.get("/platform/subscriptions", response_model=Page[TenantSubscriptionRow], tags=["platform"])
def list_subscriptions(
    db: DB,
    _: BillingReader,
    q: Annotated[str | None, Query(max_length=100, description="Company name or subdomain")] = None,
    status: Annotated[str | None, Query(max_length=30)] = None,
    plan_code: Annotated[str | None, Query(max_length=40)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    conditions = []
    if q and (term := q.strip().lower()):
        pattern = f"%{escape_like(term)}%"
        conditions.append(
            or_(func.lower(Tenant.name).like(pattern, escape="\\"), Tenant.slug.like(pattern, escape="\\"))
        )
    if status:
        conditions.append(Subscription.status == status)
    if plan_code:
        conditions.append(Plan.code == plan_code)
    base = (
        select(Subscription, Tenant, PlanVersion, Plan)
        .join(Tenant, Tenant.id == Subscription.tenant_id)
        .join(PlanVersion, PlanVersion.id == Subscription.plan_version_id)
        .join(Plan, Plan.id == PlanVersion.plan_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Subscription.updated_at.desc(), Subscription.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = [
        TenantSubscriptionRow(
            subscription_id=s.id,
            tenant_id=t.id,
            tenant_name=t.name,
            tenant_slug=t.slug,
            tenant_status=t.status,
            status=s.status,
            billing_mode=s.billing_mode,
            plan_code=p.code,
            plan_name=p.name,
            price_minor=v.price_minor,
            currency=v.currency,
            billing_interval=v.billing_interval,
            trial_ends_at=s.trial_ends_at,
            current_period_end=s.current_period_end,
            updated_at=s.updated_at,
        )
        for s, t, v, p in rows
    ]
    return Page.build(items, total, page, page_size)


@router.get("/platform/subscriptions/{subscription_id}", response_model=SubscriptionDetail, tags=["platform"])
def get_subscription(subscription_id: uuid.UUID, db: DB, _: BillingReader):
    return subs.detail(db, subs.get_by_id(db, subscription_id))


@router.get("/platform/subscriptions/{subscription_id}/invoices", response_model=Page[InvoiceOut], tags=["platform"])
def subscription_invoices(
    subscription_id: uuid.UUID,
    db: DB,
    _: BillingReader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    sub = subs.get_by_id(db, subscription_id)
    return billing_service.list_invoices(db, sub.tenant_id, page=page, page_size=page_size)


@router.post("/platform/subscriptions/{subscription_id}/change-plan", response_model=SubscriptionOut, tags=["platform"])
def platform_change_plan(
    subscription_id: uuid.UUID, body: PlatformChangePlan, db: DB, ctx: SubsManagerStepUp, key: IdempotencyKey = None
):
    """Assign a plan version (manual override; no charge). Reason required; audited."""
    return subs.platform_change_plan(db, ctx, subscription_id, body, key)


@router.post("/platform/subscriptions/{subscription_id}/cancel", response_model=SubscriptionOut, tags=["platform"])
def platform_cancel(
    subscription_id: uuid.UUID, body: PlatformCancel, db: DB, ctx: SubsManagerStepUp, key: IdempotencyKey = None
):
    return subs.platform_cancel(db, ctx, subscription_id, body, key)


@router.post("/platform/subscriptions/{subscription_id}/reactivate", response_model=SubscriptionOut, tags=["platform"])
def platform_reactivate(
    subscription_id: uuid.UUID, body: Reason, db: DB, ctx: SubsManagerStepUp, key: IdempotencyKey = None
):
    return subs.platform_reactivate(db, ctx, subscription_id, body.reason, key)


@router.post("/platform/subscriptions/{subscription_id}/suspend", response_model=SubscriptionOut, tags=["platform"])
def platform_suspend(
    subscription_id: uuid.UUID, body: Reason, db: DB, ctx: SubsManagerStepUp, key: IdempotencyKey = None
):
    """Block the company's feature APIs (billing pages stay reachable). Data is kept."""
    return subs.platform_suspend(db, ctx, subscription_id, body.reason, key)


@router.post("/platform/subscriptions/{subscription_id}/unsuspend", response_model=SubscriptionOut, tags=["platform"])
def platform_unsuspend(
    subscription_id: uuid.UUID, body: Reason, db: DB, ctx: SubsManagerStepUp, key: IdempotencyKey = None
):
    return subs.platform_unsuspend(db, ctx, subscription_id, body.reason, key)


@router.post(
    "/platform/subscriptions/{subscription_id}/extend-trial", response_model=SubscriptionOut, tags=["platform"]
)
def platform_extend_trial(
    subscription_id: uuid.UUID, body: ExtendTrial, db: DB, ctx: SubsManager, key: IdempotencyKey = None
):
    return subs.platform_extend_trial(db, ctx, subscription_id, body, key)


@router.post("/platform/subscriptions/{subscription_id}/notes", response_model=SubscriptionDetail, tags=["platform"])
def platform_note(subscription_id: uuid.UUID, body: Note, db: DB, ctx: SubsManager):
    return subs.platform_note(db, ctx, subscription_id, body.note)


@router.post(
    "/platform/subscriptions/{subscription_id}/overrides", response_model=SubscriptionDetail, tags=["platform"]
)
def add_override(subscription_id: uuid.UUID, body: OverrideCreate, db: DB, ctx: SubsManagerStepUp):
    """Grant or remove a feature, or change a limit, for this company only (reason required)."""
    return subs.add_override(db, ctx, subscription_id, body)


@router.post(
    "/platform/subscriptions/{subscription_id}/overrides/{override_id}/revoke",
    response_model=SubscriptionDetail,
    tags=["platform"],
)
def revoke_override(subscription_id: uuid.UUID, override_id: uuid.UUID, body: Reason, db: DB, ctx: SubsManagerStepUp):
    return subs.revoke_override(db, ctx, subscription_id, override_id, body.reason)


@router.post("/platform/payments/{payment_id}/refunds", response_model=RefundOut, status_code=201, tags=["platform"])
def request_refund(
    payment_id: uuid.UUID,
    body: RefundIn,
    db: DB,
    ctx: SubsManagerStepUp,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80)],
):
    """Refund (part of) a succeeded payment. Requires explicit confirmation, a reason and an
    Idempotency-Key (a retry returns the same refund). The refund stays "pending" until the
    provider's verified webhook reports the outcome."""
    refund = billing_service.request_refund(
        db, ctx, payment_id, amount_minor=body.amount_minor, reason=body.reason, idempotency_key=idempotency_key
    )
    settings = get_settings()
    if refund.is_simulated and refund.status == "pending" and settings.billing_provider == "mock":
        # Development simulator: settle through a signed simulated webhook, like a real provider.
        payment = db.get_one(Payment, refund.payment_id)
        headers, raw = signed_event(
            event_type=f"refund.{settings.mock_refund_outcome}",
            payment_reference=payment.provider_reference,
            amount_minor=refund.amount_minor,
            currency=refund.currency,
            refund_receipt=str(refund.id),
        )
        with rls.elevated(db, "simulated refund webhook"):
            webhook_service.receive(db, "mock", headers, raw)
        db.refresh(refund)
    return refund


@router.get("/platform/payments/{payment_id}/refunds", response_model=list[RefundOut], tags=["platform"])
def list_refunds(payment_id: uuid.UUID, db: DB, _: BillingReader):
    return db.scalars(select(Refund).where(Refund.payment_id == payment_id).order_by(Refund.created_at.desc())).all()


def _invoice_pdf(db, invoice: Invoice) -> Response:
    payment_status = db.scalar(
        select(Payment.status).where(Payment.invoice_id == invoice.id).order_by(Payment.created_at.desc()).limit(1)
    )
    return file_response(invoice_pdf.render(invoice, payment_status), "application/pdf", f"{invoice.number}.pdf")


@router.get("/platform/invoices/{invoice_id}/pdf", tags=["platform"])
def platform_invoice_pdf(invoice_id: uuid.UUID, db: DB, _: BillingReader):
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFoundError("Invoice not found")
    return _invoice_pdf(db, invoice)


@router.get("/platform/tax-rates", response_model=list[TaxRateOut], tags=["platform"])
def list_tax_rates(db: DB, _: BillingReader):
    return db.scalars(select(TaxRate).order_by(TaxRate.country, TaxRate.component, TaxRate.effective_from)).all()


@router.post("/platform/tax-rates", response_model=TaxRateOut, status_code=201, tags=["platform"])
def create_tax_rate(body: TaxRateIn, db: DB, ctx: SubsManagerStepUp):
    """Add a tax component from a validated rule (approval note required). Applies to invoices
    issued from ``effective_from``; existing invoices keep their frozen tax."""
    if body.effective_to is not None and body.effective_to <= body.effective_from:
        raise ConflictError("The end date must be after the start date", code="invalid_period")
    overlap = db.scalar(
        select(TaxRate.id).where(
            TaxRate.country == body.country,
            TaxRate.component == body.component,
            TaxRate.applies_to == body.applies_to,
            or_(TaxRate.effective_to.is_(None), TaxRate.effective_to > body.effective_from),
            TaxRate.effective_from < (body.effective_to or date.max),
        )
    )
    if overlap:
        raise ConflictError("An overlapping rate exists for this component; end it first", code="overlap")
    rate = TaxRate(**body.model_dump(), created_by=ctx.user_id)
    db.add(rate)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="billing.tax_rate_added",
        resource_type="tax_rate",
        resource_id=rate.id,
        metadata=body.model_dump(mode="json"),
    )
    db.commit()
    return rate


@router.post("/platform/tax-rates/{rate_id}/end", response_model=TaxRateOut, tags=["platform"])
def end_tax_rate(rate_id: uuid.UUID, body: TaxRateEnd, db: DB, ctx: SubsManagerStepUp):
    """Rates are never edited or deleted (invoices reference their history); they are ended."""
    rate = db.get(TaxRate, rate_id)
    if rate is None:
        raise NotFoundError("Tax rate not found")
    if body.effective_to <= rate.effective_from or (rate.effective_to and body.effective_to > rate.effective_to):
        raise ConflictError("Choose an end date within the rate's period", code="invalid_period")
    rate.effective_to = body.effective_to
    audit_service.record(
        db,
        ctx=ctx,
        action="billing.tax_rate_ended",
        resource_type="tax_rate",
        resource_id=rate.id,
        metadata={"effective_to": body.effective_to.isoformat()},
    )
    db.commit()
    return rate


@router.get("/platform/billing/overview", response_model=BillingOverview, tags=["platform"])
def billing_overview(db: DB, _: BillingReader):
    return billing_service.overview(db)


@router.post("/platform/billing/reconcile-usage", tags=["platform"])
def reconcile_usage(db: DB, _: SubsManager) -> dict:
    """Recompute usage gauges from authoritative records."""
    corrections = usage.reconcile(db)
    db.commit()
    return {"corrections": corrections}


# --- company -------------------------------------------------------------------------------------


@router.get("/company/subscription", response_model=SubscriptionOut, tags=["subscription"])
def company_subscription(db: DB, ctx: CompanyBillingReader):
    return subs.subscription_out(db, subs.get_for_tenant(db, ctx.tenant_id))


@router.get("/company/subscription/invoices/{invoice_id}/pdf", tags=["subscription"])
def company_invoice_pdf(invoice_id: uuid.UUID, db: DB, ctx: CompanyBillingReader):
    invoice = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == ctx.tenant_id))
    if invoice is None:
        raise NotFoundError("Invoice not found")
    return _invoice_pdf(db, invoice)


@router.get("/company/billing/tax-profile", response_model=TaxProfileOut | None, tags=["subscription"])
def get_tax_profile(db: DB, ctx: CompanyBillingReader):
    return db.get(BillingTaxProfile, ctx.tenant_id)


@router.put("/company/billing/tax-profile", response_model=TaxProfileOut, tags=["subscription"])
def put_tax_profile(body: TaxProfileIn, db: DB, ctx: CompanyBillingManager):
    """Billing identity for invoices (legal name, tax id such as a GSTIN, country, region/state).
    Used for invoices issued from now on; issued invoices keep their snapshot."""
    profile = db.get(BillingTaxProfile, ctx.tenant_id)
    if profile is None:
        profile = BillingTaxProfile(tenant_id=ctx.tenant_id, **body.model_dump(), updated_by=ctx.user_id)
        db.add(profile)
    else:
        for k, v in body.model_dump().items():
            setattr(profile, k, v)
        profile.updated_by = ctx.user_id
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="billing.tax_profile_updated",
        resource_type="company",
        resource_id=ctx.tenant_id,
        metadata={"country": body.country, "region": body.region, "tax_id_set": bool(body.tax_id)},
    )
    db.commit()
    db.refresh(profile)
    return profile


@router.get("/company/subscription/usage", response_model=list[UsageLineOut], tags=["subscription"])
def company_usage(db: DB, ctx: CompanyBillingReader):
    return [
        UsageLineOut(**line.__dict__, over_limit=line.over_limit, warning=line.warning)
        for line in usage.report(db, ctx.tenant_id)
    ]


@router.get("/company/subscription/invoices", response_model=Page[InvoiceOut], tags=["subscription"])
def company_invoices(
    db: DB,
    ctx: CompanyBillingReader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return billing_service.list_invoices(db, ctx.tenant_id, page=page, page_size=page_size)


@router.get("/company/subscription/preview", response_model=ChangePreview, tags=["subscription"])
def company_preview(db: DB, ctx: CompanyBillingReader, plan_code: Annotated[str, Query(max_length=40)]):
    """What changing to ``plan_code`` would do and cost (no changes made)."""
    return billing_service.preview(db, ctx.tenant_id, plan_code)


@router.post("/company/subscription/change-plan", response_model=ChangeResult, tags=["subscription"])
def company_change_plan(
    body: TenantChangePlan, db: DB, ctx: CompanyBillingManager, host: TenantHost, key: IdempotencyKey = None
):
    """Upgrade (returns a checkout URL; applied after payment), downgrade (scheduled for period end)
    or switch plan during a trial (immediate)."""
    return billing_service.tenant_change_plan(
        db, ctx, body.plan_code, acknowledged=body.acknowledge_over_limit, key=key, return_host=host.hostname
    )


@router.post("/company/subscription/checkout", response_model=ChangeResult, tags=["subscription"])
def company_checkout(
    body: TenantCheckout, db: DB, ctx: CompanyBillingManager, host: TenantHost, key: IdempotencyKey = None
):
    """Pay for a plan now: convert a trial, restart a lapsed subscription, or pay for an upgrade."""
    return billing_service.tenant_checkout(db, ctx, body.plan_code, key=key, return_host=host.hostname)


@router.post("/company/billing/checkout/verify", response_model=VerifyResult, tags=["subscription"])
def company_verify_checkout(body: CheckoutVerifyIn, db: DB, ctx: CompanyBillingManager):
    """Verify Razorpay Checkout's result on the server (signature + Razorpay's own payment record)
    and apply the plan. The browser's report alone never activates anything."""
    return billing_service.verify_checkout(
        db, ctx, body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature
    )


@router.post("/company/billing/invoices/{invoice_id}/pay", response_model=CheckoutOptions, tags=["subscription"])
def company_pay_invoice(invoice_id: uuid.UUID, db: DB, ctx: CompanyBillingManager, host: TenantHost):
    """Checkout options for an open invoice of this company (e.g. a renewal)."""
    return billing_service.pay_invoice(db, ctx, invoice_id, host.hostname)


@router.post("/company/billing/payments/{payment_id}/retry", response_model=CheckoutOptions, tags=["subscription"])
def company_retry_payment(payment_id: uuid.UUID, db: DB, ctx: CompanyBillingManager):
    """Checkout options for the same pending order again (no new invoice)."""
    return billing_service.resume_checkout(db, ctx, payment_id)


@router.post("/company/billing/payments/{payment_id}/checkout-failure", status_code=204, tags=["subscription"])
def company_checkout_failure(payment_id: uuid.UUID, body: CheckoutFailureIn, db: DB, ctx: CompanyBillingManager):
    """Record that the browser's checkout was cancelled or failed (audit only; settles nothing)."""
    billing_service.record_checkout_failure(db, ctx, payment_id, body.reason, body.description)
    return Response(status_code=204)


@router.get("/company/billing/payments", response_model=Page[TenantPaymentOut], tags=["subscription"])
def company_payments(
    db: DB,
    ctx: CompanyBillingReader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """This company's payments (pending, succeeded, failed, refunded) with refunds."""
    return billing_service.list_tenant_payments(db, ctx.tenant_id, page=page, page_size=page_size)


@router.post("/company/subscription/cancel", response_model=ChangeResult, tags=["subscription"])
def company_cancel(body: TenantCancel, db: DB, ctx: CompanyBillingManager, key: IdempotencyKey = None):
    sub = subs.tenant_cancel(db, ctx, body.at_period_end, body.reason, key)
    message = (
        "Your subscription will end at the end of the current period."
        if sub.status == "cancel_at_period_end"
        else "Your subscription is cancelled. Your data stays available read-only."
    )
    return ChangeResult(action="cancelled", message=message, subscription=subs.subscription_out(db, sub))


@router.post("/company/subscription/resume", response_model=ChangeResult, tags=["subscription"])
def company_resume(db: DB, ctx: CompanyBillingManager, key: IdempotencyKey = None):
    """Withdraw a cancellation scheduled for the end of the period."""
    sub = subs.tenant_resume(db, ctx, key)
    return ChangeResult(
        action="resumed", message="Your subscription will continue.", subscription=subs.subscription_out(db, sub)
    )


@router.post("/company/subscription/simulated-checkout/{reference}", tags=["subscription"])
def complete_simulated_checkout(reference: str, body: SimulatedOutcome, db: DB, ctx: CompanyBillingManager) -> dict:
    """Development only: settle a mock checkout. Builds a signed mock webhook and feeds it
    through the same verification and processing as a real provider callback."""
    settings = get_settings()
    if settings.billing_provider != "mock" or settings.environment == "production":
        raise NotFoundError("Not found")
    payment = db.scalar(
        select(Payment).where(
            Payment.provider == "mock", Payment.provider_reference == reference, Payment.tenant_id == ctx.tenant_id
        )
    )
    if payment is None:
        raise NotFoundError("Checkout not found")
    if payment.status != "pending":
        raise ConflictError("This checkout is already settled", code="already_settled")
    headers, raw = signed_event(
        event_type=f"payment.{body.outcome}",
        payment_reference=reference,
        amount_minor=payment.amount_minor,
        currency=payment.currency,
        failure_reason="Simulated card decline" if body.outcome == "failed" else None,
    )
    status, result = webhook_service.receive(db, "mock", headers, raw)
    return {"simulated": True, "webhook_status": status, **result}


@router.get("/company/subscription/simulated-checkout/{reference}", tags=["subscription"])
def simulated_checkout_info(reference: str, db: DB, ctx: CompanyBillingManager) -> dict:
    settings = get_settings()
    if settings.billing_provider != "mock" or settings.environment == "production":
        raise NotFoundError("Not found")
    payment = db.scalar(
        select(Payment).where(
            Payment.provider == "mock", Payment.provider_reference == reference, Payment.tenant_id == ctx.tenant_id
        )
    )
    if payment is None:
        raise NotFoundError("Checkout not found")
    return {
        "reference": reference,
        "amount_minor": payment.amount_minor,
        "currency": payment.currency,
        "status": payment.status,
        "simulated": True,
    }


def _entitlement_rows(db: DB, ctx: AuthContext) -> list[EntitlementOut]:
    ents = entitlements.load(db, ctx.tenant_id)
    out = []
    for spec in FEATURES:
        d = entitlements.decide(db, ents, spec.key, permissions=ctx.permissions)
        out.append(
            EntitlementOut(
                feature_key=spec.key,
                name=spec.name,
                category=spec.category,
                allowed=d.allowed,
                reason=d.reason,
                message=d.message,
                implemented=spec.key in IMPLEMENTED_FEATURES,
                included=spec.key in ents.features,
                upgrade_plans=list(d.upgrade_plans),
                access=d.access,
            )
        )
    return out


@router.get("/company/entitlements", response_model=list[EntitlementOut], tags=["entitlements"])
def company_entitlements(db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.ORG_READ))]):
    """Every feature with the decision for this company and the signed-in user. Use it to show,
    hide or label features; the API enforces the same decisions independently."""
    return _entitlement_rows(db, ctx)


@router.get("/company/entitlements/{feature_key}", response_model=EntitlementOut, tags=["entitlements"])
def company_entitlement(feature_key: str, db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.ORG_READ))]):
    for row in _entitlement_rows(db, ctx):
        if row.feature_key == feature_key:
            return row
    raise NotFoundError("Unknown feature")


# --- webhooks ------------------------------------------------------------------------------------


async def _raw_body(request: Request) -> bytes:
    # Signatures are computed over the exact bytes received, so read them unparsed.
    return await request.body()


@router.post("/webhooks/billing/{provider}", tags=["webhooks"])
def billing_webhook(
    provider: str, request: Request, db: DB, body: Annotated[bytes, Depends(_raw_body)]
) -> JSONResponse:
    """Provider callbacks. Signature-verified, stored once per event id, processed idempotently."""
    get_provider(provider)  # 404 for unknown or unconfigured providers
    # The tenant comes from the verified event, not the request: system scope.
    rls.set_system(db, "billing webhook")
    status, result = webhook_service.receive(db, provider, dict(request.headers), body)
    return JSONResponse(result, status_code=status)
