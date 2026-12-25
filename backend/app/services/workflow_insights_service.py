"""Phase 17 workflow intelligence, built on the Phase 8–15 engine (no second engine).

Read-only reports for ``workflows:manage``:
* ``insights``: per workflow, runs by status, success rate, run duration p50/p95, retries,
  failing steps and grouped error messages;
* ``bottlenecks``: approval steps ranked by how long decisions take and how many are
  overdue now;
* ``versions`` / ``compare``: the published versions of one workflow and a structural
  comparison of two of them.

Nothing here changes a workflow or re-runs anything. Replay stays the existing ``retry``, which
is limited to failed runs and reuses each step's idempotency key.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import User, Workflow, WorkflowApproval, WorkflowExecution, WorkflowExecutionStep, WorkflowVersion

FINISHED = ("succeeded", "failed", "stopped", "cancelled")


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.WORKFLOWS_MANAGE):
        raise PermissionDeniedError("You cannot manage workflows")


def _since(days: int) -> datetime:
    if not 1 <= days <= 366:
        raise ValidationFailedError("Choose between 1 and 366 days", details=[{"field": "days"}])
    return datetime.now(UTC) - timedelta(days=days)


def _error_group(message: str | None) -> str:
    """Group similar errors: numbers, ids and quoted values are replaced, so "HTTP 503 from
    https://x/1" and "HTTP 502 from https://x/2" fall into one group."""
    text = (message or "unknown error").strip()
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<id>", text, flags=re.I)
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(r"'[^']*'|\"[^\"]*\"", "<value>", text)
    text = re.sub(r"\d+", "<n>", text)
    return text[:160]


def insights(db: Session, ctx: AuthContext, *, days: int = 30) -> dict[str, Any]:
    _require(ctx)
    since = _since(days)
    seconds = func.extract("epoch", WorkflowExecution.finished_at - WorkflowExecution.started_at)
    rows = db.execute(
        select(
            Workflow.id,
            Workflow.name,
            Workflow.status,
            func.count(WorkflowExecution.id),
            func.count().filter(WorkflowExecution.status == "succeeded"),
            func.count().filter(WorkflowExecution.status == "failed"),
            func.count().filter(WorkflowExecution.status.in_(FINISHED)),
            func.count().filter(WorkflowExecution.attempts > 1),
            func.percentile_cont(0.5).within_group(seconds).filter(WorkflowExecution.status == "succeeded"),
            func.percentile_cont(0.95).within_group(seconds).filter(WorkflowExecution.status == "succeeded"),
            func.count().filter(
                WorkflowExecution.status.in_(("queued", "running", "waiting_approval", "waiting_until"))
            ),
        )
        .join(WorkflowExecution, WorkflowExecution.workflow_id == Workflow.id)
        .where(Workflow.tenant_id == ctx.tenant_id, WorkflowExecution.created_at >= since)
        .group_by(Workflow.id, Workflow.name, Workflow.status)
        .order_by(func.count().filter(WorkflowExecution.status == "failed").desc(), Workflow.name)
    ).all()

    failing_steps = db.execute(
        select(
            WorkflowExecution.workflow_id,
            WorkflowExecutionStep.step_index,
            WorkflowExecutionStep.step_type,
            func.count(),
        )
        .join(WorkflowExecution, WorkflowExecution.id == WorkflowExecutionStep.execution_id)
        .where(
            WorkflowExecutionStep.tenant_id == ctx.tenant_id,
            WorkflowExecutionStep.status == "failed",
            WorkflowExecution.created_at >= since,
        )
        .group_by(WorkflowExecution.workflow_id, WorkflowExecutionStep.step_index, WorkflowExecutionStep.step_type)
    ).all()
    steps_by_wf: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for wf_id, index, step_type, n in failing_steps:
        steps_by_wf.setdefault(wf_id, []).append({"step": index + 1, "type": step_type, "failures": n})

    errors = db.execute(
        select(WorkflowExecution.workflow_id, WorkflowExecution.error_summary).where(
            WorkflowExecution.tenant_id == ctx.tenant_id,
            WorkflowExecution.status == "failed",
            WorkflowExecution.created_at >= since,
        )
    ).all()
    groups: dict[uuid.UUID, dict[str, int]] = {}
    for wf_id, message in errors:
        bucket = groups.setdefault(wf_id, {})
        key = _error_group(message)
        bucket[key] = bucket.get(key, 0) + 1

    workflows = []
    for wf_id, name, status, runs, ok, failed, finished, retried, p50, p95, in_flight in rows:
        workflows.append(
            {
                "workflow_id": wf_id,
                "name": name,
                "status": status,
                "runs": runs,
                "succeeded": ok,
                "failed": failed,
                "in_progress": in_flight,
                "success_rate_pct": round(ok * 100 / finished, 1) if finished else None,
                "retried_runs": retried,
                "duration_p50_s": round(float(p50), 1) if p50 is not None else None,
                "duration_p95_s": round(float(p95), 1) if p95 is not None else None,
                "failing_steps": sorted(steps_by_wf.get(wf_id, []), key=lambda s: -s["failures"]),
                "error_groups": [
                    {"pattern": k, "count": v}
                    for k, v in sorted(groups.get(wf_id, {}).items(), key=lambda kv: -kv[1])[:5]
                ],
            }
        )
    totals = {
        "runs": sum(w["runs"] for w in workflows),
        "succeeded": sum(w["succeeded"] for w in workflows),
        "failed": sum(w["failed"] for w in workflows),
        "in_progress": sum(w["in_progress"] for w in workflows),
    }
    return {
        "days": days,
        "generated_at": datetime.now(UTC),
        "definition": (
            "Runs created in the period. Success rate = succeeded ÷ finished (succeeded, failed, stopped, "
            "cancelled). Duration = finish − start of succeeded runs, including time waiting for approvals. "
            "Retried runs = more than one attempt. Error groups merge messages that differ only in numbers, "
            "ids, links or quoted values."
        ),
        "totals": totals,
        "workflows": workflows,
    }


def bottlenecks(db: Session, ctx: AuthContext, *, days: int = 90) -> dict[str, Any]:
    _require(ctx)
    since = _since(days)
    now = datetime.now(UTC)
    hours = func.extract("epoch", WorkflowApproval.decided_at - WorkflowApproval.created_at) / 3600.0
    decided = WorkflowApproval.status.in_(("approved", "rejected"))
    rows = db.execute(
        select(
            Workflow.id,
            Workflow.name,
            WorkflowApproval.step_index,
            func.min(WorkflowApproval.title),
            func.count().filter(decided),
            func.avg(hours).filter(decided),
            func.percentile_cont(0.95).within_group(hours).filter(decided),
            func.count().filter(WorkflowApproval.status == "pending"),
            func.count().filter(WorkflowApproval.status == "pending", WorkflowApproval.due_at < now),
            func.count().filter(WorkflowApproval.status.in_(("escalated", "expired"))),
        )
        .join(WorkflowExecution, WorkflowExecution.id == WorkflowApproval.execution_id)
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .where(WorkflowApproval.tenant_id == ctx.tenant_id, WorkflowApproval.created_at >= since)
        .group_by(Workflow.id, Workflow.name, WorkflowApproval.step_index)
    ).all()
    steps = [
        {
            "workflow_id": wf_id,
            "workflow": name,
            "step": index + 1,
            "title": title,
            "decided": n,
            "avg_hours": round(float(avg), 1) if avg is not None else None,
            "p95_hours": round(float(p95), 1) if p95 is not None else None,
            "pending": pending,
            "overdue": overdue,
            "escalated_or_expired": esc,
        }
        for wf_id, name, index, title, n, avg, p95, pending, overdue, esc in rows
    ]
    steps.sort(key=lambda s: (-(s["overdue"]), -(s["p95_hours"] or 0)))
    return {
        "days": days,
        "definition": (
            "Approval steps of workflow runs started in the period. Hours = decision time − request time "
            "(decided approvals only). Overdue = still pending after the due time now."
        ),
        "steps": steps,
    }


def _workflow(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> Workflow:
    wf = db.scalar(select(Workflow).where(Workflow.id == workflow_id, Workflow.tenant_id == ctx.tenant_id))
    if wf is None:
        raise NotFoundError("Workflow not found")
    return wf


def versions(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> list[dict[str, Any]]:
    _require(ctx)
    wf = _workflow(db, ctx, workflow_id)
    rows = db.execute(
        select(WorkflowVersion, User.email)
        .outerjoin(User, User.id == WorkflowVersion.published_by)
        .where(WorkflowVersion.workflow_id == wf.id, WorkflowVersion.tenant_id == ctx.tenant_id)
        .order_by(WorkflowVersion.version.desc())
    ).all()
    runs: dict[uuid.UUID, int] = dict(
        db.execute(
            select(WorkflowExecution.version_id, func.count())
            .where(WorkflowExecution.workflow_id == wf.id)
            .group_by(WorkflowExecution.version_id)
        )
        .tuples()
        .all()
    )
    return [
        {
            "id": v.id,
            "version": v.version,
            "trigger": v.trigger,
            "steps": len(v.definition.get("steps", [])),
            "conditions": len(v.definition.get("conditions", [])),
            "published_at": v.published_at,
            "published_by_email": email,
            "current": v.id == wf.current_version_id,
            "runs": runs.get(v.id, 0),
        }
        for v, email in rows
    ]


def _changed_keys(a: dict[str, Any], b: dict[str, Any]) -> list[dict[str, Any]]:
    keys = sorted(set(a) | set(b))
    return [{"field": k, "from": a.get(k), "to": b.get(k)} for k in keys if a.get(k) != b.get(k)]


def compare(
    db: Session, ctx: AuthContext, workflow_id: uuid.UUID, from_version: int, to_version: int
) -> dict[str, Any]:
    """Structural comparison: trigger, conditions and steps by position (added, removed, changed
    with the changed fields). Secrets are never stored in definitions, so nothing is masked."""
    _require(ctx)
    wf = _workflow(db, ctx, workflow_id)
    found = {
        v.version: v
        for v in db.scalars(
            select(WorkflowVersion).where(
                WorkflowVersion.workflow_id == wf.id, WorkflowVersion.version.in_((from_version, to_version))
            )
        )
    }
    if from_version not in found or to_version not in found:
        raise NotFoundError("Version not found")
    a, b = found[from_version], found[to_version]
    steps_a, steps_b = a.definition.get("steps", []), b.definition.get("steps", [])
    step_changes: list[dict[str, Any]] = []
    for i in range(max(len(steps_a), len(steps_b))):
        sa = steps_a[i] if i < len(steps_a) else None
        sb = steps_b[i] if i < len(steps_b) else None
        if sa == sb:
            continue
        if sa is None:
            step_changes.append({"step": i + 1, "change": "added", "type": (sb or {}).get("type"), "fields": []})
        elif sb is None:
            step_changes.append({"step": i + 1, "change": "removed", "type": sa.get("type"), "fields": []})
        else:
            step_changes.append(
                {"step": i + 1, "change": "changed", "type": sb.get("type"), "fields": _changed_keys(sa, sb)}
            )
    conds_a, conds_b = a.definition.get("conditions", []), b.definition.get("conditions", [])
    return {
        "workflow_id": wf.id,
        "from_version": from_version,
        "to_version": to_version,
        "trigger": None if a.trigger == b.trigger else {"from": a.trigger, "to": b.trigger},
        "conditions": None if conds_a == conds_b else {"from": conds_a, "to": conds_b},
        "steps": step_changes,
        "identical": a.trigger == b.trigger and conds_a == conds_b and not step_changes,
    }
