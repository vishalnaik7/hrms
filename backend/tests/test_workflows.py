"""Workflow automation (Phase 8): allowlisted definitions and validation, versioned publishing,
events only for real committed changes, duplicate-safe dispatch, idempotent steps, retries with
backoff, approvals (no self-approval), chain depth, concurrency cap, tenant isolation and plan
gating."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode
from app.models import (
    DomainEvent,
    Notification,
    WorkflowApproval,
    WorkflowExecution,
    WorkflowExecutionStep,
)
from app.services import notification_service, workflow_service
from tests.conftest import auth_headers

R = RoleCode
URL = "/api/v1/workflows"


def notify_step(kind="role", title="Welcome {employee}", **party):
    return {"type": "notify", "recipient": {"kind": kind, **party}, "title": title}


def create(client, acme, *, trigger="employee.created", conditions=(), steps=None, name="Welcome", publish=True):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {
        "name": name,
        "trigger": trigger,
        "definition": {
            "conditions": list(conditions),
            "steps": steps or [notify_step("user", user_id=str(acme.users[R.HR_ADMIN].id))],
        },
    }
    r = client.post(URL, json=body, headers=hr)
    assert r.status_code == 201, r.text
    w = r.json()
    if publish:
        r = client.post(f"{URL}/{w['id']}/publish", headers=hr)
        assert r.status_code == 200, r.text
        w = r.json()
    return w


def new_employee(client, acme, code, dept="ENG", **extra):
    r = client.post(
        "/api/v1/employees",
        json={
            "employee_code": code,
            "first_name": "Nina",
            "last_name": code,
            "work_email": f"{code.lower()}@example.com",
            "date_of_joining": "2026-11-02",
            "employment_type": "full_time",
            "department_id": str(acme.departments[dept].id),
            **extra,
        },
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def drain(db):
    """Dispatch pending events and run due executions until nothing changes."""
    for _ in range(10):
        if not (workflow_service.dispatch_events(db) + workflow_service.run_executions(db)):
            break


def test_catalog_and_permissions(client, acme):
    r = client.get(f"{URL}/catalog", headers=auth_headers(acme.users[R.HR_ADMIN]))
    assert r.status_code == 200
    triggers = {t["key"] for t in r.json()["triggers"]}
    assert {"employee.created", "onboarding.started", "leave.submitted", "document.expiring"} <= triggers
    actions = {a["type"] for a in r.json()["actions"]}
    # Nothing that changes permissions, payroll or deletes records (Phase 9 added branching,
    # webhooks and SMS, which do none of that either).
    assert actions == {
        "notify",
        "email",
        "create_task",
        "approval",
        "wait",
        "audit",
        "start_workflow",
        "branch",
        "goto",
        "webhook",
        "sms",
    }
    for role in (R.EMPLOYEE, R.MANAGER, R.FINANCE):
        assert client.get(URL, headers=auth_headers(acme.users[role])).status_code == 403


def test_validation_rejects_anything_outside_the_catalog(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    w = create(client, acme, publish=False)
    eng = str(acme.departments["ENG"].id)
    bad_definitions = [
        {"conditions": [{"field": "salary", "op": "eq", "value": 1}], "steps": [notify_step("manager")]},
        {"conditions": [{"field": "department_id", "op": "gt", "value": eng}], "steps": [notify_step("manager")]},
        {
            "conditions": [{"field": "department_id", "op": "eq", "value": "1=1; DROP TABLE x"}],
            "steps": [notify_step("manager")],
        },
        {
            "conditions": [{"field": "employment_type", "op": "eq", "value": "__import__('os')"}],
            "steps": [notify_step("manager")],
        },
        {"conditions": [], "steps": []},
        {"conditions": [], "steps": [{"type": "approval", "approver": {"kind": "employee"}, "title": "Self check"}]},
        {"conditions": [], "steps": [notify_step("role", role_id=999999)]},
        {"conditions": [], "steps": [{"type": "start_workflow", "workflow_id": w["id"]}]},
    ]
    for d in bad_definitions:
        assert client.patch(f"{URL}/{w['id']}", json={"definition": d}, headers=hr).status_code == 200
        v = client.post(f"{URL}/{w['id']}/validate", headers=hr).json()
        assert v["valid"] is False and v["issues"], d
        assert client.post(f"{URL}/{w['id']}/publish", headers=hr).status_code == 422, d
    # Unknown step types and extra keys never reach storage.
    for d in (
        {"steps": [{"type": "run_sql", "sql": "DELETE FROM employees"}]},
        {"steps": [{"type": "notify", "recipient": {"kind": "manager"}, "title": "Hi there", "code": "x"}]},
        {"steps": [{"type": "set_permission", "role": "company_admin"}]},
    ):
        assert client.patch(f"{URL}/{w['id']}", json={"definition": d}, headers=hr).status_code == 422
    ok = {"conditions": [{"field": "department_id", "op": "eq", "value": eng}], "steps": [notify_step("manager")]}
    client.patch(f"{URL}/{w['id']}", json={"definition": ok}, headers=hr)
    v = client.post(f"{URL}/{w['id']}/validate", headers=hr).json()
    assert v["valid"] and v["preview"][0] == "When: Employee created"


def test_no_event_without_active_workflow_or_for_failed_change(client, db, acme):
    new_employee(client, acme, "NOWF01")
    assert db.scalar(select(func.count()).select_from(DomainEvent)) == 0
    create(client, acme)
    # A rejected change (duplicate code) records no event.
    r = client.post(
        "/api/v1/employees",
        json={
            "employee_code": "NOWF01",
            "first_name": "A",
            "last_name": "B",
            "work_email": "dup@example.com",
            "date_of_joining": "2026-11-02",
            "employment_type": "full_time",
        },
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code in (409, 422)
    assert db.scalar(select(func.count()).select_from(DomainEvent)) == 0


def test_conditions_versions_and_duplicate_delivery(client, db, acme):
    hr_user = acme.users[R.HR_ADMIN]
    hr = auth_headers(hr_user)
    eng = str(acme.departments["ENG"].id)
    w = create(client, acme, conditions=[{"field": "department_id", "op": "eq", "value": eng}])
    assert w["status"] == "active" and w["current_version"] == 1
    new_employee(client, acme, "ENG001")
    new_employee(client, acme, "FIN001", dept="FIN")
    assert db.scalar(select(func.count()).select_from(DomainEvent)) == 2
    assert workflow_service.dispatch_events(db) == 1  # only the Engineering joiner matches
    # Edit and publish v2 before the run executes: the run keeps version 1.
    client.patch(
        f"{URL}/{w['id']}",
        json={"definition": {"conditions": [], "steps": [notify_step("user", "Version two", user_id=str(hr_user.id))]}},
        headers=hr,
    )
    assert client.get(f"{URL}/{w['id']}", headers=hr).json()["draft_changed"] is True
    assert client.post(f"{URL}/{w['id']}/publish", headers=hr).json()["current_version"] == 2
    drain(db)
    runs = client.get(f"{URL}/runs", params={"workflow_id": w["id"]}, headers=hr).json()["items"]
    assert [(r["status"], r["version"]) for r in runs] == [("succeeded", 1)]
    detail = client.get(f"{URL}/runs/{runs[0]['id']}", headers=hr).json()
    assert (
        detail["steps"][0]["status"] == "succeeded"
        and detail["definition"]["steps"][0]["title"] == "Welcome {employee}"
    )
    n = db.scalars(select(Notification).where(Notification.type == "workflow.notification")).all()
    assert [x.title for x in n] == ["Welcome Nina ENG001"]
    # Delivering the same event again creates no second run.
    ev = db.scalar(select(DomainEvent).where(DomainEvent.employee_id.is_not(None)).order_by(DomainEvent.id))
    ev.status = "pending"
    db.commit()
    assert workflow_service.dispatch_events(db) == 0
    assert db.scalar(select(func.count()).select_from(WorkflowExecution)) == 1


def test_approval_pauses_and_blocks_self_approval(client, db, acme):
    me = acme.employees["me"]  # managed by Maya (manager role)
    steps = [
        {"type": "approval", "approver": {"kind": "manager"}, "title": "Approve laptop for {employee}"},
        notify_step("employee", "Your laptop was approved"),
    ]
    create(client, acme, trigger="leave.submitted", steps=steps)
    workflow_service.emit(
        db,
        tenant_id=acme.org.id,
        event_type="leave.submitted",
        subject_type="leave_request",
        subject_id=me.id,
        employee_id=me.id,
        extra={"days": 2.0},
    )
    db.commit()
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "waiting_approval"
    approval = db.scalar(select(WorkflowApproval))
    employee_h = auth_headers(acme.users[R.EMPLOYEE])
    manager_h = auth_headers(acme.users[R.MANAGER])
    assert client.get("/api/v1/workflow-approvals", headers=employee_h).json() == []
    r = client.post(f"/api/v1/workflow-approvals/{approval.id}/decision", json={"approve": True}, headers=employee_h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"
    # Someone not named cannot decide either.
    other = client.post(
        f"/api/v1/workflow-approvals/{approval.id}/decision",
        json={"approve": True},
        headers=auth_headers(acme.users[R.FINANCE]),
    )
    assert other.status_code == 404
    mine = client.get("/api/v1/workflow-approvals", headers=manager_h).json()
    assert len(mine) == 1 and mine[0]["can_decide"] and mine[0]["title"] == "Approve laptop for Esha Employee"
    assert (
        client.post(
            f"/api/v1/workflow-approvals/{approval.id}/decision", json={"approve": False}, headers=manager_h
        ).status_code
        == 422
    )  # a rejection needs a reason
    r = client.post(f"/api/v1/workflow-approvals/{approval.id}/decision", json={"approve": True}, headers=manager_h)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    again = client.post(f"/api/v1/workflow-approvals/{approval.id}/decision", json={"approve": True}, headers=manager_h)
    assert again.status_code == 409
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"
    assert (
        db.scalar(
            select(func.count()).select_from(WorkflowExecutionStep).where(WorkflowExecutionStep.execution_id == ex.id)
        )
        == 2
    )


def test_rejection_and_expiry_stop_the_run(client, db, acme):
    me = acme.employees["me"]
    steps = [{"type": "approval", "approver": {"kind": "manager"}, "title": "Check this"}, notify_step("manager")]
    create(client, acme, trigger="expense.submitted", steps=steps)
    for _ in range(2):
        workflow_service.emit(
            db,
            tenant_id=acme.org.id,
            event_type="expense.submitted",
            subject_type="expense_claim",
            subject_id=me.id,
            employee_id=me.id,
        )
    db.commit()
    drain(db)
    first, second = db.scalars(select(WorkflowApproval).order_by(WorkflowApproval.created_at)).all()
    r = client.post(
        f"/api/v1/workflow-approvals/{first.id}/decision",
        json={"approve": False, "comment": "Not needed"},
        headers=auth_headers(acme.users[R.MANAGER]),
    )
    assert r.status_code == 200
    second.due_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert workflow_service.expire_approvals(db) == 1
    drain(db)
    statuses = {e.status for e in db.scalars(select(WorkflowExecution))}
    assert statuses == {"stopped"}
    assert (
        db.scalar(select(func.count()).select_from(Notification).where(Notification.type == "workflow.notification"))
        == 0
    )


def test_transient_errors_retry_with_backoff_then_fail_and_manual_retry(client, db, acme, monkeypatch):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    create(client, acme)
    new_employee(client, acme, "RTY001")
    workflow_service.dispatch_events(db)

    real = notification_service.notify
    calls = {"n": 0}

    def flaky(*a, **kw):
        if kw.get("type") == "workflow.notification":
            calls["n"] += 1
            raise RuntimeError("mail provider down")
        return real(*a, **kw)

    monkeypatch.setattr(notification_service, "notify", flaky)
    ex = db.scalar(select(WorkflowExecution))
    delays = []
    for _ in range(10):
        workflow_service.run_executions(db)
        db.refresh(ex)
        if ex.status == "failed":
            break
        assert ex.status == "queued"
        delays.append(round((ex.next_attempt_at - datetime.now(UTC)).total_seconds() / 60))
        ex.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)  # skip the wait
        db.commit()
    assert ex.status == "failed" and calls["n"] == 5 and delays == [1, 2, 4, 8]
    assert "temporary" not in (ex.error_summary or "") and "mail provider" not in (ex.error_summary or "")
    owner_note = db.scalar(select(Notification).where(Notification.type == "workflow.failed"))
    assert owner_note.recipient_user_id == acme.users[R.HR_ADMIN].id

    monkeypatch.setattr(notification_service, "notify", real)
    r = client.post(f"{URL}/runs/{ex.id}/retry", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert client.post(f"{URL}/runs/{ex.id}/retry", headers=hr).status_code == 409
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"
    assert (
        db.scalar(select(func.count()).select_from(Notification).where(Notification.type == "workflow.notification"))
        == 1
    )


def test_steps_are_not_repeated_after_a_later_failure(client, db, acme, monkeypatch):
    """Step 1 succeeds, step 2 fails once: the retry continues at step 2 without resending step 1."""
    hr_id = str(acme.users[R.HR_ADMIN].id)
    create(client, acme, steps=[notify_step("user", "First", user_id=hr_id), {"type": "audit", "note": "Second step"}])
    new_employee(client, acme, "IDEM01")
    workflow_service.dispatch_events(db)
    real = workflow_service.audit_service.record

    def boom(*a, **kw):
        if kw.get("action") == "workflow.note":
            raise RuntimeError("db blip")
        return real(*a, **kw)

    monkeypatch.setattr(workflow_service.audit_service, "record", boom)
    workflow_service.run_executions(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "queued" and ex.current_step == 1 and ex.attempts == 1
    monkeypatch.setattr(workflow_service.audit_service, "record", real)
    ex.next_attempt_at = None
    db.commit()
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"
    assert db.scalar(select(func.count()).select_from(Notification).where(Notification.title == "First")) == 1


def test_permanent_error_fails_without_retry(client, db, acme):
    steps = [{"type": "create_task", "title": "Order laptop", "assignee": {"kind": "manager"}}]
    create(client, acme, steps=steps)
    new_employee(client, acme, "TSK001")  # no onboarding checklist is open
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "failed" and ex.attempts == 0 and "no open onboarding" in ex.error_summary


def test_task_step_is_added_once_to_the_open_checklist(client, db, acme):
    steps = [
        {
            "type": "create_task",
            "title": "Order laptop for {employee}",
            "assignee": {"kind": "manager"},
            "due_in_days": 2,
        }
    ]
    create(client, acme, trigger="onboarding.started", steps=steps)
    me = acme.employees["me"]
    r = client.post(
        "/api/v1/onboarding",
        json={"employee_id": str(me.id), "use_default_tasks": False},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 201, r.text
    drain(db)
    # Re-running the same step (e.g. after a crash) does not add a second task.
    ex = db.scalar(select(WorkflowExecution))
    workflow_service._run_step(
        db,
        ex,
        db.get(workflow_service.Workflow, ex.workflow_id),
        0,
        db.get(workflow_service.WorkflowVersion, ex.version_id).definition["steps"][0],
        {},
    )
    db.commit()
    tasks = client.get(f"/api/v1/onboarding/{r.json()['id']}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()[
        "tasks"
    ]
    assert [t["title"] for t in tasks] == ["Order laptop for Esha Employee"]
    assert tasks[0]["assignee"]["id"] == str(acme.users[R.MANAGER].id)


def test_chain_depth_is_limited(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    chain = []
    for i in range(4):
        steps = (
            [{"type": "start_workflow", "workflow_id": chain[-1]["id"]}]
            if chain
            else [{"type": "audit", "note": "end"}]
        )
        chain.append(create(client, acme, trigger="workflow.started", name=f"Link {i}", steps=steps))
    head = create(client, acme, name="Head", steps=[{"type": "start_workflow", "workflow_id": chain[-1]["id"]}])
    assert head["status"] == "active"
    new_employee(client, acme, "CHN001")
    drain(db)
    runs = client.get(f"{URL}/runs", params={"page_size": 50}, headers=hr).json()["items"]
    by_name = {r["workflow_name"]: r for r in runs}
    # Head (depth 0) → Link 3 (1) → Link 2 (2) → Link 1 (3) whose start step would reach depth 4.
    assert by_name["Head"]["status"] == "succeeded" and by_name["Link 2"]["status"] == "succeeded"
    assert by_name["Link 1"]["status"] == "failed" and "Chain limit" in by_name["Link 1"]["error_summary"]
    assert "Link 0" not in by_name


def test_concurrency_cap_per_company(client, db, acme, globex):
    create(client, acme)
    for i in range(6):
        new_employee(client, acme, f"CAP{i:03d}")
    workflow_service.dispatch_events(db)
    runs = db.scalars(select(WorkflowExecution)).all()
    for ex in runs[:5]:
        ex.status = "running"
    db.commit()
    assert workflow_service._claim(db) is None  # the company is at its limit of 5
    runs[0].status = "succeeded"
    db.commit()
    assert workflow_service._claim(db).id == runs[5].id


def test_tenant_isolation_and_lifecycle(client, db, acme, globex):
    w = create(client, acme)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{URL}/{w['id']}", headers=g).status_code == 404
    assert client.post(f"{URL}/{w['id']}/pause", headers=g).status_code == 404
    assert client.get(URL, headers=g).json()["total"] == 0
    # Another company's user cannot be a recipient.
    hr = auth_headers(acme.users[R.HR_ADMIN])
    bad = create(
        client,
        acme,
        name="Bad",
        publish=False,
        steps=[notify_step("user", user_id=str(globex.users[R.COMPANY_ADMIN].id))],
    )
    assert client.post(f"{URL}/{bad['id']}/publish", headers=hr).status_code == 422
    # Events of one company never start another company's workflows.
    new_employee(client, acme, "ISO001")
    drain(db)
    assert {e.tenant_id for e in db.scalars(select(WorkflowExecution))} == {acme.org.id}
    # Pause → no new runs; resume; archive is final for editing.
    assert client.post(f"{URL}/{w['id']}/pause", headers=hr).json()["status"] == "paused"
    new_employee(client, acme, "ISO002")
    assert db.scalar(select(func.count()).select_from(WorkflowExecution)) == 1
    assert client.post(f"{URL}/{w['id']}/resume", headers=hr).json()["status"] == "active"
    clone = client.post(f"{URL}/{w['id']}/clone", headers=hr).json()
    assert clone["status"] == "draft" and clone["name"] == "Welcome (copy)"
    assert client.post(f"{URL}/{w['id']}/archive", headers=hr).json()["status"] == "archived"
    assert client.patch(f"{URL}/{w['id']}", json={"name": "Renamed"}, headers=hr).status_code == 409


def test_plan_gating(client, db, factory):
    fx = factory.org("small", plan="strength")
    admin = factory.user(fx, R.COMPANY_ADMIN)
    r = client.get(URL, headers=auth_headers(admin))
    assert r.status_code == 403
    assert client.get("/api/v1/workflow-approvals", headers=auth_headers(admin)).status_code == 403
