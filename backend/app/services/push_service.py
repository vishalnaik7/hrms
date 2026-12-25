"""Web Push subscriptions and delivery (Phase 9).

A person turns on push per browser. ``notification_service.notify`` marks an in-app notification
``push_status = 'pending'`` when the recipient has a subscription in that company; the worker sends
one generic push per subscription (no title or details on the lock screen) and records what the push
services answered. A subscription the browser dropped (404/410) is deleted. Off unless VAPID keys are
configured.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, ValidationFailedError
from app.integrations import webpush
from app.models import Notification, PushSubscription

MAX_DEVICES = 10


def config(db: Session, ctx: AuthContext) -> dict:
    s = get_settings()
    devices = db.scalar(
        select(func.count()).where(PushSubscription.tenant_id == ctx.tenant_id, PushSubscription.user_id == ctx.user_id)
    )
    return {
        "enabled": webpush.enabled(),
        "public_key": s.webpush_vapid_public_key if webpush.enabled() else None,
        "devices": devices or 0,
    }


def subscribe(db: Session, ctx: AuthContext, *, endpoint: str, p256dh: str, auth: str, user_agent: str | None) -> dict:
    if not webpush.enabled():
        raise ConflictError("Push notifications are not set up for this installation.", code="push_unavailable")
    if not webpush.allowed_endpoint(endpoint):
        raise ValidationFailedError("This browser's push service is not supported.", code="push_endpoint_not_allowed")
    existing = db.scalar(
        select(PushSubscription.user_id).where(
            PushSubscription.tenant_id == ctx.tenant_id, PushSubscription.endpoint == endpoint
        )
    )
    if existing is None:
        devices = db.scalar(
            select(func.count()).where(
                PushSubscription.tenant_id == ctx.tenant_id, PushSubscription.user_id == ctx.user_id
            )
        )
        if (devices or 0) >= MAX_DEVICES:
            raise ConflictError(
                f"Push is on for {MAX_DEVICES} devices already; turn one off first.", code="push_device_limit"
            )
    # The same browser signed in as someone else: the subscription now belongs to the current person.
    values = {"user_id": ctx.user_id, "p256dh": p256dh, "auth": auth, "user_agent": (user_agent or "")[:200] or None}
    db.execute(
        pg_insert(PushSubscription)
        .values(tenant_id=ctx.tenant_id, endpoint=endpoint, **values)
        .on_conflict_do_update(index_elements=["tenant_id", "endpoint"], set_=values)
    )
    db.commit()
    return config(db, ctx)


def unsubscribe(db: Session, ctx: AuthContext, endpoint: str) -> dict:
    db.execute(
        delete(PushSubscription).where(
            PushSubscription.tenant_id == ctx.tenant_id,
            PushSubscription.user_id == ctx.user_id,
            PushSubscription.endpoint == endpoint,
        )
    )
    db.commit()
    return config(db, ctx)


def recipients_with_devices(db: Session, tenant_id: uuid.UUID, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not user_ids or not webpush.enabled():
        return set()
    return set(
        db.scalars(
            select(PushSubscription.user_id)
            .where(PushSubscription.tenant_id == tenant_id, PushSubscription.user_id.in_(user_ids))
            .distinct()
        )
    )


def send_pending(db: Session, *, batch_size: int = 200, session=None) -> dict[str, int]:
    """Send queued pushes (system scope; rows claimed with SKIP LOCKED so several workers can run).
    ``accepted`` = at least one push service took it. Transient failures are retried on later passes
    up to ``EMAIL_MAX_ATTEMPTS`` attempts."""
    result = {"accepted": 0, "failed": 0, "retrying": 0, "removed": 0}
    if not webpush.enabled():
        return result
    max_attempts = get_settings().email_max_attempts
    rows = db.scalars(
        select(Notification)
        .where(Notification.push_status == "pending")
        .order_by(Notification.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    ).all()
    now = datetime.now(UTC)
    for n in rows:
        n.push_attempts += 1
        if n.read_at is not None:
            n.push_status = None  # already seen in the app: no push needed
            continue
        subs = db.scalars(
            select(PushSubscription).where(
                PushSubscription.tenant_id == n.tenant_id, PushSubscription.user_id == n.recipient_user_id
            )
        ).all()
        outcomes = []
        for sub in subs:
            outcome = webpush.send(webpush.Subscription(sub.endpoint, sub.p256dh, sub.auth), session=session)
            outcomes.append(outcome)
            if outcome == "accepted":
                sub.last_success_at = now
            elif outcome == "gone":
                db.delete(sub)
                result["removed"] += 1
        if "accepted" in outcomes:
            n.push_status = "accepted"
            result["accepted"] += 1
        elif "failed" in outcomes and n.push_attempts < max_attempts:
            result["retrying"] += 1  # stays pending
        else:
            n.push_status = "failed" if subs else None
            result["failed"] += 1 if subs else 0
    db.commit()
    return result
