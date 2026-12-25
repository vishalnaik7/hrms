"""Phase 19 batch 2, module 2: ATS connections. Only the signed generic webhook is live (vendor
APIs are listed as not connected); the secret is shown once and stored encrypted; inbound
deliveries are HMAC-verified with a timestamp window, stored once per event id, validated and
imported (candidates de-duplicated by email, consent recorded as coming from the ATS); an
application to an unmapped job waits until the job is mapped; a closed requisition fails
permanently; retry; disabled connections, another company's host and a plan without recruitment
are refused; audit and isolation."""

# ruff: noqa: F811 - pytest fixtures imported from test_recruitment are used as parameters
import json
import time

from sqlalchemy import delete, func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.integrations.hub import signature
from app.models import (
    Application,
    AtsConnection,
    AtsInboundEvent,
    AuditLog,
    Candidate,
    JobRequisition,
    TenantEntitlementOverride,
)
from app.services import ats_service
from tests.conftest import auth_headers
from tests.test_recruitment import URL, approved, grant, h, rec  # noqa: F401

A = f"{URL}/ats"
IN = "/api/v1/ats/inbound"


def connect(client, fx, name="Main ATS", **kw):
    r = client.post(
        f"{A}/connections", json={"provider": "generic_webhook", "name": name, **kw}, headers=h(fx, R.HR_ADMIN)
    )
    assert r.status_code == 201, r.text
    return r.json()


def deliver(client, fx, cid, secret, event_id, event="candidate.upserted", data=None, *, ts=None, sig=None):
    payload = {"event_id": event_id, "event": event, "data": data if data is not None else cand()}
    body = json.dumps(payload).encode()
    stamp = str(ts or int(time.time()))
    headers = {
        **fx.host,
        "X-CHCRM-Timestamp": stamp,
        "X-CHCRM-Signature": sig or f"v1={signature(secret, stamp, body)}",
        "Content-Type": "application/json",
    }
    return client.post(f"{IN}/{cid}", content=body, headers=headers)


def cand(email="asha@example.org", **extra):
    return {"candidate": {"first_name": "Asha", "last_name": "Rao", "email": email, "location": "Pune"}, **extra}


def test_providers_and_connection_secrets(client, db, rec):
    providers = {p["key"]: p for p in client.get(f"{A}/providers", headers=h(rec, R.HR_ADMIN)).json()}
    assert providers["generic_webhook"]["live"] is True
    for key in ("greenhouse", "lever", "workable", "zoho_recruit"):
        assert providers[key]["live"] is False
        r = client.post(f"{A}/connections", json={"provider": key, "name": key}, headers=h(rec, R.HR_ADMIN))
        assert r.status_code == 409 and r.json()["error"]["code"] == "provider_not_connected"
    # ATS connections need ats:manage (HR admins), not ordinary recruitment access.
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert client.get(f"{A}/connections", headers=h(rec, role)).status_code == 403
    c = connect(client, rec, source_label="Greenhouse export")
    secret = c["secret"]
    assert len(secret) >= 32 and c["secret_hint"].endswith(secret[-4:])
    assert c["endpoint_path"] == f"/api/v1/ats/inbound/{c['id']}"
    row = db.get(AtsConnection, c["id"])
    assert secret not in row.secret_encrypted
    listed = client.get(f"{A}/connections", headers=h(rec, R.HR_ADMIN)).json()
    assert len(listed) == 1 and "secret" not in listed[0]
    dup = client.post(
        f"{A}/connections", json={"provider": "generic_webhook", "name": "Main ATS"}, headers=h(rec, R.HR_ADMIN)
    )
    assert dup.json()["error"]["code"] == "duplicate_name"
    # Rotation retires the old secret.
    new = client.post(f"{A}/connections/{c['id']}/rotate-secret", headers=h(rec, R.HR_ADMIN)).json()["secret"]
    assert new != secret
    assert deliver(client, rec, c["id"], secret, "evt-1").status_code == 401
    assert deliver(client, rec, c["id"], new, "evt-1").status_code == 200
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("ats.%"))))
    assert {"ats.connection_created", "ats.event_received", "ats.event_imported"} <= actions


def test_signed_inbound_import_and_idempotency(client, db, rec):
    c = connect(client, rec)
    cid, secret = c["id"], c["secret"]
    # Authentication: one generic answer for a bad signature, a stale timestamp and an unknown id.
    bad = deliver(client, rec, cid, "wrong-secret", "evt-1")
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "ats_auth_failed"
    stale = deliver(client, rec, cid, secret, "evt-1", ts=int(time.time()) - 3600)
    assert stale.status_code == 401
    assert deliver(client, rec, "00000000-0000-0000-0000-000000000000", secret, "evt-1").status_code == 401
    # Validation of the event after the signature.
    r = deliver(client, rec, cid, secret, "evt-2", data=cand(email="not-an-email"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_payload"
    r = deliver(client, rec, cid, secret, "evt 3 has spaces")
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_payload"
    assert db.scalar(select(func.count()).select_from(AtsInboundEvent)) == 0
    # A candidate is imported once; the same event id is a no-op.
    r = deliver(client, rec, cid, secret, "evt-1")
    assert r.status_code == 200 and r.json()["status"] == "processed", r.text
    assert deliver(client, rec, cid, secret, "evt-1").json() == {"status": "duplicate"}
    c1 = db.scalar(select(Candidate).where(Candidate.tenant_id == rec.org.id))
    assert c1.source == "ats:Main ATS" and c1.consent_source == "ats:Main ATS" and c1.location == "Pune"
    # The same person again (different case) is the same candidate.
    assert deliver(client, rec, cid, secret, "evt-4", data=cand(email="ASHA@example.org")).json()["status"] == (
        "processed"
    )
    assert db.scalar(select(func.count()).select_from(Candidate).where(Candidate.tenant_id == rec.org.id)) == 1
    # Unknown events are recorded and ignored, never imported.
    r = deliver(client, rec, cid, secret, "evt-5", event="interview.scheduled", data={})
    assert r.json()["status"] == "ignored"
    events = client.get(f"{A}/connections/{cid}/events", headers=h(rec, R.HR_ADMIN)).json()
    assert events["total"] == 3 and {e["status"] for e in events["items"]} == {"processed", "ignored"}


def test_applications_wait_for_job_mapping_and_retry(client, db, rec):
    c = connect(client, rec)
    cid, secret = c["id"], c["secret"]
    req = approved(client, rec, title="Platform Engineer")
    r = deliver(client, rec, cid, secret, "app-1", event="application.created", data=cand(job_id="R-204"))
    assert r.json()["status"] == "failed"
    ev = db.scalar(select(AtsInboundEvent).where(AtsInboundEvent.external_event_id == "app-1"))
    assert "not mapped" in ev.last_error and ev.next_attempt_at is None
    assert db.scalar(select(func.count()).select_from(Application)) == 0
    # Mapping the job releases the waiting event.
    r = client.post(
        f"{A}/connections/{cid}/mappings",
        json={"external_job_id": "R-204", "requisition_id": req["id"]},
        headers=h(rec, R.HR_ADMIN),
    )
    assert r.status_code == 201 and r.json()["requeued_events"] == 1
    db.expire_all()
    ev = db.get(AtsInboundEvent, ev.id)
    assert ev.status == "processed" and ev.application_id is not None
    application = db.get(Application, ev.application_id)
    assert str(application.requisition_id) == req["id"] and application.source == "ats:Main ATS"
    dup = client.post(
        f"{A}/connections/{cid}/mappings",
        json={"external_job_id": "R-204", "requisition_id": req["id"]},
        headers=h(rec, R.HR_ADMIN),
    )
    assert dup.json()["error"]["code"] == "duplicate_mapping"
    bad = client.post(
        f"{A}/connections/{cid}/mappings",
        json={"external_job_id": "R 204!", "requisition_id": req["id"]},
        headers=h(rec, R.HR_ADMIN),
    )
    assert bad.json()["error"]["code"] == "invalid_job_id"
    # The same application again is not created twice.
    r = deliver(client, rec, cid, secret, "app-2", event="application.created", data=cand(job_id="R-204"))
    assert r.json()["status"] == "processed"
    assert db.scalar(select(func.count()).select_from(Application)) == 1
    # A closed requisition fails permanently; retry after reopening succeeds.
    db.execute(update(JobRequisition).where(JobRequisition.id == req["id"]).values(status="closed"))
    db.commit()
    r = deliver(
        client, rec, cid, secret, "app-3", event="application.created", data=cand(email="b@example.org", job_id="R-204")
    )
    assert r.json()["status"] == "failed"
    db.execute(update(JobRequisition).where(JobRequisition.id == req["id"]).values(status="published"))
    db.commit()
    out = client.post(f"{A}/connections/{cid}/events/retry", json={}, headers=h(rec, R.HR_ADMIN)).json()
    assert out["requeued"] == 1 and out["now_processed"] == 1
    assert db.scalar(select(func.count()).select_from(Application)) == 2
    mappings = client.get(f"{A}/connections/{cid}/mappings", headers=h(rec, R.HR_ADMIN)).json()
    assert len(mappings) == 1 and mappings[0]["external_job_id"] == "R-204"
    assert (
        client.delete(f"{A}/connections/{cid}/mappings/{mappings[0]['id']}", headers=h(rec, R.HR_ADMIN)).status_code
        == 204
    )
    # The worker pass finds nothing left to do.
    assert ats_service.process_pending(db) == {}


def test_disabled_connection_isolation_and_plan(client, db, rec, globex):
    c = connect(client, rec)
    cid, secret = c["id"], c["secret"]
    # Another company's host never reaches this connection.
    grant(db, globex)
    assert deliver(client, globex, cid, secret, "x-1").status_code == 401
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{A}/connections", headers=g).json() == []
    assert client.get(f"{A}/connections/{cid}/events", headers=g).status_code == 404
    assert client.patch(f"{A}/connections/{cid}", json={"status": "disabled"}, headers=g).status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(AtsConnection)) == 0
    # A disabled connection accepts nothing.
    r = client.patch(f"{A}/connections/{cid}", json={"status": "disabled"}, headers=h(rec, R.HR_ADMIN))
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert deliver(client, rec, cid, secret, "x-2").status_code == 401
    client.patch(f"{A}/connections/{cid}", json={"status": "active"}, headers=h(rec, R.HR_ADMIN))
    assert deliver(client, rec, cid, secret, "x-3").status_code == 200
    # Without the recruitment add-on nothing is accepted.
    db.execute(delete(TenantEntitlementOverride).where(TenantEntitlementOverride.tenant_id == rec.org.id))
    db.commit()
    assert deliver(client, rec, cid, secret, "x-4").status_code in (402, 403)
    assert client.get(f"{A}/connections", headers=h(rec, R.HR_ADMIN)).status_code in (402, 403)
    assert db.scalar(select(func.count()).select_from(AtsInboundEvent)) == 1
