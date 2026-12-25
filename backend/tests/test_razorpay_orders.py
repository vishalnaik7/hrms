"""Razorpay Orders checkout (Phase 12), through the API with Razorpay's HTTP API mocked.

Covers the prompt's scenarios: successful payment, failed payment, cancelled checkout, invalid
checkout signature, invalid webhook signature, duplicate webhook, duplicate verification, amount
mismatch, cross-tenant access, subscription activation, retry without a second invoice, renewal
failure and recovery, and webhook-only activation (order.paid). Payloads follow Razorpay's
documentation; these tests do not prove Razorpay's live behaviour (see the testing report).
"""

# ruff: noqa: F811
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.billing import jobs
from app.billing.providers import razorpay as rzp
from app.core.permissions import RoleCode
from app.models import AuditLog, Invoice, Payment, PaymentWebhookEvent, Subscription
from tests.conftest import auth_headers
from tests.test_razorpay import razorpay, signed  # noqa: F401

SUB = "/api/v1/company/subscription"
BILL = "/api/v1/company/billing"
WEBHOOK = "/api/v1/webhooks/billing/razorpay"
KEY_SECRET = "rzp_test_secret"


@pytest.fixture
def trial_co(factory):
    fx = factory.org("rzpco", plan="foundation", trial=True)
    factory.user(fx, RoleCode.COMPANY_ADMIN)
    factory.user(fx, RoleCode.EMPLOYEE)
    return fx


def admin(fx):
    return auth_headers(fx.users[RoleCode.COMPANY_ADMIN])


def order_reply(razorpay, order_id="order_T1"):
    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": order_id,
                "amount": body["amount"],
                "currency": body["currency"],
                "receipt": body["receipt"],
                "status": "created",
            },
        )

    return reply


def install(razorpay, routes):
    def handler(request: httpx.Request) -> httpx.Response:
        razorpay.calls.append(request)
        for (method, path), reply in routes.items():
            if request.method == method and request.url.path == path:
                return reply(request) if callable(reply) else reply
        return httpx.Response(404, json={"error": {"description": "not found"}})

    razorpay._client = httpx.Client(
        base_url=rzp.API, auth=("rzp_test_key", KEY_SECRET), transport=httpx.MockTransport(handler)
    )


def checkout(client, razorpay, fx, plan="foundation", order_id="order_T1"):
    routes = {("POST", "/v1/orders"): order_reply(razorpay, order_id)}
    install(razorpay, routes)
    r = client.post(f"{SUB}/checkout", json={"plan_code": plan}, headers=admin(fx))
    assert r.status_code == 200, r.text
    return r.json(), routes


def sig(order_id, payment_id, secret=KEY_SECRET):
    return rzp.checkout_signature(secret, order_id, payment_id)


def remote(order_id, amount, status="captured", currency="INR", pid="pay_T1"):
    return httpx.Response(
        200,
        json={
            "id": pid,
            "order_id": order_id,
            "amount": amount,
            "currency": currency,
            "status": status,
            "error_description": "Card declined" if status == "failed" else None,
        },
    )


def verify(client, fx, order_id, pid="pay_T1", signature=None):
    return client.post(
        f"{BILL}/checkout/verify",
        json={
            "razorpay_order_id": order_id,
            "razorpay_payment_id": pid,
            "razorpay_signature": signature or sig(order_id, pid),
        },
        headers=admin(fx),
    )


def sub_status(db, fx):
    db.expire_all()
    return db.scalar(select(Subscription).where(Subscription.tenant_id == fx.org.id)).status


def test_order_is_server_priced_and_only_public_values_reach_the_browser(client, db, razorpay, trial_co):
    body, _ = checkout(client, razorpay, trial_co)
    c = body["checkout"]
    sent = json.loads(razorpay.calls[-1].content)
    inv = db.get(Invoice, c["invoice_id"])
    assert sent["amount"] == inv.total_minor == c["amount_minor"] == c["total_minor"]
    assert c["subtotal_minor"] + c["tax_minor"] == c["total_minor"]
    assert c["key_id"] == "rzp_test_key" and c["order_id"] == "order_T1" and body["checkout_url"] is None
    assert KEY_SECRET not in json.dumps(body) and "whsec" not in json.dumps(body)
    p = db.scalar(select(Payment).where(Payment.provider_order_id == "order_T1"))
    assert p.status == "pending" and p.amount_minor == inv.total_minor
    # The browser cannot choose the amount: an "amount" in the request is ignored; Razorpay is asked
    # for the server-computed invoice total.
    install(razorpay, {("POST", "/v1/orders"): order_reply(razorpay, "order_T9")})
    r = client.post(f"{SUB}/checkout", json={"plan_code": "foundation", "amount": 1}, headers=admin(trial_co))
    assert r.status_code == 200 and json.loads(razorpay.calls[-1].content)["amount"] == inv.total_minor


def test_successful_payment_is_verified_on_the_server_and_activates(client, db, razorpay, trial_co):
    body, routes = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    assert sub_status(db, trial_co) == "trialing"
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", amount)
    r = verify(client, trial_co, "order_T1")
    assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
    assert sub_status(db, trial_co) == "active"
    p = db.scalar(select(Payment).where(Payment.provider_order_id == "order_T1"))
    assert p.status == "succeeded" and p.provider_payment_id == "pay_T1" and not p.is_simulated
    assert db.get(Invoice, p.invoice_id).status == "paid"
    # Duplicate verification and a later webhook for the same payment change nothing.
    again = verify(client, trial_co, "order_T1")
    assert again.json()["status"] == "succeeded"
    payload = {
        "event": "payment.captured",
        "created_at": 1761800000,
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_T1",
                    "order_id": "order_T1",
                    "amount": amount,
                    "currency": "INR",
                    "status": "captured",
                    "notes": [],
                }
            }
        },
    }
    h, raw = signed(payload)
    assert "ignored" in client.post(WEBHOOK, content=raw, headers=h).json()["status"]
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == trial_co.org.id)) == 1


def test_authorized_payment_is_captured_before_activation(client, db, razorpay, trial_co):
    body, routes = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", amount, status="authorized")
    routes[("POST", "/v1/payments/pay_T1/capture")] = remote("order_T1", amount, status="captured")
    assert verify(client, trial_co, "order_T1").json()["status"] == "succeeded"
    capture = [c for c in razorpay.calls if c.url.path.endswith("/capture")]
    assert json.loads(capture[0].content) == {"amount": amount, "currency": "INR"}


def test_invalid_signature_is_refused_and_audited(client, db, razorpay, trial_co):
    checkout(client, razorpay, trial_co)
    r = verify(client, trial_co, "order_T1", signature=sig("order_T1", "pay_T1", secret="wrong-secret"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_signature"
    assert sub_status(db, trial_co) == "trialing"
    assert not any(c.url.path.startswith("/v1/payments") for c in razorpay.calls)  # never asked Razorpay
    assert db.scalar(select(AuditLog).where(AuditLog.action == "billing.checkout_signature_invalid"))


def test_amount_or_order_mismatch_is_refused(client, db, razorpay, trial_co):
    body, routes = checkout(client, razorpay, trial_co)
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", 100)  # paid less than the order
    r = verify(client, trial_co, "order_T1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "payment_mismatch"
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_OTHER", body["checkout"]["amount_minor"])
    assert verify(client, trial_co, "order_T1").status_code == 409
    assert sub_status(db, trial_co) == "trialing"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "billing.amount_mismatch"))


def test_failed_then_retried_payment_uses_the_same_order_and_invoice(client, db, razorpay, trial_co):
    body, routes = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    routes[("GET", "/v1/payments/pay_F1")] = remote("order_T1", amount, status="failed", pid="pay_F1")
    r = verify(client, trial_co, "order_T1", pid="pay_F1")
    assert r.json()["status"] == "failed" and "Card declined" in r.json()["message"]
    p = db.scalar(select(Payment).where(Payment.provider_order_id == "order_T1"))
    assert p.status == "failed" and db.get(Invoice, p.invoice_id).status == "open"
    assert sub_status(db, trial_co) == "trialing"
    # Cancelled checkout is only recorded; it settles nothing.
    assert (
        client.post(
            f"{BILL}/payments/{p.id}/checkout-failure", json={"reason": "cancelled"}, headers=admin(trial_co)
        ).status_code
        == 204
    )
    retry = client.post(f"{BILL}/payments/{p.id}/retry", headers=admin(trial_co))
    assert retry.status_code == 200 and retry.json()["order_id"] == "order_T1"
    routes[("GET", "/v1/payments/pay_T2")] = remote("order_T1", amount, pid="pay_T2")
    assert verify(client, trial_co, "order_T1", pid="pay_T2").json()["status"] == "succeeded"
    assert sub_status(db, trial_co) == "active"
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == trial_co.org.id)) == 1
    hist = client.get(f"{BILL}/payments", headers=admin(trial_co)).json()["items"]
    assert [(x["status"], x["can_retry"]) for x in hist] == [("succeeded", False)]


def test_webhook_alone_activates_and_is_idempotent(client, db, razorpay, trial_co):
    body, _ = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    paid = {
        "event": "order.paid",
        "created_at": 1761800000,
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_W1",
                    "order_id": "order_T1",
                    "amount": amount,
                    "currency": "INR",
                    "status": "captured",
                    "notes": [],
                }
            },
            "order": {"entity": {"id": "order_T1", "receipt": "x", "amount": amount, "status": "paid"}},
        },
    }
    h, raw = signed(paid, event_id="evt_order_paid_1")
    bad = dict(h, **{"X-Razorpay-Signature": "f" * 64})
    assert client.post(WEBHOOK, content=raw, headers=bad).status_code == 400
    assert sub_status(db, trial_co) == "trialing"
    r = client.post(WEBHOOK, content=raw, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "processed", r.text
    assert sub_status(db, trial_co) == "active"
    dup = client.post(WEBHOOK, content=raw, headers=h)
    assert dup.json()["duplicate"] is True
    assert (
        db.scalar(
            select(func.count())
            .select_from(PaymentWebhookEvent)
            .where(PaymentWebhookEvent.event_id == "evt_order_paid_1")
        )
        == 1
    )


def test_other_company_cannot_touch_the_order(client, db, razorpay, trial_co, globex):
    body, routes = checkout(client, razorpay, trial_co)
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", body["checkout"]["amount_minor"])
    other = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    r = client.post(
        f"{BILL}/checkout/verify",
        json={
            "razorpay_order_id": "order_T1",
            "razorpay_payment_id": "pay_T1",
            "razorpay_signature": sig("order_T1", "pay_T1"),
        },
        headers=other,
    )
    assert r.status_code == 404
    pid = body["checkout"]["payment_id"]
    assert client.post(f"{BILL}/payments/{pid}/retry", headers=other).status_code == 404
    assert client.get(f"{BILL}/payments", headers=other).json()["items"] == []
    # An employee of the same company cannot pay or verify.
    emp = auth_headers(trial_co.users[RoleCode.EMPLOYEE])
    assert client.post(f"{BILL}/payments/{pid}/retry", headers=emp).status_code == 403
    assert sub_status(db, trial_co) == "trialing"


def test_renewal_unpaid_goes_past_due_and_paying_the_invoice_recovers(client, db, razorpay, trial_co):
    body, routes = checkout(client, razorpay, trial_co)
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", body["checkout"]["amount_minor"])
    verify(client, trial_co, "order_T1")
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == trial_co.org.id))
    old_end = sub.current_period_end
    # The period ends: the job issues a renewal invoice (Razorpay Orders cannot charge off-session).
    sub.current_period_end = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    jobs.run_due(db)
    renewal = db.scalar(select(Invoice).where(Invoice.tenant_id == trial_co.org.id, Invoice.purpose == "renewal"))
    assert renewal is not None and renewal.status == "open"
    assert sub_status(db, trial_co) == "active"  # within the payment window
    renewal.issued_at = datetime.now(UTC) - timedelta(days=4)
    db.commit()
    jobs.run_due(db)
    assert sub_status(db, trial_co) == "past_due"
    # The admin pays the renewal invoice through checkout.
    routes[("POST", "/v1/orders")] = order_reply(razorpay, "order_R1")
    opts = client.post(f"{BILL}/invoices/{renewal.id}/pay", headers=admin(trial_co))
    assert opts.status_code == 200, opts.text
    assert opts.json()["order_id"] == "order_R1" and opts.json()["amount_minor"] == renewal.total_minor
    routes[("GET", "/v1/payments/pay_R1")] = remote("order_R1", renewal.total_minor, pid="pay_R1")
    assert verify(client, trial_co, "order_R1", pid="pay_R1").json()["status"] == "succeeded"
    assert sub_status(db, trial_co) == "active"
    db.refresh(renewal)
    assert renewal.status == "paid"
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == trial_co.org.id))
    assert sub.current_period_end > datetime.now(UTC) and old_end is not None


def test_live_mode_and_live_keys_are_refused():
    from app.core.config import Settings

    base = {"billing_provider": "razorpay", "razorpay_key_secret": "s", "razorpay_webhook_secret": "w"}
    with pytest.raises(ValueError, match="live"):
        Settings(**base, razorpay_key_id="rzp_test_abc", razorpay_mode="live")
    with pytest.raises(ValueError, match="rzp_test_"):
        Settings(**base, razorpay_key_id="rzp_live_abc")
    assert Settings(**base, razorpay_key_id="rzp_test_abc").razorpay_mode == "test"


def test_capture_race_with_auto_capture_is_not_an_error(client, db, razorpay, trial_co):
    """Phase 13 audit: Razorpay may auto-capture between our fetch and our capture call."""
    body, routes = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    fetches = iter([remote("order_T1", amount, status="authorized"), remote("order_T1", amount, status="captured")])
    routes[("GET", "/v1/payments/pay_T1")] = lambda request: next(fetches)
    routes[("POST", "/v1/payments/pay_T1/capture")] = httpx.Response(
        400, json={"error": {"description": "This payment has already been captured"}}
    )
    r = verify(client, trial_co, "order_T1")
    assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
    assert sub_status(db, trial_co) == "active"


def test_genuine_capture_failure_never_activates(client, db, razorpay, trial_co):
    """Phase 13 audit: capture refused and Razorpay still reports "authorized" -> stays pending;
    capture refused and Razorpay unreachable -> provider error, payment untouched."""
    body, routes = checkout(client, razorpay, trial_co)
    amount = body["checkout"]["amount_minor"]
    routes[("GET", "/v1/payments/pay_T1")] = remote("order_T1", amount, status="authorized")
    routes[("POST", "/v1/payments/pay_T1/capture")] = httpx.Response(
        400, json={"error": {"description": "Capture amount does not match"}}
    )
    r = verify(client, trial_co, "order_T1")
    assert r.status_code == 200 and r.json()["status"] == "pending", r.text
    p = db.scalar(select(Payment).where(Payment.provider_order_id == "order_T1"))
    db.refresh(p)
    assert p.status == "pending" and sub_status(db, trial_co) == "trialing"

    fetches = iter([remote("order_T1", amount, status="authorized"), httpx.Response(503, json={})])
    routes[("GET", "/v1/payments/pay_T1")] = lambda request: next(fetches)
    r = verify(client, trial_co, "order_T1")
    assert r.status_code == 502 and r.json()["error"]["code"] == "payment_provider_error"
    db.refresh(p)
    assert p.status == "pending" and sub_status(db, trial_co) == "trialing"
