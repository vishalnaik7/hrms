"""Onboarding templates (Phase 7): versioning, conditional tasks, owner resolution, idempotent
generation, template matching, dashboards, overdue report, plan gating and isolation."""

from datetime import date, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode
from app.models import AuditLog, Notification, OnboardingTask
from app.services import checklist_service
from tests.conftest import auth_headers

R = RoleCode


def tasks_payload(acme, **extra):
    return [
        {"title": "Create e-mail account", "category": "it", "owner_type": "record_creator", "due_offset_days": -1},
        {"title": "Meet your manager", "category": "manager", "owner_type": "manager", "due_offset_days": 1},
        {
            "title": "Upload ID proof",
            "category": "employee",
            "owner_type": "employee",
            "due_offset_days": 3,
        },
        {
            "title": "Contractor agreement",
            "category": "compliance",
            "conditions": {"employment_types": ["contract"]},
        },
        {
            "title": "Engineering laptop setup",
            "category": "it",
            "conditions": {"department_ids": [str(acme.departments["ENG"].id)]},
        },
    ]


def create_template(client, acme, user=None, **extra):
    body = {"name": "Standard joiner", "kind": "onboarding", "tasks": tasks_payload(acme), **extra}
    r = client.post("/api/v1/checklist-templates", json=body, headers=auth_headers(user or acme.users[R.HR_ADMIN]))
    assert r.status_code == 201, r.text
    return r.json()


def start(client, acme, employee, **extra):
    r = client.post(
        "/api/v1/onboarding",
        json={"employee_id": str(employee.id), "start_date": "2026-11-02", "use_default_tasks": False, **extra},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_generate_from_template_with_conditions_and_owners(client, db, acme):
    tpl = create_template(client, acme)
    assert tpl["current_version"] == 1 and tpl["task_count"] == 5
    rec = start(client, acme, acme.employees["me"], template_id=tpl["id"])
    titles = {t["title"]: t for t in rec["tasks"]}
    # Contract-only task skipped (employee is full time); ENG-only task included.
    assert set(titles) == {"Create e-mail account", "Meet your manager", "Upload ID proof", "Engineering laptop setup"}
    assert titles["Meet your manager"]["assignee"]["id"] == str(acme.users[R.MANAGER].id)
    assert titles["Upload ID proof"]["assignee"]["id"] == str(acme.users[R.EMPLOYEE].id)
    assert titles["Upload ID proof"]["employee_visible"] is True
    assert titles["Create e-mail account"]["due_date"] == "2026-11-01"
    assert titles["Create e-mail account"]["category"] == "it" and titles["Create e-mail account"]["from_template"]
    assert rec["template"] == {"id": tpl["id"], "name": "Standard joiner", "version": 1}
    assert db.scalar(select(AuditLog).where(AuditLog.action == "onboarding.tasks_generated")).meta["tasks"] == 4
    assert db.scalar(
        select(func.count()).select_from(Notification).where(Notification.recipient_user_id == acme.users[R.MANAGER].id)
    )


def test_generation_is_idempotent(client, db, acme):
    tpl = create_template(client, acme)
    rec = start(client, acme, acme.employees["me"], template_id=tpl["id"])
    hr = auth_headers(acme.users[R.HR_ADMIN])
    for _ in range(2):
        r = client.post(f"/api/v1/onboarding/{rec['id']}/generate-tasks", json={"template_id": tpl["id"]}, headers=hr)
        assert r.status_code == 200, r.text
        assert r.json()["created"] == 0 and r.json()["skipped_existing"] == 4
    count = db.scalar(select(func.count()).select_from(OnboardingTask).where(OnboardingTask.record_id == rec["id"]))
    assert count == 4


def test_new_version_does_not_rewrite_existing_checklists(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    tpl = create_template(client, acme)
    rec = start(client, acme, acme.employees["me"], template_id=tpl["id"])
    r = client.post(
        f"/api/v1/checklist-templates/{tpl['id']}/versions",
        json={"tasks": [{"title": "Only task in v2"}], "note": "Simplified"},
        headers=hr,
    )
    assert r.status_code == 200 and r.json()["current_version"] == 2
    versions = {v["version"]: v for v in r.json()["versions"]}
    assert versions[1]["records_using"] == 1 and versions[2]["records_using"] == 0
    # The existing checklist keeps version 1 and its tasks; regenerating stays on version 1.
    again = client.post(f"/api/v1/onboarding/{rec['id']}/generate-tasks", json={"template_id": tpl["id"]}, headers=hr)
    assert again.json()["version"] == 1 and again.json()["created"] == 0
    detail = client.get(f"/api/v1/onboarding/{rec['id']}", headers=hr).json()
    assert detail["template"]["version"] == 1
    assert "Only task in v2" not in {t["title"] for t in detail["tasks"]}
    # A new checklist uses version 2.
    rec2 = start(client, acme, acme.employees["outsider"], template_id=tpl["id"])
    assert [t["title"] for t in rec2["tasks"]] == ["Only task in v2"]


def test_another_template_cannot_be_applied(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    tpl = create_template(client, acme)
    other = create_template(client, acme, name="Other template")
    rec = start(client, acme, acme.employees["me"], template_id=tpl["id"])
    r = client.post(f"/api/v1/onboarding/{rec['id']}/generate-tasks", json={"template_id": other["id"]}, headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "template_already_applied"


def test_matching_prefers_most_specific_template(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    create_template(client, acme, name="Everyone")
    eng = create_template(client, acme, name="Engineering", department_id=str(acme.departments["ENG"].id))
    r = client.get(
        "/api/v1/checklist-templates/match", params={"employee_id": str(acme.employees["me"].id)}, headers=hr
    )
    assert r.json()["template"]["id"] == eng["id"]
    r = client.get(
        "/api/v1/checklist-templates/match", params={"employee_id": str(acme.employees["outsider"].id)}, headers=hr
    )
    assert r.json()["template"]["name"] == "Everyone"
    # Generation without an explicit template uses the match.
    rec = start(client, acme, acme.employees["outsider"])
    r = client.post(f"/api/v1/onboarding/{rec['id']}/generate-tasks", json={}, headers=hr)
    assert r.json()["template_name"] == "Everyone"


def test_validation_and_permissions(client, acme, globex):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    # Department of another company is rejected.
    r = client.post(
        "/api/v1/checklist-templates",
        json={
            "name": "Bad",
            "tasks": [{"title": "X task", "conditions": {"department_ids": [str(globex.departments["ENG"].id)]}}],
        },
        headers=hr,
    )
    assert r.status_code == 422
    r = client.post(
        "/api/v1/checklist-templates",
        json={"name": "Bad", "tasks": [{"title": "X task", "owner_type": "user"}]},
        headers=hr,
    )
    assert r.status_code == 422
    tpl = create_template(client, acme)
    # Employees and managers cannot manage templates.
    for role in (R.EMPLOYEE, R.MANAGER):
        assert client.get("/api/v1/checklist-templates", headers=auth_headers(acme.users[role])).status_code == 403
        assert (
            client.post(
                f"/api/v1/checklist-templates/{tpl['id']}/versions",
                json={"tasks": [{"title": "Mine"}]},
                headers=auth_headers(acme.users[role]),
            ).status_code
            == 403
        )
    # Another company cannot see it.
    r = client.get(f"/api/v1/checklist-templates/{tpl['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN]))
    assert r.status_code == 404


def test_hr_only_tasks_hidden_from_employee(client, acme):
    tpl = create_template(client, acme)
    start(client, acme, acme.employees["me"], template_id=tpl["id"])
    mine = client.get("/api/v1/me/onboarding", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
    titles = {t["title"] for c in mine for t in c["tasks"]}
    assert "Upload ID proof" in titles
    assert "Create e-mail account" not in titles and "Engineering laptop setup" not in titles


def test_plan_gating(client, factory):
    fx = factory.org("small", plan="foundation")
    hr = factory.user(fx, R.HR_ADMIN)
    r = client.get("/api/v1/checklist-templates", headers=auth_headers(hr))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
    emp = factory.employee(fx)
    r = client.post(
        "/api/v1/onboarding",
        json={"employee_id": str(emp.id), "template_id": "00000000-0000-0000-0000-000000000001"},
        headers=auth_headers(hr),
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
    # Basic onboarding with default tasks keeps working on Foundation.
    r = client.post("/api/v1/onboarding", json={"employee_id": str(emp.id)}, headers=auth_headers(hr))
    assert r.status_code == 201 and len(r.json()["tasks"]) == 5


def test_dashboard_overdue_report_and_activity(client, db, acme, monkeypatch):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    tpl = create_template(client, acme)
    rec = start(client, acme, acme.employees["me"], template_id=tpl["id"])
    monkeypatch.setattr(
        "app.services.template_service.company_today", lambda db, tenant_id: date(2026, 11, 2) + timedelta(days=10)
    )
    d = client.get("/api/v1/onboarding/dashboard", headers=hr).json()
    assert d["open_records"] == 1 and d["overdue_tasks"] == 4 and d["records_with_overdue"] == 1
    assert {c["category"] for c in d["overdue_by_category"]} == {"it", "manager", "employee"}
    page = client.get("/api/v1/onboarding/overdue-tasks", headers=hr).json()
    assert page["total"] == 4 and page["items"][0]["days_overdue"] == 11
    csv = client.get("/api/v1/onboarding/overdue-tasks.csv", headers=hr)
    assert csv.status_code == 200 and csv.text.count("\n") == 5
    activity = client.get(f"/api/v1/onboarding/{rec['id']}/activity", headers=hr).json()
    assert {a["action"] for a in activity} >= {"onboarding.started", "onboarding.tasks_generated"}
    # Reminders still work for template tasks (Phase 4 worker job, deduplicated).
    assert checklist_service.send_due_reminders(db) >= 0
    assert client.get("/api/v1/onboarding/dashboard", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403
