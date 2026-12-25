"""Phase 19 module 3: biometric device integration. Provider adapters (only live ones can be
registered), device secrets (shown once, stored encrypted), HMAC-signed ingestion with timestamp
window, idempotent event ids, per-event validation, unmapped events re-queued by a mapping,
duplicate window, direction inference, punches at device time, failure back-off and manual
retry, reconciliation, health, RBAC, plan gating, tenant isolation and RLS."""

import json
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.billing.features import TIME_TRACKING
from app.core.permissions import RoleCode as R
from app.db import rls
from app.integrations.hub import signature
from app.models import AttendancePunch, AuditLog, BiometricDevice, BiometricEvent
from app.services import attendance_service, biometric_service
from tests.conftest import auth_headers
from tests.test_entitlements import override

B = "/api/v1/biometric"


def h(fx, role):
    return auth_headers(fx.users[role])


def register(client, fx, serial="DEV-001", **kw):
    r = client.post(
        f"{B}/devices",
        json={"name": "Front gate", "serial_number": serial, "provider": "generic_push", **kw},
        headers=h(fx, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    return r.json()


def push(client, fx, serial, secret, events, *, ts=None, sig=None, path="ingest"):
    body = json.dumps({"events": events}).encode()
    stamp = str(ts or int(time.time()))
    headers = {
        **fx.host,
        "X-Device-Serial": serial,
        "X-CHCRM-Timestamp": stamp,
        "X-CHCRM-Signature": sig or f"v1={signature(secret, stamp, body)}",
        "Content-Type": "application/json",
    }
    return client.post(f"{B}/{path}", content=body, headers=headers)


def ev(event_id, code, at, direction="unknown"):
    return {"id": event_id, "user_code": code, "time": at.isoformat(), "direction": direction}


def ago(minutes):
    return datetime.now(UTC) - timedelta(minutes=minutes)


def test_providers_registration_and_secret_handling(client, db, acme):
    hr = h(acme, R.HR_ADMIN)
    providers = {p["key"]: p for p in client.get(f"{B}/providers", headers=hr).json()}
    assert providers["generic_push"]["live"] is True
    assert providers["zkteco_adms"]["live"] is False
    r = client.post(f"{B}/devices", json={"name": "ZK", "serial_number": "ZK-1", "provider": "zkteco_adms"}, headers=hr)
    assert r.status_code == 422 and r.json()["error"]["code"] == "provider_not_connected"
    d = register(client, acme)
    assert len(d["secret"]) > 30 and d["secret_hint"].endswith(d["secret"][-4:])
    stored = db.get(BiometricDevice, d["id"])
    assert stored is not None and d["secret"] not in stored.secret_encrypted
    listed = client.get(f"{B}/devices", headers=hr).json()
    assert "secret" not in listed[0] and listed[0]["health"] == "never_connected"
    dup = client.post(
        f"{B}/devices", json={"name": "Dup", "serial_number": "DEV-001", "provider": "generic_push"}, headers=hr
    )
    assert dup.status_code == 409
    for role in (R.EMPLOYEE, R.MANAGER, R.PAYROLL_ADMIN):
        assert client.get(f"{B}/devices", headers=h(acme, role)).status_code == 403
    rotated = client.post(f"{B}/devices/{d['id']}/rotate-secret", headers=hr).json()
    assert rotated["secret"] != d["secret"]
    # The old secret no longer authenticates.
    assert push(client, acme, "DEV-001", d["secret"], []).status_code == 401
    assert push(client, acme, "DEV-001", rotated["secret"], []).status_code == 200


def test_authentication_failures_are_generic(client, acme):
    d = register(client, acme)
    secret = d["secret"]
    events = [ev("1", "100", ago(10))]
    assert push(client, acme, "NOPE", secret, events).status_code == 401
    assert push(client, acme, "DEV-001", "wrong-secret", events).status_code == 401
    assert push(client, acme, "DEV-001", secret, events, ts=int(time.time()) - 3600).status_code == 401
    r = push(client, acme, "DEV-001", secret, events, sig="v1=deadbeef")
    assert r.status_code == 401 and r.json()["error"]["code"] == "device_auth_failed"
    client.patch(f"{B}/devices/{d['id']}", json={"status": "disabled"}, headers=h(acme, R.HR_ADMIN))
    assert push(client, acme, "DEV-001", secret, events).status_code == 401


def test_ingest_map_process_duplicates_and_punches(client, db, acme):
    d = register(client, acme, duplicate_window_seconds=60)
    secret = d["secret"]
    me = acme.employees["me"]
    t_in, t_dup, t_out = ago(300), ago(300) + timedelta(seconds=20), ago(60)
    batch = [
        ev("a1", "1007", t_in),
        ev("a2", "1007", t_dup),
        ev("a3", "1007", t_out),
        {"id": "bad id!", "user_code": "1007", "time": t_in.isoformat()},
        {"id": "a4", "user_code": "1007", "time": "2026-01-01T09:00:00"},  # no offset
        ev("a5", "1007", datetime.now(UTC) + timedelta(hours=2)),  # future
    ]
    r = push(client, acme, "DEV-001", secret, batch)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] == 3 and body["duplicates"] == 0 and len(body["rejected"]) == 3
    assert body["processed"] == {"unmapped": 3}
    # Same event ids again: idempotent.
    assert push(client, acme, "DEV-001", secret, batch[:3]).json()["duplicates"] == 3

    m = client.post(
        f"{B}/enrollments", json={"device_user_code": "1007", "employee_id": str(me.id)}, headers=h(acme, R.HR_ADMIN)
    )
    assert m.status_code == 201 and m.json()["requeued_events"] == 3
    biometric_service.process_tenant(db, acme.org.id)
    rows = {e.device_event_id: e for e in db.scalars(select(BiometricEvent).where(BiometricEvent.device_id == d["id"]))}
    assert rows["a1"].status == "processed" and rows["a2"].status == "duplicate" and rows["a3"].status == "processed"
    punches = list(
        db.scalars(
            select(AttendancePunch).where(AttendancePunch.employee_id == me.id).order_by(AttendancePunch.occurred_at)
        )
    )
    assert [p.kind for p in punches] == ["in", "out"] and {p.source for p in punches} == {"biometric"}
    assert abs((punches[0].occurred_at - t_in).total_seconds()) < 1
    dup_map = client.post(
        f"{B}/enrollments", json={"device_user_code": "1007", "employee_id": str(me.id)}, headers=h(acme, R.HR_ADMIN)
    )
    assert dup_map.status_code == 409
    rec = client.get(
        f"{B}/reconciliation",
        params={
            "start": str((ago(600)).date() - timedelta(days=1)),
            "end": str(datetime.now(UTC).date() + timedelta(days=1)),
        },
        headers=h(acme, R.HR_ADMIN),
    ).json()
    assert rec["totals"]["received"] == 3 and rec["totals"]["processed"] == 2
    assert rec["totals"]["duplicate"] == 1 and rec["totals"]["punches"] == 2 and rec["totals"]["unreconciled"] == 0
    health = client.get(f"{B}/health", headers=h(acme, R.HR_ADMIN)).json()
    assert health[0]["health"] == "online"
    assert (
        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "biometric.events_received")) >= 1
    )


def test_failures_back_off_and_manual_retry(client, db, acme, monkeypatch):
    d = register(client, acme)
    me = acme.employees["me"]
    client.post(
        f"{B}/enrollments", json={"device_user_code": "77", "employee_id": str(me.id)}, headers=h(acme, R.HR_ADMIN)
    )
    calls = {"n": 0}
    real = attendance_service.recalculate

    def broken(*a, **kw):
        calls["n"] += 1
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(attendance_service, "recalculate", broken)
    body = push(client, acme, "DEV-001", d["secret"], [ev("f1", "77", ago(30), "in")]).json()
    assert body["processed"] == {"failed": 1}
    row = db.scalar(select(BiometricEvent).where(BiometricEvent.device_event_id == "f1"))
    assert row is not None and row.attempts == 1 and row.next_attempt_at is not None
    assert "RuntimeError" in (row.last_error or "") and "hiccup" not in (row.last_error or "")
    # Not due yet: the worker leaves it alone.
    assert biometric_service.process_tenant(db, acme.org.id) == {}
    monkeypatch.setattr(attendance_service, "recalculate", real)
    r = client.post(f"{B}/events/retry", json={"status": "failed"}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200 and r.json()["requeued"] == 1 and r.json()["now_processed"] == 1
    assert client.post(f"{B}/events/retry", json={}, headers=h(acme, R.HR_ADMIN)).status_code == 422
    assert client.post(f"{B}/events/retry", json={"status": "failed"}, headers=h(acme, R.MANAGER)).status_code == 403
    listed = client.get(f"{B}/events", params={"status": "processed"}, headers=h(acme, R.HR_ADMIN)).json()
    assert listed["total"] == 1 and listed["items"][0]["employee_name"]


def test_plan_gating_isolation_and_rls(client, db, acme, globex):
    d = register(client, acme)
    push(client, acme, "DEV-001", d["secret"], [ev("x1", "5", ago(5))])
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{B}/devices", headers=g).json() == []
    assert client.get(f"{B}/events", headers=g).json()["total"] == 0
    assert client.patch(f"{B}/devices/{d['id']}", json={"name": "Hijack"}, headers=g).status_code == 404
    # Acme's device and secret do not work on Globex's address.
    assert push(client, globex, "DEV-001", d["secret"], [ev("x2", "5", ago(5))]).status_code == 401
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(BiometricEvent)) == 0
        assert db.scalar(select(func.count()).select_from(BiometricDevice)) == 0
    override(db, acme, feature=TIME_TRACKING, enabled=False)
    assert push(client, acme, "DEV-001", d["secret"], [ev("x3", "5", ago(5))]).status_code == 403
    assert client.get(f"{B}/devices", headers=h(acme, R.HR_ADMIN)).status_code == 403
