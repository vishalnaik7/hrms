"""Webhook verification, idempotency, ordering, failures, and provider errors."""

import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select

from app.billing import billing_service
from app.billing.providers.mock import MockProvider, signed_event
from app.core.permissions import RoleCode
from app.models import AuditLog, Invoice, Payment, PaymentWebhookEvent, Subscription
from tests.conftest import auth_headers

HOOK = "/api/v1/webhooks/billing/mock"


@pytest.fixture
def pending(client, factory):
    """A trialing company with a pending simulated checkout for Foundation."""
    fx = factory.org("hookco", plan="foundation", trial=True)
    admin = factory.user(fx, RoleCode.COMPANY_ADMIN)
    r = client.post(
        "/api/v1/company/subscription/checkout", json={"plan_code": "foundation"}, headers=auth_headers(admin)
    )
    ref = parse_qs(urlparse(r.json()["checkout_url"]).query)["ref"][0]
    return fx, ref


def deliver(client, headers, body):
    return client.post(HOOK, content=body, headers=headers)


def status_of(db, fx) -> str:
    db.expire_all()
    return db.scalar(select(Subscription.status).where(Subscription.tenant_id == fx.org.id))


def test_verified_event_is_processed(client, db, pending):
    fx, ref = pending
    headers, body = signed_event(
        event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR"
    )
    r = deliver(client, headers, body)
    assert r.status_code == 200 and r.json()["status"] == "processed"
    assert status_of(db, fx) == "active"
    row = db.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.status == "processed"))
    assert row.signature_valid and row.attempts == 1 and row.payload["simulated"] is True


@pytest.mark.parametrize(
    "tamper",
    [
        lambda h, b: ({**h, "x-mock-signature": h["x-mock-signature"][:-4] + "0000"}, b),  # wrong signature
        lambda h, b: (h, b.replace(b"499900", b"1")),  # body changed after signing
        lambda h, b: ({"content-type": "application/json"}, b),  # no signature
    ],
)
def test_invalid_signatures_are_rejected(client, db, pending, tamper):
    fx, ref = pending
    headers, body = signed_event(
        event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR"
    )
    r = deliver(client, *tamper(headers, body))
    assert r.status_code == 400
    assert status_of(db, fx) == "trialing"
    rejected = db.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.status == "rejected"))
    assert rejected.signature_valid is False and rejected.payload is None


def test_replayed_old_signature_is_rejected(client, db, pending):
    fx, ref = pending
    headers, body = signed_event(
        event_type="payment.succeeded",
        payment_reference=ref,
        amount_minor=499900,
        currency="INR",
        timestamp=int(time.time()) - 3600,
    )
    assert deliver(client, headers, body).status_code == 400
    assert status_of(db, fx) == "trialing"


def test_duplicate_events_apply_once(client, db, pending):
    fx, ref = pending
    headers, body = signed_event(
        event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR", event_id="evt_dup_1"
    )
    assert deliver(client, headers, body).json()["status"] == "processed"
    again = deliver(client, headers, body)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert (
        db.scalar(
            select(func.count()).select_from(PaymentWebhookEvent).where(PaymentWebhookEvent.event_id == "evt_dup_1")
        )
        == 1
    )


def test_late_failure_after_success_is_ignored(client, db, pending):
    fx, ref = pending
    t = datetime.now(UTC)
    ok = signed_event(
        event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR", occurred_at=t
    )
    late = signed_event(
        event_type="payment.failed",
        payment_reference=ref,
        failure_reason="declined",
        occurred_at=t - timedelta(minutes=5),
    )
    deliver(client, *ok)
    r = deliver(client, *late)
    assert r.status_code == 200 and r.json()["status"] == "ignored"
    assert status_of(db, fx) == "active"
    assert db.scalar(select(Payment.status).where(Payment.provider_reference == ref)) == "succeeded"


def test_retry_success_after_failure_is_applied(client, db, pending):
    fx, ref = pending
    deliver(client, *signed_event(event_type="payment.failed", payment_reference=ref, failure_reason="declined"))
    # A failed checkout voids its invoice; a later success for the same payment still applies.
    deliver(
        client,
        *signed_event(event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR"),
    )
    assert status_of(db, fx) == "active"


def test_unknown_payment_and_amount_mismatch_are_ignored(client, db, pending):
    fx, ref = pending
    r = deliver(
        client,
        *signed_event(event_type="payment.succeeded", payment_reference="pay_unknown", amount_minor=1, currency="INR"),
    )
    assert r.json()["status"] == "ignored"
    r = deliver(
        client, *signed_event(event_type="payment.succeeded", payment_reference=ref, amount_minor=1, currency="INR")
    )
    assert r.json()["status"] == "ignored" and status_of(db, fx) == "trialing"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "billing.amount_mismatch"))


def test_unknown_provider_is_404(client):
    assert client.post("/api/v1/webhooks/billing/stripe", content=b"{}").status_code == 404


def test_processing_failure_is_recorded_and_retried(client, db, pending, monkeypatch):
    fx, ref = pending
    real = billing_service.apply_payment_event
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database hiccup")
        return real(*args, **kwargs)

    monkeypatch.setattr(billing_service, "apply_payment_event", flaky)
    headers, body = signed_event(
        event_type="payment.succeeded", payment_reference=ref, amount_minor=499900, currency="INR"
    )
    r = deliver(client, headers, body)
    assert r.status_code == 500  # provider will redeliver
    row = db.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.status == "failed"))
    assert row.last_error.startswith("RuntimeError") and status_of(db, fx) == "trialing"
    # The provider's redelivery of the same event is processed this time.
    assert deliver(client, headers, body).json()["status"] == "processed"
    assert status_of(db, fx) == "active"


def test_provider_failure_during_checkout_voids_the_invoice(client, db, factory, monkeypatch):
    fx = factory.org("downco", plan="foundation", trial=True)
    admin = factory.user(fx, RoleCode.COMPANY_ADMIN)

    def boom(self, **kwargs):
        raise ConnectionError("provider down")

    monkeypatch.setattr(MockProvider, "create_checkout_session", boom)
    r = client.post(
        "/api/v1/company/subscription/checkout", json={"plan_code": "foundation"}, headers=auth_headers(admin)
    )
    assert r.status_code == 502 and r.json()["error"]["code"] == "payment_provider_error"
    invoice = db.scalar(select(Invoice).where(Invoice.tenant_id == fx.org.id))
    assert invoice.status == "void"
    assert db.scalar(select(Payment.status).where(Payment.invoice_id == invoice.id)) == "failed"
    assert status_of(db, fx) == "trialing"


def test_browser_cannot_mark_a_payment_paid(client, db, pending):
    """Only a verified provider event changes payment state; there is no endpoint that accepts a
    client-reported status, and the simulator itself goes through signature verification."""
    fx, ref = pending
    admin = auth_headers(fx.users[RoleCode.COMPANY_ADMIN])
    forged = client.post(
        HOOK,
        content=json.dumps(
            {
                "id": "x",
                "type": "payment.succeeded",
                "created": datetime.now(UTC).isoformat(),
                "data": {"payment_reference": ref},
            }
        ),
        headers=admin,
    )
    assert forged.status_code == 400
    assert status_of(db, fx) == "trialing"
