"""Advanced pre-boarding (Phase 8): templates, HR tasks and exceptions, portal invitations (hashed,
expiring, revocable), candidate isolation (own record, no HR tasks or notes, token useless for
the HRMS API), explicit joining without duplicates, reminders, tenant isolation and plan."""

import re
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode
from app.models import (
    DomainEvent,
    Employee,
    EmployeeDocument,
    Notification,
    OnboardingRecord,
    PreboardingInvitation,
    PreboardingRecord,
    User,
)
from app.services import preboarding_service
from tests.conftest import auth_headers

R = RoleCode
URL = "/api/v1/preboarding"
PORTAL = "/api/v1/preboarding-portal"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
JOIN_DATE = (date.today() + timedelta(days=20)).isoformat()


def category(client, acme):
    cats = client.get("/api/v1/documents/categories", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json()
    return cats[0]["id"]


def template(client, acme, cat_id):
    tasks = [
        {
            "title": "Upload ID proof",
            "category": "employee",
            "owner_type": "employee",
            "due_offset_days": 7,
            "document_category_id": cat_id,
        },
        {"title": "Share emergency contact", "category": "employee", "owner_type": "employee", "due_offset_days": 5},
        {"title": "Order laptop", "category": "it", "owner_type": "record_creator", "due_offset_days": 3},
        {
            "title": "Contractor NDA",
            "category": "compliance",
            "owner_type": "employee",
            "conditions": {"employment_types": ["contract"]},
        },
    ]
    r = client.post(
        "/api/v1/checklist-templates",
        json={"name": "Standard pre-joining", "kind": "preboarding", "tasks": tasks},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def create(client, acme, **kw):
    body = {
        "first_name": "Priya",
        "last_name": "Prejoin",
        "personal_email": "priya.prejoin@example.net",
        "planned_joining_date": JOIN_DATE,
        "department_id": str(acme.departments["ENG"].id),
        "manager_employee_id": str(acme.employees["manager"].id),
        "joining_instructions": "Report to reception at 9:30.",
        "internal_notes": "Salary negotiated upwards; keep confidential.",
        **kw,
    }
    r = client.post(URL, json=body, headers=auth_headers(acme.users[R.HR_ADMIN]))
    assert r.status_code == 201, r.text
    return r.json()


def invite(client, acme, rid, outbox):
    outbox.clear()
    r = client.post(f"{URL}/{rid}/invite", headers=auth_headers(acme.users[R.HR_ADMIN]))
    assert r.status_code == 200, r.text
    (msg,) = [m for m in outbox if m.kind == "preboarding_invitation"]
    return re.search(r"#token=([A-Za-z0-9_-]+)", msg.text).group(1)


def session(client, acme, token):
    return client.post(f"{PORTAL}/session", json={"token": token}, headers=acme.host)


def portal(acme, access):
    return {"Authorization": f"Bearer {access}", **acme.host}


def test_permissions_and_notes(client, acme):
    rec = create(client, acme)
    for role in (R.EMPLOYEE, R.MANAGER, R.FINANCE):
        assert client.get(URL, headers=auth_headers(acme.users[role])).status_code == 403
    exec_h = auth_headers(acme.users[R.HR_EXECUTIVE])
    seen = client.get(f"{URL}/{rec['id']}", headers=exec_h).json()
    assert seen["internal_notes"] is None
    assert rec["internal_notes"].startswith("Salary")
    r = client.post(
        URL,
        json={"first_name": "A", "last_name": "B", "personal_email": "a@b.example", "planned_joining_date": JOIN_DATE},
        headers=exec_h,
    )
    assert r.status_code == 403
    # One open record per personal e-mail.
    r = client.post(
        URL,
        json={
            "first_name": "P",
            "last_name": "Q",
            "personal_email": "PRIYA.prejoin@example.net",
            "planned_joining_date": JOIN_DATE,
        },
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 409


def test_template_tasks(client, acme):
    cat = category(client, acme)
    template(client, acme, cat)
    rec = create(client, acme)
    tasks = {t["title"]: t for t in rec["tasks"]}
    assert set(tasks) == {"Upload ID proof", "Share emergency contact", "Order laptop"}  # NDA is for contractors
    assert tasks["Upload ID proof"]["owner"] == "candidate" and tasks["Upload ID proof"]["kind"] == "document"
    assert tasks["Order laptop"]["owner"] == "hr" and tasks["Order laptop"]["assignee_user_id"] == str(
        acme.users[R.HR_ADMIN].id
    )
    assert tasks["Order laptop"]["due_date"] == (date.fromisoformat(JOIN_DATE) - timedelta(days=3)).isoformat()
    contractor = create(client, acme, personal_email="c@example.net", employment_type="contract")
    assert "Contractor NDA" in {t["title"] for t in contractor["tasks"]}


def test_portal_flow_and_isolation(client, db, acme, globex, outbox):
    cat = category(client, acme)
    template(client, acme, cat)
    rec = create(client, acme)
    other = create(client, acme, first_name="Other", personal_email="other@example.net")
    token = invite(client, acme, rec["id"], outbox)
    stored = db.scalar(select(PreboardingInvitation).where(PreboardingInvitation.record_id == rec["id"]))
    assert stored.token_hash != token and len(stored.token_hash) == 64
    r = session(client, acme, token)
    assert r.status_code == 200, r.text
    access = r.json()["access_token"]
    me = client.get(f"{PORTAL}/me", headers=portal(acme, access))
    assert me.status_code == 200
    body = me.json()
    assert body["first_name"] == "Priya" and body["joining_instructions"].startswith("Report")
    assert {t["title"] for t in body["tasks"]} == {"Upload ID proof", "Share emergency contact"}
    assert "Salary" not in me.text and "Order laptop" not in me.text and "Prejoin" not in me.text
    # The portal token is useless for the HRMS API, and only valid on its company's host.
    for path in ("/api/v1/auth/me", "/api/v1/employees", f"{URL}/{rec['id']}"):
        assert client.get(path, headers=portal(acme, access)).status_code == 401, path
    assert client.get(f"{PORTAL}/me", headers=portal(globex, access)).status_code == 401
    assert session(client, globex, token).status_code == 401
    # Tasks: other people's are invisible, information needs an answer, documents need a file.
    other_task = client.get(f"{URL}/{other['id']}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()["tasks"][0]
    assert (
        client.post(f"{PORTAL}/tasks/{other_task['id']}/complete", json={}, headers=portal(acme, access)).status_code
        == 404
    )
    tasks = {t["title"]: t for t in body["tasks"]}
    hr_task = next(t for t in rec["tasks"] if t["owner"] == "hr")
    assert (
        client.post(f"{PORTAL}/tasks/{hr_task['id']}/complete", json={}, headers=portal(acme, access)).status_code
        == 404
    )
    assert (
        client.post(
            f"{PORTAL}/tasks/{tasks['Upload ID proof']['id']}/complete", json={}, headers=portal(acme, access)
        ).status_code
        == 422
    )
    r = client.post(
        f"{PORTAL}/tasks/{tasks['Share emergency contact']['id']}/complete",
        json={"response_text": "Mum, +91 90000 00000"},
        headers=portal(acme, access),
    )
    assert r.status_code == 200
    bad = client.post(
        f"{PORTAL}/tasks/{tasks['Upload ID proof']['id']}/upload",
        files={"file": ("id.exe", b"MZ\x90\x00binary", "application/octet-stream")},
        headers=portal(acme, access),
    )
    assert bad.status_code == 422
    r = client.post(
        f"{PORTAL}/tasks/{tasks['Upload ID proof']['id']}/upload",
        files={"file": ("id.pdf", PDF, "application/pdf")},
        headers=portal(acme, access),
    )
    assert r.status_code == 200, r.text
    assert all(t["status"] == "completed" for t in r.json()["tasks"])
    hr = auth_headers(acme.users[R.HR_ADMIN])
    detail = client.get(f"{URL}/{rec['id']}", headers=hr).json()
    assert detail["status"] == "in_progress"  # the HR task is still open
    f = client.get(f"{URL}/{rec['id']}/tasks/{tasks['Upload ID proof']['id']}/file", headers=hr)
    assert f.status_code == 200 and f.content == PDF
    assert db.scalar(select(Notification).where(Notification.type == "preboarding.document_uploaded")) is not None
    done = client.post(f"{URL}/{rec['id']}/tasks/{hr_task['id']}", json={"action": "complete"}, headers=hr)
    assert done.status_code == 200, done.text
    assert client.get(f"{URL}/{rec['id']}", headers=hr).json()["status"] == "ready"


def test_invitations_expire_and_are_revoked(client, db, acme, outbox):
    rec = create(client, acme)
    first = invite(client, acme, rec["id"], outbox)
    access = session(client, acme, first).json()["access_token"]
    second = invite(client, acme, rec["id"], outbox)
    assert session(client, acme, first).status_code == 401  # replaced
    assert client.get(f"{PORTAL}/me", headers=portal(acme, access)).status_code == 401  # session ends at once
    access2 = session(client, acme, second).json()["access_token"]
    assert client.get(f"{PORTAL}/me", headers=portal(acme, access2)).status_code == 200
    client.post(f"{URL}/{rec['id']}/revoke", headers=auth_headers(acme.users[R.HR_ADMIN]))
    assert client.get(f"{PORTAL}/me", headers=portal(acme, access2)).status_code == 401
    third = invite(client, acme, rec["id"], outbox)
    inv = db.scalar(select(PreboardingInvitation).where(PreboardingInvitation.revoked_at.is_(None)))
    inv.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert session(client, acme, third).status_code == 401
    assert session(client, acme, "not-a-real-token-but-long-enough").status_code == 401


def test_joining_creates_employee_once(client, db, acme, outbox):
    cat = category(client, acme)
    template(client, acme, cat)
    rec = create(client, acme)
    token = invite(client, acme, rec["id"], outbox)
    access = session(client, acme, token).json()["access_token"]
    upload_task = next(t for t in rec["tasks"] if t["kind"] == "document")
    client.post(
        f"{PORTAL}/tasks/{upload_task['id']}/upload",
        files={"file": ("id.pdf", PDF, "application/pdf")},
        headers=portal(acme, access),
    )
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {"mode": "create", "employee_code": "NEWJ01", "work_email": "priya@acme.example"}
    r = client.post(f"{URL}/{rec['id']}/join", json=body, headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "open_tasks"
    users_before = db.scalar(select(func.count()).select_from(User))
    r = client.post(f"{URL}/{rec['id']}/join", json={**body, "confirm_open_tasks": True}, headers=hr)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["record"]["status"] == "joined" and out["documents_moved"] == 1 and out["onboarding_id"]
    emp = db.get(Employee, out["employee_id"])
    assert emp.full_name == "Priya Prejoin" and emp.manager_id == acme.employees["manager"].id
    assert (
        db.scalar(select(func.count()).select_from(EmployeeDocument).where(EmployeeDocument.employee_id == emp.id)) == 1
    )
    assert db.scalar(select(OnboardingRecord).where(OnboardingRecord.employee_id == emp.id)) is not None
    # No account is created and portal access ends.
    assert db.scalar(select(func.count()).select_from(User)) == users_before
    assert client.get(f"{PORTAL}/me", headers=portal(acme, access)).status_code == 401
    again = client.post(f"{URL}/{rec['id']}/join", json={**body, "confirm_open_tasks": True}, headers=hr)
    assert again.status_code == 409


def test_joining_refuses_duplicates_and_links(client, db, acme):
    existing = acme.employees["report_a"]
    hr = auth_headers(acme.users[R.HR_ADMIN])
    rec = create(client, acme, personal_email=existing.work_email, first_name="Ravi", last_name="Report")
    dupes = client.get(f"{URL}/{rec['id']}", headers=hr).json()["possible_duplicates"]
    assert dupes and dupes[0]["employee_id"] == str(existing.id)
    r = client.post(
        f"{URL}/{rec['id']}/join",
        json={
            "mode": "create",
            "employee_code": "DUP001",
            "work_email": "ravi2@acme.example",
            "start_onboarding": False,
        },
        headers=hr,
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate_employee"
    count = db.scalar(select(func.count()).select_from(Employee))
    r = client.post(
        f"{URL}/{rec['id']}/join",
        json={"mode": "link", "employee_id": str(existing.id), "start_onboarding": False},
        headers=hr,
    )
    assert r.status_code == 200 and r.json()["employee_id"] == str(existing.id)
    assert db.scalar(select(func.count()).select_from(Employee)) == count
    second = create(client, acme, personal_email="someone@example.net")
    r = client.post(
        f"{URL}/{second['id']}/join",
        json={"mode": "link", "employee_id": str(existing.id), "start_onboarding": False},
        headers=hr,
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_linked"


def test_joined_event_for_workflows(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    w = client.post(
        "/api/v1/workflows",
        json={
            "name": "Joined",
            "trigger": "employee.joined",
            "definition": {"steps": [{"type": "audit", "note": "Joined from pre-boarding"}]},
        },
        headers=hr,
    ).json()
    assert client.post(f"/api/v1/workflows/{w['id']}/publish", headers=hr).status_code == 200
    rec = create(client, acme)
    client.post(
        f"{URL}/{rec['id']}/join",
        json={"mode": "create", "employee_code": "WFJ001", "work_email": "wfj@acme.example", "start_onboarding": False},
        headers=hr,
    )
    assert db.scalar(select(DomainEvent).where(DomainEvent.event_type == "employee.joined")) is not None


def test_reminders_never_join_automatically(client, db, acme, outbox):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    rec = create(client, acme)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    client.post(
        f"{URL}/{rec['id']}/tasks",
        json={
            "title": "Sign the offer",
            "owner": "candidate",
            "due_date": (date.today() - timedelta(days=4)).isoformat(),
        },
        headers=hr,
    )
    invite(client, acme, rec["id"], outbox)
    r = db.get(PreboardingRecord, rec["id"])
    r.planned_joining_date = date.fromisoformat(yesterday)
    db.flush()
    outbox.clear()
    first = preboarding_service.run_reminders(db)
    assert (
        first["overdue"] == 1 and first["escalated"] >= 1 and first["joining"] == 1 and first["candidate_emails"] == 1
    )
    reminder = next(m for m in outbox if m.kind == "preboarding_reminder")
    assert "Sign the offer" not in reminder.text and "token" not in reminder.text
    again = preboarding_service.run_reminders(db)
    assert again == {"overdue": 0, "escalated": 0, "joining": 0, "candidate_emails": 0}
    db.refresh(r)
    assert r.status in ("invited", "in_progress") and r.employee_id is None
    note = db.scalar(select(Notification).where(Notification.type == "preboarding.joining_due"))
    assert "passed" in note.title


def test_tenant_isolation_and_plan(client, acme, globex, factory, outbox):
    rec = create(client, acme)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{URL}/{rec['id']}", headers=g).status_code == 404
    assert client.post(f"{URL}/{rec['id']}/invite", headers=g).status_code == 404
    assert client.get(URL, headers=g).json()["total"] == 0
    small = factory.org("small", plan="strength")
    admin = factory.user(small, R.COMPANY_ADMIN)
    assert client.get(URL, headers=auth_headers(admin)).status_code == 403
    assert client.post(f"{PORTAL}/session", json={"token": "x" * 40}, headers=small.host).status_code == 401
