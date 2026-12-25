"""Provider adapters for company integrations (Phase 11).

Business code never talks to a vendor directly: it records an event, and the integration service
hands it to the adapter of each subscribed connection. Adding a vendor means adding an adapter
here, not touching modules.

Adapters:
- ``webhook``  — outbound JSON POST signed with HMAC-SHA256 (``X-CHCRM-Signature: v1=<hex>`` over
  ``<timestamp>.<body>``), the same scheme as workflow webhook steps;
- ``slack``    — outbound message to a Slack *incoming webhook* URL (the URL is the secret);
- ``inbound``  — a company endpoint that accepts events signed by the sender with the connection's
  secret; deliveries are verified (signature, 5-minute timestamp window), de-duplicated by event
  id and recorded. No business action is taken on inbound events yet;
- ``calendar_feed`` (Phase 15) — an iCalendar (.ics) URL with a secret token that calendar apps
  (Google, Outlook, Apple) subscribe to: company holidays and, optionally, approved leave shown
  only as "<name>: on leave" (never the leave type or reason).

Each provider has a category (Phase 15). Categories without an adapter (HR/payroll systems,
accounting, ATS) are reached through the signed outbound webhook; no vendor API connector is
claimed until it has been tested with real credentials.

All outbound traffic goes through ``safe_http`` (https only, no private networks, no redirects).
Payloads contain identifiers and enumerations only — never names, salaries or free text.
"""

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.integrations import safe_http

TIMESTAMP_TOLERANCE = 300
DEFAULT_TIMEOUT = 10
TIMEOUT_RANGE = (2, 30)
EVENT_ID = re.compile(r"^[A-Za-z0-9._:\-]{1,200}$")
EVENT_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){0,3}$")
MAX_INBOUND_KEYS = 50

CATEGORIES: dict[str, str] = {
    "hr_payroll": "HR and payroll systems",
    "accounting": "Accounting and finance",
    "calendar": "Calendar and meetings",
    "email": "E-mail and notifications",
    "messaging": "Chat and messaging",
    "identity": "Identity and single sign-on",
    "storage": "File storage and scanning",
    "ats": "Recruitment and ATS",
    "documents": "Documents and e-signature",
    "ai": "AI provider",
    "billing": "Payments",
    "custom": "Custom (any system)",
}


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    direction: str  # outbound | inbound
    description: str
    # "generated": the server creates a signing secret and shows it once; "entered": the admin pastes
    # one (e.g. a Slack webhook URL); None: no secret.
    secret: str | None
    config_fields: tuple[str, ...] = field(default_factory=tuple)
    category: str = "custom"
    # Categories this adapter can serve (shown in the catalogue), besides its own.
    serves: tuple[str, ...] = field(default_factory=tuple)


PROVIDERS: dict[str, Provider] = {
    p.key: p
    for p in (
        Provider(
            "webhook",
            "Outbound webhook",
            "outbound",
            "POST a signed JSON event (identifiers only) to your https endpoint for the events you choose.",
            "generated",
            ("url", "events", "timeout_seconds"),
            "custom",
            ("hr_payroll", "accounting", "ats"),
        ),
        Provider(
            "slack",
            "Slack (incoming webhook)",
            "outbound",
            "Post a short message to a Slack channel through an incoming-webhook URL. No personal details.",
            "entered",
            ("events", "timeout_seconds"),
            "messaging",
        ),
        Provider(
            "inbound",
            "Inbound webhook",
            "inbound",
            "Receive events signed with this connection's secret. Verified and recorded; no action is taken yet.",
            "generated",
            (),
            "custom",
            ("hr_payroll", "ats"),
        ),
        Provider(
            "calendar_feed",
            "Calendar feed (iCalendar)",
            "feed",
            "A private .ics link for calendar apps: company holidays and, if chosen, approved leave "
            "(name and dates only). Anyone with the link can read it; rotate the link to revoke it.",
            "generated",
            ("include", "department_id"),
            "calendar",
        ),
    )
}


@dataclass(frozen=True)
class SendResult:
    ok: bool
    retry: bool
    status: int | None
    message: str


def signature(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def timeout_of(config: dict[str, Any]) -> float:
    value = config.get("timeout_seconds")
    if isinstance(value, int) and TIMEOUT_RANGE[0] <= value <= TIMEOUT_RANGE[1]:
        return float(value)
    return float(DEFAULT_TIMEOUT)


def _post(url: str, body: bytes, headers: dict[str, str], timeout: float = DEFAULT_TIMEOUT) -> SendResult:
    try:
        safe_http.check_url(url)
    except safe_http.UnsafeDestination as exc:
        return SendResult(False, False, None, f"Address refused: {exc.reason}")
    try:
        with safe_http.client(timeout=timeout) as c:
            r = c.post(url, content=body, headers=headers)
    except httpx.TimeoutException:
        return SendResult(False, True, None, f"No answer within {int(timeout)} s; will retry")
    except httpx.HTTPError as exc:
        cause: BaseException | None = exc
        while cause is not None:
            if isinstance(cause, safe_http.UnsafeDestination) and "resolved" not in cause.reason:
                return SendResult(False, False, None, f"Address refused: {cause.reason}")
            cause = cause.__cause__ or cause.__context__
        return SendResult(False, True, None, "Network error")
    if 200 <= r.status_code < 300:
        return SendResult(True, False, r.status_code, f"Delivered (HTTP {r.status_code})")
    if 300 <= r.status_code < 400:
        return SendResult(False, False, r.status_code, "The endpoint redirected; redirects are not followed")
    if r.status_code in (408, 429) or r.status_code >= 500:
        return SendResult(False, True, r.status_code, f"HTTP {r.status_code}; will retry")
    return SendResult(False, False, r.status_code, f"The endpoint refused the event (HTTP {r.status_code})")


def send(provider: str, config: dict[str, Any], secret: str | None, event: dict[str, Any]) -> SendResult:
    """Deliver ``event`` through an outbound adapter."""
    if provider == "webhook":
        if not secret:
            return SendResult(False, False, None, "The connection has no signing secret")
        body = json.dumps(event, separators=(",", ":"), sort_keys=True, default=str).encode()
        ts = str(int(time.time()))
        return _post(
            str(config.get("url", "")),
            body,
            {
                "Content-Type": "application/json",
                "User-Agent": "ConnectHiveCRM-Webhooks/1",
                "X-CHCRM-Delivery": str(event.get("delivery_id")),
                "X-CHCRM-Timestamp": ts,
                "X-CHCRM-Signature": f"v1={signature(secret, ts, body)}",
            },
            timeout_of(config),
        )
    if provider == "slack":
        if not secret or not secret.startswith("https://hooks.slack.com/"):
            return SendResult(False, False, None, "Enter a Slack incoming-webhook URL (https://hooks.slack.com/...)")
        text = f"ConnectHiveCRM: {event.get('event_label') or event.get('event')} ({event.get('company')})"
        body = json.dumps({"text": text}).encode()
        return _post(secret, body, {"Content-Type": "application/json"}, timeout_of(config))
    return SendResult(False, False, None, f"{provider} cannot send events")


class InvalidSignature(Exception):
    pass


class InvalidPayload(InvalidSignature):
    """Signed correctly but not a valid event (Phase 15 payload validation)."""


def verify_inbound(secret: str, headers: dict[str, str], body: bytes, now: float | None = None) -> dict[str, Any]:
    """Check an inbound delivery and return its JSON. Raises ``InvalidSignature``."""
    ts = headers.get("x-chcrm-timestamp", "")
    sig = headers.get("x-chcrm-signature", "")
    if not ts.isdigit() or abs((now or time.time()) - int(ts)) > TIMESTAMP_TOLERANCE:
        raise InvalidSignature("timestamp outside the allowed window")
    expected = f"v1={signature(secret, ts, body)}"
    if not hmac.compare_digest(expected, sig):
        raise InvalidSignature("signature mismatch")
    try:
        data = json.loads(body)
    except ValueError:
        raise InvalidSignature("body is not JSON") from None
    if not isinstance(data, dict):
        raise InvalidPayload("the body must be a JSON object")
    if not isinstance(data.get("event_id"), str) or not EVENT_ID.match(data["event_id"]):
        raise InvalidPayload("event_id must be 1-200 letters, digits or . _ : -")
    if not isinstance(data.get("event"), str) or not EVENT_NAME.match(data["event"]) or len(data["event"]) > 60:
        raise InvalidPayload("event must be a lower-case dotted name (e.g. candidate.created)")
    if "data" in data and not isinstance(data["data"], dict):
        raise InvalidPayload("data must be a JSON object")
    if len(data) > MAX_INBOUND_KEYS or len(data.get("data") or {}) > MAX_INBOUND_KEYS:
        raise InvalidPayload("too many fields")
    return data


# --- iCalendar feed (Phase 15) -------------------------------------------------------------------


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics(calendar_name: str, events: list[dict[str, Any]], stamp: str) -> str:
    """An RFC 5545 calendar of all-day events: ``{"uid", "summary", "start", "end"}`` with dates
    (``end`` exclusive)."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ConnectHiveCRM//HR calendar feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(calendar_name)}",
    ]
    for e in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e['uid']}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{e['start'].strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{e['end'].strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_text(e['summary'])}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _fold(line: str) -> str:
    """Fold lines longer than 75 octets (RFC 5545 section 3.1)."""
    raw = line.encode()
    if len(raw) <= 75:
        return line
    parts: list[str] = []
    current = b""
    for ch in line:
        b = ch.encode()
        if len(current) + len(b) > (75 if not parts else 74):
            parts.append(current.decode())
            current = b""
        current += b
    parts.append(current.decode())
    return "\r\n ".join(parts)
