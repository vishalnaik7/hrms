"""Checkout, invoices, payment outcomes and billing analytics.

Flow for a paid change (upgrade, paying after a trial, restarting a lapsed subscription):

1. ``tenant_change_plan`` / ``tenant_checkout`` quote the change and, in one transaction,
   create an *open* invoice with frozen line descriptions and a *pending* payment.
2. After that commit, the provider is asked for a checkout session (network call outside
   any transaction). If it fails, the invoice is voided and the payment marked failed.
3. Nothing changes for the subscription until a *verified* provider event reports the
   payment succeeded (``apply_payment_event``); the browser's return from checkout is not
   evidence. Then the plan change and status transition happen in one transaction.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.billing import subscription_service as subs
from app.billing import tax
from app.billing.lifecycle import PAYING_STATUSES, Event, Status
from app.billing.plans_service import purchasable_version
from app.billing.pricing import Line, Quote, add_interval, monthly_equivalent_minor, quote, unused_credit_minor
from app.billing.providers import NormalizedEvent, OrderCheckoutProvider, get_provider
from app.core.config import get_settings
from app.core.context import AuthContext, PlatformContext
from app.core.errors import AppError, ConflictError, NotFoundError, ValidationFailedError
from app.core.permissions import RoleCode
from app.models import (
    BillingCustomer,
    Invoice,
    InvoiceLine,
    MembershipStatus,
    Payment,
    PlanVersion,
    Refund,
    Role,
    Subscription,
    SubscriptionEvent,
    SubscriptionItem,
    Tenant,
    TenantMembership,
    TenantStatus,
    User,
)
from app.schemas.billing import (
    BillingOverview,
    ChangePreview,
    ChangeResult,
    CheckoutOptions,
    InvoiceLineOut,
    InvoiceOut,
    MoneyByCurrency,
    QuoteLineOut,
    TenantPaymentOut,
    VerifyResult,
)
from app.schemas.common import Page
from app.services import audit_service


class ProviderUnavailableError(AppError):
    status_code = 502
    code = "payment_provider_error"


class PaymentUnavailableError(ConflictError):
    code = "payments_unavailable"


# --- quoting --------------------------------------------------------------------------------


@dataclass
class ChangeQuote:
    """What a requested change would do."""

    target: PlanVersion
    direction: Literal["upgrade", "downgrade", "same", "new"]
    action: Literal["checkout", "scheduled", "immediate"]
    quote: Quote
    effective_at: datetime | None
    over_limit: list[dict]
    message: str


def _period_line(version: PlanVersion, start: datetime) -> Line:
    end = add_interval(start, version.billing_interval)
    label = {"monthly": "monthly", "yearly": "yearly", "one_time": "one-time"}[version.billing_interval]
    return Line(
        description=f"{version.plan.name} (v{version.version}), {label}",
        unit_amount_minor=version.price_minor,
        plan_version_id=version.id,
        period_start=start,
        period_end=end,
    )


def _credit_line(sub: Subscription, now: datetime, currency: str) -> Line | None:
    """Unused time on the current paid period, if it was paid through the provider."""
    current = sub.plan_version
    if (
        sub.billing_mode != "provider"
        or sub.status not in (Status.ACTIVE, Status.CANCEL_AT_PERIOD_END)
        or sub.current_period_start is None
        or sub.current_period_end is None
        or current.currency != currency
    ):
        return None
    credit = unused_credit_minor(current.price_minor, sub.current_period_start, sub.current_period_end, now)
    if credit <= 0:
        return None
    return Line(
        description=f"Unused time on {current.plan.name} (v{current.version})",
        unit_amount_minor=-credit,
        plan_version_id=current.id,
        period_start=now,
        period_end=sub.current_period_end,
    )


def taxed_quote(db: Session, tenant_id: uuid.UUID, currency: str, lines: list[Line], now: datetime) -> Quote:
    """Invoice totals with tax from the jurisdiction rules (see app.billing.tax)."""
    base = quote(currency, lines, 0)
    result = tax.calculate(db, tenant_id, base.subtotal_minor, now.date())
    return Quote(
        currency, base.lines, base.subtotal_minor, result.total_minor, base.subtotal_minor + result.total_minor
    )


def plan_change(db: Session, sub: Subscription, plan_code: str, *, now: datetime, pay_now: bool = False) -> ChangeQuote:
    """What moving to ``plan_code`` would do. ``pay_now`` (checkout) turns a trial into a paid
    subscription on the chosen plan instead of switching the trial's plan for free."""
    target = purchasable_version(db, plan_code, public_only=True)
    if target.plan.category != sub.plan_version.plan.category:
        raise ConflictError(
            "Add-on products are arranged with ConnectHiveCRM. Contact support to add them.",
            code="addon_not_self_service",
        )
    status = Status(sub.status)
    over = subs.usage.usage_against(db, sub.tenant_id, subs.target_limits(target))
    lapsed = status in (Status.CANCELLED, Status.EXPIRED, Status.PAST_DUE, Status.GRACE_PERIOD)

    if status == Status.TRIALING:
        if pay_now or target.id == sub.plan_version_id:
            return ChangeQuote(
                target,
                "same",
                "checkout",
                taxed_quote(db, sub.tenant_id, target.currency, [_period_line(target, now)], now),
                now,
                over,
                "Pay now to start your paid subscription; the trial ends when payment succeeds.",
            )
        return ChangeQuote(
            target,
            subs.direction(sub.plan_version, target),
            "immediate",
            taxed_quote(db, sub.tenant_id, target.currency, [], now),
            now,
            over,
            "Your trial continues on this plan. No charge until you subscribe.",
        )
    if lapsed:
        return ChangeQuote(
            target,
            "new",
            "checkout",
            taxed_quote(db, sub.tenant_id, target.currency, [_period_line(target, now)], now),
            now,
            over,
            "Pay to (re)start your subscription. A new billing period starts when payment succeeds.",
        )
    move = subs.direction(sub.plan_version, target)
    if move == "same":
        raise ConflictError("You are already on this plan", code="same_plan")
    if move == "upgrade":
        lines = [_period_line(target, now)]
        credit = _credit_line(sub, now, target.currency)
        if credit:
            lines.append(credit)
        return ChangeQuote(
            target,
            move,
            "checkout",
            taxed_quote(db, sub.tenant_id, target.currency, lines, now),
            now,
            over,
            "The new plan starts as soon as payment succeeds; unused time on your current plan is credited.",
        )
    return ChangeQuote(
        target,
        move,
        "scheduled",
        taxed_quote(db, sub.tenant_id, target.currency, [], now),
        sub.current_period_end,
        over,
        "The new plan starts at the end of your current billing period. Nothing changes until then.",
    )


def preview(db: Session, tenant_id: uuid.UUID, plan_code: str) -> ChangePreview:
    sub = subs.get_for_tenant(db, tenant_id)
    p = plan_change(db, sub, plan_code, now=datetime.now(UTC))
    return ChangePreview(
        plan_code=p.target.plan.code,
        plan_name=p.target.plan.name,
        direction=p.direction,
        action=p.action,
        effective_at=p.effective_at,
        currency=p.quote.currency,
        lines=[
            QuoteLineOut(
                description=line.description,
                quantity=line.quantity,
                unit_amount_minor=line.unit_amount_minor,
                amount_minor=line.amount_minor,
            )
            for line in p.quote.lines
        ],
        subtotal_minor=p.quote.subtotal_minor,
        tax_minor=p.quote.tax_minor,
        total_minor=p.quote.total_minor,
        over_limit=p.over_limit,
        message=p.message,
    )


# --- invoices -------------------------------------------------------------------------------


def next_invoice_number(db: Session, now: datetime) -> str:
    n = db.scalar(text("SELECT nextval('invoice_number_seq')"))
    return f"INV-{now.year}-{n:06d}"


def create_invoice(
    db: Session,
    sub: Subscription,
    q: Quote,
    *,
    purpose: str,
    target: PlanVersion | None,
    now: datetime,
    provider_name: str,
    simulated: bool,
) -> Invoice:
    # Tax is (re)computed and frozen at issue together with both parties' details.
    taxed = tax.calculate(db, sub.tenant_id, q.subtotal_minor, now.date())
    q = Quote(q.currency, q.lines, q.subtotal_minor, taxed.total_minor, q.subtotal_minor + taxed.total_minor)
    starts = [line.period_start for line in q.lines if line.period_start and line.unit_amount_minor > 0]
    ends = [line.period_end for line in q.lines if line.period_end and line.unit_amount_minor > 0]
    invoice = Invoice(
        tenant_id=sub.tenant_id,
        number=next_invoice_number(db, now),
        subscription_id=sub.id,
        currency=q.currency,
        subtotal_minor=q.subtotal_minor,
        tax_minor=q.tax_minor,
        total_minor=q.total_minor,
        status="open",
        purpose=purpose,
        target_plan_version_id=target.id if target else None,
        issued_at=now,
        due_at=now + timedelta(days=get_settings().billing_invoice_due_days),
        period_start=min(starts) if starts else None,
        period_end=max(ends) if ends else None,
        provider=provider_name,
        is_simulated=simulated,
        tax_lines=taxed.snapshot(),
        seller_details=taxed.seller,
        customer_details=taxed.customer,
        tax_note=taxed.note[:300],
    )
    for i, line in enumerate(q.lines):
        invoice.lines.append(
            InvoiceLine(
                position=i,
                description=line.description,
                plan_version_id=line.plan_version_id,
                quantity=line.quantity,
                unit_amount_minor=line.unit_amount_minor,
                amount_minor=line.amount_minor,
                period_start=line.period_start,
                period_end=line.period_end,
            )
        )
    for j, t in enumerate(taxed.lines):
        invoice.lines.append(
            InvoiceLine(
                position=len(q.lines) + j,
                description=f"{t.component} ({t.rate_bp / 100:g}%)",
                quantity=1,
                unit_amount_minor=t.amount_minor,
                amount_minor=t.amount_minor,
            )
        )
    db.add(invoice)
    db.flush()
    return invoice


def list_invoices(db: Session, tenant_id: uuid.UUID, *, page: int, page_size: int) -> Page[InvoiceOut]:
    total = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant_id)) or 0
    invoices = list(
        db.scalars(
            select(Invoice)
            .where(Invoice.tenant_id == tenant_id)
            .order_by(Invoice.issued_at.desc(), Invoice.number.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    latest_payment: dict[uuid.UUID | None, str] = {}
    latest_payment_id: dict[uuid.UUID | None, uuid.UUID] = {}
    refunded: dict[uuid.UUID | None, int] = {}
    if invoices:
        for invoice_id, payment_status, payment_id, refunded_minor in db.execute(
            select(Payment.invoice_id, Payment.status, Payment.id, Payment.refunded_minor)
            .where(Payment.invoice_id.in_([i.id for i in invoices]))
            .order_by(Payment.created_at)
        ):
            latest_payment[invoice_id] = payment_status
            latest_payment_id[invoice_id] = payment_id
            refunded[invoice_id] = refunded_minor
    items = [
        InvoiceOut(
            id=i.id,
            number=i.number,
            status=i.status,
            purpose=i.purpose,
            currency=i.currency,
            subtotal_minor=i.subtotal_minor,
            tax_minor=i.tax_minor,
            total_minor=i.total_minor,
            amount_paid_minor=i.amount_paid_minor,
            issued_at=i.issued_at,
            due_at=i.due_at,
            paid_at=i.paid_at,
            period_start=i.period_start,
            period_end=i.period_end,
            is_simulated=i.is_simulated,
            lines=[
                InvoiceLineOut(
                    description=line.description,
                    quantity=line.quantity,
                    unit_amount_minor=line.unit_amount_minor,
                    amount_minor=line.amount_minor,
                    period_start=line.period_start,
                    period_end=line.period_end,
                )
                for line in i.lines
            ],
            payment_status=latest_payment.get(i.id),
            payment_id=latest_payment_id.get(i.id),
            refunded_minor=refunded.get(i.id, 0),
            tax_lines=i.tax_lines,
        )
        for i in invoices
    ]
    return Page.build(items, total, page, page_size)


# --- checkout ------------------------------------------------------------------------------


def _ensure_customer(db: Session, tenant_id: uuid.UUID, provider) -> str:
    existing = db.scalar(
        select(BillingCustomer.provider_customer_id).where(
            BillingCustomer.tenant_id == tenant_id, BillingCustomer.provider == provider.name
        )
    )
    if existing:
        return existing
    tenant = db.get_one(Tenant, tenant_id)
    admin_email = db.scalar(
        select(User.email)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .join(Role, Role.id == TenantMembership.role_id)
        .where(
            TenantMembership.tenant_id == tenant_id,
            Role.code == RoleCode.COMPANY_ADMIN.value,
            Role.tenant_id.is_(None),
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
        .limit(1)
    )
    customer_id = provider.create_customer(tenant_id=str(tenant_id), name=tenant.name, email=admin_email)
    db.add(BillingCustomer(tenant_id=tenant_id, provider=provider.name, provider_customer_id=customer_id))
    return customer_id


def _start_checkout(
    db: Session, ctx: AuthContext, sub: Subscription, p: ChangeQuote, *, key: str | None, return_host: str
) -> ChangeResult:
    try:
        provider = get_provider()
    except NotFoundError:
        raise PaymentUnavailableError(
            "Online payment is not available yet. Contact ConnectHiveCRM to change your plan."
        ) from None
    now = datetime.now(UTC)
    if p.quote.total_minor == 0:
        # Nothing to pay (e.g. credit covers the upgrade): apply at once.
        _activate_paid(db, sub, p.target, now=now, source=subs.TENANT, actor_id=ctx.user_id, key=key)
        db.commit()
        return ChangeResult(
            action="applied", message="Plan changed. Nothing to pay.", subscription=subs.subscription_out(db, sub)
        )

    invoice = create_invoice(
        db,
        sub,
        p.quote,
        purpose="checkout",
        target=p.target,
        now=now,
        provider_name=provider.name,
        simulated=provider.simulated,
    )
    reference = f"pay_{uuid.uuid4().hex}"
    db.add(
        Payment(
            tenant_id=sub.tenant_id,
            invoice_id=invoice.id,
            provider=provider.name,
            provider_reference=reference,
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
            status="pending",
            is_simulated=provider.simulated,
        )
    )
    subs.record_event(
        db,
        sub,
        "checkout_started",
        source=subs.TENANT,
        actor_id=ctx.user_id,
        from_status=sub.status,
        to_status=sub.status,
        from_version=sub.plan_version_id,
        to_version=p.target.id,
        meta={
            "invoice_id": str(invoice.id),
            "total_minor": invoice.total_minor,
            "currency": invoice.currency,
            "simulated": provider.simulated,
        },
        idempotency_key=key,
    )
    db.commit()

    # Provider calls happen outside the transaction above.
    try:
        _ensure_customer(db, sub.tenant_id, provider)
        session = provider.create_checkout_session(
            payment_reference=reference,
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
            description=invoice.lines[0].description if invoice.lines else invoice.number,
            return_host=return_host,
        )
    except Exception as exc:
        db.rollback()
        invoice = db.get_one(Invoice, invoice.id)
        invoice.status = "void"
        payment = db.scalar(select(Payment).where(Payment.provider_reference == reference))
        if payment:
            payment.status, payment.failure_reason = "failed", "Could not start checkout with the provider"
        audit_service.record(
            db,
            action="billing.checkout_failed",
            resource_type="invoice",
            resource_id=invoice.id,
            tenant_id=sub.tenant_id,
            actor_user_id=ctx.user_id,
            metadata={"error": type(exc).__name__},
        )
        db.commit()
        raise ProviderUnavailableError(
            "The payment provider is not responding. No charge was made; try again later."
        ) from None
    invoice.provider_reference = session.reference
    payment = db.scalar(select(Payment).where(Payment.provider_reference == reference))
    if session.order_id and payment is not None:
        payment.provider_order_id = session.order_id
    db.commit()
    return ChangeResult(
        action="checkout",
        message="Complete payment to apply the change."
        + (" (Simulated payment: no real money moves.)" if provider.simulated else ""),
        checkout_url=session.url or None,
        checkout=checkout_options(db, ctx, payment, session.public_key) if session.order_id and payment else None,
        invoice_id=invoice.id,
        subscription=subs.subscription_out(db, sub),
    )


def checkout_options(db: Session, ctx: AuthContext, payment: Payment, public_key: str | None) -> CheckoutOptions:
    """Public checkout parameters for a pending order payment, all taken from stored records."""
    invoice = db.get_one(Invoice, payment.invoice_id)
    target = db.get(PlanVersion, invoice.target_plan_version_id) if invoice.target_plan_version_id else None
    company = db.scalar(select(Tenant.name).where(Tenant.id == payment.tenant_id)) or "ConnectHiveCRM"
    return CheckoutOptions(
        provider=payment.provider,
        key_id=public_key or "",
        order_id=payment.provider_order_id or "",
        amount_minor=payment.amount_minor,
        currency=payment.currency,
        name="ConnectHiveCRM",
        description=(invoice.lines[0].description if invoice.lines else invoice.number)[:255],
        invoice_id=invoice.id,
        invoice_number=invoice.number,
        payment_id=payment.id,
        prefill_email=ctx.email,
        plan_name=f"{target.plan.name} ({company})" if target is not None else company,
        period_start=invoice.period_start,
        period_end=invoice.period_end,
        subtotal_minor=invoice.subtotal_minor,
        tax_minor=invoice.tax_minor,
        total_minor=invoice.total_minor,
    )


def _tenant_order_payment(db: Session, ctx: AuthContext, *, order_id: str | None = None, payment_id=None) -> Payment:
    stmt = select(Payment).where(Payment.tenant_id == ctx.tenant_id, Payment.provider_order_id.is_not(None))
    stmt = stmt.where(Payment.provider_order_id == order_id) if order_id else stmt.where(Payment.id == payment_id)
    payment = db.scalar(stmt.with_for_update())
    if payment is None:
        raise NotFoundError("Payment not found")  # other companies' orders look the same as unknown ones
    return payment


def resume_checkout(db: Session, ctx: AuthContext, payment_id: uuid.UUID) -> CheckoutOptions:
    """Reopen checkout for a pending (or failed-attempt) order payment: the same order, so the same
    invoice — retrying never creates a second invoice for one purchase."""
    payment = _tenant_order_payment(db, ctx, payment_id=payment_id)
    invoice = db.get(Invoice, payment.invoice_id) if payment.invoice_id else None
    if payment.status not in ("pending", "failed") or invoice is None or invoice.status not in ("open", "draft"):
        raise ConflictError("This payment cannot be retried; start a new checkout", code="not_retryable")
    provider = get_provider(payment.provider)
    return checkout_options(db, ctx, payment, getattr(provider, "public_key", None))


def pay_invoice(db: Session, ctx: AuthContext, invoice_id: uuid.UUID, return_host: str) -> CheckoutOptions:
    """Pay an open invoice of this company (e.g. a renewal) through an embedded checkout. The amount
    is the invoice's; an order is created once and reused for retries."""
    invoice = db.scalar(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == ctx.tenant_id).with_for_update()
    )
    if invoice is None:
        raise NotFoundError("Invoice not found")
    if invoice.status != "open":
        raise ConflictError("Only an open invoice can be paid", code="not_payable")
    try:
        provider = get_provider()
    except NotFoundError:
        raise PaymentUnavailableError("Online payment is not available yet.") from None
    payment = db.scalar(
        select(Payment)
        .where(Payment.invoice_id == invoice.id, Payment.status.in_(("pending", "failed")))
        .order_by(Payment.created_at.desc())
        .with_for_update()
    )
    if payment is None or payment.provider != provider.name:
        payment = Payment(
            tenant_id=ctx.tenant_id,
            invoice_id=invoice.id,
            provider=provider.name,
            provider_reference=f"pay_{uuid.uuid4().hex}",
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
            status="pending",
            is_simulated=provider.simulated,
        )
        db.add(payment)
        db.flush()
    if not payment.provider_order_id:
        reference, payment_id = payment.provider_reference, payment.id
        db.commit()  # no lock held during the provider call
        session = provider.create_checkout_session(
            payment_reference=reference,
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
            description=invoice.lines[0].description if invoice.lines else invoice.number,
            return_host=return_host,
        )
        if not session.order_id:
            raise PaymentUnavailableError("This payment provider has no embedded checkout.")
        payment = db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
        assert payment is not None
        payment.provider_order_id = session.order_id
    audit_service.record(
        db, ctx=ctx, action="billing.invoice_checkout", resource_type="invoice", resource_id=invoice.id
    )
    db.commit()
    return checkout_options(db, ctx, payment, getattr(provider, "public_key", None))


def record_checkout_failure(
    db: Session, ctx: AuthContext, payment_id: uuid.UUID, reason: str, description: str | None
) -> None:
    """The browser reports a cancelled or failed checkout. Nothing is settled from this: a payment
    only fails or succeeds from Razorpay's own records; this is recorded for the audit trail."""
    payment = _tenant_order_payment(db, ctx, payment_id=payment_id)
    audit_service.record(
        db,
        ctx=ctx,
        action=f"billing.checkout_{reason}",
        resource_type="payment",
        resource_id=payment.id,
        metadata={"order_id": payment.provider_order_id, "description": (description or "")[:200]},
    )
    db.commit()


def verify_checkout(db: Session, ctx: AuthContext, order_id: str, payment_id: str, signature: str) -> VerifyResult:
    """Verify a Razorpay Checkout result on the server and settle the payment.

    1. the order must be one of this company's pending order payments;
    2. ``razorpay_signature`` must equal HMAC-SHA256(key secret, order_id|payment_id);
    3. the payment fetched from Razorpay must belong to that order with the expected amount and
       currency; an authorized payment is captured; only ``captured`` counts as paid.
    Then the same ``apply_payment_event`` as for webhooks runs (idempotent: a webhook or a second
    verification for the same payment changes nothing)."""
    payment = _tenant_order_payment(db, ctx, order_id=order_id)
    provider = get_provider(payment.provider)
    sub = subs.get_for_tenant(db, ctx.tenant_id)

    def result(status: Literal["succeeded", "pending", "failed"], message: str) -> VerifyResult:
        return VerifyResult(status=status, message=message, subscription=subs.subscription_out(db, sub))

    if not isinstance(provider, OrderCheckoutProvider) or not provider.verify_checkout_signature(
        order_id, payment_id, signature
    ):
        audit_service.record(
            db, ctx=ctx, action="billing.checkout_signature_invalid", resource_type="payment", resource_id=payment.id
        )
        db.commit()
        raise ValidationFailedError("The payment could not be verified", code="invalid_signature")
    if payment.status == "succeeded" and payment.provider_payment_id == payment_id:
        db.commit()
        return result("succeeded", "Payment already verified.")
    db.commit()  # release the row lock before calling Razorpay
    remote = provider.fetch_payment(payment_id)
    payment = _tenant_order_payment(db, ctx, order_id=order_id)
    if (
        remote.get("order_id") != order_id
        or int(remote.get("amount", -1)) != payment.amount_minor
        or str(remote.get("currency")) != payment.currency
    ):
        audit_service.record(
            db,
            ctx=ctx,
            action="billing.amount_mismatch",
            resource_type="payment",
            resource_id=payment.id,
            metadata={
                "expected": payment.amount_minor,
                "reported": remote.get("amount"),
                "order_ok": remote.get("order_id") == order_id,
            },
        )
        db.commit()
        raise ConflictError("The payment does not match this order", code="payment_mismatch")
    status = str(remote.get("status"))
    if status == "authorized":
        db.commit()
        try:
            remote = provider.capture(payment_id, payment.amount_minor, payment.currency)
        except AppError:
            # Razorpay's auto-capture (or a webhook-triggered capture) may have won the race, which
            # makes our capture fail: read the payment again and trust Razorpay's current status.
            remote = provider.fetch_payment(payment_id)
        payment = _tenant_order_payment(db, ctx, order_id=order_id)
        if int(remote.get("amount", -1)) != payment.amount_minor or remote.get("order_id", order_id) != order_id:
            db.commit()
            raise ConflictError("The payment does not match this order", code="payment_mismatch")
        status = str(remote.get("status"))
    now = datetime.now(UTC)
    if status == "captured":
        outcome = apply_payment_event(
            db,
            payment.provider,
            NormalizedEvent(
                event_id=f"verify:{payment_id}",
                type="payment.succeeded",
                occurred_at=now,
                payment_reference=payment.provider_reference,
                amount_minor=int(remote["amount"]),
                currency=str(remote["currency"]),
                failure_reason=None,
                simulated=False,
                provider_payment_id=payment_id,
                provider_order_id=order_id,
            ),
        )
        audit_service.record(
            db,
            ctx=ctx,
            action="billing.checkout_verified",
            resource_type="payment",
            resource_id=payment.id,
            metadata={"outcome": outcome, "provider_payment_id": payment_id},
        )
        db.commit()
        db.refresh(sub)
        return result("succeeded", "Payment received. Your plan is active.")
    if status == "failed":
        # Razorpay's own record says failed (fetched with our secret): record it; the order can be
        # paid again with "Retry".
        reason = str(remote.get("error_description") or "The payment failed")[:300]
        apply_payment_event(
            db,
            payment.provider,
            NormalizedEvent(
                event_id=f"verify:{payment_id}",
                type="payment.failed",
                occurred_at=now,
                payment_reference=payment.provider_reference,
                amount_minor=None,
                currency=None,
                failure_reason=reason,
                simulated=False,
                provider_payment_id=payment_id,
                provider_order_id=order_id,
            ),
        )
        db.commit()
        return result("failed", reason + ". You can try again.")
    db.commit()
    return result("pending", "The payment is not complete yet. It will be applied when Razorpay confirms it.")


def list_tenant_payments(db: Session, tenant_id: uuid.UUID, *, page: int, page_size: int) -> Page[TenantPaymentOut]:
    total = db.scalar(select(func.count()).select_from(Payment).where(Payment.tenant_id == tenant_id)) or 0
    rows = db.execute(
        select(Payment, Invoice.number, Invoice.status)
        .outerjoin(Invoice, Invoice.id == Payment.invoice_id)
        .where(Payment.tenant_id == tenant_id)
        .order_by(Payment.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    refunds: dict[uuid.UUID, list[dict]] = {}
    ids = [p.id for p, _n, _s in rows]
    if ids:
        for r in db.scalars(select(Refund).where(Refund.payment_id.in_(ids)).order_by(Refund.created_at)):
            refunds.setdefault(r.payment_id, []).append(
                {"amount_minor": r.amount_minor, "status": r.status, "created_at": r.created_at}
            )
    items = [
        TenantPaymentOut(
            id=p.id,
            created_at=p.created_at,
            status=p.status,
            amount_minor=p.amount_minor,
            currency=p.currency,
            refunded_minor=p.refunded_minor,
            invoice_id=p.invoice_id,
            invoice_number=number,
            provider=p.provider,
            provider_order_id=p.provider_order_id,
            provider_payment_id=p.provider_payment_id,
            failure_reason=p.failure_reason,
            is_simulated=p.is_simulated,
            can_retry=bool(p.provider_order_id)
            and p.status in ("pending", "failed")
            and inv_status in ("open", "draft"),
            refunds=refunds.get(p.id, []),
        )
        for p, number, inv_status in rows
    ]
    return Page.build(items, total, page, page_size)


def _existing_checkout(db: Session, sub: Subscription, key: str | None) -> ChangeResult | None:
    seen = subs.find_idempotent(db, sub, key)
    if seen is None:
        return None
    invoice_id = (seen.meta or {}).get("invoice_id")
    return ChangeResult(
        action="checkout" if invoice_id else "applied",
        message="This request was already received.",
        invoice_id=uuid.UUID(invoice_id) if invoice_id else None,
        subscription=subs.subscription_out(db, sub),
    )


def tenant_change_plan(
    db: Session, ctx: AuthContext, plan_code: str, *, acknowledged: bool, key: str | None, return_host: str
) -> ChangeResult:
    sub = subs.get_for_tenant(db, ctx.tenant_id, lock=True)
    subs.require_self_service(sub)
    if (done := _existing_checkout(db, sub, key)) is not None:
        return done
    now = datetime.now(UTC)
    p = plan_change(db, sub, plan_code, now=now)
    if p.direction == "downgrade" or p.action == "immediate":
        subs.check_over_limit(db, sub.tenant_id, p.target, acknowledged)
    if p.action == "immediate":
        subs.change_plan_now(
            db, sub, p.target, now=now, source=subs.TENANT, actor_id=ctx.user_id, reason=None, idempotency_key=key
        )
        db.commit()
        return ChangeResult(action="applied", message=p.message, subscription=subs.subscription_out(db, sub))
    if p.action == "scheduled":
        subs.schedule_plan(
            db, sub, p.target, source=subs.TENANT, actor_id=ctx.user_id, reason=None, idempotency_key=key
        )
        db.commit()
        return ChangeResult(action="scheduled", message=p.message, subscription=subs.subscription_out(db, sub))
    return _start_checkout(db, ctx, sub, p, key=key, return_host=return_host)


def tenant_checkout(
    db: Session, ctx: AuthContext, plan_code: str, *, key: str | None, return_host: str
) -> ChangeResult:
    """Pay for a plan now: end a trial, restart a lapsed subscription, or upgrade."""
    sub = subs.get_for_tenant(db, ctx.tenant_id, lock=True)
    subs.require_self_service(sub)
    if (done := _existing_checkout(db, sub, key)) is not None:
        return done
    p = plan_change(db, sub, plan_code, now=datetime.now(UTC), pay_now=True)
    if p.action != "checkout":
        raise ConflictError(p.message + " Use change plan instead.", code="no_payment_needed")
    subs.check_over_limit(db, sub.tenant_id, p.target, acknowledged=True)
    return _start_checkout(db, ctx, sub, p, key=key, return_host=return_host)


# --- payment outcomes -----------------------------------------------------------------------


def _activate_paid(
    db: Session,
    sub: Subscription,
    target: PlanVersion,
    *,
    now: datetime,
    source: str,
    actor_id: uuid.UUID | None = None,
    key: str | None = None,
) -> None:
    """A paid checkout succeeded: put the company on ``target`` with a fresh billing period."""
    if target.id != sub.plan_version_id:
        subs.change_plan_now(
            db, sub, target, now=now, source=source, actor_id=actor_id, reason=None, idempotency_key=key
        )
        key = None
    sub.billing_mode = "provider"
    sub.pending_plan_version_id = None
    sub.trial_ends_at = None
    subs.start_period(sub, target, now)
    status = Status(sub.status)
    event = {
        Status.TRIALING: Event.ACTIVATE,
        Status.PAST_DUE: Event.PAYMENT_SUCCEEDED,
        Status.GRACE_PERIOD: Event.PAYMENT_SUCCEEDED,
        Status.CANCELLED: Event.REACTIVATE,
        Status.EXPIRED: Event.REACTIVATE,
        Status.CANCEL_AT_PERIOD_END: Event.UNDO_CANCEL,
    }.get(status)
    if event is not None:
        subs.apply(db, sub, event, source=source, now=now, actor_id=actor_id, idempotency_key=key)
    elif status == Status.SUSPENDED:
        sub.status_before_suspension = Status.ACTIVE.value  # paid; restored when the suspension is lifted
    elif key:
        subs.record_event(
            db,
            sub,
            "paid",
            source=source,
            actor_id=actor_id,
            idempotency_key=key,
            from_status=sub.status,
            to_status=sub.status,
        )


def apply_payment_event(db: Session, provider_name: str, event: NormalizedEvent) -> str:
    """Apply a verified provider event. Returns 'processed' or 'ignored: <why>'. Caller commits.

    Ordering rules: a payment only moves forward (pending → succeeded/failed, failed →
    succeeded on a later retry, succeeded → refunded). A late 'failed' for a payment that
    already succeeded is ignored, and a renewal failure older than the last applied provider
    event cannot push an active subscription back to past due.
    """
    payment = db.scalar(
        select(Payment)
        .where(Payment.provider == provider_name, Payment.provider_reference == event.payment_reference)
        .with_for_update()
    )
    if payment is None and event.provider_order_id:
        # Razorpay order events identify our payment by the order id (Phase 12).
        payment = db.scalar(
            select(Payment)
            .where(Payment.provider == provider_name, Payment.provider_order_id == event.provider_order_id)
            .with_for_update()
        )
    if payment is None and event.provider_payment_id and event.type.startswith("refund."):
        # Refund events identify the payment by the provider's payment id.
        payment = db.scalar(
            select(Payment)
            .where(Payment.provider == provider_name, Payment.provider_payment_id == event.provider_payment_id)
            .with_for_update()
        )
    if payment is None:
        return "ignored: unknown payment"
    invoice = db.get(Invoice, payment.invoice_id) if payment.invoice_id else None
    sub = subs.get_for_tenant(db, payment.tenant_id, lock=True)
    now = event.occurred_at

    if event.type == "payment.succeeded":
        if payment.status == "succeeded":
            return "ignored: already succeeded"
        if payment.status == "refunded":
            return "ignored: already refunded"
        if event.amount_minor is not None and (
            event.amount_minor != payment.amount_minor or event.currency != payment.currency
        ):
            audit_service.record(
                db,
                action="billing.amount_mismatch",
                resource_type="payment",
                resource_id=payment.id,
                tenant_id=payment.tenant_id,
                metadata={"expected": payment.amount_minor, "event_amount": event.amount_minor},
            )
            return "ignored: amount mismatch"
        payment.status, payment.succeeded_at, payment.failure_reason = "succeeded", now, None
        if event.provider_payment_id:
            payment.provider_payment_id = event.provider_payment_id[:120]
        if invoice:
            invoice.status, invoice.amount_paid_minor, invoice.paid_at = "paid", invoice.total_minor, now
        if invoice and invoice.purpose == "checkout" and invoice.target_plan_version_id:
            target = db.get_one(PlanVersion, invoice.target_plan_version_id)
            _activate_paid(db, sub, target, now=now, source=subs.WEBHOOK)
        elif invoice and invoice.purpose == "renewal":
            if sub.status in (Status.PAST_DUE, Status.GRACE_PERIOD):
                subs.apply(db, sub, Event.PAYMENT_SUCCEEDED, source=subs.WEBHOOK, now=now)
            if (
                invoice.period_start
                and invoice.period_end
                and (sub.current_period_end is None or invoice.period_end > sub.current_period_end)
            ):
                sub.current_period_start, sub.current_period_end = invoice.period_start, invoice.period_end
                subs.record_event(
                    db,
                    sub,
                    Event.RENEW.value,
                    source=subs.WEBHOOK,
                    from_status=sub.status,
                    to_status=sub.status,
                    meta={"invoice": invoice.number, "period_end": invoice.period_end.isoformat()},
                )
        subs.record_event(
            db,
            sub,
            "payment_succeeded",
            source=subs.WEBHOOK,
            from_status=sub.status,
            to_status=sub.status,
            meta={
                "invoice": invoice.number if invoice else None,
                "amount_minor": payment.amount_minor,
                "currency": payment.currency,
                "simulated": payment.is_simulated,
            },
        )
    elif event.type == "payment.failed":
        if payment.status in ("succeeded", "refunded"):
            return "ignored: payment already settled"
        payment.status, payment.failure_reason = "failed", (event.failure_reason or "Payment failed")[:300]
        stale = sub.last_provider_event_at is not None and now < sub.last_provider_event_at
        if invoice and invoice.purpose == "checkout" and not payment.provider_order_id:
            # Payment links end with one failure; a Razorpay order can still be paid on retry,
            # so its invoice stays open.
            invoice.status = "void"
        elif (
            invoice
            and invoice.purpose == "renewal"
            and not stale
            and sub.status in (Status.ACTIVE, Status.CANCEL_AT_PERIOD_END)
        ):
            subs.apply(db, sub, Event.PAYMENT_FAILED, source=subs.WEBHOOK, now=now, reason=payment.failure_reason)
        subs.record_event(
            db,
            sub,
            "payment_failed",
            source=subs.WEBHOOK,
            from_status=sub.status,
            to_status=sub.status,
            reason=payment.failure_reason,
            meta={"invoice": invoice.number if invoice else None, "stale": stale},
        )
    elif event.type == "payment.refunded":
        if payment.status != "succeeded":
            return "ignored: refund for a payment that did not succeed"
        payment.status = "refunded"
        subs.record_event(
            db,
            sub,
            "payment_refunded",
            source=subs.WEBHOOK,
            from_status=sub.status,
            to_status=sub.status,
            meta={"invoice": invoice.number if invoice else None, "amount_minor": payment.amount_minor},
        )
    elif event.type in ("refund.succeeded", "refund.failed"):
        result = _apply_refund_event(db, payment, event)
        if result != "processed":
            return result
    else:
        return f"ignored: unhandled event type {event.type}"
    if sub.last_provider_event_at is None or now > sub.last_provider_event_at:
        sub.last_provider_event_at = now
    return "processed"


# --- refunds --------------------------------------------------------------------------------


def _apply_refund_event(db: Session, payment: Payment, event: NormalizedEvent) -> str:
    """A verified refund outcome. Matches our refund by the echoed receipt (our refund id) or the
    provider's refund id; only this changes a refund to succeeded or failed."""
    refund = None
    if event.refund_receipt:
        try:
            refund = db.scalar(
                select(Refund)
                .where(Refund.id == uuid.UUID(event.refund_receipt), Refund.payment_id == payment.id)
                .with_for_update()
            )
        except ValueError:
            refund = None
    if refund is None and event.provider_refund_id:
        refund = db.scalar(
            select(Refund)
            .where(Refund.provider_refund_id == event.provider_refund_id, Refund.payment_id == payment.id)
            .with_for_update()
        )
    if refund is None:
        return "ignored: unknown refund"
    if refund.status in ("succeeded", "failed"):
        return "ignored: refund already settled"
    if event.amount_minor is not None and event.amount_minor != refund.amount_minor:
        return "ignored: refund amount mismatch"
    now = event.occurred_at
    if event.provider_refund_id:
        refund.provider_refund_id = event.provider_refund_id[:120]
    if event.type == "refund.succeeded":
        refund.status, refund.completed_at = "succeeded", now
        payment.refunded_minor += refund.amount_minor
        if payment.refunded_minor >= payment.amount_minor:
            payment.status = "refunded"
    else:
        refund.status, refund.completed_at = "failed", now
        refund.failure_reason = (event.failure_reason or "The provider could not process the refund")[:300]
    audit_service.record(
        db,
        action=f"billing.refund_{refund.status}",
        resource_type="refund",
        resource_id=refund.id,
        tenant_id=payment.tenant_id,
        metadata={"payment_id": str(payment.id), "amount_minor": refund.amount_minor, "currency": refund.currency},
    )
    return "processed"


def refundable_minor(db: Session, payment: Payment) -> int:
    """Amount not yet refunded or being refunded."""
    reserved = (
        db.scalar(
            select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
                Refund.payment_id == payment.id, Refund.status.in_(("requested", "pending", "succeeded"))
            )
        )
        or 0
    )
    return max(payment.amount_minor - int(reserved), 0)


def request_refund(
    db: Session,
    ctx: PlatformContext,
    payment_id: uuid.UUID,
    *,
    amount_minor: int,
    reason: str,
    idempotency_key: str,
) -> Refund:
    """Ask the provider to refund (part of) a succeeded payment. The refund is ``pending`` until the
    provider's verified webhook says it succeeded or failed; a retry with the same idempotency key
    returns the same refund instead of creating another."""
    payment = db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None:
        raise NotFoundError("Payment not found")
    existing = db.scalar(
        select(Refund).where(Refund.payment_id == payment.id, Refund.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing
    if payment.status != "succeeded":
        raise ConflictError("Only succeeded payments can be refunded", code="not_refundable")
    if amount_minor <= 0 or amount_minor > refundable_minor(db, payment):
        raise ConflictError(
            f"At most {refundable_minor(db, payment)} (minor units) can still be refunded", code="refund_too_large"
        )
    provider = get_provider(payment.provider)
    refund = Refund(
        tenant_id=payment.tenant_id,
        payment_id=payment.id,
        amount_minor=amount_minor,
        currency=payment.currency,
        reason=reason.strip()[:300],
        idempotency_key=idempotency_key[:80],
        is_simulated=payment.is_simulated,
        requested_by=ctx.user_id,
    )
    db.add(refund)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="billing.refund_requested",
        resource_type="refund",
        resource_id=refund.id,
        metadata={"payment_id": str(payment.id), "amount_minor": amount_minor, "currency": payment.currency},
    )
    db.commit()  # recorded before calling the provider: a crash cannot lose the request
    try:
        result = provider.refund(
            payment_reference=payment.provider_reference,
            amount_minor=amount_minor,
            provider_payment_id=payment.provider_payment_id or "",
            receipt=str(refund.id),
        )
    except AppError as exc:
        refund = db.get_one(Refund, refund.id)
        refund.status, refund.failure_reason = "failed", exc.message[:300]
        db.commit()
        return refund
    refund = db.get_one(Refund, refund.id)
    refund.status = "pending"
    if result and result.get("id"):
        refund.provider_refund_id = str(result["id"])[:120]
    db.commit()
    return refund


# --- analytics ------------------------------------------------------------------------------


def _money(rows) -> list[MoneyByCurrency]:
    return [MoneyByCurrency(currency=c, amount_minor=int(a)) for c, a in rows if a]


def overview(db: Session) -> BillingOverview:
    now = datetime.now(UTC)
    by_status: dict[str, int] = {
        status: n for status, n in db.execute(select(Subscription.status, func.count()).group_by(Subscription.status))
    }
    tenants_total = db.scalar(select(func.count()).select_from(Tenant)) or 0
    tenants_inactive = (
        db.scalar(select(func.count()).select_from(Tenant).where(Tenant.status != TenantStatus.ACTIVE)) or 0
    )

    # Contracted MRR (estimate): paying provider-billed subscriptions whose latest paid
    # invoice was a real (not simulated) payment.
    real_paid = (
        select(Invoice.subscription_id)
        .where(Invoice.status == "paid", Invoice.is_simulated.is_(False), Invoice.total_minor > 0)
        .distinct()
        .subquery()
    )
    rows = db.execute(
        select(
            SubscriptionItem.currency,
            SubscriptionItem.unit_price_minor,
            SubscriptionItem.quantity,
            PlanVersion.billing_interval,
        )
        .join(Subscription, Subscription.id == SubscriptionItem.subscription_id)
        .join(PlanVersion, PlanVersion.id == SubscriptionItem.plan_version_id)
        .join(real_paid, real_paid.c.subscription_id == Subscription.id)
        .where(
            SubscriptionItem.ended_at.is_(None),
            Subscription.billing_mode == "provider",
            Subscription.status.in_([s.value for s in PAYING_STATUSES]),
        )
    ).all()
    mrr: dict[str, int] = {}
    for currency, price, qty, interval in rows:
        mrr[currency] = mrr.get(currency, 0) + monthly_equivalent_minor(price * qty, interval)

    since = now - timedelta(days=30)
    collected = db.execute(
        select(Payment.currency, Payment.is_simulated, func.sum(Payment.amount_minor))
        .where(Payment.status == "succeeded", Payment.succeeded_at >= since)
        .group_by(Payment.currency, Payment.is_simulated)
    ).all()
    recent = db.execute(
        select(SubscriptionEvent, Tenant.name)
        .join(Tenant, Tenant.id == SubscriptionEvent.tenant_id)
        .order_by(SubscriptionEvent.created_at.desc(), SubscriptionEvent.id.desc())
        .limit(20)
    ).all()
    return BillingOverview(
        tenants_total=tenants_total,
        tenants_inactive=tenants_inactive,
        by_status={s.value: by_status.get(s.value, 0) for s in Status},
        mrr_estimate=_money(sorted(mrr.items())),
        arr_estimate=_money(sorted((c, v * 12) for c, v in mrr.items())),
        collected_30d=_money((c, a) for c, sim, a in collected if not sim),
        simulated_collected_30d=_money((c, a) for c, sim, a in collected if sim),
        simulated_billing=get_settings().billing_provider == "mock",
        recent_events=[
            {
                "tenant": name,
                "event_type": e.event_type,
                "to_status": e.to_status,
                "source": e.source,
                "created_at": e.created_at.isoformat(),
            }
            for e, name in recent
        ],
        generated_at=now,
    )
