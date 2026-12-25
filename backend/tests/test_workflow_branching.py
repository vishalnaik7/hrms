"""Workflow additions (Phase 9): if/otherwise branching with forward-only jumps, multi-level
approvals as sequential approval steps, signed SSRF-safe webhooks with retries, and SMS steps."""

import hashlib
import hmac
import json

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.integrations import safe_http
from app.integrations.sms import get_sms_sender
from app.models import Notification, WorkflowApproval, WorkflowExecution, WorkflowExecutionStep
from app.services import workflow_service
from tests.conftest import auth_headers
from tests.test_workflows import URL, create, drain, new_employee, notify_step


def titles(db):
    return sorted(n.title for n in db.scalars(select(Notification).where(Notification.type == "workflow.notification")))


def step_states(db, ex):
    rows = db.scalars(
        select(WorkflowExecutionStep)
        .where(WorkflowExecutionStep.execution_id == ex.id)
        .order_by(WorkflowExecutionStep.step_index)
    )
    return [(r.step_index, r.step_type, r.status) for r in rows]


def branch_workflow(client, acme):
    hr = str(acme.users[R.HR_ADMIN].id)
    eng = str(acme.departments["ENG"].id)
    steps = [
        {"type": "branch", "conditions": [{"field": "department_id", "op": "eq", "value": eng}], "else_step": 3},
        notify_step("user", "Engineering welcome {employee}", user_id=hr),
        {"type": "goto", "step": 4},
        notify_step("user", "General welcome {employee}", user_id=hr),
    ]
    return create(client, acme, steps=steps)


def test_branch_then_path(client, db, acme):
    branch_workflow(client, acme)
    new_employee(client, acme, "BR001", dept="ENG")
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "succeeded"
    assert titles(db) == ["Engineering welcome Nina BR001"]
    assert step_states(db, ex) == [
        (0, "branch", "succeeded"),
        (1, "notify", "succeeded"),
        (2, "goto", "succeeded"),
        (3, "notify", "skipped"),
    ]


def test_branch_otherwise_path(client, db, acme):
    branch_workflow(client, acme)
    new_employee(client, acme, "BR002", dept="FIN")
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "succeeded"
    assert titles(db) == ["General welcome Nina BR002"]
    assert step_states(db, ex) == [
        (0, "branch", "succeeded"),
        (1, "notify", "skipped"),
        (2, "goto", "skipped"),
        (3, "notify", "succeeded"),
    ]


def test_branch_any_match(client, db, acme):
    hr = str(acme.users[R.HR_ADMIN].id)
    conditions = [
        {"field": "department_id", "op": "eq", "value": str(acme.departments["ENG"].id)},
        {"field": "department_id", "op": "eq", "value": str(acme.departments["FIN"].id)},
    ]
    steps = [
        {"type": "branch", "conditions": conditions, "match": "any", "else_step": 2},
        notify_step("user", "Matched", user_id=hr),
    ]
    create(client, acme, steps=steps)
    new_employee(client, acme, "BR003", dept="FIN")
    drain(db)
    assert titles(db) == ["Matched"]


@pytest.mark.parametrize(
    ("step", "path"),
    [
        ({"type": "goto", "step": 0}, "steps.1.step"),  # backwards (loop)
        ({"type": "goto", "step": 1}, "steps.1.step"),  # itself
        ({"type": "goto", "step": 9}, "steps.1.step"),  # past the end
        (
            {"type": "branch", "conditions": [{"field": "salary", "op": "gt", "value": 1}], "else_step": 2},
            "steps.1.conditions.0.field",
        ),
        (
            {"type": "branch", "conditions": [{"field": "department_id", "op": "gt", "value": 1}], "else_step": 2},
            "steps.1.conditions.0.op",
        ),
    ],
)
def test_branch_validation(client, acme, step, path):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {
        "name": "Bad",
        "trigger": "employee.created",
        "definition": {"steps": [{"type": "audit", "note": "first"}, step]},
    }
    r = client.post(URL, json=body, headers=hr)
    if r.status_code == 422:  # already refused by the schema (e.g. a jump to step 0)
        assert any(d["field"].startswith("definition.steps.1") for d in r.json()["error"]["details"])
        return
    result = client.post(f"{URL}/{r.json()['id']}/validate", headers=hr).json()
    assert not result["valid"] and any(i["path"] == path for i in result["issues"]), result


def test_multi_level_approval_in_order(client, db, acme):
    """Manager, then HR (role), then a named Company Admin: each level waits for the previous one;
    the employee the run is about can approve none of them."""
    me = acme.employees["me"]
    hr_role = acme.roles[R.HR_ADMIN].id if hasattr(acme, "roles") else None
    hr_party = (
        {"kind": "role", "role_id": hr_role} if hr_role else {"kind": "user", "user_id": str(acme.users[R.HR_ADMIN].id)}
    )
    steps = [
        {"type": "approval", "approver": {"kind": "manager"}, "title": "Level 1"},
        {"type": "approval", "approver": hr_party, "title": "Level 2"},
        {
            "type": "approval",
            "approver": {"kind": "user", "user_id": str(acme.users[R.COMPANY_ADMIN].id)},
            "title": "Level 3",
        },
        {"type": "audit", "note": "All levels approved"},
    ]
    w = create(client, acme, trigger="leave.submitted", steps=steps)
    preview = client.post(f"{URL}/{w['id']}/validate", headers=auth_headers(acme.users[R.HR_ADMIN])).json()["preview"]
    assert any("level 2" in p for p in preview) and any("level 3" in p for p in preview)
    workflow_service.emit(
        db,
        tenant_id=acme.org.id,
        event_type="leave.submitted",
        subject_type="leave_request",
        subject_id=me.id,
        employee_id=me.id,
        extra={"days": 1.0},
    )
    db.commit()
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    order = [(R.MANAGER, "Level 1"), (R.HR_ADMIN, "Level 2"), (R.COMPANY_ADMIN, "Level 3")]
    for role, title in order:
        pending = db.scalars(select(WorkflowApproval).where(WorkflowApproval.status == "pending")).all()
        assert [a.title for a in pending] == [title]  # only the current level exists
        employee = client.post(
            f"/api/v1/workflow-approvals/{pending[0].id}/decision",
            json={"approve": True},
            headers=auth_headers(acme.users[R.EMPLOYEE]),
        )
        assert employee.status_code in (403, 404)
        r = client.post(
            f"/api/v1/workflow-approvals/{pending[0].id}/decision",
            json={"approve": True},
            headers=auth_headers(acme.users[role]),
        )
        assert r.status_code == 200, r.text
        drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded"


def test_same_approver_twice_warns(client, acme):
    steps = [
        {"type": "approval", "approver": {"kind": "manager"}, "title": "One"},
        {"type": "approval", "approver": {"kind": "manager"}, "title": "Two"},
    ]
    w = create(client, acme, trigger="leave.submitted", steps=steps, publish=False)
    result = client.post(f"{URL}/{w['id']}/validate", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert any(i["severity"] == "warning" and i["path"] == "steps.1.approver" for i in result["issues"])


# --- Webhooks ---------------------------------------------------------------------------

HOOK = "https://hooks.partner.example.com/hrms"


@pytest.fixture
def endpoint():
    calls: list[httpx.Request] = []
    replies: list[httpx.Response] = []

    def handler(request):
        calls.append(request)
        return replies.pop(0) if replies else httpx.Response(204)

    safe_http.set_test_transport(httpx.MockTransport(handler))
    yield calls, replies
    safe_http.set_test_transport(None)


def webhook_workflow(client, acme, url=HOOK):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    w = create(client, acme, steps=[{"type": "webhook", "url": url}], publish=False)
    result = client.post(f"{URL}/{w['id']}/validate", headers=hr).json()
    assert any("signing secret" in i["message"] for i in result["issues"])  # needs a secret first
    secret = client.post(f"{URL}/{w['id']}/webhook-secret", headers=hr).json()["secret"]
    assert secret.startswith("whsec_")
    detail = client.get(f"{URL}/{w['id']}", headers=hr).json()
    assert detail["webhook_secret_set"] is True and secret not in json.dumps(detail)
    r = client.post(f"{URL}/{w['id']}/publish", headers=hr)
    assert r.status_code == 200, r.text
    return secret


def test_webhook_signed_minimal_payload(client, db, acme, endpoint):
    calls, _ = endpoint
    secret = webhook_workflow(client, acme)
    new_employee(client, acme, "WH001")
    drain(db)
    (req,) = calls
    body = req.content
    expected = hmac.new(
        secret.encode(), req.headers["X-CHCRM-Timestamp"].encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    assert req.headers["X-CHCRM-Signature"] == f"v1={expected}"
    event = json.loads(body)
    assert event["event"] == "employee.created" and event["delivery_id"] == req.headers["X-CHCRM-Delivery"]
    for private in ("Nina", "WH001", "wh001@example.com"):
        assert private not in body.decode()  # IDs only, no names, codes or e-mails
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "succeeded"


def test_webhook_retries_server_errors_then_succeeds_with_same_delivery_id(client, db, acme, endpoint, monkeypatch):
    calls, replies = endpoint
    webhook_workflow(client, acme)
    replies.extend([httpx.Response(503), httpx.Response(200)])
    new_employee(client, acme, "WH002")
    workflow_service.dispatch_events(db)
    workflow_service.run_executions(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "queued" and ex.attempts == 1
    ex.next_attempt_at = None
    db.commit()
    drain(db)
    db.refresh(ex)
    assert ex.status == "succeeded" and len(calls) == 2
    assert calls[0].headers["X-CHCRM-Delivery"] == calls[1].headers["X-CHCRM-Delivery"]


@pytest.mark.parametrize(("status", "message"), [(400, "refused the event"), (302, "redirect")])
def test_webhook_permanent_failures(client, db, acme, endpoint, status, message):
    calls, replies = endpoint
    webhook_workflow(client, acme)
    replies.append(httpx.Response(status, headers={"Location": "https://169.254.169.254/"}))
    new_employee(client, acme, f"WH{status}")
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "failed" and message in ex.error_summary and len(calls) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.partner.example.com/x",
        "https://169.254.169.254/latest",
        "https://10.0.0.8/hook",
        "https://localhost/hook",
    ],
)
def test_webhook_unsafe_urls_rejected_at_validation(client, acme, url):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    w = create(client, acme, steps=[{"type": "webhook", "url": url}], publish=False)
    client.post(f"{URL}/{w['id']}/webhook-secret", headers=hr)
    result = client.post(f"{URL}/{w['id']}/validate", headers=hr).json()
    assert not result["valid"] and any(i["path"] == "steps.0.url" for i in result["issues"])


def test_webhook_resolving_to_private_address_fails_at_send(client, db, acme, monkeypatch):
    """A name that passes validation but resolves to an internal address is refused when sending."""
    webhook_workflow(client, acme, "https://internal.partner.example.com/hook")
    monkeypatch.setattr(
        safe_http.socket, "getaddrinfo", lambda host, port, *a, **k: [(2, 1, 6, "", ("10.1.2.3", port))]
    )
    new_employee(client, acme, "WH003")
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "failed" and "private" in ex.error_summary


# --- SMS ----------------------------------------------------------------------------------


def test_sms_step_uses_verified_numbers_only(client, db, acme, monkeypatch):
    monkeypatch.setattr(get_settings(), "sms_backend", "console")
    outbox = get_sms_sender().outbox
    outbox.clear()
    hr, mgr = acme.users[R.HR_ADMIN], acme.users[R.MANAGER]
    from datetime import UTC, datetime

    hr.phone_e164, hr.phone_verified_at = "+919811111111", datetime.now(UTC)
    mgr.phone_e164, mgr.phone_verified_at = "+919822222222", None  # not verified
    db.commit()
    steps = [
        {"type": "sms", "recipient": {"kind": "user", "user_id": str(hr.id)}, "text": "New joiner {employee}"},
        {"type": "sms", "recipient": {"kind": "user", "user_id": str(mgr.id)}, "text": "Hello"},
    ]
    create(client, acme, steps=steps)
    new_employee(client, acme, "SM001")
    drain(db)
    assert [(m.to, m.text) for m in outbox] == [("+919811111111", "New joiner Nina SM001")]
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "succeeded"
    assert step_states(db, ex) == [(0, "sms", "succeeded"), (1, "sms", "skipped")]


def test_sms_step_fails_clearly_without_provider(client, db, acme):
    steps = [
        {"type": "sms", "recipient": {"kind": "user", "user_id": str(acme.users[R.HR_ADMIN].id)}, "text": "Hello there"}
    ]
    w = create(client, acme, steps=steps)
    assert w["status"] == "active"
    new_employee(client, acme, "SM002")
    drain(db)
    ex = db.scalar(select(WorkflowExecution))
    assert ex.status == "failed" and "No SMS provider" in ex.error_summary
