"""E-signature provider adapters.

Only one adapter exists: ``simulated``, a development/test stand-in that makes no network
calls, signs nothing and has **no legal effect** (production refuses to start with it). Real
providers (e.g. DocuSign, Adobe Acrobat Sign, Zoho Sign, Leegality) need an adapter that
implements ``ESignProvider`` against their API, and testing against a real account, before they
can be offered. Whether an electronic signature is legally valid depends on the provider and the
process, not on this application.
"""

import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.config import get_settings


class InvalidWebhook(Exception):
    pass


@dataclass(frozen=True)
class Credentials:
    account_id: str | None
    api_key: str | None


@dataclass(frozen=True)
class Recipient:
    name: str
    email: str


@dataclass(frozen=True)
class CreatedRequest:
    provider_request_id: str
    recipient_ids: list[str]


@dataclass(frozen=True)
class WebhookEvent:
    event_id: str
    event_type: str  # recipient_signed, recipient_declined, completed, expired, cancelled
    provider_request_id: str
    recipient_id: str | None
    occurred_at: datetime | None


class ESignProvider(Protocol):
    code: str
    name: str
    simulated: bool

    def test_connection(self, creds: Credentials) -> tuple[bool, str]: ...
    def create_request(
        self,
        creds: Credentials,
        *,
        document: bytes,
        filename: str,
        subject: str,
        message: str | None,
        recipients: list[Recipient],
        expires_at: datetime | None,
    ) -> CreatedRequest: ...
    def cancel(self, creds: Credentials, provider_request_id: str) -> None: ...
    def fetch_signed_document(self, creds: Credentials, provider_request_id: str, original: bytes) -> bytes: ...
    def request_id_of(self, body: bytes) -> str | None: ...
    def verify_webhook(self, secret: str, headers: dict[str, str], body: bytes) -> WebhookEvent: ...


class SimulatedProvider:
    """Webhooks carry ``X-Simulated-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "t.body")>``
    and are refused outside the timestamp tolerance."""

    code = "simulated"
    name = "Simulated provider (development only, no legal effect)"
    simulated = True

    def test_connection(self, creds: Credentials) -> tuple[bool, str]:
        if not creds.api_key:
            return False, "API key missing"
        return True, "ok"

    def create_request(
        self,
        creds: Credentials,
        *,
        document: bytes,
        filename: str,
        subject: str,
        message: str | None,
        recipients: list[Recipient],
        expires_at: datetime | None,
    ) -> CreatedRequest:
        return CreatedRequest(f"sim-{uuid.uuid4().hex}", [f"r-{uuid.uuid4().hex[:12]}" for _ in recipients])

    def cancel(self, creds: Credentials, provider_request_id: str) -> None:
        return None

    def fetch_signed_document(self, creds: Credentials, provider_request_id: str, original: bytes) -> bytes:
        marker = f"\n% SIMULATED SIGNATURE {provider_request_id} - NO LEGAL EFFECT\n".encode()
        return original + marker

    def request_id_of(self, body: bytes) -> str | None:
        try:
            data = json.loads(body)
        except ValueError:
            return None
        value = data.get("request_id") if isinstance(data, dict) else None
        return value if isinstance(value, str) else None

    @staticmethod
    def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
        t = timestamp or int(time.time())
        mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        return f"t={t},v1={mac}"

    def verify_webhook(self, secret: str, headers: dict[str, str], body: bytes) -> WebhookEvent:
        header = headers.get("x-simulated-signature", "")
        parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
        try:
            t = int(parts["t"])
        except (KeyError, ValueError):
            raise InvalidWebhook("missing signature") from None
        if abs(time.time() - t) > get_settings().webhook_tolerance_seconds:
            raise InvalidWebhook("timestamp outside tolerance")
        expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts.get("v1", "")):
            raise InvalidWebhook("bad signature")
        try:
            data = json.loads(body)
            return WebhookEvent(
                event_id=str(data["event_id"]),
                event_type=str(data["type"]),
                provider_request_id=str(data["request_id"]),
                recipient_id=data.get("recipient_id"),
                occurred_at=None,
            )
        except (ValueError, KeyError, TypeError):
            raise InvalidWebhook("malformed payload") from None


REGISTRY: dict[str, ESignProvider] = {"simulated": SimulatedProvider()}


def available() -> list[ESignProvider]:
    allowed = set(get_settings().esignature_providers)
    return [p for code, p in REGISTRY.items() if code in allowed]


def get_provider(code: str) -> ESignProvider | None:
    return REGISTRY.get(code) if code in get_settings().esignature_providers else None
