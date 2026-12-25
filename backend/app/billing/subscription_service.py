"""Subscription lifecycle: creation, status changes, plan changes, overrides.

Every status change goes through ``lifecycle.transition`` and writes a
``subscription_events`` row plus an audit entry in the same transaction. Operations that
accept an Idempotency-Key record it on their event; a repeated request with the same key
returns the current state without applying the change again.

Policies:
- Platform owners may assign any active plan (public or not), immediately or at period
  end, but must give a reason; manual assignments do not create charges.
- Companies self-serve only on their base (HRMS) plan and only when billed through the
  provider. Upgrades need payment first (see billing_service); downgrades are scheduled
  for the end of the current period; changes during a trial apply at once, free.
- A downgrade whose limits are below current usage needs explicit acknowledgement. No data
  is removed: usage above a limit only blocks new records of that kind.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.billing import lifecycle, usage
from app.billing.features import LIMIT_KEYS
from app.billing.lifecycle import ACCESS_BY_STATUS, Event, Status
from app.billing.plans_service import assert_assignable, purchasable_version
from app.billing.pricing import add_interval, monthly_equivalent_minor
from app.billing.providers import provider_configured
from app.core.config import get_settings
from app.core.context import AuthContext, PlatformContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models import (
    Feature,
    PlanVersion,
    Subscription,
    SubscriptionEvent,
    SubscriptionItem,
    Tenant,
    TenantEntitlementOverride,
    User,
)
from app.schemas.billing import (
    ExtendTrial,
    OverrideCreate,
    OverrideOut,
    PlanRef,
    PlatformCancel,
    PlatformChangePlan,
    SubscriptionDetail,
    SubscriptionEventOut,
    SubscriptionItemOut,
    SubscriptionOut,
    UsageLineOut,
)
from app.services import audit_service

PLATFORM, TENANT, SYSTEM, WEBHOOK = "platform", "tenant", "system", "webhook"

CANCELLATION_POLICY = (
    "Cancelling keeps full access until the end of the current billing period; after that the "
    "account becomes read-only and no further charges are made. You can resume before the period "
    "ends. A trial cancelled early ends at once. Your data is never deleted because a subscription ends."
)


class ManagedSubscriptionError(ConflictError):
    code = "managed_subscription"


# --- reading ------------------------------------------------------------------------------


def plan_ref(version: PlanVersion) -> PlanRef:
    return PlanRef(
        plan_id=version.plan_id,
        plan_version_id=version.id,
        code=version.plan.code,
        name=version.plan.name,
        category=version.plan.category,
        version=version.version,
        billing_interval=version.billing_interval,
        currency=version.currency,
        price_minor=version.price_minor,
    )


def subscription_out(db: Session, sub: Subscription) -> SubscriptionOut:
    items = db.scalars(
        select(SubscriptionItem)
        .where(SubscriptionItem.subscription_id == sub.id)
        .order_by(SubscriptionItem.ended_at.is_not(None), SubscriptionItem.started_at.desc())
    ).all()
    return SubscriptionOut(
        id=sub.id,
        tenant_id=sub.tenant_id,
        status=sub.status,
        access=ACCESS_BY_STATUS[Status(sub.status)].value,
        billing_mode=sub.billing_mode,
        plan=plan_ref(sub.plan_version),
        items=[
            SubscriptionItemOut(
                id=i.id,
                kind=i.kind,
                category=i.category,
                plan=plan_ref(i.plan_version),
                quantity=i.quantity,
                unit_price_minor=i.unit_price_minor,
                currency=i.currency,
                started_at=i.started_at,
                ended_at=i.ended_at,
            )
            for i in items
        ],
        trial_ends_at=sub.trial_ends_at,
        current_period_start=sub.current_period_start,
        current_period_end=sub.current_period_end,
        past_due_since=sub.past_due_since,
        grace_ends_at=sub.grace_ends_at,
        cancelled_at=sub.cancelled_at,
        suspended_at=sub.suspended_at,
        pending_plan=plan_ref(sub.pending_plan_version) if sub.pending_plan_version else None,
        simulated_billing=get_settings().billing_provider == "mock",
        provider_configured=provider_configured(),
        cancellation_policy=CANCELLATION_POLICY,
        version=sub.version,
    )


def get_for_tenant(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> Subscription:
    stmt = select(Subscription).where(Subscription.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update(of=Subscription)
    sub = db.scalar(stmt)
    if sub is None:
        raise NotFoundError("No subscription")
    return sub


def get_by_id(db: Session, subscription_id: uuid.UUID, *, lock: bool = False) -> Subscription:
    stmt = select(Subscription).where(Subscription.id == subscription_id)
    if lock:
        stmt = stmt.with_for_update(of=Subscription)
    sub = db.scalar(stmt)
    if sub is None:
        raise NotFoundError("Subscription not found")
    return sub


def events_out(db: Session, sub_id: uuid.UUID, limit: int = 100) -> list[SubscriptionEventOut]:
    rows = db.execute(
        select(SubscriptionEvent, User.email)
        .outerjoin(User, User.id == SubscriptionEvent.actor_user_id)
        .where(SubscriptionEvent.subscription_id == sub_id)
        .order_by(SubscriptionEvent.created_at.desc(), SubscriptionEvent.id.desc())
        .limit(limit)
    ).all()
    version_ids = {v for e, _ in rows for v in (e.from_plan_version_id, e.to_plan_version_id) if v}
    names = {
        v.id: f"{v.plan.name} v{v.version}"
        for v in (db.scalars(select(PlanVersion).where(PlanVersion.id.in_(version_ids))) if version_ids else [])
    }
    return [
        SubscriptionEventOut(
            id=e.id,
            event_type=e.event_type,
            from_status=e.from_status,
            to_status=e.to_status,
            from_plan=names.get(e.from_plan_version_id) if e.from_plan_version_id else None,
            to_plan=names.get(e.to_plan_version_id) if e.to_plan_version_id else None,
            source=e.source,
            actor_email=email,
            reason=e.reason,
            metadata=e.meta,
            created_at=e.created_at,
        )
        for e, email in rows
    ]


def overrides_out(db: Session, tenant_id: uuid.UUID) -> list[OverrideOut]:
    rows = db.execute(
        select(TenantEntitlementOverride, Feature.key, User.email)
        .outerjoin(Feature, Feature.id == TenantEntitlementOverride.feature_id)
        .outerjoin(User, User.id == TenantEntitlementOverride.created_by)
        .where(TenantEntitlementOverride.tenant_id == tenant_id)
        .order_by(TenantEntitlementOverride.created_at.desc())
    ).all()
    return [
        OverrideOut(
            id=o.id,
            feature_key=key,
            enabled=o.enabled,
            limit_key=o.limit_key,
            limit_value=o.limit_value,
            reason=o.reason,
            expires_at=o.expires_at,
            created_by_email=email,
            created_at=o.created_at,
            revoked_at=o.revoked_at,
        )
        for o, key, email in rows
    ]


def detail(db: Session, sub: Subscription) -> SubscriptionDetail:
    tenant = db.get_one(Tenant, sub.tenant_id)
    return SubscriptionDetail(
        subscription=subscription_out(db, sub),
        tenant_name=tenant.name,
        tenant_slug=tenant.slug,
        tenant_status=tenant.status,
        events=events_out(db, sub.id),
        overrides=overrides_out(db, sub.tenant_id),
        usage=[
            UsageLineOut(**line.__dict__, over_limit=line.over_limit, warning=line.warning)
            for line in usage.report(db, sub.tenant_id)
        ],
    )


# --- core mechanics -------------------------------------------------------------------------


def find_idempotent(db: Session, sub: Subscription, key: str | None) -> SubscriptionEvent | None:
    if not key:
        return None
    return db.scalar(
        select(SubscriptionEvent).where(
            SubscriptionEvent.subscription_id == sub.id, SubscriptionEvent.idempotency_key == key
        )
    )


def record_event(
    db: Session,
    sub: Subscription,
    event_type: str,
    *,
    source: str,
    actor_id: uuid.UUID | None = None,
    reason: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    from_version: uuid.UUID | None = None,
    to_version: uuid.UUID | None = None,
    meta: dict | None = None,
    idempotency_key: str | None = None,
) -> SubscriptionEvent:
    event = SubscriptionEvent(
        subscription_id=sub.id,
        tenant_id=sub.tenant_id,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        from_plan_version_id=from_version,
        to_plan_version_id=to_version,
        source=source,
        actor_user_id=actor_id,
        reason=reason,
        meta=meta,
        idempotency_key=idempotency_key,
    )
    db.add(event)
    # Platform-initiated changes are platform audit events; everything else is the tenant's.
    audit_service.record(
        db,
        action=f"subscription.{event_type}",
        resource_type="subscription",
        resource_id=sub.id,
        tenant_id=None if source == PLATFORM else sub.tenant_id,
        actor_user_id=actor_id,
        metadata={
            "tenant_id": str(sub.tenant_id),
            "from_status": from_status,
            "to_status": to_status,
            "reason": reason,
            **(meta or {}),
        },
    )
    return event


def apply(
    db: Session,
    sub: Subscription,
    event: Event,
    *,
    source: str,
    now: datetime,
    actor_id: uuid.UUID | None = None,
    reason: str | None = None,
    meta: dict | None = None,
    idempotency_key: str | None = None,
) -> Status:
    """Move the subscription along one lifecycle edge and set the related timestamps."""
    settings = get_settings()
    old = Status(sub.status)
    new = lifecycle.transition(old, event, previous=sub.status_before_suspension)
    if new == Status.ACTIVE and old != Status.ACTIVE:
        sub.past_due_since = sub.grace_ends_at = sub.cancelled_at = None
    if new == Status.PAST_DUE:
        sub.past_due_since = now
    if new == Status.GRACE_PERIOD:
        sub.grace_ends_at = now + timedelta(days=settings.grace_period_days)
    if new == Status.CANCELLED:
        sub.cancelled_at = now
    if new == Status.SUSPENDED:
        sub.status_before_suspension, sub.suspended_at = old.value, now
    if event == Event.UNSUSPEND:
        sub.status_before_suspension = sub.suspended_at = None
    if new == Status.CANCELLED or new == Status.EXPIRED:
        sub.pending_plan_version_id = None
    sub.status = new.value
    record_event(
        db,
        sub,
        event.value,
        source=source,
        actor_id=actor_id,
        reason=reason,
        from_status=old.value,
        to_status=new.value,
        meta=meta,
        idempotency_key=idempotency_key,
    )
    return new


def start_period(sub: Subscription, version: PlanVersion, start: datetime) -> None:
    sub.current_period_start = start
    sub.current_period_end = add_interval(start, version.billing_interval)


def _live_item(db: Session, sub: Subscription, category: str) -> SubscriptionItem | None:
    return db.scalar(
        select(SubscriptionItem).where(
            SubscriptionItem.subscription_id == sub.id,
            SubscriptionItem.category == category,
            SubscriptionItem.ended_at.is_(None),
        )
    )


def put_item(db: Session, sub: Subscription, version: PlanVersion, now: datetime) -> SubscriptionItem | None:
    """End the live item of the version's product line (if any) and start one for ``version``."""
    category = version.plan.category
    base_category = sub.plan_version.plan.category if sub.plan_version_id else category
    old = _live_item(db, sub, category)
    if old is not None:
        old.ended_at = now
        db.flush()
    kind = "base" if category == base_category else "addon"
    db.add(
        SubscriptionItem(
            subscription_id=sub.id,
            plan_version_id=version.id,
            kind=kind,
            category=category,
            quantity=1,
            unit_price_minor=version.price_minor,
            currency=version.currency,
            started_at=now,
        )
    )
    if kind == "base":
        sub.plan_version_id = version.id
        sub.plan_version = version
    return old


def create_subscription(
    db: Session,
    tenant_id: uuid.UUID,
    version: PlanVersion,
    *,
    trial: bool,
    billing_mode: str,
    now: datetime,
    source: str,
    actor_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> Subscription:
    """A first subscription for a tenant (registration, seed). Caller commits."""
    status = Status.TRIALING if trial and version.trial_days > 0 else Status.ACTIVE
    sub = Subscription(tenant_id=tenant_id, status=status.value, plan_version_id=version.id, billing_mode=billing_mode)
    sub.plan_version = version
    if status == Status.TRIALING:
        sub.trial_ends_at = now + timedelta(days=version.trial_days)
    else:
        sub.current_period_start = now
        sub.current_period_end = add_interval(now, version.billing_interval) if billing_mode == "provider" else None
    db.add(sub)
    db.flush()
    db.add(
        SubscriptionItem(
            subscription_id=sub.id,
            plan_version_id=version.id,
            kind="base",
            category=version.plan.category,
            unit_price_minor=version.price_minor,
            currency=version.currency,
            started_at=now,
        )
    )
    record_event(
        db,
        sub,
        Event.START_TRIAL.value if status == Status.TRIALING else "created",
        source=source,
        actor_id=actor_id,
        reason=reason,
        to_status=status.value,
        to_version=version.id,
        meta={"plan": version.plan.code, "trial_ends_at": sub.trial_ends_at.isoformat() if sub.trial_ends_at else None},
    )
    usage.ensure_counter(db, tenant_id)
    return sub


def start_trial_for_new_tenant(db: Session, tenant_id: uuid.UUID, *, actor_id: uuid.UUID | None) -> Subscription:
    """Registration: trial on the default plan, self-service (provider) billing."""
    version = purchasable_version(db, get_settings().default_trial_plan_code, public_only=False)
    return create_subscription(
        db,
        tenant_id,
        version,
        trial=True,
        billing_mode="provider",
        now=datetime.now(UTC),
        source=SYSTEM,
        actor_id=actor_id,
        reason="Trial started at registration",
    )


def direction(current: PlanVersion, target: PlanVersion) -> Literal["upgrade", "downgrade", "same"]:
    if current.id == target.id:
        return "same"
    cur = monthly_equivalent_minor(current.price_minor, current.billing_interval)
    tgt = monthly_equivalent_minor(target.price_minor, target.billing_interval)
    return "upgrade" if tgt > cur else "downgrade"


def target_limits(version: PlanVersion) -> dict[str, int | None]:
    return {key: version.limit(key) for key in LIMIT_KEYS}


def check_over_limit(db: Session, tenant_id: uuid.UUID, version: PlanVersion, acknowledged: bool) -> list[dict]:
    over = usage.usage_against(db, tenant_id, target_limits(version))
    if over and not acknowledged:
        raise ConflictError(
            "Current usage exceeds the new plan's limits. Existing records are kept, but new ones will be "
            "blocked until usage is below the limit. Confirm to continue.",
            code="over_limit",
            details=over,
        )
    return over


def change_plan_now(
    db: Session,
    sub: Subscription,
    version: PlanVersion,
    *,
    now: datetime,
    source: str,
    actor_id: uuid.UUID | None,
    reason: str | None,
    idempotency_key: str | None = None,
    meta: dict | None = None,
) -> None:
    old_version_id = sub.plan_version_id
    put_item(db, sub, version, now)
    if version.plan.category == sub.plan_version.plan.category:
        sub.pending_plan_version_id = None
    record_event(
        db,
        sub,
        "plan_changed",
        source=source,
        actor_id=actor_id,
        reason=reason,
        from_status=sub.status,
        to_status=sub.status,
        from_version=old_version_id,
        to_version=version.id,
        meta={
            "plan": version.plan.code,
            "price_minor": version.price_minor,
            "currency": version.currency,
            **(meta or {}),
        },
        idempotency_key=idempotency_key,
    )


def schedule_plan(
    db: Session,
    sub: Subscription,
    version: PlanVersion,
    *,
    source: str,
    actor_id: uuid.UUID | None,
    reason: str | None,
    idempotency_key: str | None = None,
) -> None:
    if sub.current_period_end is None:
        raise ConflictError("This subscription has no billing period end to schedule a change for")
    sub.pending_plan_version_id = version.id
    sub.pending_plan_version = version
    record_event(
        db,
        sub,
        "plan_change_scheduled",
        source=source,
        actor_id=actor_id,
        reason=reason,
        from_status=sub.status,
        to_status=sub.status,
        from_version=sub.plan_version_id,
        to_version=version.id,
        meta={"effective_at": sub.current_period_end.isoformat(), "plan": version.plan.code},
        idempotency_key=idempotency_key,
    )


# --- platform-owner operations --------------------------------------------------------------


def _platform_guard(db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, key: str | None):
    sub = get_by_id(db, subscription_id, lock=True)
    return sub, find_idempotent(db, sub, key)


def platform_change_plan(
    db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, data: PlatformChangePlan, key: str | None
) -> SubscriptionOut:
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if seen:
        return subscription_out(db, sub)
    version = db.get(PlanVersion, data.plan_version_id)
    if version is None:
        raise NotFoundError("Plan version not found")
    assert_assignable(db, version)
    is_base = version.plan.category == sub.plan_version.plan.category
    if is_base:
        check_over_limit(db, sub.tenant_id, version, data.acknowledge_over_limit)
    now = datetime.now(UTC)
    if data.effective == "period_end":
        if not is_base:
            raise ValidationFailedError(
                "Add-ons change immediately", details=[{"field": "effective", "message": "Use now for add-ons"}]
            )
        schedule_plan(db, sub, version, source=PLATFORM, actor_id=ctx.user_id, reason=data.reason, idempotency_key=key)
    else:
        if data.billing_mode and data.billing_mode != sub.billing_mode:
            sub.billing_mode = data.billing_mode
        change_plan_now(
            db,
            sub,
            version,
            now=now,
            source=PLATFORM,
            actor_id=ctx.user_id,
            reason=data.reason,
            idempotency_key=key,
            meta={"billing_mode": sub.billing_mode, "manual_override": True},
        )
        if is_base and sub.billing_mode == "manual":
            # Manual terms run until the platform owner changes them; no automatic renewal charges.
            sub.current_period_start, sub.current_period_end = now, None
    db.commit()
    return subscription_out(db, sub)


def platform_cancel(
    db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, data: PlatformCancel, key: str | None
):
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if not seen:
        now = datetime.now(UTC)
        if data.at_period_end and sub.status == Status.ACTIVE and sub.current_period_end:
            apply(
                db,
                sub,
                Event.SCHEDULE_CANCEL,
                source=PLATFORM,
                now=now,
                actor_id=ctx.user_id,
                reason=data.reason,
                idempotency_key=key,
            )
        else:
            apply(
                db,
                sub,
                Event.CANCEL_NOW,
                source=PLATFORM,
                now=now,
                actor_id=ctx.user_id,
                reason=data.reason,
                idempotency_key=key,
            )
        db.commit()
    return subscription_out(db, sub)


def platform_reactivate(db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, reason: str, key: str | None):
    """Platform policy: cancelled/expired subscriptions can be reactivated by hand (no charge
    is made; the subscription becomes manually billed unless the company later pays online);
    a scheduled cancellation can be withdrawn."""
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if not seen:
        now = datetime.now(UTC)
        if sub.status == Status.CANCEL_AT_PERIOD_END:
            apply(
                db,
                sub,
                Event.UNDO_CANCEL,
                source=PLATFORM,
                now=now,
                actor_id=ctx.user_id,
                reason=reason,
                idempotency_key=key,
            )
        else:
            apply(
                db,
                sub,
                Event.REACTIVATE,
                source=PLATFORM,
                now=now,
                actor_id=ctx.user_id,
                reason=reason,
                idempotency_key=key,
            )
            sub.billing_mode = "manual"
            sub.current_period_start, sub.current_period_end, sub.trial_ends_at = now, None, None
        db.commit()
    return subscription_out(db, sub)


def platform_suspend(db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, reason: str, key: str | None):
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if not seen:
        apply(
            db,
            sub,
            Event.SUSPEND,
            source=PLATFORM,
            now=datetime.now(UTC),
            actor_id=ctx.user_id,
            reason=reason,
            idempotency_key=key,
        )
        db.commit()
    return subscription_out(db, sub)


def platform_unsuspend(db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, reason: str, key: str | None):
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if not seen:
        apply(
            db,
            sub,
            Event.UNSUSPEND,
            source=PLATFORM,
            now=datetime.now(UTC),
            actor_id=ctx.user_id,
            reason=reason,
            idempotency_key=key,
        )
        db.commit()
    return subscription_out(db, sub)


MAX_TRIAL_DAYS = 90


def platform_extend_trial(
    db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, data: ExtendTrial, key: str | None
):
    """Trial policy: only trialing subscriptions can be extended, by up to 90 days at a time,
    and never beyond 90 days from now in total."""
    sub, seen = _platform_guard(db, ctx, subscription_id, key)
    if seen:
        return subscription_out(db, sub)
    if sub.status != Status.TRIALING or sub.trial_ends_at is None:
        raise ConflictError("Only an active trial can be extended")
    now = datetime.now(UTC)
    new_end = sub.trial_ends_at + timedelta(days=data.days)
    if new_end > now + timedelta(days=MAX_TRIAL_DAYS):
        raise ValidationFailedError(
            "Trial too long",
            details=[{"field": "days", "message": f"Trials cannot run more than {MAX_TRIAL_DAYS} days ahead"}],
        )
    old_end = sub.trial_ends_at
    sub.trial_ends_at = new_end
    record_event(
        db,
        sub,
        "trial_extended",
        source=PLATFORM,
        actor_id=ctx.user_id,
        reason=data.reason,
        from_status=sub.status,
        to_status=sub.status,
        meta={"from": old_end.isoformat(), "to": new_end.isoformat()},
        idempotency_key=key,
    )
    db.commit()
    return subscription_out(db, sub)


def platform_note(db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, note: str) -> SubscriptionDetail:
    sub = get_by_id(db, subscription_id)
    record_event(db, sub, "note", source=PLATFORM, actor_id=ctx.user_id, reason=note)
    db.commit()
    return detail(db, sub)


def add_override(
    db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, data: OverrideCreate
) -> SubscriptionDetail:
    sub = get_by_id(db, subscription_id, lock=True)
    feature_id = None
    if data.feature_key:
        feature = db.scalar(select(Feature).where(Feature.key == data.feature_key, Feature.status == "active"))
        if feature is None:
            raise ValidationFailedError(
                "Unknown feature", details=[{"field": "feature_key", "message": "Unknown feature"}]
            )
        feature_id = feature.id
    if data.limit_key and data.limit_key not in LIMIT_KEYS:
        raise ValidationFailedError("Unknown limit", details=[{"field": "limit_key", "message": "Unknown limit"}])
    if data.expires_at and data.expires_at <= datetime.now(UTC):
        raise ValidationFailedError(
            "Expiry must be in the future", details=[{"field": "expires_at", "message": "In the past"}]
        )
    override = TenantEntitlementOverride(
        tenant_id=sub.tenant_id,
        feature_id=feature_id,
        enabled=data.enabled if data.feature_key else None,
        limit_key=data.limit_key,
        limit_value=data.limit_value if data.limit_key else None,
        reason=data.reason,
        expires_at=data.expires_at,
        created_by=ctx.user_id,
    )
    db.add(override)
    db.flush()
    record_event(
        db,
        sub,
        "override_added",
        source=PLATFORM,
        actor_id=ctx.user_id,
        reason=data.reason,
        meta={
            "override_id": str(override.id),
            "feature_key": data.feature_key,
            "enabled": data.enabled,
            "limit_key": data.limit_key,
            "limit_value": data.limit_value,
            "expires_at": data.expires_at.isoformat() if data.expires_at else None,
        },
    )
    db.commit()
    return detail(db, sub)


def revoke_override(
    db: Session, ctx: PlatformContext, subscription_id: uuid.UUID, override_id: uuid.UUID, reason: str
) -> SubscriptionDetail:
    sub = get_by_id(db, subscription_id, lock=True)
    override = db.scalar(
        select(TenantEntitlementOverride).where(
            TenantEntitlementOverride.id == override_id, TenantEntitlementOverride.tenant_id == sub.tenant_id
        )
    )
    if override is None:
        raise NotFoundError("Override not found")
    if override.revoked_at is None:
        override.revoked_at, override.revoked_by = datetime.now(UTC), ctx.user_id
        record_event(
            db,
            sub,
            "override_revoked",
            source=PLATFORM,
            actor_id=ctx.user_id,
            reason=reason,
            meta={"override_id": str(override.id)},
        )
        db.commit()
    return detail(db, sub)


# --- company self-service (non-payment parts) ------------------------------------------------


def require_self_service(sub: Subscription) -> None:
    if sub.billing_mode == "manual":
        raise ManagedSubscriptionError("Your subscription is managed by ConnectHiveCRM. Contact support to change it.")
    if sub.status == Status.SUSPENDED:
        raise ConflictError("Your subscription is suspended. Contact ConnectHiveCRM support.", code="suspended")


def tenant_cancel(
    db: Session, ctx: AuthContext, at_period_end: bool, reason: str | None, key: str | None
) -> Subscription:
    sub = get_for_tenant(db, ctx.tenant_id, lock=True)
    require_self_service(sub)
    if find_idempotent(db, sub, key):
        return sub
    now = datetime.now(UTC)
    if sub.status == Status.ACTIVE and at_period_end and sub.current_period_end:
        apply(
            db,
            sub,
            Event.SCHEDULE_CANCEL,
            source=TENANT,
            now=now,
            actor_id=ctx.user_id,
            reason=reason,
            idempotency_key=key,
        )
    else:
        apply(
            db, sub, Event.CANCEL_NOW, source=TENANT, now=now, actor_id=ctx.user_id, reason=reason, idempotency_key=key
        )
    db.commit()
    return sub


def tenant_resume(db: Session, ctx: AuthContext, key: str | None) -> Subscription:
    sub = get_for_tenant(db, ctx.tenant_id, lock=True)
    require_self_service(sub)
    if find_idempotent(db, sub, key):
        return sub
    if sub.status != Status.CANCEL_AT_PERIOD_END:
        raise ConflictError(
            "Only a cancellation scheduled for the end of the period can be withdrawn. To restart a "
            "cancelled or expired subscription, choose a plan and pay.",
            code="invalid_transition",
        )
    apply(db, sub, Event.UNDO_CANCEL, source=TENANT, now=datetime.now(UTC), actor_id=ctx.user_id, idempotency_key=key)
    db.commit()
    return sub
