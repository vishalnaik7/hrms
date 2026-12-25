"""Workflow automation, Phase 11 (increment 3): parallel approvals ("all" / "any"), escalation on
timeout (once), run-level pause/resume/cancel with permission and tenant checks, triggers that are
not about an employee (validation), recruitment/project events from real module actions, and
weekly/monthly schedules raised once per period."""

# ruff: noqa: F811
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import DomainEvent, Notification, WorkflowApproval, WorkflowExecution
from app.services import workflow_service
from app.services.role_service import system_role_id
from tests.conftest import auth_headers
from tests.test_recruitment import approved, candidate, grant
from tests.test_workflows import URL, create, drain, notify_step

DECIDE = "/api/v1/workflow-approvals/{}/decision"


def hr_role(db):
    return system_role_id(db, R.HR_ADMIN)


def start(db, acme, trigger="leave.submitted"):
    me = acme.employees["me"]
    workflow_service.emit(
        db, tenant_id=acme.org.id, event_type=trigger, subject_type="x", subject_id=me.id, employee_id=me.id
    )
    db.commit()
    drain(db)
    return db.scalar(select(WorkflowExecution).order_by(WorkflowExecution.created_at.desc()))


def approvals(db, ex):
    return {
        a.approver_index: a for a in db.scalars(select(WorkflowApproval).where(WorkflowApproval.execution_id == ex.id))
    }


def decide(client, fx, role, approval, approve=True):
    body = {"approve": approve} if approve else {"approve": False, "comment": "No"}
    return client.post(DECIDE.format(approval.id), json=body, headers=auth_headers(fx.users[role]))


def parallel(db, mode, **extra):
    return [
        {
            "type": "approval",
            "approver": {"kind": "manager"},
            "additional_approvers": [{"kind": "role", "role_id": hr_role(db)}],
            "mode": mode,
            "title": "Approve {employee}",
            **extra,
        },
        notify_step("employee", "Done"),
    ]


def test_parallel_all_needs_every_approval(client, db, acme):
    create(client, acme, trigger="leave.submitted", steps=parallel(db, "all"))
    ex = start(db, acme)
    a = approvals(db, ex)
    assert set(a) == {0, 1} and ex.status == "waiting_approval"
    assert decide(client, acme, R.MANAGER, a[0]).status_code == 200
    drain(db)
    db.refresh(ex)
    assert ex.status == "waiting_approval"  # HR has not decided yet
    assert decide(client, acme, R.HR_ADMIN, a[1]).status_code == 200
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"


def test_parallel_all_stops_on_one_rejection_and_closes_the_rest(client, db, acme):
    create(client, acme, trigger="leave.submitted", steps=parallel(db, "all"))
    ex = start(db, acme)
    a = approvals(db, ex)
    assert decide(client, acme, R.HR_ADMIN, a[1], approve=False).status_code == 200
    db.refresh(ex)
    db.refresh(a[0])
    assert ex.status == "stopped" and a[0].status == "cancelled"
    assert decide(client, acme, R.MANAGER, a[0]).status_code == 409


def test_parallel_any_first_decision_settles(client, db, acme):
    create(client, acme, trigger="leave.submitted", steps=parallel(db, "any"))
    ex = start(db, acme)
    a = approvals(db, ex)
    assert decide(client, acme, R.MANAGER, a[0]).status_code == 200
    db.refresh(a[1])
    assert a[1].status == "cancelled"
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"


def test_parallel_approvers_must_differ_and_not_be_the_employee(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {
        "name": "Dup",
        "trigger": "leave.submitted",
        "definition": {
            "steps": [
                {
                    "type": "approval",
                    "approver": {"kind": "manager"},
                    "additional_approvers": [{"kind": "manager"}, {"kind": "employee"}],
                    "title": "Check",
                }
            ]
        },
    }
    w = client.post(URL, json=body, headers=hr).json()
    issues = client.post(f"{URL}/{w['id']}/validate", headers=hr).json()["issues"]
    paths = {i["path"] for i in issues if i["severity"] == "error"}
    assert "steps.0.additional_approvers" in paths and "steps.0.additional_approvers.1" in paths


def test_escalation_hands_over_once_then_expires(client, db, acme):
    steps = [
        {
            "type": "approval",
            "approver": {"kind": "manager"},
            "escalate_to": {"kind": "role", "role_id": hr_role(db)},
            "escalation_days": 2,
            "title": "Approve",
        },
        notify_step("employee", "Done"),
    ]
    create(client, acme, trigger="leave.submitted", steps=steps)
    ex = start(db, acme)
    first = approvals(db, ex)[0]
    first.due_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    workflow_service.expire_approvals(db)
    db.refresh(ex)
    a = approvals(db, ex)
    assert a[0].status == "escalated" and ex.status == "waiting_approval"
    escalated = a[10]
    assert escalated.escalated_from_id == first.id and escalated.approver_role_id == hr_role(db)
    mine = client.get("/api/v1/workflow-approvals", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert [x["escalated"] for x in mine] == [True]
    assert db.scalar(
        select(Notification).where(
            Notification.recipient_user_id == acme.users[R.HR_ADMIN].id,
            Notification.title == "A workflow approval was escalated to you",
        )
    )
    # The escalation itself is not escalated again: the run stops when it times out.
    escalated.due_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    workflow_service.expire_approvals(db)
    db.refresh(ex)
    db.refresh(escalated)
    assert escalated.status == "expired" and ex.status == "stopped"


def test_pause_resume_cancel_runs(client, db, acme, globex):
    create(client, acme, trigger="leave.submitted", steps=parallel(db, "all"))
    ex = start(db, acme)
    hr = auth_headers(acme.users[R.HR_ADMIN])
    run = f"{URL}/runs/{ex.id}"
    assert client.post(f"{run}/pause", headers=auth_headers(acme.users[R.MANAGER])).status_code == 403
    assert client.post(
        f"{URL}/runs/{ex.id}/pause", headers=auth_headers(globex.users[R.COMPANY_ADMIN])
    ).status_code in (
        403,
        404,
    )
    r = client.post(f"{run}/pause", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "paused" and r.json()["paused_from"] == "waiting_approval"
    a = approvals(db, ex)
    r = decide(client, acme, R.MANAGER, a[0])
    assert r.status_code == 409 and r.json()["error"]["code"] == "run_paused"
    a[0].due_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert workflow_service.expire_approvals(db) == 1  # seen, but paused runs keep their approvals
    db.refresh(a[0])
    assert a[0].status == "pending"
    assert client.post(f"{run}/pause", headers=hr).status_code == 409
    r = client.post(f"{run}/resume", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "waiting_approval"
    db.refresh(a[0])
    assert a[0].due_at > datetime.now(UTC)  # a fresh day to decide
    r = client.post(f"{run}/cancel", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert {x.status for x in approvals(db, ex).values()} == {"cancelled"}
    assert client.post(f"{run}/resume", headers=hr).status_code == 409
    assert client.post(f"{run}/retry", headers=hr).status_code == 409


def test_non_employee_triggers_reject_employee_parties(client, db, acme):
    grant(db, acme)
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {
        "name": "Shortlist",
        "trigger": "recruitment.stage_changed",
        "definition": {
            "steps": [
                notify_step("manager", "Shortlisted"),
                {"type": "create_task", "title": "Prepare", "assignee": {"kind": "role", "role_id": hr_role(db)}},
            ]
        },
    }
    w = client.post(URL, json=body, headers=hr).json()
    errors = {i["path"] for i in client.post(f"{URL}/{w['id']}/validate", headers=hr).json()["issues"]}
    assert {"steps.0.recipient", "steps.1"} <= errors
    cat = client.get(f"{URL}/catalog", headers=hr).json()
    assert next(t for t in cat["triggers"] if t["key"] == "recruitment.stage_changed")["about_employee"] is False


def test_recruitment_stage_change_starts_a_workflow_without_candidate_details(client, db, acme):
    grant(db, acme)
    hr_id = str(acme.users[R.HR_ADMIN].id)
    create(
        client,
        acme,
        trigger="recruitment.stage_changed",
        conditions=[{"field": "stage_key", "op": "eq", "value": "screening"}],
        steps=[notify_step("user", "A candidate was shortlisted", user_id=hr_id)],
    )
    req = approved(client, acme)
    c = candidate(client, acme)
    h = auth_headers(acme.users[R.HR_EXECUTIVE])
    app = client.post(
        "/api/v1/recruitment/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=h
    ).json()
    stages = {s["key"]: s["id"] for s in client.get("/api/v1/recruitment/stages", headers=h).json()}
    r = client.post(
        f"/api/v1/recruitment/applications/{app['id']}/move", json={"stage_id": stages["screening"]}, headers=h
    )
    assert r.status_code == 200, r.text
    ev = db.scalar(select(DomainEvent).where(DomainEvent.event_type == "recruitment.stage_changed"))
    assert ev.payload == {"department_id": None, "stage_key": "screening", "stage_kind": "active"}
    assert ev.employee_id is None
    drain(db)
    assert db.scalar(select(WorkflowExecution)).status == "succeeded"


def test_project_member_added_event_carries_the_employee(client, db, acme):
    from tests.test_projects import add, project  # noqa: PLC0415

    grant(db, acme, "projects.project_management")
    create(client, acme, trigger="project.member_added", steps=[notify_step("manager", "{employee} joined a project")])
    p = project(client, acme)
    add(client, acme, p["id"], R.EMPLOYEE)
    ev = db.scalar(select(DomainEvent).where(DomainEvent.event_type == "project.member_added"))
    assert ev.employee_id == acme.employees["me"].id and ev.payload["project_role"] == "member"
    drain(db)
    assert db.scalar(
        select(Notification).where(
            Notification.recipient_user_id == acme.users[R.MANAGER].id,
            Notification.title == "Esha Employee joined a project",
        )
    )


def test_weekly_schedule_raises_one_event_per_week(client, db, acme, monkeypatch):
    hr_id = str(acme.users[R.HR_ADMIN].id)
    w = create(client, acme, trigger="schedule.weekly", steps=[notify_step("user", "Weekly check", user_id=hr_id)])
    monkeypatch.setattr(workflow_service, "company_today", lambda db, t: date(2026, 11, 2))  # a Monday
    assert workflow_service._raise_schedules(db) == 1
    assert workflow_service._raise_schedules(db) == 0
    monkeypatch.setattr(workflow_service, "company_today", lambda db, t: date(2026, 11, 3))
    assert workflow_service._raise_schedules(db) == 0
    drain(db)
    ex = db.scalar(select(WorkflowExecution).where(WorkflowExecution.workflow_id == w["id"]))
    assert ex.status == "succeeded" and ex.employee_id is None


def test_templates_create_valid_drafts_and_report_blocked_ones(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    listed = {t["key"]: t for t in client.get(f"{URL}/templates", headers=hr).json()}
    assert listed["performance_review"]["reason"] == "covered_by_module"
    assert listed["positive_feedback_hiring_approval"]["reason"] == "not_in_plan"
    r = client.post(f"{URL}/templates/positive_feedback_hiring_approval", headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_in_plan"
    assert client.get(f"{URL}/templates", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403
    grant(db, acme)
    grant(db, acme, "projects.project_management")
    for t in client.get(f"{URL}/templates", headers=hr).json():
        key = t["key"]
        if not t["available"]:
            assert key == "performance_review"
            continue
        w = client.post(f"{URL}/templates/{key}", headers=hr)
        assert w.status_code == 201, (key, w.text)
        assert w.json()["status"] == "draft"  # nothing runs until an admin publishes it
        v = client.post(f"{URL}/{w.json()['id']}/validate", headers=hr).json()
        assert v["valid"], (key, v["issues"])
