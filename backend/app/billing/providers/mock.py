"""Development payment simulator. NOT a payment provider.

Checkout opens a page in this app labelled "Simulated payment" where an admin chooses
success or failure; the backend then produces a webhook signed exactly like a real one
and feeds it through the normal webhook endpoint logic. Renewal charges settle with
MOCK_RENEWAL_OUTCOME. Every resulting payment and invoice is flagged ``is_simulated``.

Webhook signature: header ``X-Mock-Signature: t=<unix>,v1=<hex HMAC-SHA256>`` over
``"<t>.<body>"`` with MOCK_WEBHOOK_SECRET, rejected outside WEBHOOK_TOLERANCE_SECONDS
(replay protection), compared in constant time.
"""

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime

from app.billing.providers import CheckoutSession, NormalizedEvent
from app.core.config import get_settings

SIGNATURE_HEADER = "x-mock-signature"


def _sign(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def signed_event(
    *,
    event_type: str,
    payment_reference: str,
    amount_minor: int | None = None,
    currency: str | None = None,
    failure_reason: str | None = None,
    refund_receipt: str | None = None,
    occurred_at: datetime | None = None,
    event_id: str | None = None,
    secret: str | None = None,
    timestamp: int | None = None,
) -> tuple[dict[str, str], bytes]:
    """Headers and body of a simulated webhook, signed like a real delivery."""
    body = json.dumps(
        {
            "id": event_id or f"evt_mock_{uuid.uuid4().hex}",
            "type": event_type,
            "created": (occurred_at or datetime.now(UTC)).isoformat(),
            "data": {
                "payment_reference": payment_reference,
                "amount_minor": amount_minor,
                "currency": currency,
                "failure_reason": failure_reason,
                "refund_receipt": refund_receipt,
            },
            "simulated": True,
        },
        separators=(",", ":"),
    ).encode()
    ts = timestamp if timestamp is not None else int(time.time())
    signature = _sign(secret or get_settings().mock_webhook_secret, ts, body)
    return {SIGNATURE_HEADER: f"t={ts},v1={signature}", "content-type": "application/json"}, body


class MockProvider:
    name = "mock"
    simulated = True

    def create_customer(self, *, tenant_id: str, name: str, email: str | None) -> str:
        return f"cus_mock_{uuid.UUID(tenant_id).hex[:16]}"

    def create_checkout_session(
        self, *, payment_reference: str, amount_minor: int, currency: str, description: str, return_host: str
    ) -> CheckoutSession:
        url = get_settings().public_url(return_host, f"/billing/simulated-checkout?ref={payment_reference}")
        return CheckoutSession(reference=payment_reference, url=url)

    def charge(self, *, customer_id: str, payment_reference: str, amount_minor: int, currency: str) -> None:
        # Settled by the caller with a simulated webhook (see billing jobs).
        return None

    def retrieve_payment_status(self, payment_reference: str) -> str:
        return "unknown"  # the simulator has no server-side state; webhooks are authoritative

    def refund(
        self, *, payment_reference: str, amount_minor: int, provider_payment_id: str = "", receipt: str = ""
    ) -> dict | None:
        # Settled by the caller with a simulated, signed refund webhook.
        return None

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> bool:
        header = {k.lower(): v for k, v in headers.items()}.get(SIGNATURE_HEADER, "")
        try:
            parts = dict(p.split("=", 1) for p in header.split(","))
            timestamp = int(parts["t"])
            signature = parts["v1"]
        except (ValueError, KeyError):
            return False
        settings = get_settings()
        if abs(time.time() - timestamp) > settings.webhook_tolerance_seconds:
            return False
        expected = _sign(settings.mock_webhook_secret, timestamp, body)
        return hmac.compare_digest(expected, signature)

    def parse_webhook(self, body: bytes, headers: Mapping[str, str] | None = None) -> NormalizedEvent:
        payload = json.loads(body)
        data = payload["data"]
        return NormalizedEvent(
            event_id=str(payload["id"]),
            type=str(payload["type"]),
            occurred_at=datetime.fromisoformat(payload["created"]),
            payment_reference=str(data["payment_reference"]),
            amount_minor=data.get("amount_minor"),
            currency=data.get("currency"),
            failure_reason=data.get("failure_reason"),
            simulated=True,
            provider_payment_id=data.get("provider_payment_id"),
            provider_refund_id=data.get("provider_refund_id"),
            refund_receipt=data.get("refund_receipt"),
        )
