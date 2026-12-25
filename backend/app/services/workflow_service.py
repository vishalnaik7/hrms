"""Workflow automation (Phase 8, feature ``workflows.workflow_automation``).

Lifecycle: draft → (validate) → publish (an immutable version; status active) → pause →
re-publish/resume → archive. Editing a published workflow edits its draft; executions always
use the version recorded when they were created.

Events: ``publish_event`` writes a ``domain_events`` row in the caller's transaction, only when
the company has an active workflow for that trigger (a rolled-back change leaves no event).
The worker then:
1. ``dispatch_events`` — matches pending events to active workflows (conditions evaluated in
   Python against allowlisted payload fields) and creates executions; the unique
   (workflow, event) pair makes duplicate deliveries harmless.
2. ``run_executions`` — runs due executions step by step, committing after each step. Each
   action is idempotent (dedupe keys / unique source keys), so a retried run never repeats a
   completed effect. Transient errors are retried with exponential backoff up to
   ``WORKFLOW_MAX_ATTEMPTS``; permanent errors and exhausted retries mark the run failed (kept
   for manual retry) and notify the workflow's owner.

Limits: 20 steps, 10 conditions, chain depth ``WORKFLOW_MAX_DEPTH`` for "start workflow",
``WORKFLOW_MAX_RUNNING_PER_TENANT`` concurrent runs per company, a per-pass time limit.
Approval steps pause the run until an eligible approver decides (never the employee the run is
about); rejection or expiry stops it. Phase 11: an approval step may name up to four additional
approvers deciding in parallel ("all" must approve, or the first decision of "any" settles it) and
an escalation party that receives a timed-out approval once. Administrators can pause, resume and
cancel individual runs; recruitment, project and weekly/monthly schedule triggers exist.
Workflows cannot change permissions, payroll, delete
records or make employment decisions — no such action exists.
"""

import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import and_, false, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import WORKFLOWS
from app.core import secrets as secret_store
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.integrations import safe_http
from app.integrations.sms import SmsMessage, get_sms_sender
from app.models import (
    ApprovalDelegation,
    AssetCategory,
    Department,
    Designation,
    DocumentCategory,
    DomainEvent,
    Employee,
    LeaveType,
    Location,
    MembershipStatus,
    OffboardingRecord,
    OffboardingTask,
    OnboardingRecord,
    OnboardingTask,
    Role,
    TenantMembership,
    User,
    Workflow,
    WorkflowApproval,
    WorkflowExecution,
    WorkflowExecutionStep,
    WorkflowVersion,
)
from app.schemas.common import Page
from app.schemas.workflows import (
    ApprovalOut,
    DecisionIn,
    Definition,
    ExecutionDetail,
    ExecutionOut,
    Issue,
    StepOut,
    ValidationResult,
    VersionOut,
    WorkflowCreate,
    WorkflowDetail,
    WorkflowOut,
    WorkflowUpdate,
)
from app.services import approval_service, audit_service, integration_service, notification_service
from app.services.workflow_catalog import (
    ACTIONS,
    OPERATOR_LABELS,
    OPERATORS,
    TRIGGERS,
    coerce,
)

REF_MODELS: dict[str, Any] = {
    "department": Department,
    "location": Location,
    "designation": Designation,
    "leave_type": LeaveType,
    "asset_category": AssetCategory,
    "document_category": DocumentCategory,
}
OPEN = ("not_started", "in_progress")
PASS_SECONDS = 60


class StepError(Exception):
    """A permanent problem with a step (configuration no longer valid, nothing to act on)."""


def company_today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today as today  # noqa: PLC0415 - import cycle

    return today(db, tenant_id)


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.WORKFLOWS_MANAGE):
        raise PermissionDeniedError("You cannot manage workflows")


# --- Event outbox -----------------------------------------------------------------------


def publish_event(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    subject_type: str,
    subject_id: object,
    employee_id: uuid.UUID | None,
    payload: dict[str, Any],
    actor_user_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
) -> bool:
    """Record an event in the current transaction (committed with the change). Skipped when no
    active workflow and no enabled integration (Phase 11) listens, so ordinary operations do not
    pay for it."""
    listening = db.scalar(
        select(Workflow.id)
        .where(Workflow.tenant_id == tenant_id, Workflow.trigger == event_type, Workflow.status == "active")
        .limit(1)
    )
    if listening is None and not integration_service.listening(db, tenant_id, event_type):
        return False
    trigger = TRIGGERS[event_type]
    allowed = {f.name for f in trigger.fields}
    clean = {k: (str(v) if isinstance(v, (uuid.UUID, date)) else v) for k, v in payload.items() if k in allowed}
    stmt = pg_insert(DomainEvent).values(
        tenant_id=tenant_id,
        event_type=event_type,
        subject_type=subject_type,
        subject_id=str(subject_id),
        employee_id=employee_id,
        payload=clean,
        actor_user_id=actor_user_id,
        dedupe_key=dedupe_key,
    )
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["tenant_id", "dedupe_key"], index_where=DomainEvent.dedupe_key.is_not(None)
        )
    db.execute(stmt)
    return True


def emit(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    subject_type: str,
    subject_id: object,
    employee_id: uuid.UUID,
    extra: dict[str, Any] | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    """``publish_event`` for an event about an employee: adds their department, location and
    employment type to ``extra``."""
    emp = db.get(Employee, employee_id)
    payload = (employee_payload(emp) if emp else {}) | (extra or {})
    publish_event(
        db,
        tenant_id=tenant_id,
        event_type=event_type,
        subject_type=subject_type,
        subject_id=subject_id,
        employee_id=employee_id,
        payload=payload,
        actor_user_id=actor_user_id,
    )


def employee_payload(emp: Employee) -> dict[str, Any]:
    return {
        "department_id": emp.department_id,
        "location_id": emp.location_id,
        "designation_id": emp.designation_id,
        "employment_type": str(emp.employment_type) if emp.employment_type else None,
        "date_of_joining": emp.date_of_joining,
    }


# --- Validation -------------------------------------------------------------------------


def _parse(definition: dict) -> Definition:
    try:
        return Definition.model_validate(definition)
    except ValidationError as exc:
        raise ValidationFailedError(
            "The workflow definition is not valid",
            details=[{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()],
        ) from None


def validate_definition(
    db: Session, tenant_id: uuid.UUID, workflow_id: uuid.UUID | None, trigger_key: str, raw: dict
) -> ValidationResult:
    issues: list[Issue] = []
    preview: list[str] = []

    def err(path: str, message: str) -> None:
        issues.append(Issue(path=path, message=message, severity="error"))

    def warn(path: str, message: str) -> None:
        issues.append(Issue(path=path, message=message, severity="warning"))

    trigger = TRIGGERS.get(trigger_key)
    if trigger is None:
        err("trigger", "Unknown trigger")
        return ValidationResult(valid=False, issues=issues, preview=preview)
    if trigger.feature and not entitlements.allowed(db, tenant_id, trigger.feature):
        err("trigger", "The module this trigger belongs to is not in your plan")
    preview.append(f"When: {trigger.label}")
    try:
        d = Definition.model_validate(raw)
    except ValidationError as exc:
        for e in exc.errors():
            err(".".join(str(p) for p in e["loc"]), e["msg"])
        return ValidationResult(valid=False, issues=issues, preview=preview)

    _check_conditions(db, tenant_id, trigger, d.conditions, "conditions", err, preview, "If")

    def party(p: Any, path: str) -> None:
        if not trigger.about_employee and p.kind in ("employee", "manager"):
            err(path, "This trigger is not about an employee; choose a company role or a user")
        _check_party(db, tenant_id, p, path, err)

    if not d.steps:
        err("steps", "Add at least one step")
    approvals = 0
    previous_approver: tuple | None = None
    n = len(d.steps)
    for i, step in enumerate(d.steps):
        path = f"steps.{i}"
        label = ACTIONS[step.type]["label"]
        if step.type != "approval":
            previous_approver = None
        if step.type in ("notify", "email"):
            party(step.recipient, f"{path}.recipient")
            preview.append(f"{i + 1}. {label} to {step.recipient.kind}: “{step.title}”")
        elif step.type == "create_task":
            if not trigger.about_employee:
                err(path, "Checklist tasks need an event about an employee")
            party(step.assignee, f"{path}.assignee")
            preview.append(f"{i + 1}. {label}: “{step.title}” due in {step.due_in_days} days")
        elif step.type == "approval":
            everyone = [step.approver, *step.additional_approvers]
            for j, p in enumerate(everyone):
                where = f"{path}.approver" if j == 0 else f"{path}.additional_approvers.{j - 1}"
                if p.kind == "employee":
                    err(where, "The employee the workflow is about cannot approve it")
                party(p, where)
            keys = [(p.kind, p.role_id, p.user_id) for p in everyone]
            if len(set(keys)) != len(keys):
                err(f"{path}.additional_approvers", "Each parallel approver must be different")
            if step.escalate_to is not None:
                if step.escalate_to.kind == "employee":
                    err(f"{path}.escalate_to", "The employee the workflow is about cannot approve it")
                party(step.escalate_to, f"{path}.escalate_to")
                if (step.escalate_to.kind, step.escalate_to.role_id, step.escalate_to.user_id) in keys:
                    warn(f"{path}.escalate_to", "Escalating to one of the approvers changes nothing")
            approvals += 1
            who = (step.approver.kind, step.approver.role_id, step.approver.user_id)
            if who == previous_approver:
                warn(f"{path}.approver", "The same approver as the previous level; use a different person or role")
            previous_approver = who
            level = f" (level {approvals})" if approvals > 1 else ""
            who_all = ", ".join(p.kind for p in everyone)
            how = "" if len(everyone) == 1 else (" — all must approve" if step.mode == "all" else " — first decision")
            then = (
                f"escalates to {step.escalate_to.kind} for {step.escalation_days} more days"
                if step.escalate_to
                else "expires"
            )
            preview.append(f"{i + 1}. {label}{level} from {who_all}{how} ({then} after {step.timeout_days} days)")
        elif step.type == "wait":
            if step.days > 30:
                warn(f"{path}.days", "Long waits keep the run open; consider a reminder rule instead")
            preview.append(f"{i + 1}. Wait {step.days} days")
        elif step.type == "audit":
            preview.append(f"{i + 1}. {label}")
        elif step.type == "start_workflow":
            target = db.scalar(select(Workflow).where(Workflow.id == step.workflow_id, Workflow.tenant_id == tenant_id))
            if target is None:
                err(f"{path}.workflow_id", "Unknown workflow")
            elif target.id == workflow_id:
                err(f"{path}.workflow_id", "A workflow cannot start itself")
            elif target.trigger != "workflow.started":
                err(f"{path}.workflow_id", "The target's trigger must be “Started by another workflow”")
            elif target.status != "active":
                warn(f"{path}.workflow_id", "The target workflow is not active; this step will fail until it is")
            preview.append(f"{i + 1}. {label}")
        elif step.type == "branch":
            if not i < step.else_step <= n:
                err(f"{path}.else_step", "Choose a later step (or the end)")
            _check_conditions(db, tenant_id, trigger, step.conditions, f"{path}.conditions", err, None, None)
            goes_to = "the end" if step.else_step == n else f"step {step.else_step + 1}"
            joiner = " and " if step.match == "all" else " or "
            what = joiner.join(f"{c.field} {OPERATOR_LABELS.get(c.op, c.op)}" for c in step.conditions)
            preview.append(f"{i + 1}. If {what}: continue; otherwise go to {goes_to}")
        elif step.type == "goto":
            if not i < step.step <= n:
                err(f"{path}.step", "Choose a later step (or the end)")
            preview.append(f"{i + 1}. Go to {'the end' if step.step == n else f'step {step.step + 1}'}")
        elif step.type == "webhook":
            try:
                safe_http.check_url(step.url)
            except safe_http.UnsafeDestination as exc:
                err(f"{path}.url", exc.reason)
            if workflow_id is not None:
                w = db.get(Workflow, workflow_id)
                if w is not None and not w.webhook_secret_encrypted:
                    err(f"{path}.url", "Generate a signing secret for this workflow first")
            preview.append(f"{i + 1}. {label}: POST to {step.url}")
        elif step.type == "sms":
            party(step.recipient, f"{path}.recipient")
            if get_sms_sender() is None:
                warn(f"{path}", "No SMS provider is configured for this installation; this step will fail")
            preview.append(f"{i + 1}. {label} to {step.recipient.kind}")
    notifies = sum(1 for s in d.steps if s.type in ("notify", "email", "sms"))
    if notifies > 5:
        warn("steps", "Many messages in one workflow can overwhelm people")
    if approvals == 0 and any(s.type == "create_task" for s in d.steps) and trigger.key.startswith("offboarding"):
        warn("steps", "Consider an approval step for offboarding-related actions")
    return ValidationResult(valid=not any(x.severity == "error" for x in issues), issues=issues, preview=preview)


def _check_conditions(
    db: Session,
    tenant_id: uuid.UUID,
    trigger: Any,
    conditions: list,
    prefix: str,
    err: Any,
    preview: list[str] | None,
    word: str | None,
) -> None:
    """Conditions may only use the trigger's fields with operators and values of the declared type."""
    for i, c in enumerate(conditions):
        path = f"{prefix}.{i}"
        f = trigger.field(c.field)
        if f is None:
            err(f"{path}.field", "This field is not available for the trigger")
            continue
        if c.op not in OPERATORS[f.type]:
            err(f"{path}.op", f"Operator not allowed for {f.label}")
            continue
        if c.op in ("present", "absent"):
            if preview is not None:
                preview.append(f"{word} {f.label} {OPERATOR_LABELS[c.op]}")
            continue
        values = c.value if c.op == "in" else [c.value]
        if c.op == "in" and (not isinstance(c.value, list) or not 1 <= len(c.value) <= 50):
            err(f"{path}.value", "Choose 1–50 values")
            continue
        try:
            values = [coerce(f, v) for v in values]
        except (ValueError, TypeError) as exc:
            err(f"{path}.value", str(exc))
            continue
        if f.type == "ref" and f.ref:
            model = REF_MODELS[f.ref]
            ids = []
            for v in values:
                try:
                    ids.append(uuid.UUID(str(v)))
                except ValueError:
                    err(f"{path}.value", "Unknown value")
            found = (
                set(db.scalars(select(model.id).where(model.tenant_id == tenant_id, model.id.in_(ids))))
                if ids
                else set()
            )
            if len(found) != len(ids):
                err(f"{path}.value", "Unknown value")
        if preview is not None:
            preview.append(f"{word} {f.label} {OPERATOR_LABELS[c.op]} {', '.join(str(v) for v in values)}")


def _check_party(db: Session, tenant_id: uuid.UUID, party: Any, path: str, err: Any) -> None:
    if party.kind == "role":
        role = db.get(Role, party.role_id) if party.role_id else None
        if role is None or role.scope != "tenant" or (role.tenant_id is not None and role.tenant_id != tenant_id):
            err(path, "Choose a company role")
    elif party.kind == "user":
        member = (
            db.scalar(
                select(TenantMembership.id).where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.user_id == party.user_id,
                    TenantMembership.status == MembershipStatus.ACTIVE,
                )
            )
            if party.user_id
            else None
        )
        if member is None:
            err(path, "Choose an active user of the company")


# --- Management -------------------------------------------------------------------------


def _load(db: Session, ctx: AuthContext, workflow_id: uuid.UUID, *, lock: bool = False) -> Workflow:
    stmt = select(Workflow).where(Workflow.id == workflow_id, Workflow.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    w = db.scalar(stmt)
    if w is None:
        raise NotFoundError("Workflow not found")
    return w


def _out(db: Session, w: Workflow, counts: dict | None = None) -> dict:
    version = (
        db.scalar(select(WorkflowVersion.version).where(WorkflowVersion.id == w.current_version_id))
        if w.current_version_id
        else None
    )
    c = (counts or {}).get(w.id, (0, 0))
    return {
        "id": w.id,
        "name": w.name,
        "description": w.description,
        "trigger": w.trigger,
        "trigger_label": TRIGGERS[w.trigger].label if w.trigger in TRIGGERS else w.trigger,
        "status": w.status,
        "draft": w.draft,
        "draft_changed": w.draft_changed,
        "current_version": version,
        "last_validated_at": w.last_validated_at,
        "created_at": w.created_at,
        "updated_at": w.updated_at,
        "runs_last_30_days": c[0],
        "failed_last_30_days": c[1],
        "webhook_secret_set": bool(w.webhook_secret_encrypted),
    }


def list_workflows(
    db: Session, ctx: AuthContext, *, status: str | None, page: int, page_size: int
) -> Page[WorkflowOut]:
    _require(ctx)
    conditions = [Workflow.tenant_id == ctx.tenant_id]
    if status:
        conditions.append(Workflow.status == status)
    total = db.scalar(select(func.count()).select_from(Workflow).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(Workflow).where(*conditions).order_by(Workflow.name).offset((page - 1) * page_size).limit(page_size)
        )
    )
    since = _now() - timedelta(days=30)
    counts = {
        wid: (n, f)
        for wid, n, f in db.execute(
            select(
                WorkflowExecution.workflow_id,
                func.count(),
                func.count().filter(WorkflowExecution.status == "failed"),
            )
            .where(WorkflowExecution.workflow_id.in_([w.id for w in rows]), WorkflowExecution.created_at >= since)
            .group_by(WorkflowExecution.workflow_id)
        ).all()
    }
    return Page.build([WorkflowOut(**_out(db, w, counts)) for w in rows], total, page, page_size)


def get_workflow(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> WorkflowDetail:
    _require(ctx)
    w = _load(db, ctx, workflow_id)
    versions = db.execute(
        select(WorkflowVersion, User.full_name)
        .outerjoin(User, User.id == WorkflowVersion.published_by)
        .where(WorkflowVersion.workflow_id == w.id)
        .order_by(WorkflowVersion.version.desc())
    ).all()
    return WorkflowDetail(
        **_out(db, w),
        versions=[
            VersionOut(
                id=v.id,
                version=v.version,
                trigger=v.trigger,
                definition=v.definition,
                published_at=v.published_at,
                published_by=n,
            )
            for v, n in versions
        ],
    )


def create_workflow(db: Session, ctx: AuthContext, data: WorkflowCreate) -> WorkflowDetail:
    _require(ctx)
    if data.trigger not in TRIGGERS:
        raise ValidationFailedError("Unknown trigger", details=[{"field": "trigger", "message": "Unknown trigger"}])
    w = Workflow(
        tenant_id=ctx.tenant_id,
        name=data.name.strip(),
        description=data.description,
        trigger=data.trigger,
        draft=data.definition.model_dump(mode="json"),
        created_by=ctx.user_id,
        updated_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(w)
            db.flush()
    except IntegrityError:
        raise ConflictError("A workflow with this name already exists", code="duplicate_name") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="workflow.created",
        resource_type="workflow",
        resource_id=w.id,
        metadata={"trigger": w.trigger},
    )
    db.commit()
    return get_workflow(db, ctx, w.id)


def update_workflow(db: Session, ctx: AuthContext, workflow_id: uuid.UUID, data: WorkflowUpdate) -> WorkflowDetail:
    _require(ctx)
    w = _load(db, ctx, workflow_id, lock=True)
    if w.status == "archived":
        raise ConflictError("Archived workflows cannot be edited", code="archived")
    if data.trigger is not None and data.trigger != w.trigger:
        if data.trigger not in TRIGGERS:
            raise ValidationFailedError("Unknown trigger")
        if w.current_version_id:
            raise ConflictError("The trigger of a published workflow cannot change; clone it instead", code="published")
        w.trigger = data.trigger
    if data.name is not None:
        w.name = data.name.strip()
    if data.description is not None:
        w.description = data.description
    if data.definition is not None:
        w.draft = data.definition.model_dump(mode="json")
    w.draft_changed = True
    w.updated_by = ctx.user_id
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("A workflow with this name already exists", code="duplicate_name") from None
    audit_service.record(db, ctx=ctx, action="workflow.edited", resource_type="workflow", resource_id=w.id)
    db.commit()
    return get_workflow(db, ctx, w.id)


def validate(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> ValidationResult:
    _require(ctx)
    w = _load(db, ctx, workflow_id, lock=True)
    result = validate_definition(db, ctx.tenant_id, w.id, w.trigger, w.draft)
    w.last_validated_at = _now()
    w.last_validation = [i.model_dump() for i in result.issues]
    db.commit()
    return result


def publish(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> WorkflowDetail:
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    w = _load(db, ctx, workflow_id, lock=True)
    if w.status == "archived":
        raise ConflictError("Archived workflows cannot be published", code="archived")
    result = validate_definition(db, ctx.tenant_id, w.id, w.trigger, w.draft)
    if not result.valid:
        raise ValidationFailedError(
            "Fix the workflow before publishing",
            details=[{"field": i.path, "message": i.message} for i in result.issues if i.severity == "error"],
        )
    number = (db.scalar(select(func.max(WorkflowVersion.version)).where(WorkflowVersion.workflow_id == w.id)) or 0) + 1
    v = WorkflowVersion(
        tenant_id=ctx.tenant_id,
        workflow_id=w.id,
        version=number,
        trigger=w.trigger,
        definition=w.draft,
        published_by=ctx.user_id,
    )
    db.add(v)
    db.flush()
    w.current_version_id, w.status, w.draft_changed = v.id, "active", False
    audit_service.record(
        db,
        ctx=ctx,
        action="workflow.published",
        resource_type="workflow",
        resource_id=w.id,
        metadata={"version": number, "trigger": w.trigger},
    )
    db.commit()
    return get_workflow(db, ctx, w.id)


def set_status(db: Session, ctx: AuthContext, workflow_id: uuid.UUID, action: str) -> WorkflowDetail:
    _require(ctx)
    w = _load(db, ctx, workflow_id, lock=True)
    if action == "pause":
        if w.status != "active":
            raise ConflictError("Only active workflows can be paused", code="not_active")
        w.status = "paused"
    elif action == "resume":
        if w.status != "paused" or w.current_version_id is None:
            raise ConflictError("Only paused, published workflows can be resumed", code="not_paused")
        entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
        w.status = "active"
    elif action == "archive":
        w.status = "archived"
    else:
        raise NotFoundError("Unknown action")
    audit_service.record(
        db,
        ctx=ctx,
        action=f"workflow.{action}d" if action != "pause" else "workflow.paused",
        resource_type="workflow",
        resource_id=w.id,
    )
    db.commit()
    return get_workflow(db, ctx, w.id)


def rotate_webhook_secret(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> dict:
    """New signing secret for webhook steps; returned once, stored encrypted. Receivers must be
    updated, as older signatures stop matching immediately."""
    _require(ctx)
    w = _load(db, ctx, workflow_id, lock=True)
    secret = "whsec_" + secrets.token_urlsafe(32)
    w.webhook_secret_encrypted = secret_store.encrypt(secret)
    audit_service.record(
        db, ctx=ctx, action="workflow.webhook_secret_rotated", resource_type="workflow", resource_id=w.id
    )
    db.commit()
    return {"secret": secret}


def clone(db: Session, ctx: AuthContext, workflow_id: uuid.UUID) -> WorkflowDetail:
    _require(ctx)
    w = _load(db, ctx, workflow_id)
    base, n = f"{w.name} (copy)", 1
    name = base
    while db.scalar(select(Workflow.id).where(Workflow.tenant_id == ctx.tenant_id, Workflow.name == name)):
        n += 1
        name = f"{base} {n}"
    return create_workflow(
        db,
        ctx,
        WorkflowCreate(name=name[:120], description=w.description, trigger=w.trigger, definition=_parse(w.draft)),
    )


# --- Executions -------------------------------------------------------------------------


def _execution_rows(db: Session, stmt: Any) -> list[ExecutionOut]:
    out = []
    for ex, wname, version, event_type, first, last in db.execute(stmt).all():
        out.append(
            ExecutionOut(
                id=ex.id,
                workflow_id=ex.workflow_id,
                workflow_name=wname,
                version=version,
                event_type=event_type,
                employee=f"{first} {last}" if first else None,
                status=ex.status,
                current_step=ex.current_step,
                attempts=ex.attempts,
                error_summary=ex.error_summary,
                created_at=ex.created_at,
                started_at=ex.started_at,
                finished_at=ex.finished_at,
                next_attempt_at=ex.next_attempt_at,
                paused_from=ex.paused_from,
            )
        )
    return out


def _execution_query(ctx: AuthContext):
    return (
        select(
            WorkflowExecution,
            Workflow.name,
            WorkflowVersion.version,
            DomainEvent.event_type,
            Employee.first_name,
            Employee.last_name,
        )
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .join(WorkflowVersion, WorkflowVersion.id == WorkflowExecution.version_id)
        .join(DomainEvent, DomainEvent.id == WorkflowExecution.event_id)
        .outerjoin(Employee, Employee.id == WorkflowExecution.employee_id)
        .where(WorkflowExecution.tenant_id == ctx.tenant_id)
    )


def list_executions(
    db: Session, ctx: AuthContext, *, workflow_id: uuid.UUID | None, status: str | None, page: int, page_size: int
) -> Page[ExecutionOut]:
    _require(ctx)
    stmt = _execution_query(ctx)
    if workflow_id:
        stmt = stmt.where(WorkflowExecution.workflow_id == workflow_id)
    if status:
        stmt = stmt.where(WorkflowExecution.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.with_only_columns(WorkflowExecution.id).subquery())) or 0
    items = _execution_rows(
        db, stmt.order_by(WorkflowExecution.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return Page.build(items, total, page, page_size)


def get_execution(db: Session, ctx: AuthContext, execution_id: uuid.UUID) -> ExecutionDetail:
    _require(ctx)
    rows = _execution_rows(db, _execution_query(ctx).where(WorkflowExecution.id == execution_id))
    if not rows:
        raise NotFoundError("Run not found")
    ex = db.get_one(WorkflowExecution, execution_id)
    steps = db.scalars(
        select(WorkflowExecutionStep)
        .where(WorkflowExecutionStep.execution_id == execution_id)
        .order_by(WorkflowExecutionStep.step_index)
    )
    version = db.get_one(WorkflowVersion, ex.version_id)
    return ExecutionDetail(
        **rows[0].model_dump(),
        steps=[
            StepOut(
                step_index=s.step_index,
                step_type=s.step_type,
                status=s.status,
                summary=s.summary,
                finished_at=s.finished_at,
            )
            for s in steps
        ],
        definition=version.definition,
    )


def retry(db: Session, ctx: AuthContext, execution_id: uuid.UUID) -> ExecutionDetail:
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    ex = db.scalar(
        select(WorkflowExecution)
        .where(WorkflowExecution.id == execution_id, WorkflowExecution.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if ex is None:
        raise NotFoundError("Run not found")
    if ex.status != "failed":
        raise ConflictError("Only failed runs can be retried", code="not_failed")
    # Completed steps are not repeated: the run continues from the step that failed.
    ex.status, ex.attempts, ex.error_summary, ex.next_attempt_at, ex.finished_at = "queued", 0, None, None, None
    audit_service.record(
        db, ctx=ctx, action="workflow.run_retried", resource_type="workflow_execution", resource_id=ex.id
    )
    db.commit()
    return get_execution(db, ctx, ex.id)


PAUSABLE = ("queued", "waiting_until", "waiting_approval")
CANCELLABLE = ("queued", "waiting_until", "waiting_approval", "paused", "failed")


def control_run(db: Session, ctx: AuthContext, execution_id: uuid.UUID, action: str) -> ExecutionDetail:
    """Pause, resume or cancel one run (Phase 11). A run being executed by the worker right now
    ("running") cannot be paused; a paused run is never claimed, its approvals cannot be decided
    and do not expire. Cancelling closes the run's pending approvals. Completed effects are not
    undone — the audit trail says who stopped what."""
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    ex = db.scalar(
        select(WorkflowExecution)
        .where(WorkflowExecution.id == execution_id, WorkflowExecution.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if ex is None:
        raise NotFoundError("Run not found")
    now = _now()
    if action == "pause":
        if ex.status not in PAUSABLE:
            raise ConflictError(f"A {ex.status.replace('_', ' ')} run cannot be paused", code="invalid_transition")
        ex.paused_from, ex.status = ex.status, "paused"
    elif action == "resume":
        if ex.status != "paused":
            raise ConflictError("Only a paused run can be resumed", code="invalid_transition")
        ex.status, ex.paused_from = ex.paused_from or "queued", None
        # Approvals that fell due while paused get a fresh day rather than expiring at once.
        db.execute(
            update(WorkflowApproval)
            .where(
                WorkflowApproval.execution_id == ex.id,
                WorkflowApproval.status == "pending",
                WorkflowApproval.due_at < now + timedelta(days=1),
            )
            .values(due_at=now + timedelta(days=1))
        )
    elif action == "cancel":
        if ex.status not in CANCELLABLE:
            raise ConflictError(f"A {ex.status.replace('_', ' ')} run cannot be cancelled", code="invalid_transition")
        ex.status, ex.finished_at, ex.next_attempt_at, ex.paused_from = "cancelled", now, None, None
        ex.error_summary = f"Cancelled by {ctx.email}"
        db.execute(
            update(WorkflowApproval)
            .where(WorkflowApproval.execution_id == ex.id, WorkflowApproval.status == "pending")
            .values(status="cancelled", decided_at=now)
        )
    else:
        raise NotFoundError("Unknown action")
    audit_service.record(
        db,
        ctx=ctx,
        action=f"workflow.run_{action}d" if action != "cancel" else "workflow.run_cancelled",
        resource_type="workflow_execution",
        resource_id=ex.id,
    )
    db.commit()
    return get_execution(db, ctx, ex.id)


# --- Engine -----------------------------------------------------------------------------


def _matches(conditions: list[dict], payload: dict[str, Any], trigger_key: str, match: str = "all") -> bool:
    if match == "any":
        return any(_matches([c], payload, trigger_key) for c in conditions)
    trigger = TRIGGERS[trigger_key]
    for c in conditions:
        f = trigger.field(c["field"])
        if f is None:
            return False
        actual: Any = payload.get(c["field"])
        op: str = c["op"]
        value: Any = c.get("value")
        if op == "present":
            ok = actual not in (None, "")
        elif op == "absent":
            ok = actual in (None, "")
        elif actual in (None, ""):
            ok = False
        elif op == "eq":
            ok = str(actual) == str(value) if f.type != "number" else float(actual) == float(value)
        elif op == "ne":
            ok = str(actual) != str(value) if f.type != "number" else float(actual) != float(value)
        elif op == "in":
            ok = str(actual) in {str(v) for v in value or []}
        elif op == "gt":
            ok = float(actual) > float(value)
        elif op == "lt":
            ok = float(actual) < float(value)
        elif op == "before":
            ok = str(actual)[:10] < str(value)
        elif op == "after":
            ok = str(actual)[:10] > str(value)
        elif op == "contains":
            ok = str(value).lower() in str(actual).lower()
        else:
            ok = False
        if not ok:
            return False
    return True


def dispatch_events(db: Session, *, limit: int = 200) -> int:
    """Turn pending events into executions. Returns executions created."""
    events = db.scalars(
        select(DomainEvent)
        .where(DomainEvent.status == "pending")
        .order_by(DomainEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    created = 0
    for ev in events:
        if entitlements.allowed(db, ev.tenant_id, WORKFLOWS):
            stmt = (
                select(Workflow, WorkflowVersion)
                .join(WorkflowVersion, WorkflowVersion.id == Workflow.current_version_id)
                .where(
                    Workflow.tenant_id == ev.tenant_id, Workflow.trigger == ev.event_type, Workflow.status == "active"
                )
            )
            if ev.target_workflow_id:
                stmt = stmt.where(Workflow.id == ev.target_workflow_id)
            for w, v in db.execute(stmt).all():
                if not _matches(v.definition.get("conditions", []), ev.payload, ev.event_type):
                    continue
                inserted = db.scalar(
                    pg_insert(WorkflowExecution)
                    .values(
                        id=uuid.uuid4(),
                        tenant_id=ev.tenant_id,
                        workflow_id=w.id,
                        version_id=v.id,
                        event_id=ev.id,
                        employee_id=ev.employee_id,
                        depth=ev.depth,
                        status="queued",
                    )
                    .on_conflict_do_nothing(index_elements=["workflow_id", "event_id"])
                    .returning(WorkflowExecution.id)
                )
                created += 1 if inserted else 0
            integration_service.enqueue_for_event(db, ev)
        ev.status, ev.processed_at = "processed", _now()
    db.commit()
    return created


def _users_for(db: Session, tenant_id: uuid.UUID, party: dict, employee_id: uuid.UUID | None) -> list[uuid.UUID]:
    kind = party["kind"]
    if kind == "employee":
        uid = approval_service.user_for_employee(db, tenant_id, employee_id) if employee_id else None
        return [uid] if uid else []
    if kind == "manager":
        uid = approval_service.manager_user(db, tenant_id, employee_id) if employee_id else None
        return [uid] if uid else []
    if kind == "role":
        return list(
            db.scalars(
                select(TenantMembership.user_id)
                .where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.role_id == party.get("role_id"),
                    TenantMembership.status == MembershipStatus.ACTIVE,
                )
                .limit(50)
            )
        )
    uid = party.get("user_id")
    member = db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == (uuid.UUID(uid) if uid else None),
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )
    return [member] if member else []


def _render(text: str | None, emp: Employee | None) -> str | None:
    if text is None:
        return None
    return text.replace("{employee}", emp.full_name if emp else "the employee")


def _record(db: Session, ex: WorkflowExecution, index: int, step_type: str, status: str, summary: str) -> None:
    db.execute(
        pg_insert(WorkflowExecutionStep)
        .values(
            tenant_id=ex.tenant_id,
            execution_id=ex.id,
            step_index=index,
            step_type=step_type,
            status=status,
            summary=summary[:300],
        )
        .on_conflict_do_update(
            index_elements=["execution_id", "step_index"],
            set_={"status": status, "summary": summary[:300], "finished_at": func.now()},
        )
    )


def _run_step(db: Session, ex: WorkflowExecution, w: Workflow, index: int, step: dict, payload: dict) -> str:
    """Perform one step. Returns "next", "wait", "approval" or "jump:<step>". Idempotent per (run,
    step) except for external calls (webhooks carry a delivery ID so receivers can de-duplicate)."""
    tenant_id = ex.tenant_id
    emp = db.get(Employee, ex.employee_id) if ex.employee_id else None
    key = f"wf:{ex.id}:{index}"
    t = step["type"]
    if t in ("notify", "email"):
        users = _users_for(db, tenant_id, step["recipient"], ex.employee_id)
        if not users:
            _record(db, ex, index, t, "skipped", "Nobody to notify (no matching active user)")
            return "next"
        notification_service.notify(
            db,
            tenant_id=tenant_id,
            user_ids=users,
            type="workflow.notification",
            title=_render(step["title"], emp) or "",
            body=_render(step.get("body"), emp),
            resource_type="workflow",
            resource_id=w.id,
            dedupe_key=key,
            force_email=t == "email",
        )
        _record(db, ex, index, t, "succeeded", f"Sent to {len(users)} people")
        return "next"
    if t == "create_task":
        if emp is None:
            raise StepError("The event is not about an employee")
        records: list[tuple[Any, Any, str]] = (
            [(OnboardingRecord, OnboardingTask, "onboarding"), (OffboardingRecord, OffboardingTask, "offboarding")]
            if not w.trigger.startswith("offboarding")
            else [(OffboardingRecord, OffboardingTask, "offboarding"), (OnboardingRecord, OnboardingTask, "onboarding")]
        )
        for R, T, name in records:
            rec = db.scalar(select(R).where(R.tenant_id == tenant_id, R.employee_id == emp.id, R.status.in_(OPEN)))
            if rec is None:
                continue
            users = _users_for(db, tenant_id, step["assignee"], ex.employee_id)
            due = company_today(db, tenant_id) + timedelta(days=step.get("due_in_days", 3))
            position = (db.scalar(select(func.max(T.position)).where(T.record_id == rec.id)) or 0) + 1
            db.execute(
                pg_insert(T)
                .values(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    record_id=rec.id,
                    title=(_render(step["title"], emp) or "")[:200],
                    description=_render(step.get("description"), emp),
                    assignee_user_id=users[0] if users else None,
                    due_date=due,
                    position=position,
                    employee_visible=bool(step.get("employee_visible")),
                    category="other",
                    source_key=key,
                )
                .on_conflict_do_nothing(
                    index_elements=["record_id", "source_key"], index_where=T.source_key.is_not(None)
                )
            )
            _record(db, ex, index, t, "succeeded", f"Task added to the {name} checklist")
            return "next"
        raise StepError("The employee has no open onboarding or offboarding checklist")
    if t == "approval":
        subject_user = approval_service.user_for_employee(db, tenant_id, ex.employee_id) if ex.employee_id else None
        parties = [step["approver"], *step.get("additional_approvers", [])]
        for n, approver in enumerate(parties):
            users = _users_for(db, tenant_id, approver, ex.employee_id)
            if not users:
                raise StepError("No eligible approver (e.g. the employee has no manager with an account)")
            _open_approval(db, ex, index, step, emp, approver, users, n, subject_user, days=step.get("timeout_days", 7))
        many = len(parties) > 1
        _record(
            db,
            ex,
            index,
            t,
            "waiting",
            f"Waiting for {len(parties)} parallel decisions" if many else "Waiting for a decision",
        )
        return "approval"
    if t == "wait":
        ex.next_attempt_at = _now() + timedelta(days=step["days"])
        _record(db, ex, index, t, "succeeded", f"Waiting {step['days']} days")
        return "wait"
    if t == "audit":
        audit_service.record(
            db,
            action="workflow.note",
            resource_type="workflow",
            resource_id=w.id,
            tenant_id=tenant_id,
            metadata={"note": step["note"], "execution_id": str(ex.id)},
        )
        _record(db, ex, index, t, "succeeded", "Audit entry recorded")
        return "next"
    if t == "start_workflow":
        if ex.depth + 1 > get_settings().workflow_max_depth:
            raise StepError("Chain limit reached: too many workflows started each other")
        target = db.scalar(
            select(Workflow).where(Workflow.id == uuid.UUID(step["workflow_id"]), Workflow.tenant_id == tenant_id)
        )
        if target is None or target.status != "active" or target.trigger != "workflow.started":
            raise StepError("The workflow to start is not active")
        db.execute(
            pg_insert(DomainEvent)
            .values(
                tenant_id=tenant_id,
                event_type="workflow.started",
                subject_type="workflow_execution",
                subject_id=str(ex.id),
                employee_id=ex.employee_id,
                payload={k: payload.get(k) for k in ("department_id", "location_id", "employment_type")},
                dedupe_key=key,
                target_workflow_id=target.id,
                depth=ex.depth + 1,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "dedupe_key"], index_where=DomainEvent.dedupe_key.is_not(None)
            )
        )
        _record(db, ex, index, t, "succeeded", f"Started “{target.name}”")
        return "next"
    if t == "branch":
        if _matches(step["conditions"], payload, w.trigger, step.get("match", "all")):
            _record(db, ex, index, t, "succeeded", "Conditions met; continuing")
            return "next"
        else_step = int(step["else_step"])
        _record(db, ex, index, t, "succeeded", "Conditions not met; skipping ahead")
        return f"jump:{else_step}"
    if t == "goto":
        _record(db, ex, index, t, "succeeded", "Skipping ahead")
        return f"jump:{int(step['step'])}"
    if t == "webhook":
        return _send_webhook(db, ex, w, index, step, payload)
    if t == "sms":
        return _send_sms(db, ex, index, step, emp)
    raise StepError(f"Unknown step type {t}")


class WebhookRetry(Exception):
    """A temporary webhook failure: the run retries the step with backoff."""


def webhook_signature(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def _unsafe(exc: BaseException) -> safe_http.UnsafeDestination | None:
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, safe_http.UnsafeDestination):
            return seen
        seen = seen.__cause__ or seen.__context__
    return None


def _open_approval(
    db: Session,
    ex: WorkflowExecution,
    index: int,
    step: dict,
    emp: Employee | None,
    approver: dict,
    users: list[uuid.UUID],
    approver_index: int,
    subject_user: uuid.UUID | None,
    *,
    days: int,
    escalated_from: uuid.UUID | None = None,
) -> None:
    db.execute(
        pg_insert(WorkflowApproval)
        .values(
            id=uuid.uuid4(),
            tenant_id=ex.tenant_id,
            execution_id=ex.id,
            step_index=index,
            approver_index=approver_index,
            escalated_from_id=escalated_from,
            title=(_render(step["title"], emp) or "")[:200],
            instructions=step.get("instructions"),
            employee_id=ex.employee_id,
            approver_kind=approver["kind"],
            approver_user_id=users[0] if approver["kind"] in ("manager", "user") else None,
            approver_role_id=approver.get("role_id") if approver["kind"] == "role" else None,
            due_at=_now() + timedelta(days=days),
        )
        .on_conflict_do_nothing(index_elements=["execution_id", "step_index", "approver_index"])
    )
    notification_service.notify(
        db,
        tenant_id=ex.tenant_id,
        user_ids=[u for u in users if u != subject_user],
        type="workflow.approval_requested",
        title="A workflow approval was escalated to you"
        if escalated_from
        else "A workflow is waiting for your approval",
        resource_type="workflow_execution",
        resource_id=ex.id,
        link="/approvals?tab=workflow",
        dedupe_key=f"wf:{ex.id}:{index}:{approver_index}",
    )


def _send_webhook(db: Session, ex: WorkflowExecution, w: Workflow, index: int, step: dict, payload: dict) -> str:
    """POST a minimal event (IDs only) signed with the workflow's secret. 2xx = delivered; 408/429/5xx
    and network errors are retried; other answers, redirects and unsafe addresses fail the step."""
    secret = secret_store.decrypt(w.webhook_secret_encrypted) if w.webhook_secret_encrypted else None
    if not secret:
        raise StepError("The workflow has no webhook signing secret")
    try:
        safe_http.check_url(step["url"])
    except safe_http.UnsafeDestination as exc:
        raise StepError(f"Webhook address refused: {exc.reason}") from None
    delivery = f"wf:{ex.id}:{index}"
    event = {
        "delivery_id": delivery,
        "event": w.trigger,
        "workflow": {"id": str(w.id), "name": w.name},
        "execution_id": str(ex.id),
        "employee_id": str(ex.employee_id) if ex.employee_id else None,
        "data": {k: payload.get(k) for k in ("department_id", "location_id", "employment_type") if k in payload},
        "sent_at": _now().isoformat(),
    }
    body = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "ConnectHiveCRM-Webhooks/1",
        "X-CHCRM-Delivery": delivery,
        "X-CHCRM-Timestamp": timestamp,
        "X-CHCRM-Signature": f"v1={webhook_signature(secret, timestamp, body)}",
    }
    try:
        with safe_http.client(timeout=10) as c:
            r = c.post(step["url"], content=body, headers=headers)
    except httpx.HTTPError as exc:
        unsafe = _unsafe(exc)
        if unsafe is not None and "resolved" not in unsafe.reason:
            raise StepError(f"Webhook address refused: {unsafe.reason}") from None
        raise WebhookRetry("network error") from None
    if 200 <= r.status_code < 300:
        _record(db, ex, index, "webhook", "succeeded", f"Delivered (HTTP {r.status_code})")
        return "next"
    if 300 <= r.status_code < 400:
        raise StepError(f"The endpoint redirected (HTTP {r.status_code}); redirects are not followed")
    if r.status_code in (408, 429) or r.status_code >= 500:
        raise WebhookRetry(f"HTTP {r.status_code}")
    raise StepError(f"The endpoint refused the event (HTTP {r.status_code})")


def _send_sms(db: Session, ex: WorkflowExecution, index: int, step: dict, emp: Employee | None) -> str:
    sender = get_sms_sender()
    if sender is None:
        raise StepError("No SMS provider is configured for this installation")
    users = _users_for(db, ex.tenant_id, step["recipient"], ex.employee_id)
    phones = (
        list(
            db.scalars(
                select(User.phone_e164).where(
                    User.id.in_(users), User.phone_verified_at.is_not(None), User.phone_e164.is_not(None)
                )
            )
        )
        if users
        else []
    )
    if not phones:
        _record(db, ex, index, "sms", "skipped", "Nobody with a verified mobile number")
        return "next"
    text = (_render(step["text"], emp) or "")[:160]
    accepted = sum(1 for phone in phones if sender.send(SmsMessage(to=str(phone), text=text)).status == "accepted")
    status = "succeeded" if accepted else "failed"
    summary = f"Accepted by the SMS provider for {accepted} of {len(phones)} numbers (not proof of delivery)"
    if not accepted:
        raise StepError(summary)
    _record(db, ex, index, "sms", status, summary)
    return "next"


def _fail(db: Session, ex: WorkflowExecution, message: str) -> None:
    ex.status, ex.error_summary, ex.finished_at, ex.next_attempt_at = "failed", message[:500], _now(), None
    w = db.get_one(Workflow, ex.workflow_id)
    notification_service.notify(
        db,
        tenant_id=ex.tenant_id,
        user_ids=[w.updated_by, w.created_by],
        type="workflow.failed",
        title=f"A run of the workflow “{w.name}” failed",
        resource_type="workflow_execution",
        resource_id=ex.id,
        link=f"/workflows/{w.id}?tab=runs",
        dedupe_key=f"wf-failed:{ex.id}:{ex.attempts}",
    )
    audit_service.record(
        db,
        action="workflow.run_failed",
        resource_type="workflow_execution",
        resource_id=ex.id,
        tenant_id=ex.tenant_id,
        metadata={"workflow_id": str(w.id), "error": message[:200]},
    )


def _claim(db: Session) -> WorkflowExecution | None:
    now = _now()
    running = (
        select(WorkflowExecution.tenant_id)
        .where(WorkflowExecution.status == "running")
        .group_by(WorkflowExecution.tenant_id)
        .having(func.count() >= get_settings().workflow_max_running_per_tenant)
    )
    return db.scalar(
        select(WorkflowExecution)
        .where(
            or_(
                (WorkflowExecution.status == "queued")
                & (WorkflowExecution.next_attempt_at.is_(None) | (WorkflowExecution.next_attempt_at <= now)),
                (WorkflowExecution.status == "waiting_until") & (WorkflowExecution.next_attempt_at <= now),
            ),
            WorkflowExecution.tenant_id.not_in(running),
        )
        .order_by(WorkflowExecution.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def run_executions(db: Session, *, limit: int = 50) -> int:
    done = 0
    for _ in range(limit):
        ex = _claim(db)
        if ex is None:
            break
        ex.status = "running"
        ex.started_at = ex.started_at or _now()
        db.commit()
        # The run touches one company only: narrow row-level security to it.
        with rls.tenant_scope(db, ex.tenant_id):
            _execute(db, ex.id)
        done += 1
    return done


def _execute(db: Session, execution_id: uuid.UUID) -> None:
    settings = get_settings()
    deadline = time.monotonic() + PASS_SECONDS
    ex = db.get_one(WorkflowExecution, execution_id)
    w = db.get_one(Workflow, ex.workflow_id)
    version = db.get_one(WorkflowVersion, ex.version_id)
    event = db.get_one(DomainEvent, ex.event_id)
    steps = version.definition.get("steps", [])
    if not entitlements.allowed(db, ex.tenant_id, WORKFLOWS):
        _fail(db, ex, "Workflow automation is not in the company's plan")
        db.commit()
        return
    while ex.current_step < len(steps):
        if time.monotonic() > deadline:
            _fail(db, ex, "The run took too long and was stopped")
            db.commit()
            return
        index = ex.current_step
        try:
            outcome = _run_step(db, ex, w, index, steps[index], event.payload)
        except StepError as exc:
            db.rollback()
            ex = db.get_one(WorkflowExecution, execution_id)
            _record(db, ex, index, steps[index]["type"], "failed", str(exc))
            _fail(db, ex, str(exc))
            db.commit()
            return
        except Exception:  # noqa: BLE001 - transient: retried with backoff, then marked failed
            db.rollback()
            ex = db.get_one(WorkflowExecution, execution_id)
            ex.attempts += 1
            if ex.attempts >= settings.workflow_max_attempts:
                _fail(db, ex, "The step kept failing after several attempts")
            else:
                ex.status = "queued"
                ex.next_attempt_at = _now() + timedelta(minutes=min(60, 2 ** (ex.attempts - 1)))
                ex.error_summary = "A temporary error occurred; will retry"
            db.commit()
            return
        ex.current_step = index + 1
        if outcome.startswith("jump:"):
            target = int(outcome.split(":", 1)[1])
            if not index < target <= len(steps):  # forward only; a published definition guarantees it
                _fail(db, ex, "Invalid jump in the workflow definition")
                db.commit()
                return
            for skipped in range(index + 1, target):
                _record(db, ex, skipped, steps[skipped]["type"], "skipped", "Skipped by an “if / otherwise” step")
            ex.current_step = target
            db.commit()
            continue
        if outcome == "approval":
            ex.current_step = index  # resumes after the decision
            ex.status = "waiting_approval"
            db.commit()
            return
        if outcome == "wait":
            ex.status = "waiting_until"
            db.commit()
            return
        db.commit()
    ex.status, ex.finished_at, ex.error_summary, ex.next_attempt_at = "succeeded", _now(), None, None
    db.commit()


# --- Approvals --------------------------------------------------------------------------


def _can_decide(
    ctx: AuthContext, a: WorkflowApproval, role_id: int | None, delegators: frozenset[uuid.UUID] = frozenset()
) -> bool:
    if a.status != "pending" or (a.employee_id is not None and a.employee_id == ctx.employee_id):
        return False
    if a.approver_kind == "role":
        return role_id is not None and role_id == a.approver_role_id
    return a.approver_user_id == ctx.user_id or a.approver_user_id in delegators


def _delegators(db: Session, ctx: AuthContext) -> frozenset[uuid.UUID]:
    """Users whose personal workflow approvals the caller may decide today (Phase 14). Role
    approvals are never delegated: a delegate cannot gain a role's reach."""
    today = company_today(db, ctx.tenant_id)
    return frozenset(
        db.scalars(
            select(ApprovalDelegation.delegator_user_id).where(
                ApprovalDelegation.tenant_id == ctx.tenant_id,
                ApprovalDelegation.delegate_user_id == ctx.user_id,
                ApprovalDelegation.revoked_at.is_(None),
                ApprovalDelegation.starts_on <= today,
                ApprovalDelegation.ends_on >= today,
            )
        )
    )


def _active_delegates(db: Session, tenant_id: uuid.UUID, delegator_user_id: uuid.UUID) -> list[uuid.UUID]:
    today = company_today(db, tenant_id)
    return list(
        db.scalars(
            select(ApprovalDelegation.delegate_user_id).where(
                ApprovalDelegation.tenant_id == tenant_id,
                ApprovalDelegation.delegator_user_id == delegator_user_id,
                ApprovalDelegation.revoked_at.is_(None),
                ApprovalDelegation.starts_on <= today,
                ApprovalDelegation.ends_on >= today,
            )
        )
    )


def delegate_candidates(db: Session, ctx: AuthContext, q: str) -> list[dict]:
    """Active colleagues to delegate to: name only, at most 20, needs 2+ characters (no browsing
    the whole company), so every user can pick a delegate without ``users:read``."""
    term = q.strip().replace("%", "").replace("_", "")
    if len(term) < 2:
        return []
    rows = db.execute(
        select(User.id, User.full_name)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
            User.id != ctx.user_id,
            User.full_name.ilike(f"%{term}%"),
        )
        .order_by(User.full_name)
        .limit(20)
    ).all()
    return [{"user_id": uid, "name": name} for uid, name in rows]


def _delegation_out(db: Session, d: ApprovalDelegation) -> dict:
    names: dict[uuid.UUID, str] = dict(
        db.execute(select(User.id, User.full_name).where(User.id.in_([d.delegator_user_id, d.delegate_user_id])))
        .tuples()
        .all()
    )
    return {
        "id": d.id,
        "delegator_user_id": d.delegator_user_id,
        "delegator": names.get(d.delegator_user_id),
        "delegate_user_id": d.delegate_user_id,
        "delegate": names.get(d.delegate_user_id),
        "starts_on": d.starts_on,
        "ends_on": d.ends_on,
        "reason": d.reason,
        "revoked_at": d.revoked_at,
    }


def list_delegations(db: Session, ctx: AuthContext) -> list[dict]:
    rows = db.scalars(
        select(ApprovalDelegation)
        .where(
            ApprovalDelegation.tenant_id == ctx.tenant_id,
            or_(
                ApprovalDelegation.delegator_user_id == ctx.user_id, ApprovalDelegation.delegate_user_id == ctx.user_id
            ),
        )
        .order_by(ApprovalDelegation.starts_on.desc())
        .limit(100)
    ).all()
    return [_delegation_out(db, d) for d in rows]


def create_delegation(db: Session, ctx: AuthContext, data: dict) -> dict:
    """Hand one's own personal workflow approvals to an active colleague for a period."""
    if data["delegate_user_id"] == ctx.user_id:
        raise ValidationFailedError("Choose someone else")
    if data["ends_on"] < data["starts_on"]:
        raise ValidationFailedError("The period ends before it starts")
    if (data["ends_on"] - data["starts_on"]).days > 92:
        raise ValidationFailedError("A delegation lasts at most 92 days")
    member = db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.user_id == data["delegate_user_id"],
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if member is None:
        raise ValidationFailedError("Choose an active user of the company", details=[{"field": "delegate_user_id"}])
    d = ApprovalDelegation(
        tenant_id=ctx.tenant_id,
        delegator_user_id=ctx.user_id,
        delegate_user_id=data["delegate_user_id"],
        starts_on=data["starts_on"],
        ends_on=data["ends_on"],
        reason=data.get("reason"),
    )
    db.add(d)
    db.flush()
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[d.delegate_user_id],
        type="workflow.delegation",
        title="You will decide workflow approvals on behalf of a colleague",
        resource_type="approval_delegation",
        resource_id=d.id,
        link="/workflow-approvals",
        dedupe_key=f"deleg:{d.id}",
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="workflow.delegation_created",
        resource_type="approval_delegation",
        resource_id=d.id,
        metadata={"delegate": str(d.delegate_user_id), "from": d.starts_on.isoformat(), "to": d.ends_on.isoformat()},
    )
    db.commit()
    return _delegation_out(db, d)


def revoke_delegation(db: Session, ctx: AuthContext, delegation_id: uuid.UUID) -> dict:
    d = db.scalar(
        select(ApprovalDelegation)
        .where(
            ApprovalDelegation.id == delegation_id,
            ApprovalDelegation.tenant_id == ctx.tenant_id,
            ApprovalDelegation.delegator_user_id == ctx.user_id,
        )
        .with_for_update()
    )
    if d is None:
        raise NotFoundError("Delegation not found")
    d.revoked_at = d.revoked_at or _now()
    audit_service.record(
        db, ctx=ctx, action="workflow.delegation_revoked", resource_type="approval_delegation", resource_id=d.id
    )
    db.commit()
    return _delegation_out(db, d)


def send_approval_reminders(db: Session, *, hours_before: int = 24) -> int:
    """Remind approvers once about pending workflow approvals due within ``hours_before`` (worker)."""
    now = _now()
    rows = db.scalars(
        select(WorkflowApproval)
        .join(WorkflowExecution, WorkflowExecution.id == WorkflowApproval.execution_id)
        .where(
            WorkflowApproval.status == "pending",
            WorkflowApproval.reminded_at.is_(None),
            WorkflowApproval.due_at.is_not(None),
            WorkflowApproval.due_at <= now + timedelta(hours=hours_before),
            WorkflowApproval.due_at > now,
            WorkflowExecution.status == "waiting_approval",
        )
        .limit(500)
        .with_for_update(of=WorkflowApproval, skip_locked=True)
    ).all()
    for a in rows:
        party = (
            {"kind": "role", "role_id": a.approver_role_id}
            if a.approver_kind == "role"
            else {"kind": "user", "user_id": str(a.approver_user_id) if a.approver_user_id else None}
        )
        users = list(_users_for(db, a.tenant_id, party, a.employee_id))
        if a.approver_kind != "role" and a.approver_user_id is not None:
            # Whoever decides on the approver's behalf today is reminded too (Phase 14 delegation).
            users += _active_delegates(db, a.tenant_id, a.approver_user_id)
        notification_service.notify(
            db,
            tenant_id=a.tenant_id,
            user_ids=users,
            type="workflow.approval_reminder",
            title="A workflow approval is due within a day",
            resource_type="workflow_approval",
            resource_id=a.id,
            link="/workflow-approvals",
            dedupe_key=f"wf-remind:{a.id}",
        )
        a.reminded_at = now
    db.commit()
    return len(rows)


def sla_report(db: Session, ctx: AuthContext, days: int = 90) -> list[dict]:
    """Per workflow: approvals decided, average hours to decide, share decided before the due time,
    pending and overdue now (``workflows:manage``)."""
    _require(ctx)
    since = _now() - timedelta(days=max(1, min(days, 366)))
    now = _now()
    hours = func.extract("epoch", WorkflowApproval.decided_at - WorkflowApproval.created_at) / 3600.0
    decided = WorkflowApproval.status.in_(("approved", "rejected"))
    rows = db.execute(
        select(
            Workflow.id,
            Workflow.name,
            func.count().filter(decided),
            func.avg(hours).filter(decided),
            func.count().filter(decided, WorkflowApproval.decided_at <= WorkflowApproval.due_at),
            func.count().filter(WorkflowApproval.status == "pending"),
            func.count().filter(WorkflowApproval.status == "pending", WorkflowApproval.due_at < now),
            func.count().filter(WorkflowApproval.status.in_(("escalated", "expired"))),
            func.count().filter(WorkflowApproval.decided_on_behalf_of.is_not(None)),
        )
        .select_from(WorkflowApproval)
        .join(WorkflowExecution, WorkflowExecution.id == WorkflowApproval.execution_id)
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .where(WorkflowApproval.tenant_id == ctx.tenant_id, WorkflowApproval.created_at >= since)
        .group_by(Workflow.id, Workflow.name)
        .order_by(Workflow.name)
    ).all()
    return [
        {
            "workflow_id": wid,
            "workflow": name,
            "decided": n,
            "avg_hours_to_decide": round(float(avg), 1) if avg is not None else None,
            "within_sla_pct": round(100 * on_time / n, 1) if n else None,
            "pending": pending,
            "overdue": overdue,
            "escalated_or_expired": esc,
            "decided_by_delegate": by_delegate,
        }
        for wid, name, n, avg, on_time, pending, overdue, esc, by_delegate in rows
    ]


def _my_role(db: Session, ctx: AuthContext) -> int | None:
    return db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))


def my_approvals(
    db: Session, ctx: AuthContext, *, include_decided: bool = False, approval_id: uuid.UUID | None = None
) -> list[ApprovalOut]:
    role_id = _my_role(db, ctx)
    delegators = _delegators(db, ctx)
    conditions = [
        *([WorkflowApproval.id == approval_id] if approval_id is not None else []),
        WorkflowApproval.tenant_id == ctx.tenant_id,
        or_(
            WorkflowApproval.approver_user_id == ctx.user_id,
            WorkflowApproval.approver_role_id == role_id,
            and_(WorkflowApproval.approver_user_id.in_(delegators), WorkflowApproval.status == "pending")
            if delegators
            else false(),
            # What the caller decided (e.g. as a delegate) stays in their history.
            WorkflowApproval.decided_by == ctx.user_id,
        ),
    ]
    if not include_decided:
        conditions.append(WorkflowApproval.status == "pending")
    decider = User.__table__.alias("decider")
    rows = db.execute(
        select(
            WorkflowApproval,
            Workflow.name,
            Employee.first_name,
            Employee.last_name,
            decider.c.full_name,
            WorkflowExecution.status,
        )
        .join(WorkflowExecution, WorkflowExecution.id == WorkflowApproval.execution_id)
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .outerjoin(Employee, Employee.id == WorkflowApproval.employee_id)
        .outerjoin(decider, decider.c.id == WorkflowApproval.decided_by)
        .where(*conditions)
        .order_by(WorkflowApproval.created_at.desc())
        .limit(200)
    ).all()
    return [
        ApprovalOut(
            id=a.id,
            execution_id=a.execution_id,
            workflow_name=wname,
            title=a.title,
            instructions=a.instructions,
            employee=f"{first} {last}" if first else None,
            status=a.status,
            due_at=a.due_at,
            created_at=a.created_at,
            decided_by=dname,
            decided_at=a.decided_at,
            comment=a.comment,
            can_decide=_can_decide(ctx, a, role_id, delegators) and estatus != "paused",
            on_behalf_of=str(a.approver_user_id) if a.approver_user_id in delegators else None,
            escalated=a.escalated_from_id is not None,
        )
        for a, wname, first, last, dname, estatus in rows
    ]


def decide(db: Session, ctx: AuthContext, approval_id: uuid.UUID, data: DecisionIn) -> ApprovalOut:
    a = db.scalar(
        select(WorkflowApproval)
        .where(WorkflowApproval.id == approval_id, WorkflowApproval.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if a is None:
        raise NotFoundError("Approval not found")
    role_id = _my_role(db, ctx)
    if a.employee_id is not None and a.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot approve a request about yourself", code="self_approval")
    if a.status != "pending":
        raise ConflictError("This approval has already been decided", code="already_decided")
    delegators = _delegators(db, ctx)
    if not _can_decide(ctx, a, role_id, delegators):
        raise NotFoundError("Approval not found")
    if not data.approve and not (data.comment and data.comment.strip()):
        raise ValidationFailedError("Give a reason for the rejection")
    ex = db.scalar(select(WorkflowExecution).where(WorkflowExecution.id == a.execution_id).with_for_update())
    assert ex is not None
    if ex.status == "paused":
        raise ConflictError("The run is paused; it can be decided after it is resumed", code="run_paused")
    a.status, a.decided_by, a.decided_at, a.comment = (
        ("approved" if data.approve else "rejected"),
        ctx.user_id,
        _now(),
        data.comment,
    )
    if a.approver_kind != "role" and a.approver_user_id != ctx.user_id:
        a.decided_on_behalf_of = a.approver_user_id
    if ex.status == "waiting_approval" and ex.current_step == a.step_index:
        _settle(db, ex, a, ctx.email)
    audit_service.record(
        db,
        ctx=ctx,
        action="workflow.approval_" + ("approved" if data.approve else "rejected"),
        resource_type="workflow_approval",
        resource_id=a.id,
        metadata={
            "execution_id": str(a.execution_id),
            "on_behalf_of": str(a.decided_on_behalf_of) if a.decided_on_behalf_of else None,
        },
    )
    db.commit()
    # Looked up by id: the newest-200 list missed older approvals and the decision answered 500.
    return my_approvals(db, ctx, include_decided=True, approval_id=a.id)[0]


def _step_def(db: Session, ex: WorkflowExecution, index: int) -> dict:
    version = db.get_one(WorkflowVersion, ex.version_id)
    steps = version.definition.get("steps", [])
    return steps[index] if index < len(steps) else {}


def _settle(db: Session, ex: WorkflowExecution, a: WorkflowApproval, actor: str) -> None:
    """After a decision on step ``a.step_index``: continue, stop or keep waiting.

    ``all``: any rejection stops the run; it continues once no approval of the step is pending
    (escalated approvals are replaced by their escalation). ``any``: the first decision settles
    the step. Approvals left open are closed as "cancelled"."""
    mode = _step_def(db, ex, a.step_index).get("mode", "all")
    db.flush()  # the decision just made must not count as pending
    pending = db.scalar(
        select(func.count()).where(
            WorkflowApproval.execution_id == ex.id,
            WorkflowApproval.step_index == a.step_index,
            WorkflowApproval.status == "pending",
        )
    )
    if a.status == "approved" and mode == "all" and pending:
        _record(db, ex, a.step_index, "approval", "waiting", f"Approved by {actor}; {pending} decision(s) outstanding")
        return
    if pending:
        db.execute(
            update(WorkflowApproval)
            .where(
                WorkflowApproval.execution_id == ex.id,
                WorkflowApproval.step_index == a.step_index,
                WorkflowApproval.status == "pending",
            )
            .values(status="cancelled", decided_at=_now())
        )
    if a.status == "approved":
        _record(db, ex, a.step_index, "approval", "succeeded", f"Approved by {actor}")
        ex.current_step, ex.status, ex.next_attempt_at = a.step_index + 1, "queued", None
    else:
        _record(db, ex, a.step_index, "approval", "succeeded", "Rejected; the workflow stopped")
        ex.status, ex.finished_at = "stopped", _now()
        ex.error_summary = "Stopped: the approval was rejected"


def expire_approvals(db: Session) -> int:
    now = _now()
    rows = db.scalars(
        select(WorkflowApproval)
        .where(WorkflowApproval.status == "pending", WorkflowApproval.due_at < now)
        .with_for_update(skip_locked=True)
    ).all()
    for a in rows:
        ex = db.get(WorkflowExecution, a.execution_id)
        if ex is None or ex.status == "paused":
            continue  # paused runs keep their approvals open until resumed
        step = _step_def(db, ex, a.step_index)
        target = step.get("escalate_to")
        if target and a.escalated_from_id is None and ex.status == "waiting_approval":
            users = _users_for(db, ex.tenant_id, target, ex.employee_id)
            if users:
                a.status = "escalated"
                emp = db.get(Employee, ex.employee_id) if ex.employee_id else None
                subject_user = (
                    approval_service.user_for_employee(db, ex.tenant_id, ex.employee_id) if ex.employee_id else None
                )
                _open_approval(
                    db,
                    ex,
                    a.step_index,
                    step,
                    emp,
                    target,
                    users,
                    10 + a.approver_index,
                    subject_user,
                    days=step.get("escalation_days", 3),
                    escalated_from=a.id,
                )
                _record(db, ex, a.step_index, "approval", "waiting", "Not decided in time; escalated")
                audit_service.record(
                    db,
                    action="workflow.approval_escalated",
                    resource_type="workflow_approval",
                    resource_id=a.id,
                    tenant_id=ex.tenant_id,
                    metadata={"execution_id": str(ex.id), "to": target.get("kind")},
                )
                continue
        a.status = "expired"
        db.execute(
            update(WorkflowApproval)
            .where(
                WorkflowApproval.execution_id == a.execution_id,
                WorkflowApproval.step_index == a.step_index,
                WorkflowApproval.status == "pending",
            )
            .values(status="cancelled", decided_at=now)
        )
        db.execute(
            update(WorkflowExecution)
            .where(WorkflowExecution.id == a.execution_id, WorkflowExecution.status == "waiting_approval")
            .values(
                status="stopped", finished_at=now, error_summary="Stopped: nobody decided before the approval expired"
            )
        )
    db.commit()
    return len(rows)


# --- Time-based events (worker) ---------------------------------------------------------


SCHEDULED_TRIGGERS = (
    "onboarding.task_overdue",
    "asset.return_due",
    "document.expiring",
    "employee.probation_ending",
    "performance.review_due",
)


def raise_scheduled_events(db: Session) -> int:
    """Raise once-per-occurrence events from real due dates (overdue tasks, assets due back,
    documents expiring) for companies with an active workflow on those triggers."""
    from app.models import Asset, AssetAssignment, EmployeeDocument

    raised = 0
    tenants = db.execute(
        select(Workflow.tenant_id, Workflow.trigger)
        .where(
            Workflow.status == "active",
            Workflow.trigger.in_(SCHEDULED_TRIGGERS),
        )
        .distinct()
    ).all()
    raised += _raise_schedules(db)
    for tenant_id, trigger in tenants:
        today = company_today(db, tenant_id)
        if trigger == "onboarding.task_overdue":
            rows = db.execute(
                select(OnboardingTask, Employee)
                .join(OnboardingRecord, OnboardingRecord.id == OnboardingTask.record_id)
                .join(Employee, Employee.id == OnboardingRecord.employee_id)
                .where(
                    OnboardingTask.tenant_id == tenant_id,
                    OnboardingTask.status == "pending",
                    OnboardingTask.due_date < today,
                    OnboardingTask.due_date >= today - timedelta(days=30),
                    OnboardingRecord.status.in_(OPEN),
                )
                .limit(2000)
            ).all()
            for task, emp in rows:
                raised += publish_event(
                    db,
                    tenant_id=tenant_id,
                    event_type=trigger,
                    subject_type="onboarding_task",
                    subject_id=task.id,
                    employee_id=emp.id,
                    payload={"department_id": emp.department_id, "category": task.category, "due_date": task.due_date},
                    dedupe_key=f"overdue:{task.id}:{task.due_date}",
                )
        elif trigger == "asset.return_due":
            rows2 = db.execute(
                select(AssetAssignment, Asset, Employee)
                .join(Asset, Asset.id == AssetAssignment.asset_id)
                .join(Employee, Employee.id == AssetAssignment.employee_id)
                .where(
                    AssetAssignment.tenant_id == tenant_id,
                    AssetAssignment.returned_at.is_(None),
                    AssetAssignment.expected_return_date.between(today, today + timedelta(days=3)),
                )
                .limit(2000)
            ).all()
            for s, asset, emp in rows2:
                raised += publish_event(
                    db,
                    tenant_id=tenant_id,
                    event_type=trigger,
                    subject_type="asset_assignment",
                    subject_id=s.id,
                    employee_id=emp.id,
                    payload={
                        "department_id": emp.department_id,
                        "category_id": asset.category_id,
                        "expected_return_date": s.expected_return_date,
                    },
                    dedupe_key=f"return:{s.id}:{s.expected_return_date}",
                )
        elif trigger == "employee.probation_ending":
            raised += _raise_probation(db, tenant_id, today)
        elif trigger == "performance.review_due":
            raised += _raise_reviews_due(db, tenant_id, today)
        else:
            rows3 = db.execute(
                select(EmployeeDocument, Employee)
                .join(Employee, Employee.id == EmployeeDocument.employee_id)
                .where(
                    EmployeeDocument.tenant_id == tenant_id,
                    EmployeeDocument.status == "active",
                    EmployeeDocument.expires_on.between(today, today + timedelta(days=30)),
                )
                .limit(2000)
            ).all()
            for doc, emp in rows3:
                raised += publish_event(
                    db,
                    tenant_id=tenant_id,
                    event_type=trigger,
                    subject_type="employee_document",
                    subject_id=doc.id,
                    employee_id=emp.id,
                    payload={
                        "department_id": emp.department_id,
                        "category_id": doc.category_id,
                        "expires_on": doc.expires_on,
                    },
                    dedupe_key=f"expiring:{doc.id}:{doc.expires_on}",
                )
        db.commit()
    return raised


def _raise_probation(db: Session, tenant_id: uuid.UUID, today: date) -> int:
    """Phase 15: employees on probation whose probation (company setting, in months after the date
    of joining) ends within 14 days. Nothing is raised while the setting is 0."""
    from app.services.company_service import load_settings  # noqa: PLC0415

    months = load_settings(db, tenant_id).probation_months
    if not months:
        return 0
    raised = 0
    earliest = _add_months(today, -months)
    latest = _add_months(today + timedelta(days=14), -months)
    rows = db.scalars(
        select(Employee)
        .where(
            Employee.tenant_id == tenant_id,
            Employee.status == "probation",
            Employee.date_of_joining.between(earliest - timedelta(days=3), latest),
        )
        .limit(2000)
    ).all()
    for emp in rows:
        ends = _add_months(emp.date_of_joining, months)
        if not today <= ends <= today + timedelta(days=14):
            continue
        raised += publish_event(
            db,
            tenant_id=tenant_id,
            event_type="employee.probation_ending",
            subject_type="employee",
            subject_id=emp.id,
            employee_id=emp.id,
            payload={**employee_payload(emp), "probation_end_date": ends},
            dedupe_key=f"probation:{emp.id}:{ends}",
        )
    return raised


def _add_months(d: date, months: int) -> date:
    import calendar  # noqa: PLC0415

    month0 = d.month - 1 + months
    year, month = d.year + month0 // 12, month0 % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _raise_reviews_due(db: Session, tenant_id: uuid.UUID, today: date) -> int:
    """Phase 15: reviews of active cycles whose current stage is due within 3 days."""
    from app.models import PerformanceCycle, PerformanceReview  # noqa: PLC0415

    raised = 0
    soon = today + timedelta(days=3)
    for stage, due_col in (
        ("self_review", PerformanceCycle.self_review_due),
        ("manager_review", PerformanceCycle.manager_review_due),
    ):
        rows = db.execute(
            select(PerformanceReview, Employee, due_col)
            .join(PerformanceCycle, PerformanceCycle.id == PerformanceReview.cycle_id)
            .join(Employee, Employee.id == PerformanceReview.employee_id)
            .where(
                PerformanceReview.tenant_id == tenant_id,
                PerformanceCycle.status == "active",
                PerformanceReview.status == stage,
                due_col.between(today, soon),
            )
            .limit(2000)
        ).all()
        for review, emp, due in rows:
            raised += publish_event(
                db,
                tenant_id=tenant_id,
                event_type="performance.review_due",
                subject_type="performance_review",
                subject_id=review.id,
                employee_id=emp.id,
                payload={"department_id": emp.department_id, "stage": stage, "due_on": due},
                dedupe_key=f"reviewdue:{review.id}:{stage}:{due}",
            )
    return raised


def _raise_schedules(db: Session) -> int:
    """Weekly (Mondays) and monthly (1st) workflows: one event per workflow and period, in the
    company's time zone. The dedupe key makes repeated worker passes harmless."""
    raised = 0
    rows = db.execute(
        select(Workflow.id, Workflow.tenant_id, Workflow.trigger).where(
            Workflow.status == "active", Workflow.trigger.in_(("schedule.weekly", "schedule.monthly"))
        )
    ).all()
    for wid, tenant_id, trigger in rows:
        today = company_today(db, tenant_id)
        if trigger == "schedule.weekly":
            if today.weekday() != 0:
                continue
            period = f"{today.isocalendar().year}-W{today.isocalendar().week:02d}"
        else:
            if today.day != 1:
                continue
            period = f"{today:%Y-%m}"
        created = db.scalar(
            pg_insert(DomainEvent)
            .values(
                tenant_id=tenant_id,
                event_type=trigger,
                subject_type="schedule",
                subject_id=period,
                employee_id=None,
                payload={},
                dedupe_key=f"sched:{wid}:{period}",
                target_workflow_id=wid,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "dedupe_key"], index_where=DomainEvent.dedupe_key.is_not(None)
            )
            .returning(DomainEvent.id)
        )
        raised += 1 if created else 0
    db.commit()
    return raised


def catalog() -> dict:
    """Triggers, condition fields, operators and actions for the editor."""
    return {
        "triggers": [
            {
                "key": t.key,
                "label": t.label,
                "description": t.description,
                "feature": t.feature,
                "about_employee": t.about_employee,
                "fields": [
                    {
                        "name": f.name,
                        "label": f.label,
                        "type": f.type,
                        "ref": f.ref,
                        "values": list(f.values),
                        "operators": list(OPERATORS[f.type]),
                    }
                    for f in t.fields
                ],
            }
            for t in TRIGGERS.values()
        ],
        "operators": OPERATOR_LABELS,
        "actions": [{"type": k, **v} for k, v in ACTIONS.items()],
        "limits": {"max_conditions": 10, "max_steps": 20, "max_depth": get_settings().workflow_max_depth},
    }
