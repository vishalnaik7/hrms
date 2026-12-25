"""Phase 18 feature 10: grievance management. Categories (SLA, sensitive), case submission and
workflow, complainant vs handler views (internal notes and history hidden), confidential cases
(strict role access, assignment limits), respondent and manager exclusion, messages, reopen and
withdraw, overdue escalation worker, reports, audit and notifications without narratives,
validation and tenant isolation."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, GrievanceCase, Notification
from app.services import grievance_service
from tests.conftest import auth_headers

G = "/api/v1/grievances"
SECRET = "my supervisor shouted at me in the meeting on Monday"


def h(fx, role):
    return auth_headers(fx.users[role])


def categories(client, fx):
    hr = h(fx, R.HR_ADMIN)
    work = client.post(f"{G}/categories", json={"name": "Workplace", "sla_days": 10}, headers=hr)
    assert work.status_code == 201, work.text
    sens = client.post(f"{G}/categories", json={"name": "Harassment", "sla_days": 7, "sensitive": True}, headers=hr)
    return work.json(), sens.json()


def raise_case(client, fx, cat, role=R.EMPLOYEE, **extra):
    body = {"category_id": cat["id"], "subject": "Meeting conduct", "description": SECRET, **extra}
    r = client.post(f"{G}/cases", json=body, headers=h(fx, role))
    assert r.status_code == 201, r.text
    return r.json()


def test_ordinary_case_flow_and_views(client, db, acme):
    work, _ = categories(client, acme)
    emp, mgr, hr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER), h(acme, R.HR_ADMIN)
    # Categories: only handlers manage them; names are unique.
    assert client.post(f"{G}/categories", json={"name": "Pay"}, headers=emp).status_code == 403
    assert client.post(f"{G}/categories", json={"name": "workplace"}, headers=hr).status_code == 409
    assert [c["name"] for c in client.get(f"{G}/categories", headers=emp).json()] == ["Harassment", "Workplace"]

    case = raise_case(client, acme, work)
    assert case["reference"].startswith(f"GRV-{datetime.now(UTC).year}-") and case["status"] == "submitted"
    assert case["confidential"] is False and "assigned_to" not in case and case["is_complainant"]
    cid = case["id"]
    # The reporting line has no access; neither do other employees.
    assert client.get(f"{G}/cases/{cid}", headers=mgr).status_code == 404
    assert client.get(f"{G}/cases", headers=mgr).status_code == 403
    assert client.get(f"{G}/cases/{cid}", headers=h(acme, R.FINANCE)).status_code == 404
    # HR handles it.
    queue = client.get(f"{G}/cases", headers=hr).json()
    assert queue["total"] == 1 and "description" not in queue["items"][0]
    assert client.get(f"{G}/cases/{cid}", headers=hr).json()["is_handler"] is True
    r = client.post(f"{G}/cases/{cid}/transition", json={"action": "acknowledge"}, headers=hr)
    assert r.json()["status"] == "acknowledged" and r.json()["assigned_to"] == str(acme.users[R.HR_ADMIN].id)
    client.post(f"{G}/cases/{cid}/messages", json={"body": "Spoke to witness A", "internal": True}, headers=hr)
    client.post(f"{G}/cases/{cid}/messages", json={"body": "Can you share the date?"}, headers=hr)
    client.post(f"{G}/cases/{cid}/messages", json={"body": "It was 2 November"}, headers=emp)
    # The complainant cannot write internal notes and never sees them or internal history.
    assert (
        client.post(f"{G}/cases/{cid}/messages", json={"body": "x", "internal": True}, headers=emp).status_code == 403
    )
    mine = client.get(f"{G}/cases/{cid}", headers=emp).json()
    assert [m["body"] for m in mine["messages"]] == ["Can you share the date?", "It was 2 November"]
    assert mine["messages"][0]["author"] == "Case handler" and "witness" not in str(mine)
    handler_view = client.get(f"{G}/cases/{cid}", headers=hr).json()
    assert len(handler_view["messages"]) == 3
    # Resolve needs a resolution; the complainant may reopen; then close.
    assert client.post(f"{G}/cases/{cid}/transition", json={"action": "close"}, headers=hr).status_code == 409
    assert client.post(f"{G}/cases/{cid}/transition", json={"action": "resolve"}, headers=hr).status_code == 422
    client.post(f"{G}/cases/{cid}/transition", json={"action": "investigate"}, headers=hr)
    r = client.post(
        f"{G}/cases/{cid}/transition", json={"action": "resolve", "note": "Apology and training"}, headers=hr
    )
    assert r.json()["status"] == "resolved"
    assert client.post(f"{G}/cases/{cid}/reopen", json={"reason": "Happened again"}, headers=hr).status_code == 404
    assert (
        client.post(f"{G}/cases/{cid}/reopen", json={"reason": "Happened again"}, headers=emp).json()["status"]
        == "investigating"
    )
    client.post(f"{G}/cases/{cid}/transition", json={"action": "resolve", "note": "Moved teams"}, headers=hr)
    assert client.post(f"{G}/cases/{cid}/transition", json={"action": "close"}, headers=hr).json()["status"] == "closed"
    assert client.post(f"{G}/cases/{cid}/messages", json={"body": "One more"}, headers=emp).status_code == 409
    assert client.get(f"{G}/mine", headers=emp).json()["items"][0]["status"] == "closed"

    # Audit and notifications carry the reference, never the narrative.
    logs = db.scalars(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action.like("grievance.%"))
    ).all()
    assert {
        "grievance.submitted",
        "grievance.viewed",
        "grievance.acknowledge",
        "grievance.resolve",
        "grievance.close",
    } <= {a.action for a in logs}
    assert not any("shouted" in str(getattr(a, "metadata_", "")) for a in logs)
    notes = db.scalars(select(Notification).where(Notification.type.like("grievance.%"))).all()
    assert notes and not any("shouted" in (n.title + (n.body or "")) for n in notes)
    rep = client.get(f"{G}/report", headers=hr).json()
    assert rep["total"] == 1 and rep["by_status"] == {"closed": 1} and "description" not in str(rep)


def test_confidential_cases_and_conflicts(client, db, acme):
    work, harass = categories(client, acme)
    hr, ca, emp = h(acme, R.HR_ADMIN), h(acme, R.COMPANY_ADMIN), h(acme, R.EMPLOYEE)
    case = raise_case(client, acme, harass)
    assert case["confidential"] is True  # sensitive category forces it
    cid = case["id"]
    # An ordinary handler cannot see or touch it; the confidential handler can.
    assert client.get(f"{G}/cases/{cid}", headers=hr).status_code == 404
    assert client.get(f"{G}/cases", headers=hr).json()["total"] == 0
    assert client.get(f"{G}/report", headers=hr).json()["total"] == 0
    assert client.post(f"{G}/cases/{cid}/transition", json={"action": "acknowledge"}, headers=hr).status_code == 404
    assert client.get(f"{G}/cases", headers=ca).json()["total"] == 1
    # Only confidential handlers may be assigned; sensitive cases stay confidential.
    r = client.post(f"{G}/cases/{cid}/assign", json={"user_id": str(acme.users[R.HR_ADMIN].id)}, headers=ca)
    assert r.status_code == 422
    assert (
        client.post(f"{G}/cases/{cid}/assign", json={"user_id": str(acme.users[R.EMPLOYEE].id)}, headers=ca).status_code
        == 422
    )
    assert client.patch(f"{G}/cases/{cid}", json={"confidential": False}, headers=ca).status_code == 409
    # An ordinary case can be marked confidential only by a confidential handler.
    other = raise_case(client, acme, work, subject="Shift allocation")
    assert client.patch(f"{G}/cases/{other['id']}", json={"confidential": True}, headers=hr).status_code == 403
    assert (
        client.patch(f"{G}/cases/{other['id']}", json={"confidential": True}, headers=ca).json()["confidential"] is True
    )
    assert client.get(f"{G}/cases/{other['id']}", headers=hr).status_code == 404
    # The complainant still sees their own confidential cases.
    assert client.get(f"{G}/mine", headers=emp).json()["total"] == 2

    # A case about the HR admin: they never see or handle it, even though it is not confidential.
    about_hr = raise_case(
        client,
        acme,
        work,
        subject="About HR",
        respondent_employee_id=str(acme.users[R.HR_ADMIN].membership.employee_id),
    )
    assert client.get(f"{G}/cases/{about_hr['id']}", headers=hr).status_code == 404
    assert about_hr["id"] not in [c["id"] for c in client.get(f"{G}/cases", headers=hr).json()["items"]]
    # The respondent is not told; only handlers are notified.
    assert not db.scalar(
        select(func.count()).where(
            Notification.recipient_user_id == acme.users[R.HR_ADMIN].id, Notification.resource_id == about_hr["id"]
        )
    )
    # Handlers cannot handle their own cases.
    own = raise_case(client, acme, work, role=R.HR_ADMIN, subject="My own issue")
    assert client.post(f"{G}/cases/{own['id']}/transition", json={"action": "acknowledge"}, headers=hr).status_code in (
        403,
        404,
    )


def test_validation_withdraw_and_escalation(client, db, acme):
    work, _ = categories(client, acme)
    emp, hr = h(acme, R.EMPLOYEE), h(acme, R.HR_ADMIN)
    base = {"category_id": work["id"], "subject": "Meeting conduct", "description": SECRET}
    for bad in (
        {"description": "too short"},
        {"subject": "Hi"},
        {"respondent_employee_id": str(acme.employees["me"].id)},
        {"priority": "critical"},
        {"extra": "x"},
    ):
        assert client.post(f"{G}/cases", json={**base, **bad}, headers=emp).status_code == 422, bad
    client.put(
        f"{G}/categories/{work['id']}", json={"name": "Workplace", "sla_days": 10, "status": "inactive"}, headers=hr
    )
    assert client.post(f"{G}/cases", json=base, headers=emp).status_code == 422
    client.put(f"{G}/categories/{work['id']}", json={"name": "Workplace", "sla_days": 10}, headers=hr)

    w = raise_case(client, acme, work)
    assert client.post(f"{G}/cases/{w['id']}/withdraw", json={}, headers=hr).status_code == 404
    assert (
        client.post(f"{G}/cases/{w['id']}/withdraw", json={"reason": "Sorted"}, headers=emp).json()["status"]
        == "withdrawn"
    )
    assert client.post(f"{G}/cases/{w['id']}/withdraw", json={}, headers=emp).status_code == 409

    late = raise_case(client, acme, work, subject="Overdue matter")
    db.execute(
        update(GrievanceCase).where(GrievanceCase.id == late["id"]).values(due_at=datetime.now(UTC) - timedelta(days=1))
    )
    db.commit()
    assert client.get(f"{G}/cases", params={"overdue": True}, headers=hr).json()["total"] == 1
    assert grievance_service.escalate_overdue(db) == 1
    assert grievance_service.escalate_overdue(db) == 0  # new due date set
    db.execute(
        update(GrievanceCase).where(GrievanceCase.id == late["id"]).values(due_at=datetime.now(UTC) - timedelta(days=1))
    )
    db.commit()
    assert grievance_service.escalate_overdue(db) == 1
    db.expire_all()
    c = db.get(GrievanceCase, late["id"])
    assert c.escalation_level == 2 and c.priority == "high" and c.due_at > datetime.now(UTC)
    view = client.get(f"{G}/cases/{late['id']}", headers=hr).json()
    assert [e["action"] for e in view["history"]].count("escalated") == 2
    assert "escalated" not in [
        e["action"] for e in client.get(f"{G}/cases/{late['id']}", headers=emp).json()["history"]
    ]
    assert db.scalar(select(func.count()).where(Notification.type == "grievance.escalated")) >= 2


def test_tenant_isolation(client, db, acme, globex):
    work, _ = categories(client, acme)
    case = raise_case(client, acme, work)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{G}/cases/{case['id']}", headers=g).status_code == 404
    assert client.get(f"{G}/cases", headers=g).json()["total"] == 0
    assert client.get(f"{G}/categories", headers=g).json() == []
    assert (
        client.post(f"{G}/cases/{case['id']}/transition", json={"action": "acknowledge"}, headers=g).status_code == 404
    )
    assert client.post(
        f"{G}/cases", json={"category_id": work["id"], "subject": "Cross tenant", "description": SECRET}, headers=g
    ).status_code in (422, 403)
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(GrievanceCase)) == 0
