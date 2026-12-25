"""Onboarding and offboarding checklists (one implementation, two kinds).

Rules:
- A record belongs to one employee of the company; at most one open record per employee and
  kind (database partial unique index).
- Tasks have an optional owner (an active user of the company) and due date. Owners may mark
  their own tasks complete; everything else needs the kind's *manage* permission.
- A task is **overdue** when it is pending and its due date is before *today in the company's
  time zone* (``tenants.timezone``).
- Record status: ``not_started`` → ``in_progress`` when the first task is completed →
  ``completed`` automatically when no task is pending (or explicitly, under the same
  condition); ``cancelled`` at any time (pending tasks are cancelled too). Completed and
  cancelled records are kept as history.
- Offboarding exit reasons are visible only with ``offboarding:manage``. Finishing an
  offboarding is a separate, explicit **finalize** action (``offboarding:manage``, plus
  ``users:deactivate`` to also deactivate the account). Nothing is deactivated merely
  because an offboarding exists. No external system access is revoked by this application.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    ChecklistStatus,
    Department,
    Employee,
    EmployeeStatus,
    MembershipStatus,
    OffboardingRecord,
    OffboardingTask,
    OnboardingRecord,
    OnboardingTask,
    OnboardingTemplate,
    OnboardingTemplateVersion,
    TaskStatus,
    Tenant,
    TenantMembership,
    User,
)
from app.repositories.employee_repository import escape_like
from app.schemas.checklist import (
    FinalizeRequest,
    MyTask,
    OffboardingCreate,
    OnboardingCreate,
    Progress,
    RecordDetail,
    RecordSummary,
    RecordUpdate,
    TaskOut,
    TaskUpdate,
    TaskWrite,
    TemplateRef,
    UserRef,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.services import audit_service, notification_service


@dataclass(frozen=True)
class Kind:
    name: str
    label: str
    record: Any
    task: Any
    read: Perm
    manage: Perm
    link: str


ONBOARDING = Kind(
    "onboarding",
    "Onboarding",
    OnboardingRecord,
    OnboardingTask,
    Perm.ONBOARDING_READ,
    Perm.ONBOARDING_MANAGE,
    "/onboarding",
)
OFFBOARDING = Kind(
    "offboarding",
    "Offboarding",
    OffboardingRecord,
    OffboardingTask,
    Perm.OFFBOARDING_READ,
    Perm.OFFBOARDING_MANAGE,
    "/offboarding",
)
KINDS = {k.name: k for k in (ONBOARDING, OFFBOARDING)}
OPEN = (ChecklistStatus.NOT_STARTED, ChecklistStatus.IN_PROGRESS)

# (title, description, owner: "hr" | "employee", day offset from start / before exit)
DEFAULT_TASKS = {
    "onboarding": [
        ("Complete employee profile", "Check contact details and personal information.", "employee", 3),
        ("Submit required documents", "Upload the documents listed by HR on your profile.", "employee", 5),
        ("Review company policies", "Read and acknowledge the company policies.", "employee", 7),
        ("Complete joining formalities", "Collect signed agreements and set up records.", "hr", 3),
        ("Confirm equipment request", "Arrange the laptop and other equipment, if applicable.", "hr", 1),
    ],
    "offboarding": [
        ("Recover company assets", "Collect laptop, ID card and other company property.", "hr", 0),
        (
            "Revoke application access",
            "Remove access to external systems (record what was done; nothing is revoked automatically).",
            "hr",
            0,
        ),
        ("Complete exit documentation", "Prepare and file the exit paperwork.", "hr", 2),
        ("Confirm final handover", "Hand over work and knowledge to the team.", "employee", 3),
    ],
}


def company_today(db: Session, tenant_id: uuid.UUID) -> date:
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id)) or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except Exception:
        return datetime.now(UTC).date()


def _check_read(ctx: AuthContext, kind: Kind) -> None:
    if not ctx.has(kind.read) and not ctx.has(kind.manage):
        raise PermissionDeniedError(f"You cannot view {kind.label.lower()}")


def _check_manage(ctx: AuthContext, kind: Kind) -> None:
    if not ctx.has(kind.manage):
        raise PermissionDeniedError(f"You cannot manage {kind.label.lower()}")


def _active_user(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID | None, field: str = "assignee_user_id") -> None:
    if user_id is None:
        return
    ok = db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if not ok:
        raise ValidationFailedError(
            "Invalid task", details=[{"field": field, "message": "Not an active user of this company"}]
        )


def _employee_user(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.employee_id == employee_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


# --- Progress ---------------------------------------------------------------------------


def _progress_columns(kind: Kind, today: date):
    t = kind.task
    live = t.status != TaskStatus.CANCELLED
    return (
        func.count().filter(live),
        func.count().filter(t.status == TaskStatus.COMPLETED),
        func.count().filter((t.status == TaskStatus.PENDING) & (t.due_date < today)),
    )


def _progress_map(db: Session, kind: Kind, record_ids: list[uuid.UUID], today: date) -> dict[uuid.UUID, Progress]:
    if not record_ids:
        return {}
    rows = db.execute(
        select(kind.task.record_id, *_progress_columns(kind, today))
        .where(kind.task.record_id.in_(record_ids))
        .group_by(kind.task.record_id)
    ).all()
    return {r: Progress(total=a, completed=b, overdue=c) for r, a, b, c in rows}


def _summary(kind: Kind, rec: Any, emp: Employee, dept: str | None, progress: Progress | None) -> dict:
    data: dict[str, Any] = {
        "id": rec.id,
        "kind": kind.name,
        "employee": EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
        "department": dept,
        "status": rec.status,
        "progress": progress or Progress(total=0, completed=0, overdue=0),
        "created_at": rec.created_at,
        "completed_at": rec.completed_at,
    }
    if kind is ONBOARDING:
        data.update(start_date=rec.start_date, target_date=rec.target_date)
    else:
        data.update(exit_date=rec.exit_date)
    return data


# --- Records ----------------------------------------------------------------------------


def list_records(
    db: Session,
    ctx: AuthContext,
    kind: Kind,
    *,
    status: str | None,
    q: str | None,
    overdue_only: bool,
    page: int,
    page_size: int,
) -> Page[RecordSummary]:
    _check_read(ctx, kind)
    today = company_today(db, ctx.tenant_id)
    R = kind.record
    conditions: list[Any] = [R.tenant_id == ctx.tenant_id]
    if status == "open":
        conditions.append(R.status.in_(OPEN))
    elif status:
        conditions.append(R.status == status)
    if q and (term := q.strip().lower()):
        conditions.append(Employee.search_text.like(f"%{escape_like(term)}%", escape="\\"))
    if overdue_only:
        conditions.append(
            R.id.in_(
                select(kind.task.record_id).where(
                    kind.task.tenant_id == ctx.tenant_id,
                    kind.task.status == TaskStatus.PENDING,
                    kind.task.due_date < today,
                )
            )
        )
    base = (
        select(R, Employee, Department.name)
        .join(Employee, Employee.id == R.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(R.id).subquery())) or 0
    order = R.exit_date.asc() if kind is OFFBOARDING else R.created_at.desc()
    rows = db.execute(base.order_by(order, R.id).offset((page - 1) * page_size).limit(page_size)).all()
    progress = _progress_map(db, kind, [r.id for r, _, _ in rows], today)
    return Page.build(
        [RecordSummary(**_summary(kind, r, e, d, progress.get(r.id))) for r, e, d in rows], total, page, page_size
    )


def _load(db: Session, ctx: AuthContext, kind: Kind, record_id: uuid.UUID, *, lock: bool = False):
    stmt = select(kind.record).where(kind.record.id == record_id, kind.record.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    rec = db.scalar(stmt)
    if rec is None:
        raise NotFoundError(f"{kind.label} record not found")
    return rec


def _task_out(task: Any, today: date, ctx: AuthContext, kind: Kind, names: dict[uuid.UUID, str]) -> TaskOut:
    return TaskOut(
        id=task.id,
        title=task.title,
        description=task.description,
        assignee=UserRef(id=task.assignee_user_id, full_name=names.get(task.assignee_user_id, "Unknown"))
        if task.assignee_user_id
        else None,
        due_date=task.due_date,
        status=task.status,
        overdue=task.status == TaskStatus.PENDING and task.due_date is not None and task.due_date < today,
        completed_at=task.completed_at,
        completed_by=names.get(task.completed_by) if task.completed_by else None,
        can_complete=task.status != TaskStatus.CANCELLED
        and (ctx.has(kind.manage) or task.assignee_user_id == ctx.user_id),
        employee_visible=task.employee_visible,
        category=task.category,
        document_category_id=task.document_category_id,
        from_template=bool(task.source_key and task.source_key.startswith("tpl:")),
    )


def get_record(db: Session, ctx: AuthContext, kind: Kind, record_id: uuid.UUID) -> RecordDetail:
    rec = _load(db, ctx, kind, record_id)
    tasks = db.scalars(
        select(kind.task).where(kind.task.record_id == rec.id).order_by(kind.task.position, kind.task.created_at)
    ).all()
    # Assignees may see the record their task belongs to (title, employee, their tasks).
    if not (ctx.has(kind.read) or ctx.has(kind.manage) or any(t.assignee_user_id == ctx.user_id for t in tasks)):
        raise NotFoundError(f"{kind.label} record not found")
    today = company_today(db, ctx.tenant_id)
    emp = db.get_one(Employee, rec.employee_id)
    dept = db.scalar(select(Department.name).where(Department.id == emp.department_id)) if emp.department_id else None
    user_ids = {u for t in tasks for u in (t.assignee_user_id, t.completed_by) if u}
    names = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))).tuples().all())
        if user_ids
        else {}
    )
    progress = _progress_map(db, kind, [rec.id], today).get(rec.id)
    manage = ctx.has(kind.manage)
    data = _summary(kind, rec, emp, dept, progress)
    data.update(
        notes=rec.notes if (ctx.has(kind.read) or manage) else None,
        tasks=[_task_out(t, today, ctx, kind, names) for t in tasks],
        can_manage=manage,
        template=_template_ref(db, rec.template_version_id),
    )
    if kind is OFFBOARDING:
        data.update(
            reason_category=rec.reason_category if manage else None,
            reason_notes=rec.reason_notes if manage else None,
            finalized_at=rec.finalized_at,
            account_deactivated=rec.account_deactivated,
            can_finalize=manage and rec.finalized_at is None and rec.status != ChecklistStatus.CANCELLED,
        )
    return RecordDetail(**data)


def _template_ref(db: Session, version_id: uuid.UUID | None) -> TemplateRef | None:
    if version_id is None:
        return None
    row = db.execute(
        select(OnboardingTemplate.id, OnboardingTemplate.name, OnboardingTemplateVersion.version)
        .join(OnboardingTemplateVersion, OnboardingTemplateVersion.template_id == OnboardingTemplate.id)
        .where(OnboardingTemplateVersion.id == version_id)
    ).first()
    return TemplateRef(id=row[0], name=row[1], version=row[2]) if row else None


def _default_tasks(db: Session, ctx: AuthContext, kind: Kind, rec: Any, employee_user: uuid.UUID | None) -> list[Any]:
    anchor = rec.start_date if kind is ONBOARDING else rec.exit_date
    tasks = []
    for i, (title, description, owner, offset) in enumerate(DEFAULT_TASKS[kind.name]):
        due = anchor + timedelta(days=offset) if kind is ONBOARDING else anchor - timedelta(days=offset)
        assignee = employee_user if owner == "employee" and employee_user else ctx.user_id
        tasks.append(
            kind.task(
                tenant_id=ctx.tenant_id,
                record_id=rec.id,
                title=title,
                description=description,
                assignee_user_id=assignee,
                due_date=due,
                position=i,
                employee_visible=owner == "employee",
            )
        )
    return tasks


def _notify_assignees(db: Session, ctx: AuthContext, kind: Kind, rec: Any, tasks: list[Any]) -> None:
    by_user: dict[uuid.UUID, int] = {}
    for t in tasks:
        if t.assignee_user_id:
            by_user[t.assignee_user_id] = by_user.get(t.assignee_user_id, 0) + 1
    for uid, count in by_user.items():
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[uid],
            type=f"{kind.name}.task_assigned",
            title=f"{kind.label}: {count} task{'s' if count > 1 else ''} assigned to you",
            resource_type=kind.name,
            resource_id=rec.id,
            link=f"{kind.link}/{rec.id}",
            exclude_user=ctx.user_id,
        )


def create_record(
    db: Session, ctx: AuthContext, kind: Kind, data: OnboardingCreate | OffboardingCreate
) -> RecordDetail:
    _check_manage(ctx, kind)
    if data.template_id is not None:
        # Template tasks replace the defaults; generated after the record exists (Strength plan).
        from app.billing import entitlements
        from app.billing.features import ONBOARDING_TEMPLATES

        entitlements.ensure(db, ctx.tenant_id, ONBOARDING_TEMPLATES, write=True)
    emp = db.scalar(select(Employee).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None or emp.archived_at is not None:
        raise NotFoundError("Employee not found")
    values: dict[str, Any] = {
        "tenant_id": ctx.tenant_id,
        "employee_id": emp.id,
        "notes": data.notes,
        "created_by": ctx.user_id,
    }
    if isinstance(data, OnboardingCreate):
        start = data.start_date or max(emp.date_of_joining, company_today(db, ctx.tenant_id))
        if data.target_date and data.target_date < start:
            raise ValidationFailedError(
                "Invalid dates", details=[{"field": "target_date", "message": "Before the start date"}]
            )
        values.update(start_date=start, target_date=data.target_date or start + timedelta(days=14))
    else:
        values.update(exit_date=data.exit_date, reason_category=data.reason_category, reason_notes=data.reason_notes)
    duplicate = ConflictError(f"{emp.full_name} already has an open {kind.label.lower()}", code="already_open")
    if db.scalar(select(kind.record.id).where(kind.record.employee_id == emp.id, kind.record.status.in_(OPEN))):
        raise duplicate
    rec = kind.record(**values)
    try:
        with db.begin_nested():
            db.add(rec)
            db.flush()
    except IntegrityError:  # a concurrent request opened one first
        raise duplicate from None
    tasks = (
        _default_tasks(db, ctx, kind, rec, _employee_user(db, ctx.tenant_id, emp.id))
        if data.use_default_tasks and data.template_id is None
        else []
    )
    db.add_all(tasks)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind.name}.started",
        resource_type=kind.name,
        resource_id=rec.id,
        metadata={"employee_id": str(emp.id), "tasks": len(tasks)},
    )
    _notify_assignees(db, ctx, kind, rec, tasks)
    from app.services import workflow_service  # noqa: PLC0415 - import cycle

    workflow_service.emit(
        db,
        tenant_id=ctx.tenant_id,
        event_type=f"{kind.name}.started",
        subject_type=kind.name,
        subject_id=rec.id,
        employee_id=emp.id,
        extra={"start_date": values.get("start_date"), "exit_date": values.get("exit_date")},
        actor_user_id=ctx.user_id,
    )
    if kind.name == "offboarding":
        from app.services import project_service  # noqa: PLC0415 - import cycle

        project_service.on_employee_exit(db, ctx, emp.id, rec.id)
    db.commit()
    if data.template_id is not None:
        from app.services import template_service

        template_service.generate(db, ctx, kind.name, rec.id, data.template_id)
    return get_record(db, ctx, kind, rec.id)


def _recompute_status(db: Session, kind: Kind, rec: Any) -> None:
    if rec.status not in OPEN:
        return
    counts = db.execute(
        select(
            func.count().filter(kind.task.status == TaskStatus.PENDING),
            func.count().filter(kind.task.status == TaskStatus.COMPLETED),
        ).where(kind.task.record_id == rec.id)
    ).one()
    pending, completed = counts
    if completed and not pending:
        rec.status = ChecklistStatus.COMPLETED
        rec.completed_at = datetime.now(UTC)
    elif completed:
        rec.status = ChecklistStatus.IN_PROGRESS
    else:
        rec.status = ChecklistStatus.NOT_STARTED


def update_record(db: Session, ctx: AuthContext, kind: Kind, record_id: uuid.UUID, data: RecordUpdate) -> RecordDetail:
    _check_manage(ctx, kind)
    rec = _load(db, ctx, kind, record_id, lock=True)
    values = data.model_dump(exclude_unset=True)
    allowed = {"notes", "status"} | (
        {"start_date", "target_date"} if kind is ONBOARDING else {"exit_date", "reason_category", "reason_notes"}
    )
    if unknown := set(values) - allowed:
        raise ValidationFailedError(
            "Invalid fields for this record",
            details=[{"field": f, "message": "Not applicable"} for f in sorted(unknown)],
        )
    if rec.status not in OPEN and set(values) - {"notes"}:
        raise ConflictError(f"This {kind.label.lower()} is {rec.status}")
    changes: dict[str, Any] = {}
    for field in sorted(allowed - {"status"}):
        if field in values and values[field] != getattr(rec, field):
            secret = field in ("reason_category", "reason_notes", "notes")
            changes[field] = (
                {"redacted": True} if secret else {"from": str(getattr(rec, field)), "to": str(values[field])}
            )
            setattr(rec, field, values[field])
    if kind is ONBOARDING and rec.target_date and rec.start_date and rec.target_date < rec.start_date:
        raise ValidationFailedError(
            "Invalid dates", details=[{"field": "target_date", "message": "Before the start date"}]
        )
    target = values.get("status")
    if target == ChecklistStatus.CANCELLED and rec.status in OPEN:
        rec.status = ChecklistStatus.CANCELLED
        rec.cancelled_at = datetime.now(UTC)
        for t in db.scalars(
            select(kind.task).where(kind.task.record_id == rec.id, kind.task.status == TaskStatus.PENDING)
        ):
            t.status = TaskStatus.CANCELLED
        changes["status"] = {"from": "open", "to": "cancelled"}
    elif target == ChecklistStatus.COMPLETED and rec.status in OPEN:
        pending = db.scalar(
            select(func.count()).where(kind.task.record_id == rec.id, kind.task.status == TaskStatus.PENDING)
        )
        if pending:
            raise ConflictError(f"{pending} task(s) are still pending", code="tasks_pending")
        rec.status, rec.completed_at = ChecklistStatus.COMPLETED, datetime.now(UTC)
        changes["status"] = {"from": "open", "to": "completed"}
    if changes:
        changes["employee_id"] = str(rec.employee_id)
        audit_service.record(
            db, ctx=ctx, action=f"{kind.name}.updated", resource_type=kind.name, resource_id=rec.id, metadata=changes
        )
    db.commit()
    return get_record(db, ctx, kind, rec.id)


# --- Tasks ------------------------------------------------------------------------------


def add_task(db: Session, ctx: AuthContext, kind: Kind, record_id: uuid.UUID, data: TaskWrite) -> RecordDetail:
    _check_manage(ctx, kind)
    rec = _load(db, ctx, kind, record_id, lock=True)
    if rec.status not in OPEN:
        raise ConflictError(f"This {kind.label.lower()} is {rec.status}")
    _active_user(db, ctx.tenant_id, data.assignee_user_id)
    position = (db.scalar(select(func.max(kind.task.position)).where(kind.task.record_id == rec.id)) or 0) + 1
    task = kind.task(tenant_id=ctx.tenant_id, record_id=rec.id, position=position, **data.model_dump())
    db.add(task)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind.name}.task_added",
        resource_type=kind.name,
        resource_id=rec.id,
        metadata={"employee_id": str(rec.employee_id), "task": task.title},
    )
    _notify_assignees(db, ctx, kind, rec, [task])
    db.commit()
    return get_record(db, ctx, kind, rec.id)


def update_task(db: Session, ctx: AuthContext, kind: Kind, task_id: uuid.UUID, data: TaskUpdate) -> RecordDetail:
    task = db.scalar(
        select(kind.task).where(kind.task.id == task_id, kind.task.tenant_id == ctx.tenant_id).with_for_update()
    )
    if task is None:
        raise NotFoundError("Task not found")
    rec = _load(db, ctx, kind, task.record_id, lock=True)
    values = data.model_dump(exclude_unset=True)
    if values.get("employee_visible", False) is None:
        values.pop("employee_visible")
    manage = ctx.has(kind.manage)
    is_owner = task.assignee_user_id == ctx.user_id
    if not manage:
        if not is_owner:
            raise NotFoundError("Task not found")
        if set(values) - {"status"} or values.get("status") == TaskStatus.CANCELLED:
            raise PermissionDeniedError("You can only mark your own task done or not done")
    if rec.status not in OPEN:
        raise ConflictError(f"This {kind.label.lower()} is {rec.status}")
    if "assignee_user_id" in values:
        _active_user(db, ctx.tenant_id, values["assignee_user_id"])
    changes: dict[str, Any] = {}
    previous_assignee = task.assignee_user_id
    for field in ("title", "description", "assignee_user_id", "due_date", "employee_visible"):
        if field in values and values[field] != getattr(task, field) and not (field == "title" and not values[field]):
            changes[field] = {"from": str(getattr(task, field)), "to": str(values[field])}
            setattr(task, field, values[field])
    status = values.get("status")
    if status and status != task.status:
        changes["status"] = {"from": task.status, "to": status}
        task.status = status
        if status == TaskStatus.COMPLETED:
            task.completed_at, task.completed_by = datetime.now(UTC), ctx.user_id
        else:
            task.completed_at = task.completed_by = None
    db.flush()
    was_open = rec.status
    _recompute_status(db, kind, rec)
    if changes:
        changes["employee_id"] = str(rec.employee_id)
        changes["task"] = task.title
        audit_service.record(
            db,
            ctx=ctx,
            action=f"{kind.name}.task_updated",
            resource_type=kind.name,
            resource_id=rec.id,
            metadata=changes,
        )
    if task.assignee_user_id and task.assignee_user_id != previous_assignee:
        _notify_assignees(db, ctx, kind, rec, [task])
    if rec.status == ChecklistStatus.COMPLETED and was_open != ChecklistStatus.COMPLETED and rec.created_by:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[rec.created_by],
            type=f"{kind.name}.completed",
            title=f"{kind.label} checklist completed",
            resource_type=kind.name,
            resource_id=rec.id,
            link=f"{kind.link}/{rec.id}",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return get_record(db, ctx, kind, rec.id)


def my_tasks(db: Session, ctx: AuthContext, *, include_done: bool = False, limit: int = 100) -> list[MyTask]:
    """Tasks assigned to the caller across onboarding and offboarding, soonest first."""
    today = company_today(db, ctx.tenant_id)
    out: list[MyTask] = []
    for kind in KINDS.values():
        T, R = kind.task, kind.record
        conditions: list[Any] = [T.tenant_id == ctx.tenant_id, T.assignee_user_id == ctx.user_id, R.status.in_(OPEN)]
        if not include_done:
            conditions.append(T.status == TaskStatus.PENDING)
        rows = db.execute(
            select(T, Employee)
            .join(R, R.id == T.record_id)
            .join(Employee, Employee.id == R.employee_id)
            .where(*conditions)
            .order_by(case((T.due_date.is_(None), 1), else_=0), T.due_date)
            .limit(limit)
        ).all()
        for task, emp in rows:
            base = _task_out(task, today, ctx, kind, {ctx.user_id: ""}).model_dump()
            base["assignee"] = None
            out.append(
                MyTask(
                    **base,
                    kind=kind.name,
                    record_id=task.record_id,
                    employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
                )
            )
    out.sort(key=lambda t: (t.due_date is None, t.due_date or date.max))
    return out[:limit]


# --- Offboarding finalisation -----------------------------------------------------------


def finalize(db: Session, ctx: AuthContext, record_id: uuid.UUID, data: FinalizeRequest) -> RecordDetail:
    from app.schemas.user import DeactivateRequest
    from app.services import user_service

    _check_manage(ctx, OFFBOARDING)
    if not data.confirm:
        raise ValidationFailedError("Confirm the finalisation", details=[{"field": "confirm", "message": "Required"}])
    if data.deactivate_account and not ctx.has(Perm.USERS_DEACTIVATE):
        raise PermissionDeniedError("Deactivating the account also needs permission to deactivate users")
    rec = _load(db, ctx, OFFBOARDING, record_id, lock=True)
    if rec.finalized_at is not None:
        raise ConflictError("This offboarding is already finalised")
    if rec.status == ChecklistStatus.CANCELLED:
        raise ConflictError("This offboarding was cancelled")
    pending = db.scalar(
        select(func.count()).where(OffboardingTask.record_id == rec.id, OffboardingTask.status == TaskStatus.PENDING)
    )
    if pending:
        raise ConflictError(
            f"{pending} task(s) are still pending. Complete or cancel them first.", code="tasks_pending"
        )
    emp = db.scalar(select(Employee).where(Employee.id == rec.employee_id).with_for_update(of=Employee))
    assert emp is not None
    now = datetime.now(UTC)
    rec.status, rec.completed_at = ChecklistStatus.COMPLETED, rec.completed_at or now
    rec.finalized_at, rec.finalized_by = now, ctx.user_id
    previous_status = emp.status
    emp.status = EmployeeStatus.EXITED
    emp.updated_by = ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="offboarding.finalized",
        resource_type="offboarding",
        resource_id=rec.id,
        metadata={
            "employee_id": str(emp.id),
            "employment_status": {"from": getattr(previous_status, "value", previous_status), "to": "exited"},
            "deactivate_account": data.deactivate_account,
        },
    )
    db.commit()
    if data.deactivate_account:
        membership = db.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.employee_id == emp.id
            )
        )
        if membership and membership.status != MembershipStatus.DEACTIVATED:
            # Same rules as deactivating from Users & access (delegation, last admin, sessions).
            user_service.deactivate(db, ctx, membership.user_id, DeactivateRequest(reason="Offboarding finalised"))
            rec = _load(db, ctx, OFFBOARDING, record_id, lock=True)
            rec.account_deactivated = True
            db.commit()
    return get_record(db, ctx, OFFBOARDING, record_id)


# --- Reminders (worker) -----------------------------------------------------------------


def send_due_reminders(db: Session) -> int:
    """Notify owners of pending tasks due today or tomorrow, and once when they become
    overdue. Idempotent: each reminder has a dedupe key."""
    from app.models import ReminderRule

    sent = 0
    # Companies with an enabled task reminder rule (Strength plan) get those reminders instead.
    configured = select(ReminderRule.tenant_id).where(
        ReminderRule.kind == "onboarding_task_due", ReminderRule.enabled.is_(True)
    )
    tenants = db.execute(
        select(Tenant.id, Tenant.timezone).where(Tenant.status == "active", Tenant.id.not_in(configured))
    ).all()
    for tenant_id, tz in tenants:
        try:
            today = datetime.now(ZoneInfo(tz)).date()
        except Exception:
            today = datetime.now(UTC).date()
        for kind in KINDS.values():
            T, R = kind.task, kind.record
            rows = db.execute(
                select(T.id, T.record_id, T.assignee_user_id, T.due_date, T.title)
                .join(R, R.id == T.record_id)
                .where(
                    T.tenant_id == tenant_id,
                    T.status == TaskStatus.PENDING,
                    T.assignee_user_id.is_not(None),
                    T.due_date.is_not(None),
                    T.due_date <= today + timedelta(days=1),
                    T.due_date >= today - timedelta(days=30),
                    R.status.in_(OPEN),
                )
            ).all()
            for task_id, record_id, user_id, due, title in rows:
                overdue = due < today
                sent += notification_service.notify(
                    db,
                    tenant_id=tenant_id,
                    user_ids=[user_id],
                    type=f"{kind.name}.task_overdue" if overdue else f"{kind.name}.task_due",
                    title=(
                        f"Overdue: {title}" if overdue else f"Due {'today' if due == today else 'tomorrow'}: {title}"
                    )[:200],
                    resource_type=kind.name,
                    resource_id=record_id,
                    link=f"{kind.link}/{record_id}",
                    dedupe_key=f"{'overdue' if overdue else 'due'}:{task_id}:{due.isoformat()}",
                )
        db.commit()
    return sent
