"""Time-based billing work: trial expiry, renewals, dunning, scheduled changes.

``run_due(db, now)`` is idempotent and safe to run as often as you like (cron, a
Kubernetes CronJob, or ``python -m app.scripts.billing_jobs --loop 300``). A PostgreSQL
advisory lock ensures only one runner works at a time. Each subscription is handled in
its own transaction so one failure does not block the rest.

Per subscription, in order:
- trialing, trial ended            → expired (paying ends the trial earlier, via webhook)
- past_due for PAST_DUE_DAYS       → grace_period (read-only)
- grace period over                → expired
- cancel_at_period_end, period over → cancelled
- active, period over:
    * manual billing with a fixed term → renews automatically (no invoice)
    * provider billing → scheduled downgrade applied, renewal invoice issued once per
      period and charged off-session; the outcome arrives as a payment event
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.billing import subscription_service as subs
from app.billing import usage, webhook_service
from app.billing.billing_service import _ensure_customer, create_invoice
from app.billing.lifecycle import Event, Status
from app.billing.pricing import Line, add_interval, quote
from app.billing.providers import get_provider
from app.billing.providers.mock import signed_event
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import Invoice, Payment, PlanVersion, Subscription

log = logging.getLogger(__name__)
LOCK_KEY = 820461  # arbitrary, constant advisory-lock id for the billing job


@dataclass
class JobReport:
    trials_expired: int = 0
    entered_grace: int = 0
    expired: int = 0
    cancelled: int = 0
    renewed_manual: int = 0
    renewal_invoices: int = 0
    downgrades_applied: int = 0
    webhooks_retried: int = 0
    usage_corrections: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_locked: bool = False


def _renew_provider(db: Session, sub: Subscription, now: datetime, report: JobReport) -> None:
    assert sub.current_period_end is not None
    period_start = sub.current_period_end
    if sub.pending_plan_version_id:
        target = db.get_one(PlanVersion, sub.pending_plan_version_id)
        subs.change_plan_now(
            db,
            sub,
            target,
            now=period_start,
            source=subs.SYSTEM,
            actor_id=None,
            reason="Scheduled plan change at period end",
        )
        report.downgrades_applied += 1
    version = sub.plan_version
    period_end = add_interval(period_start, version.billing_interval)
    if period_end is None:  # one-time plan: nothing to renew
        sub.current_period_end = None
        return
    already = db.scalar(
        select(Invoice.id).where(
            Invoice.subscription_id == sub.id, Invoice.purpose == "renewal", Invoice.period_start == period_start
        )
    )
    if already:
        # Providers that cannot charge off-session (Razorpay Orders): the company pays the renewal
        # invoice through checkout. Unpaid after RENEWAL_PAYMENT_DAYS, normal dunning starts.
        inv = db.get_one(Invoice, already)
        due = inv.issued_at + timedelta(days=get_settings().renewal_payment_days)
        if inv.status == "open" and Status(sub.status) == Status.ACTIVE and due <= now:
            subs.apply(db, sub, Event.PAYMENT_FAILED, source=subs.SYSTEM, now=now, reason="Renewal invoice not paid")
            db.commit()
        return
    provider = get_provider()
    line = Line(
        f"{version.plan.name} (v{version.version}), renewal",
        version.price_minor,
        1,
        version.id,
        period_start,
        period_end,
    )
    invoice = create_invoice(
        db,
        sub,
        quote(version.currency, [line], 0),  # tax is added from the jurisdiction rules at issue
        purpose="renewal",
        target=version,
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
        "renewal_invoiced",
        source=subs.SYSTEM,
        from_status=sub.status,
        to_status=sub.status,
        meta={"invoice": invoice.number, "total_minor": invoice.total_minor},
    )
    db.commit()
    report.renewal_invoices += 1
    customer = _ensure_customer(db, sub.tenant_id, provider)
    db.commit()
    try:
        provider.charge(
            customer_id=customer,
            payment_reference=reference,
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
        )
    except AppError as exc:
        # E.g. Razorpay Payment Links cannot charge off-session: the invoice stays open (pending
        # payment) and normal dunning applies; the company pays it through a checkout.
        subs.record_event(
            db,
            sub,
            "renewal_charge_unavailable",
            source=subs.SYSTEM,
            from_status=sub.status,
            to_status=sub.status,
            reason=exc.message[:300],
            meta={"invoice": invoice.number},
        )
        db.commit()
        return
    if provider.name == "mock":
        outcome = get_settings().mock_renewal_outcome
        headers, body = signed_event(
            event_type=f"payment.{outcome}",
            payment_reference=reference,
            amount_minor=invoice.total_minor,
            currency=invoice.currency,
            failure_reason="Simulated card decline" if outcome == "failed" else None,
            occurred_at=now,
        )
        webhook_service.receive(db, "mock", headers, body)


def _handle(db: Session, sub: Subscription, now: datetime, report: JobReport) -> None:
    settings = get_settings()
    status = Status(sub.status)
    if status == Status.TRIALING and sub.trial_ends_at and sub.trial_ends_at <= now:
        subs.apply(db, sub, Event.TRIAL_EXPIRED, source=subs.SYSTEM, now=now, reason="Trial ended without payment")
        report.trials_expired += 1
    elif (
        status == Status.PAST_DUE
        and sub.past_due_since
        and sub.past_due_since + timedelta(days=settings.past_due_days) <= now
    ):
        subs.apply(db, sub, Event.ENTER_GRACE, source=subs.SYSTEM, now=now, reason="Payment still outstanding")
        report.entered_grace += 1
    elif status == Status.GRACE_PERIOD and sub.grace_ends_at and sub.grace_ends_at <= now:
        subs.apply(db, sub, Event.GRACE_EXPIRED, source=subs.SYSTEM, now=now, reason="Grace period ended unpaid")
        report.expired += 1
    elif status == Status.CANCEL_AT_PERIOD_END and sub.current_period_end and sub.current_period_end <= now:
        subs.apply(db, sub, Event.PERIOD_ENDED_CANCELLED, source=subs.SYSTEM, now=now)
        report.cancelled += 1
    elif status == Status.ACTIVE and sub.current_period_end and sub.current_period_end <= now:
        if sub.billing_mode == "manual":
            start = sub.current_period_end
            if sub.pending_plan_version_id:
                target = db.get_one(PlanVersion, sub.pending_plan_version_id)
                subs.change_plan_now(
                    db,
                    sub,
                    target,
                    now=start,
                    source=subs.SYSTEM,
                    actor_id=None,
                    reason="Scheduled plan change at period end",
                )
                report.downgrades_applied += 1
            # Fixed manual terms roll over on the same plan without an invoice.
            span = sub.current_period_end - (sub.current_period_start or sub.current_period_end)
            sub.current_period_start, sub.current_period_end = start, start + span if span.total_seconds() > 0 else None
            subs.record_event(
                db, sub, Event.RENEW.value, source=subs.SYSTEM, from_status=sub.status, to_status=sub.status
            )
            report.renewed_manual += 1
        else:
            _renew_provider(db, sub, now, report)
            return
    else:
        return
    db.commit()


def run_due(db: Session, now: datetime | None = None, *, batch: int = 500) -> JobReport:
    now = now or datetime.now(UTC)
    report = JobReport()
    if not db.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}):
        report.skipped_locked = True
        return report
    try:
        due = list(
            db.scalars(
                select(Subscription.id)
                .where(
                    or_(
                        (Subscription.status == Status.TRIALING) & (Subscription.trial_ends_at <= now),
                        (Subscription.status == Status.PAST_DUE)
                        & (Subscription.past_due_since <= now - timedelta(days=get_settings().past_due_days)),
                        (Subscription.status == Status.GRACE_PERIOD) & (Subscription.grace_ends_at <= now),
                        Subscription.status.in_([Status.ACTIVE, Status.CANCEL_AT_PERIOD_END])
                        & (Subscription.current_period_end <= now),
                    )
                )
                .order_by(Subscription.updated_at)
                .limit(batch)
            )
        )
        for sub_id in due:
            try:
                sub = subs.get_by_id(db, sub_id, lock=True)
                _handle(db, sub, now, report)
            except Exception as exc:
                db.rollback()
                log.exception("billing job failed for subscription", extra={"subscription_id": str(sub_id)})
                report.errors.append(f"{sub_id}: {type(exc).__name__}")
        report.webhooks_retried = webhook_service.retry_failed(db)
        report.usage_corrections = usage.reconcile(db)
        db.commit()
    finally:
        db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
        db.commit()
    return report
