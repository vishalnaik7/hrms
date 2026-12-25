"""Verified, idempotent processing of payment-provider webhooks.

1. The signature is verified with the provider's mechanism. Invalid deliveries are
   recorded as ``rejected`` (without their payload) and answered 400.
2. The event is stored under a unique (provider, event_id) and committed *before*
   processing, so a crash cannot lose it.
3. Processing runs in its own transaction. A redelivery of an event already ``processed``
   or ``ignored`` is acknowledged without side effects; one that previously ``failed`` is
   processed again. Failures are recorded (attempts, last error) and answered 500 so the
   provider retries; ``retry_failed`` reprocesses them from the billing job as well.
"""

import logging
import uuid
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.billing import billing_service
from app.billing.providers import NormalizedEvent, get_provider
from app.models import PaymentWebhookEvent

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 10


def _event_from_row(row: PaymentWebhookEvent) -> NormalizedEvent:
    data = dict(row.payload or {})
    data["occurred_at"] = datetime.fromisoformat(data["occurred_at"])
    return NormalizedEvent(**data)


def process(db: Session, row_id: uuid.UUID) -> str:
    """Apply one stored event. Returns its final status."""
    row = db.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.id == row_id).with_for_update())
    if row is None or row.status in ("processed", "ignored", "rejected"):
        return row.status if row else "missing"
    row.attempts += 1
    provider_name = row.provider
    try:
        result = billing_service.apply_payment_event(db, provider_name, _event_from_row(row))
        row.status = "processed" if result == "processed" else "ignored"
        row.last_error = None if result == "processed" else result[:500]
        row.processed_at = datetime.now(UTC)
        db.commit()
        return row.status
    except Exception as exc:
        db.rollback()
        log.exception("webhook processing failed", extra={"provider": provider_name})
        row = db.get_one(PaymentWebhookEvent, row_id)
        row.attempts += 1
        row.status = "failed"
        row.last_error = f"{type(exc).__name__}: {exc}"[:500]
        db.commit()
        return "failed"


def receive(db: Session, provider_name: str, headers: Mapping[str, str], body: bytes) -> tuple[int, dict]:
    """Handle one delivery. Returns (HTTP status, response body)."""
    provider = get_provider(provider_name)
    if not provider.verify_webhook(headers, body):
        db.add(PaymentWebhookEvent(provider=provider.name, signature_valid=False, status="rejected", attempts=0))
        db.commit()
        return 400, {"received": False, "error": "invalid signature"}
    try:
        event = provider.parse_webhook(body, headers)
    except (ValueError, KeyError, TypeError):
        db.add(
            PaymentWebhookEvent(
                provider=provider.name, signature_valid=True, status="rejected", last_error="unparseable"
            )
        )
        db.commit()
        return 400, {"received": False, "error": "malformed event"}

    payload = asdict(event) | {"occurred_at": event.occurred_at.isoformat()}
    inserted = db.scalar(
        insert(PaymentWebhookEvent)
        .values(
            id=uuid.uuid4(),
            provider=provider.name,
            event_id=event.event_id,
            event_type=event.type,
            signature_valid=True,
            status="received",
            payload=payload,
            occurred_at=event.occurred_at,
        )
        .on_conflict_do_nothing(index_elements=["provider", "event_id"])
        .returning(PaymentWebhookEvent.id)
    )
    db.commit()
    if inserted is None:
        existing = db.scalar(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.provider == provider.name, PaymentWebhookEvent.event_id == event.event_id
            )
        )
        if existing is None or existing.status in ("processed", "ignored"):
            return 200, {"received": True, "duplicate": True}
        inserted = existing.id
    status = process(db, inserted)
    if status == "failed":
        return 500, {"received": True, "processed": False}
    return 200, {"received": True, "status": status}


def retry_failed(db: Session, limit: int = 100) -> int:
    ids = list(
        db.scalars(
            select(PaymentWebhookEvent.id)
            .where(PaymentWebhookEvent.status.in_(["failed", "received"]), PaymentWebhookEvent.attempts < MAX_ATTEMPTS)
            .order_by(PaymentWebhookEvent.received_at)
            .limit(limit)
        )
    )
    return sum(1 for i in ids if process(db, i) == "processed")
