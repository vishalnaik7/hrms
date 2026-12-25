"""Web Push (VAPID) adapter (Phase 9), using the maintained ``pywebpush`` library.

The browser hands us a subscription endpoint and the server POSTs to it, so an endpoint is a
user-supplied URL: only HTTPS endpoints on the known browser push services are accepted (no IP
addresses, no other ports, no redirects followed), which keeps the worker from being pointed at
internal infrastructure. Payloads are encrypted for the browser (aes128gcm) and deliberately
generic: a lock screen must not show names, amounts or decisions.

``accepted`` means the push service took the message (HTTP 201) — not that the device displayed it.
"""

import json
import logging
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import requests
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

from app.core.config import get_settings

log = logging.getLogger(__name__)

# Push services of the major browsers (exact hosts, or a suffix starting with ".").
ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",  # Chrome, Chromium-based browsers, Android
    "updates.push.services.mozilla.com",  # Firefox
    "web.push.apple.com",  # Safari
    ".notify.windows.com",  # Edge (WNS)
)
TIMEOUT_SECONDS = 10
GENERIC_PAYLOAD = {"title": "ConnectHiveCRM", "body": "You have a new notification.", "url": "/notifications"}

Outcome = Literal["accepted", "gone", "failed"]


def allowed_endpoint(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or port not in (None, 443) or parts.username or parts.password:
        return False
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in ALLOWED_PUSH_HOSTS)


@dataclass(frozen=True)
class Subscription:
    endpoint: str
    p256dh: str
    auth: str


def enabled() -> bool:
    s = get_settings()
    return bool(s.webpush_vapid_public_key and s.webpush_vapid_private_key)


def _session() -> requests.Session:
    session = requests.Session()
    session.max_redirects = 0  # a redirect would bypass the host allowlist
    session.trust_env = False
    return session


def send(sub: Subscription, payload: dict | None = None, *, session: requests.Session | None = None) -> Outcome:
    """Send one push. ``gone`` (404/410) means the browser dropped the subscription: delete it."""
    if not allowed_endpoint(sub.endpoint):
        return "failed"
    s = get_settings()
    try:
        webpush(
            {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            data=json.dumps(payload or GENERIC_PAYLOAD),
            vapid_private_key=Vapid02.from_string(private_key=s.webpush_vapid_private_key),
            vapid_claims={"sub": s.webpush_subject},
            timeout=TIMEOUT_SECONDS,
            ttl=24 * 3600,
            requests_session=session or _session(),
        )
        return "accepted"
    except WebPushException as exc:
        code = exc.response.status_code if exc.response is not None else None
        if code in (404, 410):
            return "gone"
        log.warning("web push rejected: HTTP %s", code)
        return "failed"
    except (requests.RequestException, ValueError) as exc:
        log.warning("web push failed: %s", type(exc).__name__)
        return "failed"
