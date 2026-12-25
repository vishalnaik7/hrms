"""Learning, engagement and workflow delegation (Phase 14): catalogue permissions, self-enrolment
and duplicates, assignment limited to HR or the reporting line, completion with certificate,
dashboards, engagement trend privacy, action plans, approval delegation (on-behalf decisions, no
role delegation, expiry), one reminder per approval, SLA figures, tenant isolation."""

# ruff: noqa: F811
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, Notification, Survey, SurveyAnswer, SurveyQuestion, SurveyResponse, WorkflowApproval
from app.services import workflow_service
from tests.conftest import auth_headers
from tests.test_workflows import create, drain, notify_step

C = "/api/v1/learning/courses"


def h(fx, role):
    return auth_headers(fx.users[role])


def course(client, fx, **extra):
    r = client.post(
        C,
        json={"title": "Secure coding", "status": "published", "certificate_validity_months": 12, **extra},
        headers=h(fx, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_catalogue_and_enrolment_rules(client, db, acme, globex):
    assert client.post(C, json={"title": "Not mine"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    draft = client.post(C, json={"title": "Draft course"}, headers=h(acme, R.HR_ADMIN)).json()
    c = course(client, acme)
    listed = client.get(C, headers=h(acme, R.EMPLOYEE)).json()["items"]
    assert [x["title"] for x in listed] == ["Secure coding"]  # drafts are hidden from learners
    assert client.post(f"{C}/{draft['id']}/enrolments", json={}, headers=h(acme, R.EMPLOYEE)).status_code == 404
    e = client.post(f"{C}/{c['id']}/enrolments", json={}, headers=h(acme, R.EMPLOYEE))
    assert e.status_code == 201 and e.json()[0]["source"] == "self"
    dup = client.post(f"{C}/{c['id']}/enrolments", json={}, headers=h(acme, R.EMPLOYEE))
    assert dup.status_code == 409
    # Managers assign their reporting line only; HR assigns anyone.
    due = (date.today() - timedelta(days=1)).isoformat()
    ok = client.post(
        f"{C}/{c['id']}/enrolments",
        json={"employee_ids": [str(acme.employees["report_a"].id)], "due_date": due},
        headers=h(acme, R.MANAGER),
    )
    assert ok.status_code == 201 and ok.json()[0]["source"] == "assigned" and ok.json()[0]["overdue"]
    no = client.post(
        f"{C}/{c['id']}/enrolments",
        json={"employee_ids": [str(acme.employees["outsider"].id)]},
        headers=h(acme, R.MANAGER),
    )
    assert no.status_code == 403
    dept = client.post(
        f"{C}/{c['id']}/enrolments",
        json={"department_id": str(acme.departments["FIN"].id)},
        headers=h(acme, R.HR_ADMIN),
    )
    assert dept.status_code == 201 and len(dept.json()) == 1
    assert client.post(
        f"{C}/{c['id']}/enrolments", json={}, headers=auth_headers(globex.users[R.COMPANY_ADMIN])
    ).status_code in (403, 404)
    dash = client.get("/api/v1/learning/dashboard", headers=h(acme, R.MANAGER)).json()
    assert dash["scope"] == "team" and dash["assigned"] == 2 and dash["overdue"] == 1


def test_completion_certificate_and_cancellation_rules(client, db, acme):
    c = course(client, acme)
    assigned = client.post(
        f"{C}/{c['id']}/enrolments", json={"employee_ids": [str(acme.employees["me"].id)]}, headers=h(acme, R.MANAGER)
    ).json()[0]
    url = f"/api/v1/learning/enrolments/{assigned['id']}"
    assert client.patch(url, json={"action": "cancel"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert (
        client.patch(url, json={"action": "progress", "progress": 40}, headers=h(acme, R.EMPLOYEE)).json()["status"]
        == "in_progress"
    )
    assert client.patch(url, json={"action": "progress", "progress": 40}, headers=h(acme, R.FINANCE)).status_code == 404
    done = client.patch(url, json={"action": "complete", "score": 92}, headers=h(acme, R.EMPLOYEE)).json()
    assert (
        done["status"] == "completed"
        and done["certificate_number"].startswith("CERT-")
        and done["certificate_expires_on"]
    )
    assert (
        client.patch(url, json={"action": "progress", "progress": 10}, headers=h(acme, R.EMPLOYEE)).status_code == 409
    )
    history = client.get("/api/v1/learning/enrolments", headers=h(acme, R.EMPLOYEE)).json()["items"]
    assert [x["status"] for x in history] == ["completed"]
    # A second attempt is allowed after completion and kept as separate history.
    again = client.post(f"{C}/{c['id']}/enrolments", json={}, headers=h(acme, R.EMPLOYEE))
    assert again.status_code == 201
    assert db.scalar(select(AuditLog).where(AuditLog.action == "learning.enrolment_complete"))


def _survey(db, fx, responses: int, values: list[int], min_group=5):
    s = Survey(
        tenant_id=fx.org.id,
        kind="engagement",
        title=f"Q{responses}",
        anonymous=True,
        status="closed",
        min_group_size=min_group,
        opened_at=datetime.now(UTC),
    )
    db.add(s)
    db.flush()
    q = SurveyQuestion(
        tenant_id=fx.org.id, survey_id=s.id, position=0, text="Happy at work?", type="rating", required=True
    )
    db.add(q)
    db.flush()
    for i in range(responses):
        resp = SurveyResponse(tenant_id=fx.org.id, survey_id=s.id, anonymous=True, submitted_on=date.today())
        db.add(resp)
        db.flush()
        db.add(
            SurveyAnswer(
                tenant_id=fx.org.id, response_id=resp.id, question_id=q.id, number_value=values[i % len(values)]
            )
        )
    db.commit()
    return s


def test_engagement_trend_respects_group_size_and_action_plans(client, db, acme):
    _survey(db, acme, 3, [5])  # too few responses: hidden
    _survey(db, acme, 5, [3, 4, 2, 3, 3])  # mean 3 -> 50
    assert client.get("/api/v1/engagement/trend", headers=h(acme, R.MANAGER)).status_code == 403
    t = client.get("/api/v1/engagement/trend", headers=h(acme, R.HR_ADMIN)).json()
    assert [(p["hidden"], p["score"]) for p in t["points"]] == [(True, None), (False, 50.0)]
    assert t["latest_score"] == 50.0 and t["points"][1]["low"] is True
    body = {
        "title": "Workload",
        "finding": "Engagement fell to 50 in the last survey.",
        "actions": [
            {
                "title": "Review sprint capacity",
                "owner_user_id": str(acme.users[R.MANAGER].id),
                "due_date": "2026-12-01",
            }
        ],
    }
    assert client.post("/api/v1/engagement/action-plans", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    p = client.post("/api/v1/engagement/action-plans", json=body, headers=h(acme, R.HR_ADMIN))
    assert p.status_code == 201 and p.json()["actions"][0]["done"] is False
    assert db.scalar(
        select(Notification).where(
            Notification.type == "engagement.action_assigned",
            Notification.recipient_user_id == acme.users[R.MANAGER].id,
        )
    )


def _pending_manager_approval(client, db, fx):
    steps = [
        {"type": "approval", "approver": {"kind": "manager"}, "title": "Approve {employee}"},
        notify_step("employee", "Done"),
    ]
    create(client, fx, trigger="leave.submitted", steps=steps)
    me = fx.employees["me"]
    workflow_service.emit(
        db, tenant_id=fx.org.id, event_type="leave.submitted", subject_type="x", subject_id=me.id, employee_id=me.id
    )
    db.commit()
    drain(db)
    return db.scalar(select(WorkflowApproval))


def test_delegation_lets_a_colleague_decide_on_behalf(client, db, acme):
    a = _pending_manager_approval(client, db, acme)
    hrx = h(acme, R.HR_EXECUTIVE)
    assert client.get("/api/v1/workflow-approvals", headers=hrx).json() == []
    today = date.today()
    d = client.post(
        "/api/v1/workflow-approvals/delegations",
        json={
            "delegate_user_id": str(acme.users[R.HR_EXECUTIVE].id),
            "starts_on": today.isoformat(),
            "ends_on": (today + timedelta(days=7)).isoformat(),
        },
        headers=h(acme, R.MANAGER),
    )
    assert d.status_code == 201, d.text
    items = client.get("/api/v1/workflow-approvals", headers=hrx).json()
    assert len(items) == 1 and items[0]["can_decide"] and items[0]["on_behalf_of"] == str(acme.users[R.MANAGER].id)
    r = client.post(f"/api/v1/workflow-approvals/{a.id}/decision", json={"approve": True}, headers=hrx)
    assert r.status_code == 200
    db.refresh(a)
    assert a.decided_by == acme.users[R.HR_EXECUTIVE].id and a.decided_on_behalf_of == acme.users[R.MANAGER].id
    log = db.scalar(select(AuditLog).where(AuditLog.action == "workflow.approval_approved"))
    assert log.meta["on_behalf_of"] == str(acme.users[R.MANAGER].id)
    # Validation: not oneself, not too long; revoke stops it.
    assert (
        client.post(
            "/api/v1/workflow-approvals/delegations",
            json={
                "delegate_user_id": str(acme.users[R.MANAGER].id),
                "starts_on": today.isoformat(),
                "ends_on": today.isoformat(),
            },
            headers=h(acme, R.MANAGER),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/workflow-approvals/delegations",
            json={
                "delegate_user_id": str(acme.users[R.FINANCE].id),
                "starts_on": today.isoformat(),
                "ends_on": (today + timedelta(days=200)).isoformat(),
            },
            headers=h(acme, R.MANAGER),
        ).status_code
        == 422
    )
    assert (
        client.post(f"/api/v1/workflow-approvals/delegations/{d.json()['id']}/revoke", headers=hrx).status_code == 404
    )  # only the delegator


def test_expired_delegation_and_delegate_about_themself(client, db, acme):
    a = _pending_manager_approval(client, db, acme)
    past = date.today() - timedelta(days=10)
    client.post(
        "/api/v1/workflow-approvals/delegations",
        json={
            "delegate_user_id": str(acme.users[R.HR_EXECUTIVE].id),
            "starts_on": past.isoformat(),
            "ends_on": (past + timedelta(days=2)).isoformat(),
        },
        headers=h(acme, R.MANAGER),
    )
    assert (
        client.post(
            f"/api/v1/workflow-approvals/{a.id}/decision", json={"approve": True}, headers=h(acme, R.HR_EXECUTIVE)
        ).status_code
        == 404
    )
    # A delegate who is the subject of the approval can never decide it.
    today = date.today()
    client.post(
        "/api/v1/workflow-approvals/delegations",
        json={
            "delegate_user_id": str(acme.users[R.EMPLOYEE].id),
            "starts_on": today.isoformat(),
            "ends_on": today.isoformat(),
        },
        headers=h(acme, R.MANAGER),
    )
    r = client.post(f"/api/v1/workflow-approvals/{a.id}/decision", json={"approve": True}, headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"


def test_reminder_once_and_sla_report(client, db, acme):
    a = _pending_manager_approval(client, db, acme)
    a.due_at = datetime.now(UTC) + timedelta(hours=5)
    db.commit()
    assert workflow_service.send_approval_reminders(db) == 1
    assert workflow_service.send_approval_reminders(db) == 0
    assert db.scalar(
        select(Notification).where(
            Notification.type == "workflow.approval_reminder",
            Notification.recipient_user_id == acme.users[R.MANAGER].id,
        )
    )
    client.post(f"/api/v1/workflow-approvals/{a.id}/decision", json={"approve": True}, headers=h(acme, R.MANAGER))
    sla = client.get("/api/v1/workflows/sla", headers=h(acme, R.HR_ADMIN))
    assert sla.status_code == 200, sla.text
    row = sla.json()[0]
    assert (row["decided"], row["within_sla_pct"], row["pending"]) == (1, 100.0, 0)
    assert client.get("/api/v1/workflows/sla", headers=h(acme, R.EMPLOYEE)).status_code == 403
