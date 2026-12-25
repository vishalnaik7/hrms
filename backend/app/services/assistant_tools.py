"""Allowlisted assistant tools with human confirmation (Phase 10).

Each tool declares its risk:
- ``read``: runs at once and returns only data the user could already see (own leave balance, own
  attendance, policy search, a project they belong to);
- ``draft``: becomes a proposal the user must confirm (creating a project task);
- ``approval``: becomes a proposal the user must confirm, and the resulting request then follows the
  organisation's own approval (a leave request goes to the manager as usual).

The same path is used whether the user picks a tool or the model proposes one: arguments are
validated with typed schemas, the feature entitlement and permissions are checked when proposing
**and again when executing**, proposals expire after 30 minutes, confirmation is idempotent, and
every call is recorded with free-text arguments redacted. There is no SQL, shell, HTTP or file tool.
Nothing here hires, rejects, terminates, promotes or changes pay.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import AI_ASSISTANT, AI_POLICY, LEAVE, PROJECTS, TIME_TRACKING
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import AiToolCall, DailyAttendance
from app.services import assistant_service, audit_service

PROPOSAL_TTL = timedelta(minutes=30)
FREE_TEXT = {"reason", "description", "query"}


def _now() -> datetime:
    return datetime.now(UTC)


# --- Argument schemas -----------------------------------------------------------------------------


class NoArgs(BaseModel):
    model_config = {"extra": "forbid"}


class MonthArgs(BaseModel):
    model_config = {"extra": "forbid"}
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Month as YYYY-MM")


class PolicySearchArgs(BaseModel):
    model_config = {"extra": "forbid"}
    query: str = Field(min_length=3, max_length=300)


class ProjectArgs(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID


class LeaveDraftArgs(BaseModel):
    model_config = {"extra": "forbid"}
    leave_type_id: uuid.UUID
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=500)


class TaskDraftArgs(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    due_date: date | None = None


# --- Handlers ------------------------------------------------------------------------------------


def _leave_balance(db: Session, ctx: AuthContext, _a: NoArgs) -> dict:
    from app.services import leave_service

    return {"balances": [b.model_dump(mode="json") for b in leave_service.balances(db, ctx)]}


def _attendance(db: Session, ctx: AuthContext, a: MonthArgs) -> dict:
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record")
    year, month = (int(x) for x in a.month.split("-"))
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    rows = db.execute(
        select(DailyAttendance.status, func.count())
        .where(
            DailyAttendance.tenant_id == ctx.tenant_id,
            DailyAttendance.employee_id == ctx.employee_id,
            DailyAttendance.work_date >= start,
            DailyAttendance.work_date < end,
        )
        .group_by(DailyAttendance.status)
    ).all()
    return {"month": a.month, "days_by_status": {str(s.value if hasattr(s, "value") else s): n for s, n in rows}}


def _policy_search(db: Session, ctx: AuthContext, a: PolicySearchArgs) -> dict:
    from app.services import knowledge_service
    from app.services.workflow_service import company_today

    passages = knowledge_service.retrieve(db, ctx, a.query, today=company_today(db, ctx.tenant_id), limit=5)
    return {"passages": [{"title": p.title, "version": p.version, "excerpt": p.text[:400]} for p in passages]}


def _project_summary(db: Session, ctx: AuthContext, a: ProjectArgs) -> dict:
    from app.services import project_service
    from app.services.workflow_service import company_today

    today = company_today(db, ctx.tenant_id)
    p = project_service.get_project(db, ctx, a.project_id, today)  # membership checked here
    rep = project_service.report(db, ctx, a.project_id, today)
    return {
        "project": f"{p['key']} {p['name']}",
        "status": p["status"],
        "tasks": {"total": p["tasks_total"], "done": p["tasks_done"], "overdue": p["tasks_overdue"]},
        "by_status": rep["by_status"],
        "milestones": [
            {"name": m["name"], "due": str(m["due_date"]), "done": m["tasks_done"], "total": m["tasks_total"]}
            for m in rep["milestones"]
        ],
    }


def _check_leave(db: Session, ctx: AuthContext, a: LeaveDraftArgs) -> dict:
    from app.schemas.leave import LeaveRequestCreate
    from app.services import leave_service

    preview = leave_service.preview(
        db,
        ctx,
        LeaveRequestCreate(
            leave_type_id=a.leave_type_id, start_date=a.start_date, end_date=a.end_date, reason=a.reason
        ),
    )
    return preview.model_dump(mode="json")


def _submit_leave(db: Session, ctx: AuthContext, a: LeaveDraftArgs) -> dict:
    from app.schemas.leave import LeaveRequestCreate
    from app.services import leave_service

    r = leave_service.create_request(
        db,
        ctx,
        LeaveRequestCreate(
            leave_type_id=a.leave_type_id, start_date=a.start_date, end_date=a.end_date, reason=a.reason
        ),
    )
    return {"leave_request_id": str(r.id), "status": r.status, "note": "Submitted for your manager's approval."}


def _check_task(db: Session, ctx: AuthContext, a: TaskDraftArgs) -> dict:
    from app.services import project_service

    p, role = project_service._project(db, ctx, a.project_id)
    project_service._can_edit(role)
    return {"project": p.key}


def _create_task(db: Session, ctx: AuthContext, a: TaskDraftArgs) -> dict:
    from app.services import project_service

    t = project_service.create_task(
        db, ctx, a.project_id, {"title": a.title, "description": a.description, "due_date": a.due_date}
    )
    return {"task_id": str(t["id"]), "ref": t["ref"]}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk: str  # read | draft | approval
    feature: str
    any_perms: tuple[Perm, ...]
    args: type[BaseModel]
    run: Callable[[Session, AuthContext, Any], dict]
    check: Callable[[Session, AuthContext, Any], dict] | None = None  # validation at proposal time
    summary: Callable[[Any], str] = field(default=lambda a: "")


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "my_leave_balance",
            "Your own leave balances by leave type.",
            "read",
            LEAVE,
            (Perm.LEAVE_REQUEST,),
            NoArgs,
            _leave_balance,
        ),
        Tool(
            "my_attendance_summary",
            "Your own attendance days by status for one month.",
            "read",
            TIME_TRACKING,
            (Perm.ATTENDANCE_PUNCH,),
            MonthArgs,
            _attendance,
        ),
        Tool(
            "search_policies",
            "Search the company's approved policy documents you may read.",
            "read",
            AI_POLICY,
            (Perm.AI_ASSISTANT_USE,),
            PolicySearchArgs,
            _policy_search,
        ),
        Tool(
            "summarize_project",
            "Status, task counts and milestones of a project you belong to.",
            "read",
            PROJECTS,
            (Perm.AI_ASSISTANT_USE,),
            ProjectArgs,
            _project_summary,
        ),
        Tool(
            "draft_leave_request",
            "Prepare a leave request for you; after you confirm it is submitted for your manager's approval.",
            "approval",
            LEAVE,
            (Perm.LEAVE_REQUEST,),
            LeaveDraftArgs,
            _submit_leave,
            _check_leave,
            lambda a: f"Request leave from {a.start_date} to {a.end_date}",
        ),
        Tool(
            "draft_task",
            "Prepare a task in a project you work on; it is created after you confirm.",
            "draft",
            PROJECTS,
            (Perm.AI_ASSISTANT_USE,),
            TaskDraftArgs,
            _create_task,
            _check_task,
            lambda a: f"Create task “{a.title}”",
        ),
    )
}


def _allowed(db: Session, ctx: AuthContext, tool: Tool) -> bool:
    return (
        ctx.has(Perm.AI_ASSISTANT_USE)
        and any(ctx.has(p) for p in tool.any_perms)
        and entitlements.allowed(db, ctx.tenant_id, tool.feature)
        and entitlements.allowed(db, ctx.tenant_id, AI_ASSISTANT)
        and assistant_service.feature_enabled(db, ctx.tenant_id, "assistant_actions")
    )


def available(db: Session, ctx: AuthContext) -> list[Tool]:
    return [t for t in TOOLS.values() if _allowed(db, ctx, t)]


def describe(db: Session, ctx: AuthContext) -> list[dict]:
    return [
        {"name": t.name, "description": t.description, "risk": t.risk, "schema": t.args.model_json_schema()}
        for t in available(db, ctx)
    ]


def _redacted(args: dict) -> dict:
    return {
        k: (f"[{len(v)} characters]" if k in FREE_TEXT and isinstance(v, str) and v else v) for k, v in args.items()
    }


def _parse(tool: Tool, arguments: dict) -> BaseModel:
    try:
        return tool.args.model_validate(arguments)
    except ValidationError as exc:
        raise ValidationFailedError(
            "Invalid tool arguments",
            details=[{"field": ".".join(str(x) for x in e["loc"]), "message": e["msg"]} for e in exc.errors()],
        ) from None


def invoke(db: Session, ctx: AuthContext, name: str, arguments: dict, *, source: str) -> dict:
    """Run a read tool now, or create a proposal for draft/approval tools."""
    tool = TOOLS.get(name)
    if tool is None or not _allowed(db, ctx, tool):
        raise NotFoundError("Unknown tool")  # unknown and not-permitted look the same
    args = _parse(tool, arguments)
    if tool.risk == "read":
        result = tool.run(db, ctx, args)
        c = AiToolCall(
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            tool=name,
            risk="read",
            arguments=_redacted(args.model_dump(mode="json")),
            status="executed",
            result=None,
            idempotency_key=f"read:{uuid.uuid4()}",
            expires_at=_now(),
            decided_at=_now(),
        )
        db.add(c)
        audit_service.record(
            db,
            ctx=ctx,
            action="ai.tool_read",
            resource_type="ai_tool_call",
            resource_id=c.id,
            metadata={"tool": name, "source": source},
        )
        db.commit()
        return {"id": c.id, "tool": name, "risk": "read", "status": "executed", "result": result}
    check = tool.check(db, ctx, args) if tool.check else {}
    c = AiToolCall(
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        tool=name,
        risk=tool.risk,
        arguments=args.model_dump(mode="json"),
        status="proposed",
        idempotency_key=f"proposal:{uuid.uuid4()}",
        expires_at=_now() + PROPOSAL_TTL,
    )
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="ai.tool_proposed",
        resource_type="ai_tool_call",
        resource_id=c.id,
        metadata={"tool": name, "risk": tool.risk, "source": source, "arguments": _redacted(c.arguments)},
    )
    db.commit()
    return {
        "id": c.id,
        "tool": name,
        "risk": tool.risk,
        "status": "proposed",
        "summary": tool.summary(args),
        "check": check,
        "expires_at": c.expires_at,
        "requires_confirmation": True,
    }


def decide(db: Session, ctx: AuthContext, call_id: uuid.UUID, confirm: bool) -> dict:
    c = db.scalar(
        select(AiToolCall)
        .where(AiToolCall.id == call_id, AiToolCall.tenant_id == ctx.tenant_id, AiToolCall.user_id == ctx.user_id)
        .with_for_update()
    )
    if c is None:
        raise NotFoundError("Proposal not found")
    tool = TOOLS[c.tool]
    if c.status != "proposed":
        return {
            "id": c.id,
            "tool": c.tool,
            "risk": c.risk,
            "status": c.status,
            "result": c.result,
            "error": c.error,
        }  # idempotent
    if c.expires_at <= _now():
        c.status, c.arguments = "expired", _redacted(c.arguments)
        db.commit()
        raise ConflictError("The proposal expired; ask again", code="proposal_expired")
    c.decided_at = _now()
    if not confirm:
        c.status, c.arguments = "rejected", _redacted(c.arguments)
        audit_service.record(
            db,
            ctx=ctx,
            action="ai.tool_rejected",
            resource_type="ai_tool_call",
            resource_id=c.id,
            metadata={"tool": c.tool},
        )
        db.commit()
        return {"id": c.id, "tool": c.tool, "risk": c.risk, "status": "rejected", "result": None, "error": None}
    if not _allowed(db, ctx, tool):  # permissions or plan may have changed since the proposal
        c.status, c.error, c.arguments = "failed", "No longer permitted", _redacted(c.arguments)
        db.commit()
        raise PermissionDeniedError("You are no longer allowed to do this")
    args = tool.args.model_validate(c.arguments)
    call_id_ = c.id
    try:
        result = tool.run(db, ctx, args)
    except (PermissionDeniedError, ValidationFailedError, ConflictError, NotFoundError) as exc:
        db.rollback()
        c = db.get_one(AiToolCall, call_id_)
        c.status, c.error, c.arguments, c.decided_at = "failed", str(exc)[:200], _redacted(c.arguments), _now()
        db.commit()
        raise
    c = db.get_one(AiToolCall, call_id_)
    c.status, c.result, c.arguments = "executed", result, _redacted(c.arguments)
    audit_service.record(
        db,
        ctx=ctx,
        action="ai.tool_executed",
        resource_type="ai_tool_call",
        resource_id=c.id,
        metadata={"tool": c.tool, "risk": c.risk},
    )
    db.commit()
    return {"id": c.id, "tool": c.tool, "risk": c.risk, "status": "executed", "result": result, "error": None}
