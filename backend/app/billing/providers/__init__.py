"""Payment-provider abstraction.

Subscription logic talks to this interface only. Adapters: ``razorpay`` (Phase 9; built from
Razorpay's documentation, not yet verified against a live sandbox — no credentials) and ``mock``,
which simulates a provider for development and tests: everything it produces is flagged
``simulated`` and is never reported as collected revenue (refused in production).

Rules every adapter must follow:
- Card data never touches this application; checkout happens on the provider's page.
- A browser redirect back from checkout proves nothing. Only a verified webhook (or a
  server-side status lookup) changes a payment's state.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from app.core.config import get_settings
from app.core.errors import NotFoundError


@dataclass(frozen=True)
class CheckoutSession:
    reference: str
    # Hosted page to redirect to (mock simulator); empty for an embedded checkout.
    url: str
    # Embedded checkout (Razorpay Orders, Phase 12): the provider's order id and the *public* key
    # id the browser needs. Secrets never leave the backend.
    order_id: str | None = None
    public_key: str | None = None


@dataclass(frozen=True)
class NormalizedEvent:
    """A provider webhook translated into the few facts subscription logic needs."""

    event_id: str
    # payment.succeeded | payment.failed | payment.refunded | refund.succeeded | refund.failed
    type: str
    occurred_at: datetime
    payment_reference: str
    amount_minor: int | None
    currency: str | None
    failure_reason: str | None
    simulated: bool
    # The provider's own ids (Phase 9): needed to refund and to match refund events.
    provider_payment_id: str | None = None
    provider_refund_id: str | None = None
    # Our refund id echoed back by the provider (Razorpay "receipt").
    refund_receipt: str | None = None
    # The provider's order id (Razorpay Orders, Phase 12): identifies our payment when the event
    # carries no reference of ours.
    provider_order_id: str | None = None


class BillingProvider(Protocol):
    name: str
    # True for simulators: payments are flagged and excluded from revenue.
    simulated: bool

    def create_customer(self, *, tenant_id: str, name: str, email: str | None) -> str: ...

    def create_checkout_session(
        self, *, payment_reference: str, amount_minor: int, currency: str, description: str, return_host: str
    ) -> CheckoutSession: ...

    def charge(self, *, customer_id: str, payment_reference: str, amount_minor: int, currency: str) -> None:
        """Start an off-session charge (renewals). The outcome arrives as a webhook."""

    def retrieve_payment_status(self, payment_reference: str) -> str: ...

    def refund(
        self, *, payment_reference: str, amount_minor: int, provider_payment_id: str = "", receipt: str = ""
    ) -> dict | None:
        """Ask the provider for a refund. The outcome arrives as a webhook."""

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> bool: ...

    def parse_webhook(self, body: bytes, headers: Mapping[str, str] | None = None) -> NormalizedEvent: ...


@runtime_checkable
class OrderCheckoutProvider(Protocol):
    """Providers with an embedded order checkout verified on the server (Razorpay, Phase 12)."""

    public_key: str

    def verify_checkout_signature(self, order_id: str, payment_id: str, provided: str) -> bool: ...

    def fetch_payment(self, payment_id: str) -> dict[str, Any]: ...

    def capture(self, payment_id: str, amount_minor: int, currency: str) -> dict[str, Any]: ...


def get_provider(name: str | None = None) -> BillingProvider:
    """The configured provider (or a named one, for webhooks). 404 if not available."""
    configured = get_settings().billing_provider
    name = name if name is not None else configured
    if name and name == configured and name == "mock":
        from app.billing.providers.mock import MockProvider

        return MockProvider()
    if name and name == configured and name == "razorpay":
        from app.billing.providers.razorpay import RazorpayProvider

        return RazorpayProvider()
    raise NotFoundError("Billing provider is not configured")


def provider_configured() -> bool:
    return bool(get_settings().billing_provider)
