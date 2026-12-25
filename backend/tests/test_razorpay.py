"""Razorpay adapter and refunds (Phase 9; checkout moved to Orders in Phase 12).

No Razorpay sandbox credentials were available: API calls go to an ``httpx.MockTransport`` that
answers with payloads shaped after Razorpay's documentation, and webhook bodies are constructed
the same way and signed with a test secret. These tests prove our signature checks, mapping,
idempotency and state rules — not Razorpay's live behaviour.
"""

import hashlib
import hmac
import json
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.billing import billing_service
from app.billing.providers import razorpay as rzp
from app.core.config import get_settings
from app.models import Payment, PaymentWebhookEvent, Refund
from tests.conftest import auth_headers

SECRET = "whsec_test_only"


@pytest.fixture
def razorpay(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "billing_provider", "razorpay")
    monkeypatch.setattr(s, "razorpay_key_id", "rzp_test_key")
    monkeypatch.setattr(s, "razorpay_key_secret", "rzp_test_secret")
    monkeypatch.setattr(s, "razorpay_webhook_secret", SECRET)
    calls: list[httpx.Request] = []
    replies: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        for path, reply in replies.items():
            if request.url.path.startswith(path):
                return reply
        return httpx.Response(404, json={"error": {"description": "not found"}})

    client = httpx.Client(
        base_url=rzp.API, auth=("rzp_test_key", "rzp_test_secret"), transport=httpx.MockTransport(handler)
    )
    provider = rzp.RazorpayProvider(client=client)
    monkeypatch.setattr("app.billing.providers.razorpay.RazorpayProvider", lambda: provider)
    provider.calls, provider.replies = calls, replies  # type: ignore[attr-defined]
    return provider


def signed(body: dict, *, secret: str = SECRET, event_id: str | None = None) -> tuple[dict, bytes]:
    raw = json.dumps(body).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return {"X-Razorpay-Signature": sig, "x-razorpay-event-id": event_id or f"evt_{uuid.uuid4().hex[:14]}"}, raw


def link_paid(reference: str, amount: int = 99900, payment_id: str = "pay_TEST123") -> dict:
    return {
        "entity": "event",
        "event": "payment_link.paid",
        "created_at": 1761700000,
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_T",
                    "reference_id": reference,
                    "status": "paid",
                    "amount": amount,
                    "amount_paid": amount,
                    "currency": "INR",
                }
            },
            "payment": {
                "entity": {"id": payment_id, "amount": amount, "currency": "INR", "status": "captured", "notes": []}
            },
        },
    }


@pytest.fixture
def payment(db, acme):
    p = Payment(
        tenant_id=acme.org.id,
        provider="razorpay",
        provider_reference=f"pay-ref-{uuid.uuid4().hex[:12]}",
        amount_minor=99900,
        currency="INR",
        status="pending",
    )
    db.add(p)
    db.flush()
    return p


def test_signature_checks(razorpay):
    headers, raw = signed({"event": "payment_link.paid"})
    assert razorpay.verify_webhook(headers, raw)
    assert not razorpay.verify_webhook(headers, raw + b" ")  # body changed
    assert not razorpay.verify_webhook({}, raw)  # no signature
    bad, _ = signed({"event": "payment_link.paid"}, secret="other")
    assert not razorpay.verify_webhook(bad, raw)


def test_event_mapping(razorpay):
    h, raw = signed(link_paid("ref-1"))
    e = razorpay.parse_webhook(raw, h)
    assert (e.type, e.payment_reference, e.amount_minor, e.currency, e.provider_payment_id, e.simulated) == (
        "payment.succeeded",
        "ref-1",
        99900,
        "INR",
        "pay_TEST123",
        False,
    )
    expired = {
        "event": "payment_link.expired",
        "payload": {"payment_link": {"entity": {"reference_id": "ref-2", "status": "expired"}}},
    }
    h, raw = signed(expired)
    assert razorpay.parse_webhook(raw, h).type == "payment.failed"
    refund = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": "rfnd_1",
                    "payment_id": "pay_TEST123",
                    "amount": 100,
                    "currency": "INR",
                    "status": "processed",
                    "notes": {},
                    "receipt": "r-1",
                }
            }
        },
    }
    h, raw = signed(refund)
    e = razorpay.parse_webhook(raw, h)
    assert (e.type, e.provider_refund_id, e.refund_receipt) == ("refund.succeeded", "rfnd_1", "r-1")
    h, raw = signed({"event": "order.paid", "payload": {}})
    assert razorpay.parse_webhook(raw, h).type == "ignored.order.paid"
    with pytest.raises(ValueError):
        razorpay.parse_webhook(raw, {})  # no event id header


def test_checkout_creates_an_order_for_the_server_amount(razorpay):
    razorpay.replies["/v1/orders"] = httpx.Response(
        200, json={"id": "order_X", "amount": 129900, "currency": "INR", "receipt": "ref-9", "status": "created"}
    )
    session = razorpay.create_checkout_session(
        payment_reference="ref-9",
        amount_minor=129900,
        currency="INR",
        description="Growth plan",
        return_host="acme.localhost",
    )
    assert (session.order_id, session.public_key, session.url) == ("order_X", "rzp_test_key", "")
    sent = json.loads(razorpay.calls[-1].content)
    assert sent["amount"] == 129900 and sent["receipt"] == "ref-9" and sent["currency"] == "INR"
    assert razorpay.calls[-1].headers["authorization"].startswith("Basic ")
    with pytest.raises(rzp.RazorpayError):
        razorpay.create_checkout_session(
            payment_reference="x" * 41, amount_minor=100, currency="INR", description="", return_host="h"
        )


def test_reconciliation_lookup(razorpay):
    razorpay.replies["/v1/orders"] = httpx.Response(200, json={"items": [{"receipt": "ref-1", "status": "paid"}]})
    assert razorpay.retrieve_payment_status("ref-1") == "succeeded"
    assert dict(razorpay.calls[-1].url.params) == {"receipt": "ref-1"}


def test_webhook_endpoint_is_verified_and_idempotent(client, db, razorpay, payment):
    url = "/api/v1/webhooks/billing/razorpay"
    h, raw = signed(link_paid(payment.provider_reference), event_id="evt_same")
    bad = dict(h, **{"X-Razorpay-Signature": "0" * 64})
    assert client.post(url, content=raw, headers=bad).status_code == 400
    r = client.post(url, content=raw, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "processed"
    db.refresh(payment)
    assert payment.status == "succeeded" and payment.provider_payment_id == "pay_TEST123" and not payment.is_simulated
    again = client.post(url, content=raw, headers=h)  # duplicate delivery
    assert again.json()["duplicate"] is True
    assert (
        db.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.event_id == "evt_same")).status == "processed"
    )
    # A later "expired" for the paid link cannot undo it.
    expired = {
        "event": "payment_link.expired",
        "payload": {"payment_link": {"entity": {"reference_id": payment.provider_reference}}},
    }
    h2, raw2 = signed(expired)
    assert "ignored" in client.post(url, content=raw2, headers=h2).json()["status"]
    db.refresh(payment)
    assert payment.status == "succeeded"


def test_amount_mismatch_is_not_accepted(client, db, razorpay, payment):
    h, raw = signed(link_paid(payment.provider_reference, amount=100))
    assert client.post("/api/v1/webhooks/billing/razorpay", content=raw, headers=h).json()["status"] == "ignored"
    db.refresh(payment)
    assert payment.status == "pending"


def test_refunds_are_authorised_partial_idempotent_and_webhook_confirmed(client, db, owner, razorpay, payment):
    payment.status, payment.provider_payment_id = "succeeded", "pay_TEST123"
    db.flush()
    razorpay.replies["/v1/payments/pay_TEST123/refund"] = httpx.Response(
        200, json={"id": "rfnd_A", "status": "pending", "amount": 40000}
    )
    h = auth_headers(owner) | {"Idempotency-Key": "refund-key-0001"}
    url = f"/api/v1/platform/payments/{payment.id}/refunds"
    body = {"amount_minor": 40000, "reason": "Duplicate charge", "confirm": True}
    assert client.post(url, json={**body, "confirm": False}, headers=h).status_code == 422
    assert client.post(url, json=body, headers=auth_headers(owner)).status_code == 422  # no idempotency key
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 201, r.text
    refund = r.json()
    assert refund["status"] == "pending" and refund["provider_refund_id"] == "rfnd_A"  # not succeeded yet
    assert json.loads(razorpay.calls[-1].content)["receipt"] == refund["id"]
    assert client.post(url, json=body, headers=h).json()["id"] == refund["id"]  # retry: same refund
    calls = len(razorpay.calls)
    # More than the remaining balance is refused.
    too_much = client.post(
        url, json={**body, "amount_minor": 60000}, headers=auth_headers(owner) | {"Idempotency-Key": "refund-key-0002"}
    )
    assert too_much.status_code == 409 and len(razorpay.calls) == calls
    # The verified webhook settles it.
    event = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": "rfnd_A",
                    "payment_id": "pay_TEST123",
                    "amount": 40000,
                    "currency": "INR",
                    "status": "processed",
                    "notes": {},
                    "receipt": refund["id"],
                }
            }
        },
    }
    hh, raw = signed(event)
    assert client.post("/api/v1/webhooks/billing/razorpay", content=raw, headers=hh).json()["status"] == "processed"
    db.refresh(payment)
    stored = db.get(Refund, uuid.UUID(refund["id"]))
    assert stored.status == "succeeded" and payment.refunded_minor == 40000 and payment.status == "succeeded"
    # Companies cannot refund; only the platform role with subscription management.
    assert client.post(url, json=body, headers=h | {"Host": "acme.localhost"}).status_code in (401, 403, 404)


def test_provider_error_marks_refund_failed(client, db, owner, razorpay, payment):
    payment.status, payment.provider_payment_id = "succeeded", "pay_TEST123"
    db.flush()
    razorpay.replies["/v1/payments/pay_TEST123/refund"] = httpx.Response(
        400, json={"error": {"description": "refund amount exceeds"}}
    )
    r = client.post(
        f"/api/v1/platform/payments/{payment.id}/refunds",
        json={"amount_minor": 100, "reason": "Goodwill credit", "confirm": True},
        headers=auth_headers(owner) | {"Idempotency-Key": "refund-key-0003"},
    )
    assert r.status_code == 201 and r.json()["status"] == "failed" and "Razorpay rejected" in r.json()["failure_reason"]
    db.refresh(payment)
    assert payment.refunded_minor == 0


def test_mock_provider_refunds_settle_through_simulated_webhooks(client, db, owner, acme):
    p = Payment(
        tenant_id=acme.org.id,
        provider="mock",
        provider_reference=f"mock-{uuid.uuid4().hex[:8]}",
        amount_minor=5000,
        currency="INR",
        status="succeeded",
        is_simulated=True,
    )
    db.add(p)
    db.flush()
    r = client.post(
        f"/api/v1/platform/payments/{p.id}/refunds",
        json={"amount_minor": 5000, "reason": "Simulated refund", "confirm": True},
        headers=auth_headers(owner) | {"Idempotency-Key": "refund-key-0004"},
    )
    assert r.status_code == 201 and r.json()["status"] == "succeeded" and r.json()["is_simulated"]
    db.refresh(p)
    assert p.status == "refunded"


def test_configuration_rules(monkeypatch):
    from app.core.config import Settings

    with pytest.raises(ValueError, match="RAZORPAY"):
        Settings(billing_provider="razorpay", razorpay_key_id="", razorpay_key_secret="", razorpay_webhook_secret="")
    assert billing_service.refundable_minor  # importable API
