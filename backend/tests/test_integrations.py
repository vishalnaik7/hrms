"""Integration framework (Phase 11, increment 8): provider adapters, encrypted secrets shown once,
real connection tests (status only after a successful answer), outbound deliveries from the event
outbox (signed, identifiers only, once per event and connection, retries with backoff, failure log
and manual retry), Slack adapter, inbound signed webhooks (timestamp window, replay-safe),
permissions, plan gate and tenant isolation. External services are mocked: no live endpoint is
claimed."""

# ruff: noqa: F811
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.integrations import safe_http
from app.models import AuditLog, IntegrationConnection, IntegrationDelivery
from app.services import integration_service
from tests.conftest import auth_headers
from tests.test_workflows import drain, new_employee

URL = "/api/v1/integrations"
HOOK = "https://hooks.partner.example.com/hrms"
SLACK = "https://hooks.slack.com/services/T000/B000/XXXX"


def h(fx, role=R.COMPANY_ADMIN):
    return auth_headers(fx.users[role])


@pytest.fixture
def endpoint():
    calls: list[httpx.Request] = []
    replies: list[httpx.Response] = []

    def handler(request):
        calls.append(request)
        return replies.pop(0) if replies else httpx.Response(204)

    safe_http.set_test_transport(httpx.MockTransport(handler))
    yield calls, replies
    safe_http.set_test_transport(None)


def webhook(client, fx, events=("employee.created",), url=HOOK):
    r = client.post(
        f"{URL}/connections",
        json={"provider": "webhook", "name": "Partner", "config": {"url": url, "events": list(events)}},
        headers=h(fx),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_permissions_and_overview_without_secrets(client, acme):
    assert client.get(URL, headers=h(acme, R.HR_ADMIN)).status_code == 403
    c = webhook(client, acme)
    assert len(c["secret"]) > 30  # shown once
    body = client.get(URL, headers=h(acme))
    assert c["secret"] not in body.text
    o = body.json()
    assert {s["key"] for s in o["system"]} >= {"email", "sms", "storage", "ai", "payments", "esignature", "sso"}
    assert o["connections"][0]["secret_set"] is True and o["connections"][0]["status"] == "unverified"
    assert "employee.created" in {e["key"] for e in o["events"]}


def test_validation_refuses_unsafe_urls_unknown_events_and_bad_slack(client, acme):
    for config in (
        {"url": "http://10.0.0.5/x", "events": ["employee.created"]},
        {"url": "https://169.254.169.254/latest", "events": ["employee.created"]},
        {"url": HOOK, "events": ["salary.changed"]},
        {"url": HOOK, "events": []},
        {"url": HOOK, "events": ["employee.created"], "headers": {"X": "1"}},
    ):
        r = client.post(
            f"{URL}/connections", json={"provider": "webhook", "name": "Bad", "config": config}, headers=h(acme)
        )
        assert r.status_code == 422, config
    r = client.post(
        f"{URL}/connections",
        json={
            "provider": "slack",
            "name": "S",
            "config": {"events": ["leave.approved"]},
            "secret": "https://evil.example.com/",
        },
        headers=h(acme),
    )
    assert r.status_code == 422


def test_connection_test_reports_the_real_answer(client, db, acme, endpoint):
    calls, replies = endpoint
    c = webhook(client, acme)
    replies.append(httpx.Response(401))
    r = client.post(f"{URL}/connections/{c['id']}/test", headers=h(acme)).json()
    assert r["ok"] is False and r["status"] == 401 and r["integration"]["status"] == "failing"
    r = client.post(f"{URL}/connections/{c['id']}/test", headers=h(acme)).json()
    assert r["ok"] is True and r["integration"]["status"] == "ok"
    req = calls[-1]
    expected = hmac.new(
        c["secret"].encode(), req.headers["X-CHCRM-Timestamp"].encode() + b"." + req.content, hashlib.sha256
    ).hexdigest()
    assert req.headers["X-CHCRM-Signature"] == f"v1={expected}"
    assert json.loads(req.content)["event"] == "integration.test"


def test_outbound_delivery_once_per_event_identifiers_only(client, db, acme, endpoint):
    calls, _ = endpoint
    c = webhook(client, acme)
    new_employee(client, acme, "INT001")
    drain(db)  # dispatches the event (no workflow listens; the integration does)
    assert integration_service.deliver_pending(db) == {"sent": 1, "retrying": 0, "failed": 0, "suspended": 0}
    (req,) = calls
    body = req.content.decode()
    event = json.loads(body)
    assert event["event"] == "employee.created" and event["company"] == acme.org.name
    for private in ("Nina", "INT001", "int001@example.com"):
        assert private not in body
    # The same event is never delivered twice, even if fanned out again.
    from app.models import DomainEvent  # noqa: PLC0415

    ev = db.scalar(select(DomainEvent).where(DomainEvent.event_type == "employee.created"))
    assert integration_service.enqueue_for_event(db, ev) == 0
    assert integration_service.deliver_pending(db) == {"sent": 0, "retrying": 0, "failed": 0, "suspended": 0}
    log = client.get(f"{URL}/connections/{c['id']}/deliveries", headers=h(acme)).json()["items"]
    assert [d["status"] for d in log] == ["succeeded"]


def test_retries_with_backoff_then_fails_and_can_be_retried(client, db, acme, endpoint, monkeypatch):
    calls, replies = endpoint
    from app.core.config import get_settings  # noqa: PLC0415

    monkeypatch.setattr(get_settings(), "integration_max_attempts", 2)
    webhook(client, acme)
    new_employee(client, acme, "INT002")
    drain(db)
    replies.extend([httpx.Response(503), httpx.Response(503)])
    assert integration_service.deliver_pending(db)["retrying"] == 1
    d = db.scalar(select(IntegrationDelivery).where(IntegrationDelivery.direction == "outbound"))
    assert d.status == "pending" and d.next_attempt_at > datetime.now(UTC)
    d.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert integration_service.deliver_pending(db)["failed"] == 1
    db.refresh(d)
    assert d.status == "failed" and d.response_status == 503 and d.attempts == 2
    r = client.post(f"{URL}/deliveries/{d.id}/retry", headers=h(acme))
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert integration_service.deliver_pending(db)["sent"] == 1
    assert len(calls) == 3
    # 4xx answers are permanent: no retry.
    new_employee(client, acme, "INT003")
    drain(db)
    replies.append(httpx.Response(400))
    assert integration_service.deliver_pending(db)["failed"] == 1


def test_disabled_connection_gets_no_events(client, db, acme, endpoint):
    calls, _ = endpoint
    c = webhook(client, acme)
    client.patch(f"{URL}/connections/{c['id']}", json={"enabled": False}, headers=h(acme))
    new_employee(client, acme, "INT004")
    drain(db)
    integration_service.deliver_pending(db)
    assert calls == []


def test_slack_adapter_posts_a_short_message(client, db, acme, endpoint):
    calls, _ = endpoint
    r = client.post(
        f"{URL}/connections",
        json={"provider": "slack", "name": "HR channel", "config": {"events": ["employee.created"]}, "secret": SLACK},
        headers=h(acme),
    )
    assert r.status_code == 201 and "secret" not in r.json()
    assert SLACK not in client.get(URL, headers=h(acme)).text
    new_employee(client, acme, "INT005")
    drain(db)
    integration_service.deliver_pending(db)
    (req,) = calls
    assert str(req.url) == SLACK
    assert json.loads(req.content) == {"text": f"ConnectHiveCRM: Employee created ({acme.org.name})"}


def _signed(secret, payload, ts=None):
    body = json.dumps(payload).encode()
    ts = str(ts or int(time.time()))
    sig = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return body, {"X-CHCRM-Timestamp": ts, "X-CHCRM-Signature": f"v1={sig}", "Content-Type": "application/json"}


def test_inbound_webhook_verifies_signature_window_and_replays(client, db, acme, globex):
    r = client.post(f"{URL}/connections", json={"provider": "inbound", "name": "ATS"}, headers=h(acme))
    c = r.json()
    path, secret = c["endpoint"], c["secret"]
    body, headers = _signed(secret, {"event_id": "e-1", "event": "candidate.synced"})
    ok = client.post(path, content=body, headers={**headers, **acme.host})
    assert ok.status_code == 202 and ok.json() == {"status": "accepted"}
    again = client.post(path, content=body, headers={**headers, **acme.host})
    assert again.json() == {"status": "duplicate"}
    bad_sig = {**headers, "X-CHCRM-Signature": "v1=" + "0" * 64}
    assert client.post(path, content=body, headers={**bad_sig, **acme.host}).status_code == 400
    old_body, old = _signed(secret, {"event_id": "e-2", "event": "x"}, ts=int(time.time()) - 3600)
    assert client.post(path, content=old_body, headers={**old, **acme.host}).status_code == 400
    # Another company's host cannot use this endpoint.
    assert client.post(path, content=body, headers={**headers, **globex.host}).status_code == 400
    conn = db.get(IntegrationConnection, c["id"])
    inbound = db.scalars(select(IntegrationDelivery).where(IntegrationDelivery.connection_id == conn.id)).all()
    assert len(inbound) == 1 and inbound[0].payload == {
        "event_id": "e-1",
        "event": "candidate.synced",
        "bytes": len(body),
    }


def test_plan_gate_and_tenant_isolation(client, db, acme, globex, factory):
    c = webhook(client, acme)
    other = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.patch(f"{URL}/connections/{c['id']}", json={"enabled": False}, headers=other).status_code == 404
    assert client.get(f"{URL}/connections/{c['id']}/deliveries", headers=other).status_code == 404
    assert client.get(URL, headers=other).json()["connections"] == []
    fx = factory.org("small", plan="foundation")
    admin = factory.user(fx, R.COMPANY_ADMIN)
    assert client.get(URL, headers=auth_headers(admin)).json()["connections_available"] is False
    r = client.post(
        f"{URL}/connections",
        json={"provider": "webhook", "name": "Xyz", "config": {"url": HOOK, "events": ["employee.created"]}},
        headers=auth_headers(admin),
    )
    assert r.status_code == 403, r.text


def test_secret_rotation_and_audit_never_store_secrets(client, db, acme):
    c = webhook(client, acme)
    r = client.post(f"{URL}/connections/{c['id']}/rotate-secret", headers=h(acme)).json()
    assert r["secret"] != c["secret"]
    stored = db.get(IntegrationConnection, c["id"]).secret_encrypted
    assert c["secret"] not in stored and r["secret"] not in stored
    for a in db.scalars(select(AuditLog).where(AuditLog.resource_type == "integration")):
        assert r["secret"] not in json.dumps(a.meta or {}) and c["secret"] not in json.dumps(a.meta or {})
