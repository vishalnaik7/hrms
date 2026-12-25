"""Biometric device adapters (Phase 19, module 3).

Only adapters that have been built and tested end to end are ``live``. The generic push adapter
is a documented, HMAC-signed JSON API that any device, vendor cloud or on-premise middleware can
call. Vendor-specific protocols are listed so administrators can see what is planned, but they
are **not connected**: they need the vendor's documentation and a real device (or sandbox) to
verify against, and registering a device with them is refused.

Generic push request (``POST /api/v1/biometric/ingest`` on the company's host)::

    X-Device-Serial: <serial registered in ConnectHiveCRM>
    X-CHCRM-Timestamp: <unix seconds>
    X-CHCRM-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>." + raw body)>

    {"events": [{"id": "log-1842", "user_code": "1007",
                 "time": "2026-12-13T09:02:11+05:30", "direction": "in"}]}

``direction`` is ``in``, ``out`` or ``unknown`` (worked out from the employee's last punch).
Times must carry a UTC offset. At most 500 events per request.
"""

import hmac
import re
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.integrations.hub import signature

MAX_EVENTS = 500
TOLERANCE_SECONDS = 300
CODE = re.compile(r"^[A-Za-z0-9._:-]{1,40}$")
EVENT_ID = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    live: bool
    description: str


PROVIDERS: dict[str, Provider] = {
    p.key: p
    for p in (
        Provider(
            "generic_push",
            "Signed push API",
            True,
            "Devices or middleware send signed JSON events to ConnectHiveCRM. Works with any device "
            "that can call an HTTPS endpoint or through a vendor's export middleware.",
        ),
        Provider(
            "zkteco_adms",
            "ZKTeco ADMS push",
            False,
            "Not connected: needs ZKTeco protocol documentation and a test device to verify. Use the "
            "signed push API through middleware until then.",
        ),
        Provider(
            "essl_ebioserver",
            "eSSL eBioServer",
            False,
            "Not connected: needs vendor API credentials and documentation to verify.",
        ),
        Provider(
            "matrix_cosec",
            "Matrix COSEC",
            False,
            "Not connected: needs vendor API credentials and documentation to verify.",
        ),
    )
}


class InvalidRequest(Exception):
    """The request is not authentic or not well formed (message is safe to return)."""


@dataclass(frozen=True)
class DeviceEvent:
    event_id: str
    user_code: str
    occurred_at: datetime
    direction: str


def verify(secret: str, timestamp: str, sig: str, body: bytes, now: float | None = None) -> None:
    if not timestamp.isdigit() or abs((now or _time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
        raise InvalidRequest("timestamp outside the allowed window")
    if not hmac.compare_digest(f"v1={signature(secret, timestamp, body)}", sig or ""):
        raise InvalidRequest("signature mismatch")


def parse(payload: Any, now: datetime) -> tuple[list[DeviceEvent], list[dict[str, Any]]]:
    """Valid events and per-event rejections (index + reason)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise InvalidRequest("the body must be a JSON object with an events list")
    raw = payload["events"]
    if len(raw) > MAX_EVENTS:
        raise InvalidRequest(f"at most {MAX_EVENTS} events per request")
    events: list[DeviceEvent] = []
    rejected: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        reason = None
        if not isinstance(item, dict):
            reason = "not an object"
        elif not isinstance(item.get("id"), str) or not EVENT_ID.match(item["id"]):
            reason = "id must be 1-80 letters, digits or . _ : -"
        elif not isinstance(item.get("user_code"), str) or not CODE.match(item["user_code"]):
            reason = "user_code must be 1-40 letters, digits or . _ : -"
        elif item.get("direction", "unknown") not in ("in", "out", "unknown"):
            reason = "direction must be in, out or unknown"
        else:
            try:
                at = datetime.fromisoformat(str(item.get("time")))
            except ValueError:
                at = None
            if at is None or at.tzinfo is None:
                reason = "time must be an ISO 8601 timestamp with a UTC offset"
            elif at > now + timedelta(minutes=5):
                reason = "time is in the future"
            elif at < now - timedelta(days=60):
                reason = "time is more than 60 days old"
        if reason:
            rejected.append({"index": i, "reason": reason})
            continue
        assert isinstance(item, dict)
        events.append(DeviceEvent(item["id"], item["user_code"], at, item.get("direction", "unknown")))  # type: ignore[arg-type]
    return events, rejected
