# ruff: noqa: F811 - pytest fixtures imported from other test modules are used as parameters
"""Assistant tools and human approval (Phase 10, increment 8): allowlisted tools filtered by
permission and plan, typed argument validation, read tools return only one's own data, draft and
approval tools need explicit confirmation (re-checked at execution, expiring, idempotent), leave
requests still go to the manager, model-proposed calls take the same path, and unknown or
forbidden tools are refused."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.integrations import ai
from app.models import AiToolCall, AuditLog, LeaveRequest
from tests.conftest import auth_headers
from tests.test_attendance import clock  # noqa: F401
from tests.test_leave import annual  # noqa: F401
from tests.test_recruitment import grant

URL = "/api/v1/assistant"


def h(fx, role):
    return auth_headers(fx.users[role])


def tool(client, fx, name, args, role=R.EMPLOYEE):
    return client.post(f"{URL}/tools/{name}", json={"arguments": args}, headers=h(fx, role))


def test_catalogue_filtered_by_permission_and_plan(client, db, acme):
    names = {t["name"] for t in client.get(f"{URL}/tools", headers=h(acme, R.EMPLOYEE)).json()}
    assert "my_leave_balance" in names and "summarize_project" not in names  # no PM add-on yet
    grant(db, acme, "projects.project_management")
    names = {t["name"] for t in client.get(f"{URL}/tools", headers=h(acme, R.EMPLOYEE)).json()}
    assert {"summarize_project", "draft_task"} <= names
    risks = {t["name"]: t["risk"] for t in client.get(f"{URL}/tools", headers=h(acme, R.EMPLOYEE)).json()}
    assert (
        risks["my_leave_balance"] == "read"
        and risks["draft_leave_request"] == "approval"
        and risks["draft_task"] == "draft"
    )


def test_unknown_tools_and_bad_arguments(client, acme):
    for name in ("run_sql", "http_get", "shell"):
        assert tool(client, acme, name, {}).status_code == 404
    bad = tool(client, acme, "my_attendance_summary", {"month": "2026-13"})
    assert bad.status_code == 422
    extra = tool(client, acme, "my_attendance_summary", {"month": "2026-10", "employee_id": "someone-else"})
    assert extra.status_code == 422  # no way to point a self-service tool at another person


def test_read_tool_returns_own_data_only(client, db, acme, annual):
    r = tool(client, acme, "my_leave_balance", {})
    assert r.status_code == 200 and r.json()["status"] == "executed"
    balances = r.json()["result"]["balances"]
    assert any(
        b["leave_type"]["name"] == "Annual leave" if isinstance(b.get("leave_type"), dict) else True for b in balances
    )
    call = db.scalar(select(AiToolCall))
    assert call.risk == "read" and call.user_id == acme.users[R.EMPLOYEE].id


def test_leave_request_needs_confirmation_then_manager(client, db, acme, annual):
    args = {
        "leave_type_id": annual["id"],
        "start_date": "2026-03-09",
        "end_date": "2026-03-10",
        "reason": "Family function in Pune",
    }
    p = tool(client, acme, "draft_leave_request", args)
    assert p.status_code == 200, p.text
    prop = p.json()
    assert prop["status"] == "proposed" and prop["requires_confirmation"] is True and prop["risk"] == "approval"
    assert db.scalar(select(LeaveRequest)) is None  # nothing submitted yet
    # Someone else cannot confirm it.
    assert client.post(f"{URL}/tool-calls/{prop['id']}/confirm", headers=h(acme, R.MANAGER)).status_code == 404
    done = client.post(f"{URL}/tool-calls/{prop['id']}/confirm", headers=h(acme, R.EMPLOYEE)).json()
    assert done["status"] == "executed" and done["result"]["status"] == "pending"
    leave = db.scalar(select(LeaveRequest))
    assert leave.status == "pending" and leave.employee_id == acme.employees["me"].id  # the manager still decides
    again = client.post(f"{URL}/tool-calls/{prop['id']}/confirm", headers=h(acme, R.EMPLOYEE)).json()
    assert again["status"] == "executed"
    assert db.scalar(select(LeaveRequest.id).where(LeaveRequest.id != leave.id)) is None  # idempotent
    # The stored and audited arguments no longer hold the free-text reason.
    call = db.get(AiToolCall, prop["id"])
    db.refresh(call)
    assert call.arguments["reason"] == "[23 characters]"
    audits = db.scalars(select(AuditLog.meta).where(AuditLog.action.like("ai.tool_%"))).all()
    assert all("Pune" not in str(m) for m in audits)


def test_reject_expiry_and_permission_recheck(client, db, acme, annual):
    args = {"leave_type_id": annual["id"], "start_date": "2026-03-16", "end_date": "2026-03-16"}
    a = tool(client, acme, "draft_leave_request", args).json()
    assert client.post(f"{URL}/tool-calls/{a['id']}/reject", headers=h(acme, R.EMPLOYEE)).json()["status"] == "rejected"
    assert (
        client.post(f"{URL}/tool-calls/{a['id']}/confirm", headers=h(acme, R.EMPLOYEE)).json()["status"] == "rejected"
    )
    b = tool(client, acme, "draft_leave_request", args).json()
    call = db.get(AiToolCall, b["id"])
    call.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    r = client.post(f"{URL}/tool-calls/{b['id']}/confirm", headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 409 and r.json()["error"]["code"] == "proposal_expired"
    assert db.scalar(select(LeaveRequest)) is None


def test_task_draft_requires_membership_and_confirmation(client, db, acme):
    grant(db, acme, "projects.project_management")
    p = client.post("/api/v1/projects", json={"key": "AI", "name": "AI pilot"}, headers=h(acme, R.MANAGER)).json()
    assert (
        tool(client, acme, "draft_task", {"project_id": p["id"], "title": "Write FAQ"}).status_code == 404
    )  # not a member
    prop = tool(client, acme, "draft_task", {"project_id": p["id"], "title": "Write FAQ"}, role=R.MANAGER).json()
    assert prop["status"] == "proposed"
    done = client.post(f"{URL}/tool-calls/{prop['id']}/confirm", headers=h(acme, R.MANAGER)).json()
    assert done["result"]["ref"] == "AI-1"
    summary = tool(client, acme, "summarize_project", {"project_id": p["id"]}, role=R.MANAGER).json()["result"]
    assert summary["tasks"]["total"] == 1


@pytest.fixture
def model(monkeypatch, client, acme):
    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "anthropic_api_key", "k")
    client.put(f"{URL}/settings", json={"external_ai_enabled": True}, headers=h(acme, R.HR_ADMIN))
    state = {"uses": [], "seen_tools": None}

    def fake(system, user, tools):
        state["seen_tools"] = [t["name"] for t in tools]
        return ai.AiResult("Here you go.", "tool_use", "fake", 50, 10, 3), state["uses"]

    monkeypatch.setattr(ai, "complete_with_tools", fake)
    return state


def test_model_proposals_take_the_same_path(client, db, acme, annual, model):
    model["uses"] = [
        ai.ToolUse(
            "draft_leave_request", {"leave_type_id": annual["id"], "start_date": "2026-03-23", "end_date": "2026-03-23"}
        )
    ]
    r = client.post(f"{URL}/chat", json={"message": "Book me leave on the 23rd"}, headers=h(acme, R.EMPLOYEE)).json()
    assert r["tool"]["status"] == "proposed" and db.scalar(select(LeaveRequest)) is None
    assert "draft_task" not in model["seen_tools"]  # tools outside the plan are not offered
    # A model asking for a tool the user may not use, or with bad arguments, is refused.
    model["uses"] = [ai.ToolUse("run_sql", {"q": "select * from salaries"})]
    assert (
        client.post(f"{URL}/chat", json={"message": "hi there"}, headers=h(acme, R.EMPLOYEE)).json()["tool"]["status"]
        == "refused"
    )
    model["uses"] = [ai.ToolUse("my_attendance_summary", {"month": "October"})]
    assert (
        client.post(f"{URL}/chat", json={"message": "hi there"}, headers=h(acme, R.EMPLOYEE)).json()["tool"]["status"]
        == "refused"
    )


def test_chat_without_provider_is_setup_required(client, acme):
    r = client.post(f"{URL}/chat", json={"message": "What is my leave balance?"}, headers=h(acme, R.EMPLOYEE)).json()
    assert r["status"] == "setup_required" and r["tool"] is None
