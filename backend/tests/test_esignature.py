"""E-signature (Phase 7) with the simulated adapter: unconfigured state, configuration and
connection test, sending with document access rules, webhook signature/replay/duplicate
handling, forward-only statuses, signed copy stored under document rules, isolation."""

import json
import time
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.integrations.esignature import SimulatedProvider
from app.models import AuditLog, EmployeeDocument, ESignatureConfig, IntegrationWebhookEvent
from tests.conftest import auth_headers

R = RoleCode
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
SECRET = "whsec-0123456789abcdef-acme"
WEBHOOK = "/api/v1/integrations/esignature/webhooks/simulated"


def configure(client, acme, test=True):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    r = client.put(
        "/api/v1/esignature/config",
        json={
            "provider": "simulated",
            "account_id": "acct-1",
            "api_key": "api-key-secret-xyz",
            "webhook_secret": SECRET,
        },
        headers=admin,
    )
    assert r.status_code == 200, r.text
    if test:
        r = client.post("/api/v1/esignature/config/test", headers=admin)
        assert r.json()["status"] == "active"
    return r.json()


def upload(client, acme, code="offer_letter", employee=None):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    cats = {c["code"]: c["id"] for c in client.get("/api/v1/documents/categories", headers=hr).json()}
    emp = employee or acme.employees["me"]
    r = client.post(
        f"/api/v1/employees/{emp.id}/documents",
        data={"category_id": cats[code], "title": "Offer letter"},
        files={"file": ("offer.pdf", PDF, "application/pdf")},
        headers=hr,
    )
    assert r.status_code == 201, r.text
    return r.json()


def send(client, acme, doc, user=None):
    return client.post(
        "/api/v1/esignature/requests",
        json={
            "document_id": doc["id"],
            "subject": "Please sign your offer letter",
            "extra_recipients": [{"name": "Company Signatory", "email": "signatory@example.com"}],
        },
        headers=auth_headers(user or acme.users[R.HR_ADMIN]),
    )


def hook(client, payload, secret=SECRET, timestamp=None, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode()
    sig = SimulatedProvider.sign(secret, body, timestamp)
    return client.post(
        WEBHOOK,
        content=body,
        headers={"X-Simulated-Signature": sig, "Content-Type": "application/json", "Host": "localhost"},
    )


def provider_ids(db, request_id):
    from app.models import SignatureRecipient, SignatureRequest

    r = db.get(SignatureRequest, uuid.UUID(request_id))
    recipients = db.scalars(
        select(SignatureRecipient).where(SignatureRecipient.request_id == r.id).order_by(SignatureRecipient.position)
    ).all()
    return r.provider_request_id, [x.provider_recipient_id for x in recipients]


def test_unconfigured_state_and_secret_handling(client, db, acme):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    out = client.get("/api/v1/esignature/config", headers=admin).json()
    assert out["configured"] is False and out["status"] == "unconfigured"
    assert [p["code"] for p in out["available_providers"]] == ["simulated"] and out["available_providers"][0][
        "simulated"
    ]
    doc = upload(client, acme)
    r = send(client, acme, doc)
    assert r.status_code == 409 and r.json()["error"]["code"] == "esignature_not_configured"
    cfg = configure(client, acme, test=False)
    assert cfg["status"] == "configured" and "api-key-secret" not in json.dumps(cfg) and cfg["webhook_secret_set"]
    row = db.scalar(select(ESignatureConfig))
    assert SECRET not in (row.webhook_secret_encrypted or "") and "api-key" not in (row.api_key_encrypted or "")
    assert send(client, acme, doc).status_code == 409  # not tested yet
    # Only Company Admin configures (HR Admin sends, but cannot configure).
    assert (
        client.put(
            "/api/v1/esignature/config", json={"provider": "simulated"}, headers=auth_headers(acme.users[R.HR_ADMIN])
        ).status_code
        == 403
    )
    bad = client.put(
        "/api/v1/esignature/config",
        json={"provider": "docusign", "api_key": "k", "webhook_secret": "x" * 20},
        headers=admin,
    )
    assert bad.status_code == 422


def test_provider_not_offered_when_not_allowed(client, acme, monkeypatch):
    monkeypatch.setattr(get_settings(), "esignature_providers", [])
    out = client.get("/api/v1/esignature/config", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json()
    assert out["available_providers"] == []


def test_send_and_complete_via_signed_webhooks(client, db, acme):
    configure(client, acme)
    doc = upload(client, acme)
    r = send(client, acme, doc)
    assert r.status_code == 201, r.text
    req = r.json()
    assert (
        req["status"] == "sent"
        and req["simulated"]
        and [x["name"] for x in req["recipients"]][1] == "Company Signatory"
    )
    pid, rids = provider_ids(db, req["id"])
    r = hook(client, {"event_id": "e1", "type": "recipient_signed", "request_id": pid, "recipient_id": rids[0]})
    assert r.json() == {"status": "processed"}
    r = hook(client, {"event_id": "e2", "type": "completed", "request_id": pid})
    assert r.json() == {"status": "processed"}
    detail = client.get(f"/api/v1/esignature/requests/{req['id']}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert detail["status"] == "completed" and detail["signed_document_id"]
    assert [e["status"] for e in detail["events"]] == ["sent", "recipient_signed", "completed"]
    signed = db.get(EmployeeDocument, uuid.UUID(detail["signed_document_id"]))
    assert signed.employee_id == acme.employees["me"].id and "SIMULATED" in signed.notes
    # The employee sees their own request.
    mine = client.get(
        "/api/v1/esignature/requests", params={"mine": True}, headers=auth_headers(acme.users[R.EMPLOYEE])
    ).json()
    assert mine["total"] == 1
    # Statuses only move forward.
    r = hook(client, {"event_id": "e3", "type": "cancelled", "request_id": pid})
    assert r.json() == {"status": "ignored"}


def test_invalid_signature_replay_and_duplicates(client, db, acme):
    configure(client, acme)
    req = send(client, acme, upload(client, acme)).json()
    pid, _ = provider_ids(db, req["id"])
    payload = {"event_id": "dup-1", "type": "expired", "request_id": pid}
    assert hook(client, payload, secret="wrong-secret-000000000").status_code == 400
    old = int(time.time()) - 3600
    assert hook(client, payload, timestamp=old).status_code == 400  # outside tolerance: replay refused
    tampered_body = json.dumps(payload).encode()
    sig = SimulatedProvider.sign(SECRET, tampered_body)
    r = client.post(
        WEBHOOK,
        content=tampered_body.replace(b"expired", b"cancel"),
        headers={"X-Simulated-Signature": sig, "Host": "localhost"},
    )
    assert r.status_code == 400
    assert hook(client, payload).json() == {"status": "processed"}
    assert hook(client, payload).json() == {"status": "duplicate"}
    assert db.scalar(select(func.count()).select_from(IntegrationWebhookEvent)) == 1
    assert db.scalar(select(AuditLog).where(AuditLog.action == "esignature.webhook_rejected"))
    assert (
        client.post(
            "/api/v1/integrations/esignature/webhooks/unknown", content=b"{}", headers={"Host": "localhost"}
        ).status_code
        == 404
    )


def test_webhook_cannot_cross_companies(client, db, acme, globex):
    configure(client, acme)
    req = send(client, acme, upload(client, acme)).json()
    pid, _ = provider_ids(db, req["id"])
    # Globex configures its own secret; signing with it does not verify for Acme's request.
    admin = auth_headers(globex.users[R.COMPANY_ADMIN])
    client.put(
        "/api/v1/esignature/config",
        json={"provider": "simulated", "api_key": "k-globex-123456", "webhook_secret": "globex-secret-0123456789"},
        headers=admin,
    )
    r = hook(client, {"event_id": "x1", "type": "completed", "request_id": pid}, secret="globex-secret-0123456789")
    assert r.status_code == 400
    # Globex users cannot see or cancel Acme requests.
    assert client.get(f"/api/v1/esignature/requests/{req['id']}", headers=admin).status_code == 404
    assert client.post(f"/api/v1/esignature/requests/{req['id']}/cancel", headers=admin).status_code == 404


def test_sender_needs_document_access(client, acme, factory):
    configure(client, acme)
    sensitive = upload(client, acme, code="identity_document")
    # HR Executive cannot read sensitive documents, so cannot send them either (no esignature:send by default anyway).
    r = send(client, acme, sensitive, user=acme.users[R.HR_EXECUTIVE])
    assert r.status_code == 403
    # A role with esignature:send but no sensitive-document access gets 404 for a sensitive document.
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    role = client.post(
        "/api/v1/company/roles",
        json={"name": "Signer", "permissions": ["esignature:send", "documents:read", "employees:read:all"]},
        headers=admin,
    ).json()
    user = factory.user(acme, R.EMPLOYEE)
    client.put(f"/api/v1/company/users/{user.id}/role", json={"role_id": role["id"]}, headers=admin)
    assert send(client, acme, sensitive, user=user).status_code == 404
    assert send(client, acme, upload(client, acme), user=user).status_code == 201


def test_cancel_and_plan(client, db, acme, factory):
    configure(client, acme)
    req = send(client, acme, upload(client, acme)).json()
    hr = auth_headers(acme.users[R.HR_ADMIN])
    assert client.post(f"/api/v1/esignature/requests/{req['id']}/cancel", headers=hr).json()["status"] == "cancelled"
    assert client.post(f"/api/v1/esignature/requests/{req['id']}/cancel", headers=hr).status_code == 409
    small = factory.org("small", plan="foundation")
    r = client.get("/api/v1/esignature/config", headers=auth_headers(factory.user(small, R.COMPANY_ADMIN)))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"request_id": 5}'])
def test_malformed_webhooks_rejected(client, raw):
    assert hook(client, None, raw=raw).status_code == 400
