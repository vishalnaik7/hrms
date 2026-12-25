"""Razorpay adapter (Phase 9, Orders checkout Phase 12). Follows Razorpay's documentation:

- Checkout (Phase 12): **Orders API** ``POST /v1/orders`` (Basic auth with key id and key secret,
  amount in the smallest currency unit computed by the server, ``receipt`` ≤ 40 chars = our payment
  reference). The browser opens Razorpay Checkout with the *public* key id and the order id only;
  card data stays with Razorpay.
- After checkout the browser sends ``razorpay_order_id``, ``razorpay_payment_id`` and
  ``razorpay_signature``. The backend checks the signature (hex HMAC-SHA256 of
  ``order_id + "|" + payment_id`` with the key secret) **and** fetches the payment from Razorpay
  (``GET /v1/payments/{id}``) to confirm order, amount, currency and status, capturing an
  authorized payment (``POST /v1/payments/{id}/capture``). Only then does a payment succeed.
- Older Payment Links (Phase 9) are still understood in webhooks; new checkouts do not create them.
- The browser returning from checkout proves nothing by itself; only the verification above or a
  verified webhook changes a payment.
- Webhooks: ``X-Razorpay-Signature`` = hex HMAC-SHA256 of the **raw** body with the webhook
  secret; ``x-razorpay-event-id`` identifies an event (deduplicated by the webhook service).
  Handled: ``order.paid``, ``payment.captured``, ``payment.failed`` (matched by order id or our
  reference), ``payment_link.paid`` / ``.expired`` / ``.cancelled`` (Phase 9 links),
  ``refund.processed``, ``refund.failed``. ``payment.authorized`` is recorded but changes nothing
  (capture happens in verification or by Razorpay's auto-capture, then ``payment.captured``).
  ``subscription.*`` events are not used: renewals are invoiced by ConnectHiveCRM and paid through
  a new order (Razorpay Subscriptions/mandates are not implemented).
- Reconciliation: ``GET /v1/orders?receipt=…``.
- Mode: only **test** keys (``rzp_test_…``) are accepted (``RAZORPAY_MODE=test``); live mode needs
  explicit approval and is refused by the settings validator.
- Refunds: ``POST /v1/payments/{payment_id}/refund`` with ``amount`` (partial allowed) and a
  unique ``receipt`` (Razorpay rejects a duplicate receipt for the same payment: idempotent).

Not supported: off-session renewal charges (needs Razorpay recurring payments/mandates, not
implemented) — renewal invoices are paid through a new checkout.

**Verification status:** see ``docs/phase12-testing-report.md`` — unit tests use payloads shaped
after Razorpay's documentation; live test-mode checks need credentials supplied locally.
"""

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import httpx

from app.billing.providers import CheckoutSession, NormalizedEvent
from app.core.config import get_settings
from app.core.errors import AppError

API = "https://api.razorpay.com/v1"
SIGNATURE_HEADER = "x-razorpay-signature"
EVENT_ID_HEADER = "x-razorpay-event-id"


class RazorpayError(AppError):
    status_code = 502
    code = "payment_provider_error"


def signature(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def checkout_signature(key_secret: str, order_id: str, payment_id: str) -> str:
    """Razorpay Checkout's ``razorpay_signature`` for an order payment."""
    return signature(key_secret, f"{order_id}|{payment_id}".encode())


class RazorpayProvider:
    name = "razorpay"
    simulated = False

    def __init__(self, client: httpx.Client | None = None) -> None:
        s = get_settings()
        if not (s.razorpay_key_id and s.razorpay_key_secret and s.razorpay_webhook_secret):
            raise RazorpayError("Razorpay is not configured (key id, key secret and webhook secret are required)")
        self._webhook_secret = s.razorpay_webhook_secret
        self._key_secret = s.razorpay_key_secret
        self.public_key = s.razorpay_key_id
        self._client = client or httpx.Client(
            base_url=API, auth=(s.razorpay_key_id, s.razorpay_key_secret), timeout=httpx.Timeout(15.0)
        )

    # -- API calls -------------------------------------------------------------------------------

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            r = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise RazorpayError(f"Razorpay could not be reached ({type(exc).__name__})") from None
        if r.status_code >= 400:
            # Razorpay errors: {"error": {"code": ..., "description": ...}}; never echo secrets.
            try:
                desc = r.json().get("error", {}).get("description") or "request failed"
            except ValueError:
                desc = "request failed"
            raise RazorpayError(f"Razorpay rejected the request: {str(desc)[:200]}")
        return r.json()

    def create_customer(self, *, tenant_id: str, name: str, email: str | None) -> str:
        # Payment Links carry customer details per link; no stored customer object is needed.
        return f"rzp_tenant_{tenant_id.replace('-', '')[:24]}"

    def create_checkout_session(
        self, *, payment_reference: str, amount_minor: int, currency: str, description: str, return_host: str
    ) -> CheckoutSession:
        """Create a Razorpay order for an amount the server computed (never the browser)."""
        if len(payment_reference) > 40:
            raise RazorpayError("Payment reference too long for Razorpay (max 40 characters)")
        if amount_minor < 100:
            raise RazorpayError("Razorpay needs an amount of at least 1.00")
        order = self._call(
            "POST",
            "/orders",
            json={
                "amount": amount_minor,
                "currency": currency,
                "receipt": payment_reference,
                "notes": {"payment_reference": payment_reference, "description": description[:200]},
            },
        )
        if order.get("amount") != amount_minor or order.get("currency") != currency:
            raise RazorpayError("Razorpay returned an order for a different amount")
        return CheckoutSession(
            reference=payment_reference, url="", order_id=str(order["id"]), public_key=self.public_key
        )

    def verify_checkout_signature(self, order_id: str, payment_id: str, provided: str) -> bool:
        if not (order_id and payment_id and provided):
            return False
        return hmac.compare_digest(checkout_signature(self._key_secret, order_id, payment_id), provided)

    def fetch_payment(self, payment_id: str) -> dict[str, Any]:
        if not payment_id.startswith("pay_"):
            raise RazorpayError("Not a Razorpay payment id")
        return self._call("GET", f"/payments/{payment_id}")

    def capture(self, payment_id: str, amount_minor: int, currency: str) -> dict[str, Any]:
        return self._call(
            "POST", f"/payments/{payment_id}/capture", json={"amount": amount_minor, "currency": currency}
        )

    def charge(self, *, customer_id: str, payment_reference: str, amount_minor: int, currency: str) -> None:
        raise RazorpayError(
            "Automatic renewal charges are not available with Razorpay Payment Links; the renewal invoice is "
            "paid through a checkout link."
        )

    def retrieve_payment_status(self, payment_reference: str) -> str:
        """Server-side reconciliation by our receipt: succeeded | pending | unknown."""
        data = self._call("GET", "/orders", params={"receipt": payment_reference})
        orders = data.get("items") or []
        if not orders:
            return "unknown"
        return "succeeded" if orders[0].get("status") == "paid" else "pending"

    def refund(
        self, *, payment_reference: str, amount_minor: int, provider_payment_id: str = "", receipt: str = ""
    ) -> dict:
        """Start a refund. ``provider_payment_id`` is Razorpay's ``pay_…`` id recorded from the
        webhook; ``receipt`` is our refund id (Razorpay refuses a duplicate receipt per payment)."""
        if not provider_payment_id.startswith("pay_"):
            raise RazorpayError("The Razorpay payment id of this payment is unknown; it cannot be refunded here")
        return self._call(
            "POST",
            f"/payments/{provider_payment_id}/refund",
            json={
                "amount": amount_minor,
                "speed": "normal",
                "receipt": receipt[:40],
                "notes": {"payment_reference": payment_reference},
            },
        )

    # -- Webhooks --------------------------------------------------------------------------------

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> bool:
        header = {k.lower(): v for k, v in headers.items()}.get(SIGNATURE_HEADER, "")
        if not header:
            return False
        return hmac.compare_digest(signature(self._webhook_secret, body), header)

    def parse_webhook(self, body: bytes, headers: Mapping[str, str] | None = None) -> NormalizedEvent:
        payload = json.loads(body)
        event = str(payload["event"])
        lowered = {k.lower(): v for k, v in (headers or {}).items()}
        event_id = lowered.get(EVENT_ID_HEADER)
        if not event_id:
            raise ValueError("missing event id")
        occurred = datetime.fromtimestamp(int(payload.get("created_at") or 0) or datetime.now(UTC).timestamp(), UTC)
        p = payload.get("payload", {})
        link = p.get("payment_link", {}).get("entity") or {}
        payment = p.get("payment", {}).get("entity") or {}
        refund = p.get("refund", {}).get("entity") or {}
        order = p.get("order", {}).get("entity") or {}
        # Razorpay sends ``notes`` as an object, or an empty array when there are none.
        raw_notes = payment.get("notes")
        notes: dict = raw_notes if isinstance(raw_notes, dict) else {}
        reference = link.get("reference_id") or order.get("receipt") or notes.get("payment_reference")
        order_id = payment.get("order_id") or order.get("id")

        def make(**fields: Any) -> NormalizedEvent:
            fields.setdefault("provider_order_id", str(order_id) if order_id else None)
            return NormalizedEvent(event_id=str(event_id), occurred_at=occurred, simulated=False, **fields)

        if event in ("order.paid", "payment.captured") and (reference or order_id) and payment:
            return make(
                type="payment.succeeded",
                payment_reference=str(reference or ""),
                amount_minor=int(payment.get("amount", 0)),
                currency=str(payment.get("currency")),
                failure_reason=None,
                provider_payment_id=payment.get("id"),
            )

        if event == "payment_link.paid":
            return make(
                type="payment.succeeded",
                payment_reference=str(link["reference_id"]),
                amount_minor=int(payment.get("amount", link.get("amount_paid", 0))),
                currency=str(payment.get("currency") or link.get("currency")),
                failure_reason=None,
                provider_payment_id=payment.get("id"),
            )
        if event in ("payment_link.expired", "payment_link.cancelled"):
            return make(
                type="payment.failed",
                payment_reference=str(link["reference_id"]),
                amount_minor=None,
                currency=None,
                failure_reason="The payment link expired"
                if event.endswith("expired")
                else "The payment link was cancelled",
            )
        if event == "payment.failed" and (reference or order_id):
            return make(
                type="payment.failed",
                payment_reference=str(reference or ""),
                amount_minor=int(payment.get("amount", 0)),
                currency=payment.get("currency"),
                failure_reason=str(payment.get("error_description") or "Payment failed")[:300],
                provider_payment_id=payment.get("id"),
            )
        if event in ("refund.processed", "refund.failed"):
            return make(
                type="refund.succeeded" if event == "refund.processed" else "refund.failed",
                payment_reference=str((refund.get("notes") or {}).get("payment_reference") or ""),
                amount_minor=int(refund.get("amount", 0)),
                currency=refund.get("currency"),
                failure_reason=None,
                provider_payment_id=refund.get("payment_id"),
                provider_refund_id=refund.get("id"),
                refund_receipt=refund.get("receipt"),
            )
        # Other events (e.g. payment.authorized: capture follows; payment_link.paid is authoritative
        # for links).
        return make(
            type=f"ignored.{event}",
            payment_reference=str(reference or ""),
            amount_minor=None,
            currency=None,
            failure_reason=None,
        )
