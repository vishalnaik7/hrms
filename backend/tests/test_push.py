"""Web Push (Phase 9): endpoint allowlist (SSRF), subscription management, generic encrypted
payload, and honest delivery outcomes. Push services are a mock HTTP adapter; the payload is
decrypted with a real browser-style key pair to prove what a lock screen would show."""

import base64
import json
import os

import http_ece
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.integrations import webpush
from app.models import Notification, PushSubscription
from app.scripts.vapid_keys import generate
from app.services import notification_service, push_service
from tests.conftest import auth_headers

FCM = "https://fcm.googleapis.com/fcm/send/abc123"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Browser:
    """A browser's push keys: the server encrypts for these, and only the browser can decrypt."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth_secret = os.urandom(16)
        pub = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.keys = {"p256dh": b64(pub), "auth": b64(self.auth_secret)}

    def decrypt(self, body: bytes) -> dict:
        return json.loads(
            http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth_secret, version="aes128gcm")
        )


class PushService(requests.adapters.BaseAdapter):
    """Answers every push with the given status; records requests."""

    def __init__(self, status=201, headers=None):
        super().__init__()
        self.status, self.headers, self.seen = status, headers or {}, []

    def send(self, request, **kwargs):
        self.seen.append(request)
        r = requests.Response()
        r.status_code, r.request, r.url = self.status, request, request.url
        r.headers.update(self.headers)
        r._content = b""
        return r

    def close(self):
        pass


def session_for(adapter):
    s = webpush._session()
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


@pytest.fixture
def vapid(monkeypatch):
    pub, priv = generate()
    s = get_settings()
    monkeypatch.setattr(s, "webpush_vapid_public_key", pub)
    monkeypatch.setattr(s, "webpush_vapid_private_key", priv)
    monkeypatch.setattr(s, "webpush_subject", "mailto:ops@example.com")
    return pub


@pytest.mark.parametrize(
    ("endpoint", "ok"),
    [
        (FCM, True),
        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
        ("https://web.push.apple.com/QABC", True),
        ("https://db5p.notify.windows.com/w/?token=x", True),
        ("http://fcm.googleapis.com/fcm/send/x", False),  # not HTTPS
        ("https://fcm.googleapis.com:8443/x", False),  # other port
        ("https://169.254.169.254/latest/meta-data", False),  # cloud metadata
        ("https://localhost/x", False),
        ("https://10.0.0.5/x", False),
        ("https://fcm.googleapis.com.attacker.example/x", False),
        ("https://notify.windows.com.evil.example/x", False),
        ("https://user:pw@fcm.googleapis.com/x", False),
        ("https://evil.example/?u=https://fcm.googleapis.com", False),
        ("not a url", False),
    ],
)
def test_endpoint_allowlist(endpoint, ok):
    assert webpush.allowed_endpoint(endpoint) is ok


def test_subscription_management(client, acme, vapid):
    h = auth_headers(acme.users[R.EMPLOYEE])
    assert client.get("/api/v1/me/push", headers=h).json() == {"enabled": True, "public_key": vapid, "devices": 0}
    keys = Browser().keys
    bad = client.post(
        "/api/v1/me/push/subscriptions", json={"endpoint": "https://169.254.169.254/x", "keys": keys}, headers=h
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "push_endpoint_not_allowed"
    r = client.post("/api/v1/me/push/subscriptions", json={"endpoint": FCM, "keys": keys}, headers=h)
    assert r.status_code == 200 and r.json()["devices"] == 1
    # Same browser, now signed in as someone else: the subscription moves to that person.
    other = auth_headers(acme.users[R.MANAGER])
    assert (
        client.post("/api/v1/me/push/subscriptions", json={"endpoint": FCM, "keys": keys}, headers=other).json()[
            "devices"
        ]
        == 1
    )
    assert client.get("/api/v1/me/push", headers=h).json()["devices"] == 0
    assert client.post("/api/v1/me/push/unsubscribe", json={"endpoint": FCM}, headers=other).json()["devices"] == 0


def test_disabled_without_keys(client, acme):
    h = auth_headers(acme.users[R.EMPLOYEE])
    assert client.get("/api/v1/me/push", headers=h).json() == {"enabled": False, "public_key": None, "devices": 0}
    r = client.post("/api/v1/me/push/subscriptions", json={"endpoint": FCM, "keys": Browser().keys}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "push_unavailable"


def test_device_limit(client, acme, vapid):
    h = auth_headers(acme.users[R.EMPLOYEE])
    keys = Browser().keys
    for i in range(push_service.MAX_DEVICES):
        assert (
            client.post(
                "/api/v1/me/push/subscriptions", json={"endpoint": f"{FCM}{i}", "keys": keys}, headers=h
            ).status_code
            == 200
        )
    r = client.post("/api/v1/me/push/subscriptions", json={"endpoint": f"{FCM}x", "keys": keys}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "push_device_limit"


def subscribe(client, user, browser, endpoint=FCM):
    r = client.post(
        "/api/v1/me/push/subscriptions", json={"endpoint": endpoint, "keys": browser.keys}, headers=auth_headers(user)
    )
    assert r.status_code == 200


def test_notify_queues_and_worker_sends_generic_encrypted_push(client, db, acme, vapid):
    employee, manager = acme.users[R.EMPLOYEE], acme.users[R.MANAGER]
    browser = Browser()
    subscribe(client, employee, browser)
    notification_service.notify(
        db,
        tenant_id=acme.org.id,
        user_ids=[employee.id, manager.id],
        type="leave.approved",
        title="Your leave for Ravi's wedding was approved",
        link="/leave",
    )
    rows = {
        n.recipient_user_id: n for n in db.scalars(select(Notification).where(Notification.type == "leave.approved"))
    }
    assert rows[employee.id].push_status == "pending" and rows[manager.id].push_status is None  # manager has no device
    service = PushService(201)
    assert push_service.send_pending(db, session=session_for(service)) == {
        "accepted": 1,
        "failed": 0,
        "retrying": 0,
        "removed": 0,
    }
    (req,) = service.seen
    assert req.url == FCM and req.headers["Content-Encoding"] == "aes128gcm"
    assert req.headers["Authorization"].startswith("vapid t=")
    assert b"Ravi" not in req.body
    assert browser.decrypt(req.body) == webpush.GENERIC_PAYLOAD  # no title or details on the lock screen
    db.refresh(rows[employee.id])
    assert rows[employee.id].push_status == "accepted"


def test_gone_subscription_removed_and_failures_retried(client, db, acme, vapid, monkeypatch):
    employee = acme.users[R.EMPLOYEE]
    subscribe(client, employee, Browser())

    def queue():
        notification_service.notify(db, tenant_id=acme.org.id, user_ids=[employee.id], type="leave.approved", title="x")

    queue()
    monkeypatch.setattr(get_settings(), "email_max_attempts", 2)
    assert push_service.send_pending(db, session=session_for(PushService(500)))["retrying"] == 1
    assert push_service.send_pending(db, session=session_for(PushService(500)))["failed"] == 1
    assert db.scalar(select(Notification.push_status).where(Notification.recipient_user_id == employee.id)) == "failed"
    queue()
    assert push_service.send_pending(db, session=session_for(PushService(410)))["removed"] == 1
    assert db.scalar(select(PushSubscription).where(PushSubscription.user_id == employee.id)) is None


def test_redirects_are_not_followed(vapid):
    service = PushService(302, {"Location": "http://169.254.169.254/latest/meta-data"})
    sub = webpush.Subscription(FCM, **Browser().keys)
    assert webpush.send(sub, session=session_for(service)) == "failed"
    assert len(service.seen) == 1  # the redirect target was never requested


def test_subscriptions_are_company_scoped(client, db, acme, globex, vapid):
    subscribe(client, acme.users[R.EMPLOYEE], Browser())
    h = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get("/api/v1/me/push", headers=h).json()["devices"] == 0
    # Unsubscribing another company's endpoint does nothing.
    client.post("/api/v1/me/push/unsubscribe", json={"endpoint": FCM}, headers=h)
    assert client.get("/api/v1/me/push", headers=auth_headers(acme.users[R.EMPLOYEE])).json()["devices"] == 1


def test_vapid_settings_validation():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="together"):
        Settings(webpush_vapid_public_key="x")
    with pytest.raises(ValueError, match="WEBPUSH_SUBJECT"):
        Settings(webpush_vapid_public_key="x", webpush_vapid_private_key="y", webpush_subject="ops@example.com")
