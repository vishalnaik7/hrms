"""Travel desk (Phase 7): drafts, submission, review by manager/HR, self-approval refusal,
withdrawal rules, completion, invalid dates, attachments, budgets, visibility and isolation."""

from datetime import date, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import ApprovalRecord, AuditLog, Notification
from tests.conftest import auth_headers

R = RoleCode
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def trip(days_ahead=10, length=3, **extra):
    start = date.today() + timedelta(days=days_ahead)
    return {
        "purpose": "Customer workshop",
        "destination": "Mumbai",
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=length - 1)).isoformat(),
        "estimated_amount": "45000.00",
        "currency": "INR",
        **extra,
    }


def create(client, user, **extra):
    r = client.post("/api/v1/travel-requests", json=trip(**extra), headers=auth_headers(user))
    assert r.status_code == 201, r.text
    return r.json()


def test_submit_review_approve_flow(client, db, acme):
    emp, mgr = acme.users[R.EMPLOYEE], acme.users[R.MANAGER]
    draft = create(client, emp)
    assert draft["status"] == "draft" and draft["can_submit"] and draft["days"] == 3
    # Drafts are private to the requester.
    assert client.get(f"/api/v1/travel-requests/{draft['id']}", headers=auth_headers(mgr)).status_code == 404
    r = client.post(f"/api/v1/travel-requests/{draft['id']}/submit", headers=auth_headers(emp))
    assert r.json()["status"] == "submitted"
    assert db.scalar(select(Notification).where(Notification.type == "travel.submitted")).recipient_user_id == mgr.id
    pending = client.get("/api/v1/travel-requests", params={"pending": True}, headers=auth_headers(mgr)).json()
    assert [x["id"] for x in pending["items"]] == [draft["id"]] and pending["items"][0]["can_review"]
    assert client.post(f"/api/v1/travel-requests/{draft['id']}/review", headers=auth_headers(mgr)).json()["status"] == (
        "under_review"
    )
    r = client.post(
        f"/api/v1/travel-requests/{draft['id']}/approve", json={"comment": "Go ahead"}, headers=auth_headers(mgr)
    )
    body = r.json()
    assert body["status"] == "approved" and body["decision_comment"] == "Go ahead"
    assert [h["action"] for h in body["history"]] == ["submitted", "review_started", "approved"]
    assert (
        db.scalar(select(AuditLog).where(AuditLog.action == "travel.approved")).meta["estimated_amount"] == "45000.00"
    )
    # Deciding twice is refused.
    again = client.post(
        f"/api/v1/travel-requests/{draft['id']}/reject", json={"comment": "x"}, headers=auth_headers(mgr)
    )
    assert again.status_code == 409


def test_reject_needs_reason_and_reviewer_scope(client, acme):
    emp = acme.users[R.EMPLOYEE]
    req = create(client, emp, submit=True)
    url = f"/api/v1/travel-requests/{req['id']}/reject"
    assert client.post(url, json={}, headers=auth_headers(acme.users[R.MANAGER])).status_code == 422
    # HR Executive (approve + read all) may decide; Finance (read all, no approve) may not.
    assert client.post(url, json={"comment": "No"}, headers=auth_headers(acme.users[R.FINANCE])).status_code in (
        403,
        404,
    )
    r = client.post(url, json={"comment": "Budget freeze"}, headers=auth_headers(acme.users[R.HR_EXECUTIVE]))
    assert r.status_code == 200 and r.json()["status"] == "rejected"


def test_no_self_approval_and_no_outside_reviewer(client, factory, acme):
    mgr = acme.users[R.MANAGER]
    own = create(client, mgr, submit=True)
    r = client.post(f"/api/v1/travel-requests/{own['id']}/approve", headers=auth_headers(mgr))
    assert r.status_code in (403, 404)
    # A manager outside the reporting line cannot see or review the request.
    other_mgr = factory.user(acme, R.MANAGER)
    req = create(client, acme.users[R.EMPLOYEE], submit=True)
    assert client.get(f"/api/v1/travel-requests/{req['id']}", headers=auth_headers(other_mgr)).status_code == 404
    assert (
        client.post(f"/api/v1/travel-requests/{req['id']}/approve", headers=auth_headers(other_mgr)).status_code == 404
    )


def test_invalid_dates(client, acme):
    emp = auth_headers(acme.users[R.EMPLOYEE])
    bad = trip()
    bad["end_date"] = (date.fromisoformat(bad["start_date"]) - timedelta(days=1)).isoformat()
    assert client.post("/api/v1/travel-requests", json=bad, headers=emp).status_code == 422
    assert client.post("/api/v1/travel-requests", json=trip(length=200), headers=emp).status_code == 422
    assert client.post("/api/v1/travel-requests", json=trip(estimated_amount="-1"), headers=emp).status_code == 422
    assert client.post("/api/v1/travel-requests", json=trip(currency="inr"), headers=emp).status_code == 422
    # A past trip can be drafted but not submitted.
    past = create(client, acme.users[R.EMPLOYEE], days_ahead=-5)
    r = client.post(f"/api/v1/travel-requests/{past['id']}/submit", headers=emp)
    assert r.status_code == 422


def test_withdraw_rules_and_completion(client, acme):
    emp, mgr, hr = acme.users[R.EMPLOYEE], acme.users[R.MANAGER], acme.users[R.HR_ADMIN]
    req = create(client, emp, submit=True)
    client.post(f"/api/v1/travel-requests/{req['id']}/approve", headers=auth_headers(mgr))
    # Approved but not started: the requester may withdraw.
    r = client.post(
        f"/api/v1/travel-requests/{req['id']}/withdraw", json={"comment": "Cancelled"}, headers=auth_headers(emp)
    )
    assert r.json()["status"] == "cancelled"
    # Someone else cannot withdraw.
    other = create(client, emp, submit=True)
    assert client.post(f"/api/v1/travel-requests/{other['id']}/withdraw", headers=auth_headers(mgr)).status_code == 403
    # Completion only after the trip has started.
    client.post(f"/api/v1/travel-requests/{other['id']}/approve", headers=auth_headers(mgr))
    r = client.post(f"/api/v1/travel-requests/{other['id']}/complete", headers=auth_headers(hr))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_started"
    assert client.post(f"/api/v1/travel-requests/{other['id']}/complete", headers=auth_headers(emp)).status_code == 403


def test_edit_draft_with_version(client, acme):
    emp = auth_headers(acme.users[R.EMPLOYEE])
    d = create(client, acme.users[R.EMPLOYEE])
    body = {**trip(destination="Pune"), "version": d["version"]}
    r = client.put(f"/api/v1/travel-requests/{d['id']}", json=body, headers=emp)
    assert r.json()["destination"] == "Pune"
    assert client.put(f"/api/v1/travel-requests/{d['id']}", json=body, headers=emp).status_code == 409


def test_attachments(client, db, acme):
    emp, mgr = acme.users[R.EMPLOYEE], acme.users[R.MANAGER]
    req = create(client, emp, submit=True)
    url = f"/api/v1/travel-requests/{req['id']}/attachments"
    bad = client.post(url, files={"file": ("x.pdf", b"MZ not a pdf", "application/pdf")}, headers=auth_headers(emp))
    assert bad.status_code == 422
    r = client.post(url, files={"file": ("agenda.pdf", PDF, "application/pdf")}, headers=auth_headers(emp))
    assert r.status_code == 200 and r.json()["attachments"][0]["content_type"] == "application/pdf"
    att = r.json()["attachments"][0]["id"]
    # The manager (reviewer) can read it; the read is audited. An outsider cannot.
    got = client.get(f"{url}/{att}", headers=auth_headers(mgr))
    assert got.status_code == 200 and got.content == PDF and "attachment" in got.headers["content-disposition"]
    assert db.scalar(select(AuditLog).where(AuditLog.action == "travel.attachment_viewed"))
    assert (
        client.post(url, files={"file": ("a.pdf", PDF, "application/pdf")}, headers=auth_headers(mgr)).status_code
        == 403
    )


def test_budget_summary_and_filters(client, acme):
    emp, mgr = acme.users[R.EMPLOYEE], acme.users[R.MANAGER]
    req = create(client, emp, submit=True)
    client.post(f"/api/v1/travel-requests/{req['id']}/approve", headers=auth_headers(mgr))
    year = date.fromisoformat(req["start_date"]).year
    s = client.get(
        "/api/v1/travel-requests/summary", params={"year": year}, headers=auth_headers(acme.users[R.FINANCE])
    )
    assert s.status_code == 200
    assert s.json()["totals"] == [{"key": "total", "currency": "INR", "trips": 1, "estimated_amount": "45000.00"}]
    assert (
        client.get("/api/v1/travel-requests/summary", params={"year": year}, headers=auth_headers(mgr)).status_code
        == 403
    )
    hr = auth_headers(acme.users[R.HR_ADMIN])
    by_dept = client.get(
        "/api/v1/travel-requests", params={"department_id": str(acme.departments["FIN"].id)}, headers=hr
    ).json()
    assert by_dept["total"] == 0
    by_emp = client.get("/api/v1/travel-requests", params={"employee_id": str(acme.employees["me"].id)}, headers=hr)
    assert by_emp.json()["total"] == 1


def test_isolation_and_plan(client, acme, globex, factory):
    req = create(client, acme.users[R.EMPLOYEE], submit=True)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"/api/v1/travel-requests/{req['id']}", headers=g).status_code == 404
    assert client.get("/api/v1/travel-requests", headers=g).json()["total"] == 0
    small = factory.org("small", plan="foundation")
    u = factory.user(small, R.EMPLOYEE)
    r = client.post("/api/v1/travel-requests", json=trip(), headers=auth_headers(u))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
    assert select(ApprovalRecord) is not None
