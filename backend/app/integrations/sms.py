"""SMS delivery behind a small interface.

``SMS_BACKEND=none`` (default): no SMS provider is configured, so mobile OTP is unavailable and
the UI says what is needed. ``console``: development and tests only; messages are kept in
memory (``outbox``) and are **never** written to logs. ``twilio`` (Phase 9): Twilio Programmable
Messaging — ``POST /2010-04-01/Accounts/{sid}/Messages.json`` (form-encoded ``To``, ``Body``,
``MessagingServiceSid`` or ``From``; Basic auth). "accepted" means Twilio accepted the message,
not that it was delivered; delivery updates arrive on the status callback, verified with
``X-Twilio-Signature`` (HMAC-SHA1 of URL + sorted params, base64 — the algorithm of Twilio's SDK).
**Not verified against a live Twilio account: no credentials were available.**
"""

import base64
import hashlib
import hmac
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import httpx

from app.core.config import get_settings


@dataclass(frozen=True)
class SmsMessage:
    to: str
    text: str


@dataclass(frozen=True)
class SmsResult:
    # "accepted": the provider accepted the message (not proof of delivery); "failed".
    status: str
    provider_message_id: str | None = None


class SmsSender(Protocol):
    def send(self, message: SmsMessage) -> SmsResult: ...


class ConsoleSmsSender:
    def __init__(self) -> None:
        self.outbox: list[SmsMessage] = []

    def send(self, message: SmsMessage) -> SmsResult:
        self.outbox.append(message)
        return SmsResult("accepted", f"console-{uuid.uuid4().hex[:12]}")


class TwilioSmsSender:
    API = "https://api.twilio.com/2010-04-01"

    def __init__(self, client: httpx.Client | None = None) -> None:
        s = get_settings()
        self.account_sid = s.twilio_account_sid
        self.sender = s.twilio_messaging_service_sid or s.twilio_from_number
        self.use_service = bool(s.twilio_messaging_service_sid)
        self.status_callback = s.twilio_status_callback_url or None
        self.client = client or httpx.Client(auth=(s.twilio_account_sid, s.twilio_auth_token), timeout=15.0)

    def send(self, message: SmsMessage) -> SmsResult:
        data = {"To": message.to, "Body": message.text}
        data["MessagingServiceSid" if self.use_service else "From"] = self.sender
        if self.status_callback:
            data["StatusCallback"] = self.status_callback
        try:
            r = self.client.post(f"{self.API}/Accounts/{self.account_sid}/Messages.json", data=data)
        except httpx.HTTPError:
            return SmsResult("failed")
        if r.status_code >= 400:
            return SmsResult("failed")
        body = r.json()
        status = body.get("status")
        return SmsResult("failed" if status in ("failed", "undelivered", "canceled") else "accepted", body.get("sid"))


def twilio_signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    """Twilio's request signature: URL followed by each parameter name and value in name order,
    HMAC-SHA1 with the auth token, base64."""
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    return base64.b64encode(hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()).decode()


def verify_twilio_callback(url: str, params: Mapping[str, str], signature: str) -> bool:
    token = get_settings().twilio_auth_token
    if not token or not signature:
        return False
    return hmac.compare_digest(twilio_signature(token, url, params), signature)


@lru_cache
def _console() -> ConsoleSmsSender:
    return ConsoleSmsSender()


def get_sms_sender() -> SmsSender | None:
    backend = get_settings().sms_backend
    if backend == "console":
        return _console()
    if backend == "twilio":
        return TwilioSmsSender()
    return None


def sms_configured() -> bool:
    return get_sms_sender() is not None
