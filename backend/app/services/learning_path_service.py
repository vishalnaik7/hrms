"""Learning paths (Phase 19, module 11).

HR (``learning:manage``) builds a path from published courses in order, marks steps required or
optional and publishes it. Employees can join a published path themselves; HR assigns anyone and a
manager assigns their reporting line. Progress is read from the employee's real course enrolments:
a step is done when a completed attempt of its course exists. In a sequential path a step can be
started only after the required steps before it are done. The assignment completes when every
required step is done (checked whenever a course is completed). Everything is audited.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Course,
    Employee,
    EmployeeStatus,
    Enrolment,
    LearningPath,
    LearningPathAssignment,
    LearningPathStep,
)
from app.services import approval_service, audit_service, notification_service


def _now() -> datetime:
    return datetime.now(UTC)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You cannot manage learning paths")


def _path(db: Session, ctx: AuthContext, path_id: uuid.UUID, *, lock: bool = False) -> LearningPath:
    stmt = select(LearningPath).where(LearningPath.id == path_id, LearningPath.tenant_id == ctx.tenant_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None or (p.status != "published" and not ctx.has(Perm.LEARNING_MANAGE)):
        raise NotFoundError("Learning path not found")
    return p


def _steps(db: Session, path_id: uuid.UUID) -> list[tuple[LearningPathStep, Course]]:
    return [
        (s, c)
        for s, c in db.execute(
            select(LearningPathStep, Course)
            .join(Course, Course.id == LearningPathStep.course_id)
            .where(LearningPathStep.path_id == path_id)
            .order_by(LearningPathStep.position)
        ).tuples()
    ]


def _path_out(db: Session, p: LearningPath) -> dict[str, Any]:
    steps = _steps(db, p.id)
    counts = dict(
        db.execute(
            select(LearningPathAssignment.status, func.count())
            .where(LearningPathAssignment.path_id == p.id)
            .group_by(LearningPathAssignment.status)
        )
        .tuples()
        .all()
    )
    return {
        "id": p.id,
        "title": p.title,
        "description": p.description,
        "sequential": p.sequential,
        "status": p.status,
        "steps": [
            {
                "id": s.id,
                "course_id": c.id,
                "course_title": c.title,
                "course_status": c.status,
                "duration_hours": c.duration_hours,
                "required": s.required,
                "position": s.position,
            }
            for s, c in steps
        ],
        "assigned": counts.get("active", 0),
        "completed": counts.get("completed", 0),
        "updated_at": p.updated_at,
    }


def list_paths(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    conds: list[Any] = [LearningPath.tenant_id == ctx.tenant_id]
    if not ctx.has(Perm.LEARNING_MANAGE):
        conds.append(LearningPath.status == "published")
    return [_path_out(db, p) for p in db.scalars(select(LearningPath).where(*conds).order_by(LearningPath.title))]


def save_path(db: Session, ctx: AuthContext, path_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    title = data["title"].strip()
    if db.scalar(
        select(LearningPath.id).where(
            LearningPath.tenant_id == ctx.tenant_id, LearningPath.title == title, LearningPath.id != path_id
        )
    ):
        raise ConflictError("A learning path with this title already exists", code="duplicate_title")
    if path_id is None:
        p = LearningPath(tenant_id=ctx.tenant_id, title=title, created_by=ctx.user_id)
        db.add(p)
    else:
        p = _path(db, ctx, path_id, lock=True)
    p.title = title
    p.description = (data.get("description") or "").strip() or None
    if data.get("sequential") is not None:
        p.sequential = bool(data["sequential"])
    new_status = data.get("status")
    if new_status and new_status != p.status:
        if new_status == "published":
            steps = _steps(db, p.id) if p.id else []
            if not steps:
                raise ConflictError("Add at least one course before publishing", code="no_steps")
            if any(c.status != "published" for _, c in steps):
                raise ConflictError("Every course in the path must be published first", code="course_not_published")
        p.status = new_status
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="learning_path.saved",
        resource_type="learning_path",
        resource_id=p.id,
        metadata={"status": p.status, "sequential": p.sequential},
    )
    db.commit()
    return _path_out(db, p)


def set_steps(db: Session, ctx: AuthContext, path_id: uuid.UUID, steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Replace the ordered steps. A path in use (anyone assigned) keeps its courses: steps can be
    added or reordered but not removed, so nobody's progress silently changes."""
    _manage(ctx)
    p = _path(db, ctx, path_id, lock=True)
    ids = [s["course_id"] for s in steps]
    if len(set(ids)) != len(ids):
        raise ValidationFailedError("A course can appear only once in a path", code="duplicate_course")
    courses = dict(
        db.execute(select(Course.id, Course.status).where(Course.tenant_id == ctx.tenant_id, Course.id.in_(ids)))
        .tuples()
        .all()
    )
    if len(courses) != len(ids):
        raise NotFoundError("Course not found")
    if p.status == "published" and any(courses[i] != "published" for i in ids):
        raise ConflictError("A published path can only contain published courses", code="course_not_published")
    existing = {s.course_id: s for s, _ in _steps(db, p.id)}
    in_use = bool(
        db.scalar(
            select(func.count()).select_from(LearningPathAssignment).where(LearningPathAssignment.path_id == p.id)
        )
    )
    removed = set(existing) - set(ids)
    if removed and in_use:
        raise ConflictError("People are on this path; courses cannot be removed from it", code="path_in_use")
    for cid in removed:
        db.delete(existing[cid])
    db.flush()
    for pos, s in enumerate(steps):
        row = existing.get(s["course_id"])
        if row is None:
            row = LearningPathStep(tenant_id=ctx.tenant_id, path_id=p.id, course_id=s["course_id"])
            db.add(row)
        row.position, row.required = pos, bool(s.get("required", True))
    if not any(bool(s.get("required", True)) for s in steps) and steps:
        raise ValidationFailedError("At least one step must be required", code="no_required_step")
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="learning_path.steps_saved",
        resource_type="learning_path",
        resource_id=p.id,
        metadata={"courses": [str(i) for i in ids]},
    )
    db.commit()
    return _path_out(db, p)


# --- Progress --------------------------------------------------------------------------------------


def _completed_courses(db: Session, employee_id: uuid.UUID, course_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not course_ids:
        return set()
    return set(
        db.scalars(
            select(Enrolment.course_id).where(
                Enrolment.employee_id == employee_id,
                Enrolment.course_id.in_(course_ids),
                Enrolment.status == "completed",
            )
        )
    )


def _open_enrolments(db: Session, employee_id: uuid.UUID, course_ids: list[uuid.UUID]) -> dict[uuid.UUID, Enrolment]:
    if not course_ids:
        return {}
    return {
        e.course_id: e
        for e in db.scalars(
            select(Enrolment).where(
                Enrolment.employee_id == employee_id,
                Enrolment.course_id.in_(course_ids),
                Enrolment.status.in_(("enrolled", "in_progress")),
            )
        )
    }


def progress(db: Session, a: LearningPathAssignment, p: LearningPath) -> dict[str, Any]:
    steps = _steps(db, p.id)
    ids = [c.id for _, c in steps]
    done = _completed_courses(db, a.employee_id, ids)
    open_ = _open_enrolments(db, a.employee_id, ids)
    out = []
    blocked = False
    for s, c in steps:
        if c.id in done:
            state = "completed"
        elif c.id in open_:
            state = "in_progress"
        elif blocked and p.sequential:
            state = "locked"
        else:
            state = "available"
        out.append(
            {
                "step_id": s.id,
                "course_id": c.id,
                "course_title": c.title,
                "required": s.required,
                "state": state,
                "enrolment_id": open_[c.id].id if c.id in open_ else None,
                "progress": open_[c.id].progress if c.id in open_ else (100 if c.id in done else 0),
            }
        )
        if s.required and c.id not in done:
            blocked = True
    required = [x for x in out if x["required"]]
    return {
        "id": a.id,
        "path_id": p.id,
        "path_title": p.title,
        "sequential": p.sequential,
        "employee_id": a.employee_id,
        "status": a.status,
        "source": a.source,
        "due_date": a.due_date,
        "completed_at": a.completed_at,
        "required_done": sum(1 for x in required if x["state"] == "completed"),
        "required_total": len(required),
        "steps": out,
    }


def _can_assign(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> None:
    if ctx.has(Perm.LEARNING_MANAGE) or approval_service.in_reporting_line(db, ctx, employee_id):
        return
    raise PermissionDeniedError("You can assign learning paths to your reporting line only")


def assign(db: Session, ctx: AuthContext, path_id: uuid.UUID, data: dict[str, Any]) -> list[dict[str, Any]]:
    """No ``employee_ids``: join yourself. Otherwise assign (HR: anyone; managers: their line)."""
    p = _path(db, ctx, path_id)
    if p.status != "published":
        raise ConflictError("Only published paths can be taken", code="not_published")
    targets: list[uuid.UUID] = list(dict.fromkeys(data.get("employee_ids") or []))
    self_join = not targets
    if self_join:
        if ctx.employee_id is None:
            raise ConflictError("Your account is not linked to an employee", code="no_employee")
        targets = [ctx.employee_id]
    if len(targets) > 1000:
        raise ValidationFailedError("Assign at most 1,000 people at once")
    valid = set(
        db.scalars(
            select(Employee.id).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id.in_(targets),
                Employee.archived_at.is_(None),
                Employee.status != EmployeeStatus.EXITED,
            )
        )
    )
    if len(valid) != len(targets):
        raise NotFoundError("Employee not found")
    if not self_join:
        for emp in targets:
            if emp != ctx.employee_id:
                _can_assign(db, ctx, emp)
    created: list[LearningPathAssignment] = []
    for emp in targets:
        a = LearningPathAssignment(
            tenant_id=ctx.tenant_id,
            path_id=p.id,
            employee_id=emp,
            source="self" if emp == ctx.employee_id else "assigned",
            assigned_by=None if self_join else ctx.user_id,
            due_date=data.get("due_date"),
        )
        try:
            with db.begin_nested():
                db.add(a)
                db.flush()
            created.append(a)
        except IntegrityError:
            if self_join:
                raise ConflictError("You are already on this path", code="already_assigned") from None
    users = [
        approval_service.user_for_employee(db, ctx.tenant_id, a.employee_id) for a in created if a.source == "assigned"
    ]
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=users,
        type="learning.path_assigned",
        title=f"Learning path assigned: {p.title}",
        resource_type="learning_path",
        resource_id=p.id,
        link="/learning/paths",
        exclude_user=ctx.user_id,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="learning_path.assigned",
        resource_type="learning_path",
        resource_id=p.id,
        metadata={"count": len(created), "self": self_join},
    )
    db.commit()
    # Courses already completed count at once.
    for a in created:
        _maybe_complete(db, a, p)
    db.commit()
    return [progress(db, a, p) for a in created]


def _assignment(db: Session, ctx: AuthContext, assignment_id: uuid.UUID) -> tuple[LearningPathAssignment, str]:
    a = db.scalar(
        select(LearningPathAssignment).where(
            LearningPathAssignment.id == assignment_id, LearningPathAssignment.tenant_id == ctx.tenant_id
        )
    )
    if a is None:
        raise NotFoundError("Assignment not found")
    if a.employee_id == ctx.employee_id:
        return a, "self"
    if ctx.has_any(Perm.LEARNING_MANAGE, Perm.LEARNING_READ_ALL):
        return a, "hr"
    if approval_service.in_reporting_line(db, ctx, a.employee_id):
        return a, "manager"
    raise NotFoundError("Assignment not found")


def my_paths(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    target = employee_id or ctx.employee_id
    if target is None:
        return []
    if target != ctx.employee_id:
        approval_service.employee_or_404(db, ctx.tenant_id, target)
        if not (
            ctx.has_any(Perm.LEARNING_MANAGE, Perm.LEARNING_READ_ALL)
            or approval_service.in_reporting_line(db, ctx, target)
        ):
            raise NotFoundError("Employee not found")
    rows = db.execute(
        select(LearningPathAssignment, LearningPath)
        .join(LearningPath, LearningPath.id == LearningPathAssignment.path_id)
        .where(LearningPathAssignment.tenant_id == ctx.tenant_id, LearningPathAssignment.employee_id == target)
        .order_by(LearningPathAssignment.created_at.desc())
    ).tuples()
    return [progress(db, a, p) for a, p in rows]


def start_step(db: Session, ctx: AuthContext, assignment_id: uuid.UUID, step_id: uuid.UUID) -> dict[str, Any]:
    """Enrol the learner in a step's course, respecting the order of a sequential path."""
    from app.services import learning_service  # noqa: PLC0415 - import cycle

    a, rel = _assignment(db, ctx, assignment_id)
    if rel != "self":
        raise PermissionDeniedError("Only the learner starts their own steps")
    if a.status != "active":
        raise ConflictError("This path is closed", code="closed")
    p = db.get_one(LearningPath, a.path_id)
    state = next((s for s in progress(db, a, p)["steps"] if s["step_id"] == step_id), None)
    if state is None:
        raise NotFoundError("Step not found")
    if state["state"] == "locked":
        raise ConflictError("Finish the earlier required steps first", code="step_locked")
    if state["state"] != "available":
        raise ConflictError("This step is already started or done", code="already_started")
    learning_service.enrol(db, ctx, state["course_id"], {})
    db.expire_all()
    return progress(db, db.get_one(LearningPathAssignment, a.id), p)


def cancel(db: Session, ctx: AuthContext, assignment_id: uuid.UUID) -> dict[str, Any]:
    a, rel = _assignment(db, ctx, assignment_id)
    if rel == "hr" and not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You can read but not change learning paths")
    if rel == "self" and a.source == "assigned":
        raise PermissionDeniedError("An assigned path can only be cancelled by whoever assigned it or HR")
    if a.status != "active":
        raise ConflictError("This path is closed", code="closed")
    a.status = "cancelled"
    audit_service.record(
        db,
        ctx=ctx,
        action="learning_path.cancelled",
        resource_type="learning_path",
        resource_id=a.path_id,
        metadata={"assignment_id": str(a.id), "employee_id": str(a.employee_id)},
    )
    db.commit()
    return progress(db, a, db.get_one(LearningPath, a.path_id))


def _maybe_complete(db: Session, a: LearningPathAssignment, p: LearningPath) -> bool:
    state = progress(db, a, p)
    if a.status == "active" and state["required_total"] and state["required_done"] == state["required_total"]:
        a.status, a.completed_at = "completed", _now()
        audit_service.record(
            db,
            action="learning_path.completed",
            resource_type="learning_path",
            resource_id=p.id,
            tenant_id=a.tenant_id,
            metadata={"assignment_id": str(a.id), "employee_id": str(a.employee_id)},
        )
        user = approval_service.user_for_employee(db, a.tenant_id, a.employee_id)
        if user:
            notification_service.notify(
                db,
                tenant_id=a.tenant_id,
                user_ids=[user],
                type="learning.path_completed",
                title=f"Learning path completed: {p.title}",
                resource_type="learning_path",
                resource_id=p.id,
                link="/learning/paths",
            )
        return True
    return False


def on_course_completed(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, course_id: uuid.UUID) -> None:
    """Called in the completing transaction: closes any active path now fully done."""
    rows = db.execute(
        select(LearningPathAssignment, LearningPath)
        .join(LearningPath, LearningPath.id == LearningPathAssignment.path_id)
        .join(LearningPathStep, LearningPathStep.path_id == LearningPath.id)
        .where(
            LearningPathAssignment.tenant_id == tenant_id,
            LearningPathAssignment.employee_id == employee_id,
            LearningPathAssignment.status == "active",
            LearningPathStep.course_id == course_id,
        )
    ).tuples()
    db.flush()
    for a, p in rows:
        _maybe_complete(db, a, p)


def report(db: Session, ctx: AuthContext, path_id: uuid.UUID, today: date | None = None) -> dict[str, Any]:
    """Who is on a path and how far they are (HR or learning readers)."""
    if not ctx.has_any(Perm.LEARNING_MANAGE, Perm.LEARNING_READ_ALL):
        raise PermissionDeniedError("You cannot see learning path reports")
    p = _path(db, ctx, path_id)
    rows = db.execute(
        select(LearningPathAssignment, Employee)
        .join(Employee, Employee.id == LearningPathAssignment.employee_id)
        .where(LearningPathAssignment.path_id == p.id, LearningPathAssignment.status != "cancelled")
        .order_by(Employee.first_name, Employee.last_name)
        .limit(500)
    ).tuples()
    items = []
    for a, e in rows:
        pr = progress(db, a, p)
        items.append(
            {
                "assignment_id": a.id,
                "employee_id": e.id,
                "employee_name": e.full_name,
                "status": a.status,
                "due_date": a.due_date,
                "overdue": bool(today and a.due_date and a.due_date < today and a.status == "active"),
                "required_done": pr["required_done"],
                "required_total": pr["required_total"],
            }
        )
    return {"path": _path_out(db, p), "items": items}
