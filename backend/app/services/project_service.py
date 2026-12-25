"""Projects and tasks (Phase 10). Rules: ``app.models.projects``.

Notifications (in-app with the person's e-mail preference, sent by the existing notification
service and worker): assignment, mention, status change (to assignee and creator), milestone
completed, due-tomorrow reminder and overdue notice (each once per task and day). Notification
titles carry the task number and project key only — no descriptions or comments.
"""

import re
import uuid
from collections import deque
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import LEAVE, PROJECTS
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db.rows import as_dict
from app.models import (
    Department,
    LeaveRequest,
    MembershipStatus,
    Milestone,
    Project,
    ProjectActivity,
    ProjectMember,
    ProjectTaskStatus,
    StoredFile,
    Task,
    TaskAttachment,
    TaskComment,
    TaskDependency,
    TenantMembership,
    TimeEntry,
    User,
)
from app.services import audit_service, file_service, notification_service, workflow_service

DEFAULT_STATUSES = [
    ("todo", "To do", "todo"),
    ("in_progress", "In progress", "in_progress"),
    ("review", "In review", "in_progress"),
    ("done", "Done", "done"),
]
MANAGE_ROLES = ("owner", "manager")
EDIT_ROLES = ("owner", "manager", "member")
MENTION_RE = re.compile(r"@\[([0-9a-fA-F-]{36})\]")
MAX_ATTACHMENT = 10 * 1024 * 1024


def _now() -> datetime:
    return datetime.now(UTC)


# --- Access --------------------------------------------------------------------------------------


def _role(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    return db.scalar(
        select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
    )


def _project(
    db: Session, ctx: AuthContext, pid: uuid.UUID, *, need: tuple[str, ...] | None = None, lock: bool = False
) -> tuple[Project, str | None]:
    stmt = select(Project).where(Project.id == pid, Project.tenant_id == ctx.tenant_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None:
        raise NotFoundError("Project not found")
    role = _role(db, p.id, ctx.user_id)
    if role is None and not ctx.has(Perm.PROJECTS_READ_ALL):
        raise NotFoundError("Project not found")
    if need is not None and role not in need:
        raise PermissionDeniedError("Your project role does not allow this")
    return p, role


def _member_ids(db: Session, project_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == project_id)))


def _activity(
    db: Session, ctx: AuthContext | None, p: Project, action: str, task: Task | None = None, **details: Any
) -> None:
    db.add(
        ProjectActivity(
            tenant_id=p.tenant_id,
            project_id=p.id,
            task_id=task.id if task else None,
            actor_id=ctx.user_id if ctx else None,
            action=action,
            details={k: str(v) for k, v in details.items()},
        )
    )


# --- Projects --------------------------------------------------------------------------------------


def _project_out(db: Session, ctx: AuthContext, p: Project, role: str | None, counts: dict | None = None) -> dict:
    budget = ctx.has(Perm.PROJECTS_BUDGET)
    dept = db.get(Department, p.department_id) if p.department_id else None
    c = (counts or {}).get(p.id, (0, 0, 0))
    return {
        "id": p.id,
        "key": p.key,
        "name": p.name,
        "description": p.description,
        "department": {"id": dept.id, "name": dept.name} if dept else None,
        "start_date": p.start_date,
        "target_date": p.target_date,
        "priority": p.priority,
        "status": p.status,
        "budget_amount": p.budget_amount if budget else None,
        "budget_currency": p.budget_currency if budget else None,
        "budget_visible": budget,
        "track_time": p.track_time,
        "client_name": p.client_name,
        "billable_default": p.billable_default,
        "archived": p.archived_at is not None,
        "my_role": role,
        "tasks_total": c[0],
        "tasks_done": c[1],
        "tasks_overdue": c[2],
    }


def _counts(db: Session, ids: list[uuid.UUID], today: date) -> dict:
    if not ids:
        return {}
    done = ProjectTaskStatus.category == "done"
    rows = db.execute(
        select(
            Task.project_id,
            func.count(),
            func.count().filter(done),
            func.count().filter(~done, Task.due_date < today),
        )
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(Task.project_id.in_(ids))
        .group_by(Task.project_id)
    ).all()
    return {pid: (t, d, o) for pid, t, d, o in rows}


def create_project(db: Session, ctx: AuthContext, data: dict) -> dict:
    if not ctx.has(Perm.PROJECTS_CREATE):
        raise PermissionDeniedError("You cannot create projects")
    if (data.get("budget_amount") is not None or data.get("budget_currency")) and not ctx.has(Perm.PROJECTS_BUDGET):
        raise PermissionDeniedError("You cannot set budgets")
    if (
        data.get("department_id")
        and db.scalar(
            select(Department.id).where(Department.id == data["department_id"], Department.tenant_id == ctx.tenant_id)
        )
        is None
    ):
        raise ValidationFailedError("Unknown department", details=[{"field": "department_id"}])
    p = Project(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data)
    try:
        with db.begin_nested():
            db.add(p)
            db.flush()
    except IntegrityError:
        raise ConflictError("A project with this key exists", code="duplicate_key") from None
    db.add(ProjectMember(project_id=p.id, user_id=ctx.user_id, tenant_id=ctx.tenant_id, role="owner"))
    for i, (key, label, cat) in enumerate(DEFAULT_STATUSES):
        db.add(
            ProjectTaskStatus(
                tenant_id=ctx.tenant_id,
                project_id=p.id,
                key=key,
                label=label,
                category=cat,
                position=i,
                allowed_from=[],
            )
        )
    _activity(db, ctx, p, "project_created")
    audit_service.record(db, ctx=ctx, action="project.created", resource_type="project", resource_id=p.id)
    db.commit()
    return _project_out(db, ctx, p, "owner")


def update_project(db: Session, ctx: AuthContext, pid: uuid.UUID, data: dict) -> dict:
    p, role = _project(db, ctx, pid, need=MANAGE_ROLES, lock=True)
    if ("budget_amount" in data or "budget_currency" in data) and not ctx.has(Perm.PROJECTS_BUDGET):
        raise PermissionDeniedError("You cannot change budgets")
    completed_now = data.get("status") == "completed" and p.status != "completed"
    for k, v in data.items():
        setattr(p, k, v)
    _activity(db, ctx, p, "project_updated", fields=",".join(sorted(data)))
    if completed_now:
        workflow_service.publish_event(
            db,
            tenant_id=ctx.tenant_id,
            event_type="project.completed",
            subject_type="project",
            subject_id=p.id,
            employee_id=None,
            payload={"department_id": p.department_id},
            actor_user_id=ctx.user_id,
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="project.updated",
        resource_type="project",
        resource_id=p.id,
        metadata={"fields": sorted(data)},
    )
    db.commit()
    return _project_out(db, ctx, p, role)


def set_archived(db: Session, ctx: AuthContext, pid: uuid.UUID, archived: bool) -> dict:
    p, role = _project(db, ctx, pid, need=("owner",), lock=True)
    p.archived_at = _now() if archived else None
    _activity(db, ctx, p, "project_archived" if archived else "project_restored")
    audit_service.record(
        db,
        ctx=ctx,
        action="project.archived" if archived else "project.restored",
        resource_type="project",
        resource_id=p.id,
    )
    db.commit()
    return _project_out(db, ctx, p, role)


def list_projects(
    db: Session,
    ctx: AuthContext,
    *,
    q: str | None,
    status: str | None,
    archived: bool,
    page: int,
    page_size: int,
    today: date,
) -> dict:
    stmt = select(Project).where(Project.tenant_id == ctx.tenant_id)
    stmt = stmt.where(Project.archived_at.is_not(None) if archived else Project.archived_at.is_(None))
    if not ctx.has(Perm.PROJECTS_READ_ALL):
        stmt = stmt.where(Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == ctx.user_id)))
    if status:
        stmt = stmt.where(Project.status == status)
    if q:
        like = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(or_(Project.name.ilike(like), Project.key.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Project.name).offset((page - 1) * page_size).limit(page_size)).all()
    roles = as_dict(
        db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.user_id == ctx.user_id, ProjectMember.project_id.in_([p.id for p in rows])
            )
        ).all()
    )
    counts = _counts(db, [p.id for p in rows], today)
    return {
        "items": [_project_out(db, ctx, p, roles.get(p.id), counts) for p in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_project(db: Session, ctx: AuthContext, pid: uuid.UUID, today: date) -> dict:
    p, role = _project(db, ctx, pid)
    out = _project_out(db, ctx, p, role, _counts(db, [p.id], today))
    out["statuses"] = statuses(db, p.id)
    out["members"] = members(db, p.id)
    out["milestones"] = milestones(db, p.id)
    return out


def members(db: Session, project_id: uuid.UUID) -> list[dict]:
    rows = db.execute(
        select(ProjectMember.user_id, ProjectMember.role, User.full_name, User.email)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == project_id)
        .order_by(User.full_name)
    ).all()
    return [{"user_id": uid, "role": role, "name": name or email} for uid, role, name, email in rows]


def set_member(db: Session, ctx: AuthContext, pid: uuid.UUID, user_id: uuid.UUID, role: str | None) -> list[dict]:
    """Add/change (``role``) or remove (``None``) a member. A project keeps at least one owner."""
    p, _role_ = _project(db, ctx, pid, need=MANAGE_ROLES, lock=True)
    current = _role(db, p.id, user_id)
    if (role == "owner" or current == "owner") and _role_ != "owner":
        raise PermissionDeniedError("Only an owner can change owners")
    if role is not None:
        active = db.scalar(
            select(TenantMembership.user_id).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.user_id == user_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
        if active is None:
            raise ValidationFailedError("Only active users of this company can be members")
        if current is None:
            db.add(ProjectMember(project_id=p.id, user_id=user_id, tenant_id=ctx.tenant_id, role=role))
        else:
            db.execute(
                update(ProjectMember)
                .where(ProjectMember.project_id == p.id, ProjectMember.user_id == user_id)
                .values(role=role)
            )
    elif current is not None:
        db.execute(delete(ProjectMember).where(ProjectMember.project_id == p.id, ProjectMember.user_id == user_id))
    db.flush()
    owners = db.scalar(select(func.count()).where(ProjectMember.project_id == p.id, ProjectMember.role == "owner"))
    if not owners:
        raise ConflictError("A project needs at least one owner", code="last_owner")
    if role is not None and current is None:
        member_emp = db.scalar(
            select(TenantMembership.employee_id).where(
                TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.user_id == user_id
            )
        )
        if member_emp:
            workflow_service.emit(
                db,
                tenant_id=ctx.tenant_id,
                event_type="project.member_added",
                subject_type="project",
                subject_id=p.id,
                employee_id=member_emp,
                extra={"project_role": role},
                actor_user_id=ctx.user_id,
            )
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[user_id],
            type="project.member_added",
            title=f"You were added to project {p.key}",
            link=f"/projects/{p.id}",
            exclude_user=ctx.user_id,
        )
    _activity(db, ctx, p, "member_changed", user=user_id, role=role or "removed")
    audit_service.record(
        db,
        ctx=ctx,
        action="project.member_changed",
        resource_type="project",
        resource_id=p.id,
        metadata={"user_id": str(user_id), "role": role},
    )
    db.commit()
    return members(db, p.id)


def statuses(db: Session, project_id: uuid.UUID) -> list[dict]:
    rows = db.scalars(
        select(ProjectTaskStatus).where(ProjectTaskStatus.project_id == project_id).order_by(ProjectTaskStatus.position)
    ).all()
    return [
        {
            "id": s.id,
            "key": s.key,
            "label": s.label,
            "category": s.category,
            "position": s.position,
            "allowed_from": s.allowed_from or [],
            "active": s.active,
        }
        for s in rows
    ]


def save_statuses(db: Session, ctx: AuthContext, pid: uuid.UUID, items: list[dict]) -> list[dict]:
    p, _r = _project(db, ctx, pid, need=MANAGE_ROLES, lock=True)
    current = {s.key: s for s in db.scalars(select(ProjectTaskStatus).where(ProjectTaskStatus.project_id == p.id))}
    keys = [i["key"] for i in items]
    if len(set(keys)) != len(keys):
        raise ValidationFailedError("A status appears twice")
    for i, item in enumerate(items):
        unknown = set(item.get("allowed_from") or []) - set(keys)
        if unknown:
            raise ValidationFailedError(f"Unknown status in allowed transitions: {', '.join(sorted(unknown))}")
        s = current.get(item["key"])
        if s is None:
            s = ProjectTaskStatus(tenant_id=ctx.tenant_id, project_id=p.id, key=item["key"])
            db.add(s)
        s.label, s.category, s.position, s.allowed_from, s.active = (
            item["label"],
            item["category"],
            i,
            item.get("allowed_from") or [],
            True,
        )
    for key, s in current.items():
        if key not in keys:
            s.active = False
    db.flush()
    active = [
        s
        for s in db.scalars(
            select(ProjectTaskStatus).where(ProjectTaskStatus.project_id == p.id, ProjectTaskStatus.active.is_(True))
        )
    ]
    if not any(s.category == "todo" for s in active) or not any(s.category == "done" for s in active):
        raise ValidationFailedError("Keep at least one to-do and one done status")
    _activity(db, ctx, p, "statuses_changed")
    db.commit()
    return statuses(db, p.id)


def milestones(db: Session, project_id: uuid.UUID) -> list[dict]:
    rows = db.scalars(
        select(Milestone)
        .where(Milestone.project_id == project_id)
        .order_by(Milestone.due_date.nulls_last(), Milestone.name)
    ).all()
    totals = as_dict(
        db.execute(
            select(Task.milestone_id, func.count())
            .where(Task.project_id == project_id, Task.milestone_id.is_not(None))
            .group_by(Task.milestone_id)
        ).all()
    )
    done = as_dict(
        db.execute(
            select(Task.milestone_id, func.count())
            .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
            .where(Task.project_id == project_id, Task.milestone_id.is_not(None), ProjectTaskStatus.category == "done")
            .group_by(Task.milestone_id)
        ).all()
    )
    return [
        {
            "id": m.id,
            "name": m.name,
            "due_date": m.due_date,
            "status": m.status,
            "completed_at": m.completed_at,
            "tasks_total": totals.get(m.id, 0),
            "tasks_done": done.get(m.id, 0),
        }
        for m in rows
    ]


def save_milestone(
    db: Session, ctx: AuthContext, pid: uuid.UUID, data: dict, milestone_id: uuid.UUID | None = None
) -> list[dict]:
    p, _r = _project(db, ctx, pid, need=MANAGE_ROLES, lock=True)
    if milestone_id:
        m = db.scalar(select(Milestone).where(Milestone.id == milestone_id, Milestone.project_id == p.id))
        if m is None:
            raise NotFoundError("Milestone not found")
    else:
        m = Milestone(tenant_id=ctx.tenant_id, project_id=p.id)
        db.add(m)
    was = m.status
    for k, v in data.items():
        setattr(m, k, v)
    if m.status == "completed" and was != "completed":
        m.completed_at = _now()
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=list(_member_ids(db, p.id)),
            type="project.milestone_completed",
            title=f"Milestone completed in {p.key}",
            link=f"/projects/{p.id}",
            exclude_user=ctx.user_id,
            dedupe_key=f"milestone:{m.id}:completed",
        )
        _activity(db, ctx, p, "milestone_completed", milestone=m.name)
    elif m.status == "open":
        m.completed_at = None
    db.commit()
    return milestones(db, p.id)


# --- Tasks -----------------------------------------------------------------------------------------


def _task(db: Session, ctx: AuthContext, tid: uuid.UUID, *, lock: bool = False) -> tuple[Task, Project, str | None]:
    stmt = select(Task).where(Task.id == tid, Task.tenant_id == ctx.tenant_id)
    t = db.scalar(stmt.with_for_update() if lock else stmt)
    if t is None:
        raise NotFoundError("Task not found")
    p, role = _project(db, ctx, t.project_id)
    return t, p, role


def _can_edit(role: str | None) -> None:
    if role not in EDIT_ROLES:
        raise PermissionDeniedError("Your project role does not allow changing tasks")


def _task_out(
    db: Session, t: Task, p: Project, status: ProjectTaskStatus | None = None, names: dict | None = None
) -> dict:
    status = status or db.get_one(ProjectTaskStatus, t.status_id)
    names = (
        names
        if names is not None
        else as_dict(
            db.execute(
                select(User.id, User.full_name).where(User.id.in_([x for x in (t.assignee_id, t.created_by) if x]))
            ).all()
        )
    )
    return {
        "id": t.id,
        "project_id": p.id,
        "ref": f"{p.key}-{t.number}",
        "title": t.title,
        "description": t.description,
        "milestone_id": t.milestone_id,
        "parent_id": t.parent_id,
        "assignee": {"id": t.assignee_id, "name": names.get(t.assignee_id)} if t.assignee_id else None,
        "created_by": t.created_by,
        "priority": t.priority,
        "status": {"id": status.id, "key": status.key, "label": status.label, "category": status.category},
        "start_date": t.start_date,
        "due_date": t.due_date,
        "labels": t.labels or [],
        "estimate_hours": t.estimate_hours,
        "completed_at": t.completed_at,
        "position": t.position,
        "version": t.version,
        "updated_at": t.updated_at,
    }


def _check_assignee(db: Session, p: Project, user_id: uuid.UUID | None) -> None:
    if user_id is not None and user_id not in _member_ids(db, p.id):
        raise ValidationFailedError("The assignee must be a project member", details=[{"field": "assignee_id"}])


def _check_refs(db: Session, p: Project, data: dict) -> None:
    if (
        data.get("milestone_id")
        and db.scalar(select(Milestone.id).where(Milestone.id == data["milestone_id"], Milestone.project_id == p.id))
        is None
    ):
        raise ValidationFailedError("Unknown milestone", details=[{"field": "milestone_id"}])
    if data.get("parent_id"):
        parent = db.scalar(select(Task).where(Task.id == data["parent_id"], Task.project_id == p.id))
        if parent is None:
            raise ValidationFailedError("Unknown parent task", details=[{"field": "parent_id"}])
        if parent.parent_id is not None:
            raise ValidationFailedError("Subtasks cannot have subtasks", details=[{"field": "parent_id"}])
    if "assignee_id" in data:
        _check_assignee(db, p, data["assignee_id"])


def create_task(db: Session, ctx: AuthContext, pid: uuid.UUID, data: dict) -> dict:
    p, role = _project(db, ctx, pid, lock=True)  # lock: task numbers are sequential per project
    _can_edit(role)
    if p.archived_at is not None:
        raise ConflictError("The project is archived", code="archived")
    _check_refs(db, p, data)
    status_id = data.pop("status_id", None)
    st = db.scalar(
        select(ProjectTaskStatus)
        .where(
            ProjectTaskStatus.project_id == p.id,
            ProjectTaskStatus.active.is_(True),
            ProjectTaskStatus.id == status_id if status_id else ProjectTaskStatus.category == "todo",
        )
        .order_by(ProjectTaskStatus.position)
    )
    if st is None:
        raise ValidationFailedError("Unknown status", details=[{"field": "status_id"}])
    t = Task(
        tenant_id=ctx.tenant_id,
        project_id=p.id,
        number=p.next_task_number,
        created_by=ctx.user_id,
        status_id=st.id,
        **data,
    )
    p.next_task_number += 1
    db.add(t)
    db.flush()
    _activity(db, ctx, p, "task_created", t, ref=f"{p.key}-{t.number}")
    if t.assignee_id:
        _notify_assignment(db, ctx, p, t)
    db.commit()
    return _task_out(db, t, p, st)


def _notify_assignment(db: Session, ctx: AuthContext, p: Project, t: Task) -> None:
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[t.assignee_id],
        type="project.task_assigned",
        title=f"Task {p.key}-{t.number} was assigned to you",
        link=f"/projects/{p.id}/tasks/{t.id}",
        exclude_user=ctx.user_id,
        dedupe_key=f"task:{t.id}:assigned:{t.assignee_id}:{t.version}",
    )


def update_task(db: Session, ctx: AuthContext, tid: uuid.UUID, data: dict, version: int | None) -> dict:
    t, p, role = _task(db, ctx, tid, lock=True)
    _can_edit(role)
    if version is not None and version != t.version:
        raise ConflictError("Someone else changed this task; reload it", code="stale_version")
    if data.get("parent_id") == t.id:
        raise ValidationFailedError("A task cannot be its own parent")
    _check_refs(db, p, data)
    status_id = data.pop("status_id", None)
    old_assignee = t.assignee_id
    changed = sorted(data)
    for k, v in data.items():
        setattr(t, k, v)
    if status_id and status_id != t.status_id:
        _change_status(db, ctx, p, t, status_id)
        changed.append("status")
    t.version += 1
    if t.assignee_id and t.assignee_id != old_assignee:
        _notify_assignment(db, ctx, p, t)
    _activity(db, ctx, p, "task_updated", t, fields=",".join(changed))
    db.commit()
    return _task_out(db, t, p)


def _change_status(db: Session, ctx: AuthContext, p: Project, t: Task, status_id: uuid.UUID) -> None:
    new = db.scalar(
        select(ProjectTaskStatus).where(
            ProjectTaskStatus.id == status_id, ProjectTaskStatus.project_id == p.id, ProjectTaskStatus.active.is_(True)
        )
    )
    if new is None:
        raise ValidationFailedError("Unknown status", details=[{"field": "status_id"}])
    old = db.get_one(ProjectTaskStatus, t.status_id)
    if new.allowed_from and old.key not in new.allowed_from:
        raise ConflictError(f"A task cannot move from {old.label} to {new.label}", code="invalid_transition")
    if new.category == "done":
        open_deps = db.scalar(
            select(func.count())
            .select_from(TaskDependency)
            .join(Task, Task.id == TaskDependency.depends_on_id)
            .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
            .where(TaskDependency.task_id == t.id, ProjectTaskStatus.category != "done")
        )
        if open_deps:
            raise ConflictError("Finish the tasks this one depends on first", code="blocked_by_dependency")
        t.completed_at = _now()
    else:
        t.completed_at = None
    t.status_id = new.id
    recipients = {x for x in (t.assignee_id, t.created_by) if x}
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=list(recipients),
        type="project.task_status",
        title=f"Task {p.key}-{t.number} moved to {new.label}",
        link=f"/projects/{p.id}/tasks/{t.id}",
        exclude_user=ctx.user_id,
        dedupe_key=f"task:{t.id}:status:{t.version}",
    )


def list_tasks(
    db: Session,
    ctx: AuthContext,
    *,
    project_id: uuid.UUID | None,
    mine: bool,
    status_id: uuid.UUID | None,
    category: str | None,
    assignee_id: uuid.UUID | None,
    milestone_id: uuid.UUID | None,
    label: str | None,
    q: str | None,
    due_from: date | None,
    due_to: date | None,
    overdue: bool,
    sort: str,
    page: int,
    page_size: int,
    today: date,
) -> dict:
    stmt = (
        select(Task, Project, ProjectTaskStatus)
        .join(Project, Project.id == Task.project_id)
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(Task.tenant_id == ctx.tenant_id, Project.archived_at.is_(None))
    )
    if project_id:
        _project(db, ctx, project_id)
        stmt = stmt.where(Task.project_id == project_id)
    elif not ctx.has(Perm.PROJECTS_READ_ALL) or mine:
        stmt = stmt.where(
            Task.project_id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == ctx.user_id))
        )
    if mine:
        stmt = stmt.where(Task.assignee_id == ctx.user_id)
    if status_id:
        stmt = stmt.where(Task.status_id == status_id)
    if category:
        stmt = stmt.where(ProjectTaskStatus.category == category)
    if assignee_id:
        stmt = stmt.where(Task.assignee_id == assignee_id)
    if milestone_id:
        stmt = stmt.where(Task.milestone_id == milestone_id)
    if label:
        stmt = stmt.where(Task.labels.contains([label]))
    if q:
        like = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(Task.title.ilike(like))
    if due_from:
        stmt = stmt.where(Task.due_date >= due_from)
    if due_to:
        stmt = stmt.where(Task.due_date <= due_to)
    if overdue:
        stmt = stmt.where(Task.due_date < today, ProjectTaskStatus.category != "done")
    orders: dict[str, list[Any]] = {
        "due": [Task.due_date.asc().nulls_last(), Task.number],
        "priority": [
            case({"urgent": 0, "high": 1, "normal": 2, "low": 3}, value=Task.priority),
            Task.due_date.asc().nulls_last(),
        ],
        "position": [ProjectTaskStatus.position, Task.position, Task.number],
        "updated": [Task.updated_at.desc()],
    }
    order = orders[sort]
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()
    ids = {x for t, _p, _s in rows for x in (t.assignee_id, t.created_by) if x}
    names = as_dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()) if ids else {}
    return {
        "items": [_task_out(db, t, p, s, names) for t, p, s in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_task(db: Session, ctx: AuthContext, tid: uuid.UUID) -> dict:
    t, p, role = _task(db, ctx, tid)
    out = _task_out(db, t, p)
    out["dependencies"] = [
        {"id": d.id, "ref": f"{p.key}-{d.number}", "title": d.title}
        for d in db.scalars(
            select(Task)
            .join(TaskDependency, TaskDependency.depends_on_id == Task.id)
            .where(TaskDependency.task_id == t.id)
        )
    ]
    out["subtasks"] = [
        {"id": s.id, "ref": f"{p.key}-{s.number}", "title": s.title}
        for s in db.scalars(select(Task).where(Task.parent_id == t.id).order_by(Task.number))
    ]
    out["my_role"] = role
    out["time_logged_minutes"] = _visible_minutes(db, ctx, p, role, task_id=t.id)
    return out


def delete_task(db: Session, ctx: AuthContext, tid: uuid.UUID) -> None:
    t, p, role = _task(db, ctx, tid, lock=True)
    if role not in MANAGE_ROLES and t.created_by != ctx.user_id:
        raise PermissionDeniedError("Only the creator or a project manager can delete a task")
    _activity(db, ctx, p, "task_deleted", None, ref=f"{p.key}-{t.number}", title=t.title[:80])
    db.delete(t)
    db.commit()


def would_cycle(db: Session, task_id: uuid.UUID, depends_on_id: uuid.UUID) -> bool:
    """True if ``depends_on_id`` already (transitively) depends on ``task_id``."""
    seen, queue = {depends_on_id}, deque([depends_on_id])
    while queue:
        current = queue.popleft()
        if current == task_id:
            return True
        for nxt in db.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == current)):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def add_dependency(db: Session, ctx: AuthContext, tid: uuid.UUID, depends_on_id: uuid.UUID) -> dict:
    t, p, role = _task(db, ctx, tid)
    _can_edit(role)
    # Serialise dependency changes in this project so two concurrent edits cannot form a cycle.
    db.scalar(select(Project.id).where(Project.id == p.id).with_for_update())
    other = db.scalar(select(Task).where(Task.id == depends_on_id, Task.project_id == p.id))
    if other is None:
        raise ValidationFailedError("Dependencies must be tasks of the same project")
    if other.id == t.id or would_cycle(db, t.id, other.id):
        raise ConflictError("This would create a circular dependency", code="circular_dependency")
    try:
        with db.begin_nested():
            db.add(TaskDependency(task_id=t.id, depends_on_id=other.id, tenant_id=ctx.tenant_id))
            db.flush()
    except IntegrityError:
        raise ConflictError("This dependency exists already", code="duplicate_dependency") from None
    _activity(db, ctx, p, "dependency_added", t, depends_on=f"{p.key}-{other.number}")
    db.commit()
    return get_task(db, ctx, tid)


def remove_dependency(db: Session, ctx: AuthContext, tid: uuid.UUID, depends_on_id: uuid.UUID) -> dict:
    t, p, role = _task(db, ctx, tid)
    _can_edit(role)
    db.execute(
        delete(TaskDependency).where(TaskDependency.task_id == t.id, TaskDependency.depends_on_id == depends_on_id)
    )
    db.commit()
    return get_task(db, ctx, tid)


# --- Comments, attachments, activity -------------------------------------------------------------


def comments(db: Session, ctx: AuthContext, tid: uuid.UUID) -> list[dict]:
    t, _p, _r = _task(db, ctx, tid)
    rows = db.execute(
        select(TaskComment, User.full_name)
        .outerjoin(User, User.id == TaskComment.author_id)
        .where(TaskComment.task_id == t.id)
        .order_by(TaskComment.created_at)
    ).all()
    return [
        {
            "id": c.id,
            "author_id": c.author_id,
            "author": n,
            "body": c.body,
            "mentions": c.mentions,
            "created_at": c.created_at,
        }
        for c, n in rows
    ]


def add_comment(db: Session, ctx: AuthContext, tid: uuid.UUID, body: str) -> list[dict]:
    """Mentions are written ``@[<user id>]``; only project members are notified (others are
    ignored, so a mention cannot reveal the task to an outsider)."""
    t, p, role = _task(db, ctx, tid)
    if role is None:
        raise PermissionDeniedError("Only project members can comment")
    members_ = _member_ids(db, p.id)
    mentioned = [uuid.UUID(m) for m in dict.fromkeys(MENTION_RE.findall(body))]
    valid = [m for m in mentioned if m in members_]
    c = TaskComment(
        tenant_id=ctx.tenant_id, task_id=t.id, author_id=ctx.user_id, body=body, mentions=[str(m) for m in valid]
    )
    db.add(c)
    db.flush()
    if valid:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=valid,
            type="project.mention",
            title=f"You were mentioned on {p.key}-{t.number}",
            link=f"/projects/{p.id}/tasks/{t.id}",
            exclude_user=ctx.user_id,
            dedupe_key=f"comment:{c.id}:mention",
        )
    _activity(db, ctx, p, "comment_added", t)
    db.commit()
    return comments(db, ctx, tid)


def add_attachment(db: Session, ctx: AuthContext, tid: uuid.UUID, data: bytes, filename: str | None) -> dict:
    t, p, role = _task(db, ctx, tid)
    _can_edit(role)
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="task_attachment",
        data=data,
        filename=filename,
        accept="document",
        max_bytes=MAX_ATTACHMENT,
        uploaded_by=ctx.user_id,
    )
    a = TaskAttachment(tenant_id=ctx.tenant_id, task_id=t.id, file_id=f.id, uploaded_by=ctx.user_id)
    db.add(a)
    _activity(db, ctx, p, "attachment_added", t)
    db.commit()
    return {"id": a.id, "file_name": f.original_name, "scan_status": f.scan_status}


def read_attachment(db: Session, ctx: AuthContext, tid: uuid.UUID, aid: uuid.UUID) -> tuple[bytes, StoredFile]:
    t, _p, _r = _task(db, ctx, tid)
    a = db.scalar(select(TaskAttachment).where(TaskAttachment.id == aid, TaskAttachment.task_id == t.id))
    if a is None:
        raise NotFoundError("Attachment not found")
    res = file_service.read(db, ctx.tenant_id, a.file_id)
    if res is None:
        raise NotFoundError("Attachment not found")
    return res


def activity(db: Session, ctx: AuthContext, pid: uuid.UUID, limit: int = 50) -> list[dict]:
    p, _r = _project(db, ctx, pid)
    rows = db.execute(
        select(ProjectActivity, User.full_name)
        .outerjoin(User, User.id == ProjectActivity.actor_id)
        .where(ProjectActivity.project_id == p.id)
        .order_by(ProjectActivity.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {"action": a.action, "task_id": a.task_id, "actor": n, "details": a.details, "at": a.created_at}
        for a, n in rows
    ]


# --- Time and workload ---------------------------------------------------------------------------


def _visible_minutes(
    db: Session, ctx: AuthContext, p: Project, role: str | None, *, task_id: uuid.UUID | None = None
) -> int | None:
    if not p.track_time:
        return None
    stmt = select(func.coalesce(func.sum(TimeEntry.minutes), 0)).where(TimeEntry.project_id == p.id)
    if task_id:
        stmt = stmt.where(TimeEntry.task_id == task_id)
    if role not in MANAGE_ROLES:
        stmt = stmt.where(TimeEntry.user_id == ctx.user_id)  # others' time is not shown to members
    return int(db.scalar(stmt) or 0)


def log_time(
    db: Session,
    ctx: AuthContext,
    tid: uuid.UUID,
    minutes: int,
    work_date: date,
    note: str | None,
    today: date,
    *,
    billable: bool | None = None,
) -> dict:
    from app.services import timesheet_service  # noqa: PLC0415 (timesheets build on projects)

    t, p, role = _task(db, ctx, tid)
    _can_edit(role)
    if not p.track_time:
        raise ConflictError("Time tracking is off for this project", code="time_tracking_off")
    if work_date > today:
        raise ValidationFailedError("Time cannot be logged in the future")
    # Phase 18: no time in a submitted or approved week, or before the company lock date.
    sheet = timesheet_service.editable_sheet(db, ctx.tenant_id, ctx.user_id, work_date)
    e = TimeEntry(
        tenant_id=ctx.tenant_id,
        task_id=t.id,
        project_id=p.id,
        user_id=ctx.user_id,
        work_date=work_date,
        minutes=minutes,
        note=note,
        billable=p.billable_default if billable is None else billable,
        timesheet_id=sheet.id if sheet else None,
    )
    db.add(e)
    db.commit()
    return {
        "id": e.id,
        "minutes": e.minutes,
        "work_date": e.work_date,
        "note": e.note,
        "billable": e.billable,
    }


def time_entries(db: Session, ctx: AuthContext, tid: uuid.UUID) -> list[dict]:
    t, p, role = _task(db, ctx, tid)
    stmt = select(TimeEntry, User.full_name).join(User, User.id == TimeEntry.user_id).where(TimeEntry.task_id == t.id)
    if role not in MANAGE_ROLES:
        stmt = stmt.where(TimeEntry.user_id == ctx.user_id)
    return [
        {"id": e.id, "user": n, "minutes": e.minutes, "work_date": e.work_date, "note": e.note}
        for e, n in db.execute(stmt.order_by(TimeEntry.work_date.desc())).all()
    ]


def workload(db: Session, ctx: AuthContext, pid: uuid.UUID, today: date) -> list[dict]:
    """Open tasks and estimates per member (owners/managers). Not a productivity measure."""
    p, _r = _project(db, ctx, pid, need=MANAGE_ROLES)
    open_ = ProjectTaskStatus.category != "done"
    rows = db.execute(
        select(
            Task.assignee_id,
            func.count().filter(open_),
            func.count().filter(open_, Task.due_date < today),
            func.coalesce(func.sum(Task.estimate_hours).filter(open_), 0),
            func.count().filter(~open_),
        )
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(Task.project_id == p.id)
        .group_by(Task.assignee_id)
    ).all()
    logged = (
        as_dict(
            db.execute(
                select(TimeEntry.user_id, func.sum(TimeEntry.minutes))
                .where(TimeEntry.project_id == p.id)
                .group_by(TimeEntry.user_id)
            ).all()
        )
        if p.track_time
        else {}
    )
    names = {m["user_id"]: m["name"] for m in members(db, p.id)}
    away = _away_days(db, ctx.tenant_id, [uid for uid, *_ in rows if uid], today)
    return [
        {
            "user_id": uid,
            "name": names.get(uid, "Unassigned") if uid else "Unassigned",
            "open_tasks": o,
            "overdue_tasks": od,
            "open_estimate_hours": Decimal(est),
            "done_tasks": d,
            "logged_minutes": int(logged.get(uid, 0)) if p.track_time else None,
            "away_days_next_14": away.get(uid) if uid else None,
        }
        for uid, o, od, est, d in rows
    ]


AVAILABILITY_DAYS = 14


def _away_days(db: Session, tenant_id: uuid.UUID, user_ids: list, today: date) -> dict:
    """Calendar days of *approved* leave in the next ``AVAILABILITY_DAYS`` per user (Phase 11).
    Only the number is shared with project managers — never the leave type or reason. Empty when
    the company has no leave module."""
    if not user_ids or not entitlements.allowed(db, tenant_id, LEAVE):
        return {}
    end = today + timedelta(days=AVAILABILITY_DAYS - 1)
    overlap = func.least(LeaveRequest.end_date, end) - func.greatest(LeaveRequest.start_date, today) + 1
    rows = db.execute(
        select(TenantMembership.user_id, func.sum(overlap))
        .join(LeaveRequest, LeaveRequest.employee_id == TenantMembership.employee_id)
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id.in_(user_ids),
            LeaveRequest.tenant_id == tenant_id,
            LeaveRequest.status == "approved",
            LeaveRequest.start_date <= end,
            LeaveRequest.end_date >= today,
        )
        .group_by(TenantMembership.user_id)
    ).all()
    return {uid: int(days or 0) for uid, days in rows}


def _member_projects(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[Project]:
    return list(
        db.scalars(
            select(Project)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(
                Project.tenant_id == tenant_id,
                ProjectMember.user_id == user_id,
                Project.archived_at.is_(None),
                Project.status.in_(("planning", "active", "on_hold")),
            )
        )
    )


def _leads(db: Session, project_id: uuid.UUID, exclude: uuid.UUID | None) -> list[uuid.UUID]:
    return [
        u
        for u in db.scalars(
            select(ProjectMember.user_id).where(
                ProjectMember.project_id == project_id, ProjectMember.role.in_(("owner", "manager"))
            )
        )
        if u != exclude
    ]


def _open_tasks(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    return [
        (pid, n)
        for pid, n in db.execute(
            select(Task.project_id, func.count())
            .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
            .where(Task.tenant_id == tenant_id, Task.assignee_id == user_id, ProjectTaskStatus.category != "done")
            .group_by(Task.project_id)
        )
    ]


def on_employee_moved(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, previous_department_id: object, change_key: str
) -> int:
    """An employee changed department (Phase 11): owners and managers of their open projects are
    told to review the assignments. Nothing is reassigned automatically — the project leads decide.
    Called in the transaction of the change. Returns the number of projects concerned."""
    if not entitlements.allowed(db, tenant_id, PROJECTS):
        return 0
    user_id = db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id, TenantMembership.employee_id == employee_id
        )
    )
    if user_id is None:
        return 0
    projects = _member_projects(db, tenant_id, user_id)
    for p in projects:
        notification_service.notify(
            db,
            tenant_id=tenant_id,
            user_ids=_leads(db, p.id, user_id),
            type="project.member_moved",
            title=f"A member of {p.key} moved to another department — review their assignments",
            resource_type="project",
            resource_id=p.id,
            link=f"/projects/{p.id}?tab=members",
            dedupe_key=f"moved:{p.id}:{change_key}"[:120],
        )
    return len(projects)


def on_employee_exit(db: Session, ctx: AuthContext, employee_id: uuid.UUID, record_id: uuid.UUID) -> int:
    """Offboarding started (Phase 11): if the leaver still has open project tasks, the offboarding
    checklist gets one hand-over task (once) for HR and project leads are told. Membership and
    access end with the account; tasks are never reassigned silently. Returns open task count."""
    from app.models import OffboardingTask  # noqa: PLC0415

    if not entitlements.allowed(db, ctx.tenant_id, PROJECTS):
        return 0
    user_id = db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.employee_id == employee_id
        )
    )
    if user_id is None:
        return 0
    open_tasks = _open_tasks(db, ctx.tenant_id, user_id)
    total = sum(n for _pid, n in open_tasks)
    if not total:
        return 0
    keys = {p.id: p.key for p in db.scalars(select(Project).where(Project.id.in_([pid for pid, _n in open_tasks])))}
    position = (
        db.scalar(select(func.max(OffboardingTask.position)).where(OffboardingTask.record_id == record_id)) or 0
    ) + 1
    db.execute(
        pg_insert(OffboardingTask)
        .values(
            id=uuid.uuid4(),
            tenant_id=ctx.tenant_id,
            record_id=record_id,
            title=f"Hand over {total} open project task(s)",
            description="Projects: " + ", ".join(sorted(keys.values())) + ". Ask the project leads to reassign them.",
            assignee_user_id=None,
            due_date=None,
            position=position,
            employee_visible=False,
            category="manager",
            source_key=f"projects:{employee_id}",
        )
        .on_conflict_do_nothing(
            index_elements=["record_id", "source_key"], index_where=OffboardingTask.source_key.is_not(None)
        )
    )
    for pid, n in open_tasks:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=_leads(db, pid, user_id),
            type="project.member_leaving",
            title=f"A member of {keys.get(pid, 'a project')} is leaving: {n} open task(s) to reassign",
            resource_type="project",
            resource_id=pid,
            link=f"/projects/{pid}",
            dedupe_key=f"leaving:{pid}:{record_id}",
        )
    return total


def report(db: Session, ctx: AuthContext, pid: uuid.UUID, today: date) -> dict:
    """Status summary, overdue, milestone progress and estimate vs. actual (managers only for time)."""
    p, role = _project(db, ctx, pid)
    by_status = [
        {"status": label, "category": cat, "count": n}
        for label, cat, n in db.execute(
            select(ProjectTaskStatus.label, ProjectTaskStatus.category, func.count(Task.id))
            .outerjoin(Task, Task.status_id == ProjectTaskStatus.id)
            .where(ProjectTaskStatus.project_id == p.id, ProjectTaskStatus.active.is_(True))
            .group_by(ProjectTaskStatus.label, ProjectTaskStatus.category, ProjectTaskStatus.position)
            .order_by(ProjectTaskStatus.position)
        ).all()
    ]
    weeks = db.execute(
        select(func.date_trunc("week", Task.completed_at).label("w"), func.count())
        .where(
            Task.project_id == p.id,
            Task.completed_at.is_not(None),
            Task.completed_at >= datetime.combine(today - timedelta(weeks=12), datetime.min.time(), tzinfo=UTC),
        )
        .group_by("w")
        .order_by("w")
    ).all()
    out: dict[str, Any] = {
        "project_id": p.id,
        "by_status": by_status,
        "overdue": sum(
            1
            for _ in db.scalars(
                select(Task.id)
                .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
                .where(Task.project_id == p.id, Task.due_date < today, ProjectTaskStatus.category != "done")
            )
        ),
        "milestones": milestones(db, p.id),
        "completed_per_week": [{"week": w.date().isoformat(), "count": n} for w, n in weeks],
    }
    if p.track_time and role in MANAGE_ROLES:
        est = db.scalar(select(func.coalesce(func.sum(Task.estimate_hours), 0)).where(Task.project_id == p.id))
        actual = db.scalar(select(func.coalesce(func.sum(TimeEntry.minutes), 0)).where(TimeEntry.project_id == p.id))
        out["effort"] = {"estimate_hours": Decimal(est or 0), "logged_hours": round(Decimal(actual or 0) / 60, 2)}
    return out


# --- Worker ---------------------------------------------------------------------------------------


def send_due_notices(db: Session, *, today: date | None = None) -> dict[str, int]:
    """Worker (system scope): "due tomorrow" reminders and overdue notices, once per task and day."""
    today = today or _now().date()
    report_ = {"due_reminders": 0, "overdue": 0}
    base = (
        select(Task, Project)
        .join(Project, Project.id == Task.project_id)
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(ProjectTaskStatus.category != "done", Task.assignee_id.is_not(None), Project.archived_at.is_(None))
    )
    for t, p in db.execute(
        base.where(
            Task.due_date == today + timedelta(days=1),
            or_(Task.due_reminded_on.is_(None), Task.due_reminded_on != today),
        ).limit(500)
    ).all():
        notification_service.notify(
            db,
            tenant_id=t.tenant_id,
            user_ids=[t.assignee_id],
            type="project.task_due",
            title=f"Task {p.key}-{t.number} is due tomorrow",
            link=f"/projects/{p.id}/tasks/{t.id}",
            dedupe_key=f"task:{t.id}:due:{today}",
        )
        t.due_reminded_on = today
        report_["due_reminders"] += 1
    for t, p in db.execute(
        base.where(
            Task.due_date < today,
            or_(Task.overdue_notified_on.is_(None), Task.overdue_notified_on < today - timedelta(days=6)),
        ).limit(500)
    ).all():
        notification_service.notify(
            db,
            tenant_id=t.tenant_id,
            user_ids=[t.assignee_id],
            type="project.task_overdue",
            title=f"Task {p.key}-{t.number} is overdue",
            link=f"/projects/{p.id}/tasks/{t.id}",
            dedupe_key=f"task:{t.id}:overdue:{today}",
        )
        t.overdue_notified_on = today  # at most weekly
        report_["overdue"] += 1
    db.commit()
    return report_
