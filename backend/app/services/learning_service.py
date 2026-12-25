"""Learning and development (Phase 14). Models: ``app.models.learning``.

- Catalogue: ``learning:manage`` creates and publishes courses; everyone sees published courses.
- Enrolment: an employee enrols themself in a published course; HR (``learning:manage``) assigns
  anyone, a manager assigns people in their reporting line. One open attempt per course and employee
  (unique index); later attempts are new rows, so the history is kept.
- Progress and completion: the learner (or HR/manager) records progress; completion issues a
  certificate number (and expiry when the course has a validity) and raises the employee's skill
  levels to the course's levels. An uploaded certificate file goes through the normal scanned upload.
- Overdue assignments are reported, never auto-closed. Every assignment and completion is audited.
"""

import calendar
import secrets
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import LEARNING
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Course, Department, Employee, EmployeeStatus, Enrolment
from app.repositories.employee_repository import reporting_line_ids
from app.services import approval_service, audit_service, notification_service, performance_service


def _now() -> datetime:
    return datetime.now(UTC)


def add_months(start: date, months: int) -> date:
    """Calendar months, day clamped to the target month's length (31 Mar + 1 = 30 Apr;
    29 Feb + 12 = 28 Feb). The previous rule clamped every day to the 28th."""
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def _feature(db: Session, ctx: AuthContext, *, write: bool = False) -> None:
    entitlements.ensure(db, ctx.tenant_id, LEARNING, write=write)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You cannot manage the course catalogue")


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today  # noqa: PLC0415 - import cycle

    return company_today(db, tenant_id)


def _course_out(c: Course, counts: dict | None = None) -> dict:
    return {
        "id": c.id,
        "title": c.title,
        "description": c.description,
        "category": c.category,
        "format": c.format,
        "duration_hours": c.duration_hours,
        "provider": c.provider,
        "url": c.url,
        "skills": c.skills,
        "status": c.status,
        "certificate_validity_months": c.certificate_validity_months,
        "enrolled": (counts or {}).get("open", 0),
        "completed": (counts or {}).get("completed", 0),
    }


def _course(db: Session, ctx: AuthContext, course_id: uuid.UUID, *, lock: bool = False) -> Course:
    stmt = select(Course).where(Course.id == course_id, Course.tenant_id == ctx.tenant_id)
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None or (c.status != "published" and not ctx.has(Perm.LEARNING_MANAGE)):
        raise NotFoundError("Course not found")
    return c


def list_courses(
    db: Session, ctx: AuthContext, *, q: str | None, status: str | None, page: int, page_size: int
) -> dict:
    _feature(db, ctx)
    cond: list[Any] = [Course.tenant_id == ctx.tenant_id]
    if not ctx.has(Perm.LEARNING_MANAGE):
        cond.append(Course.status == "published")
    elif status:
        cond.append(Course.status == status)
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        cond.append(or_(Course.title.ilike(like), Course.category.ilike(like)))
    total = db.scalar(select(func.count()).select_from(Course).where(*cond)) or 0
    rows = db.scalars(
        select(Course).where(*cond).order_by(Course.title).offset((page - 1) * page_size).limit(page_size)
    ).all()
    ids = [c.id for c in rows]
    counts: dict[uuid.UUID, dict] = {}
    if ids:
        for cid, st, n in db.execute(
            select(Enrolment.course_id, Enrolment.status, func.count())
            .where(Enrolment.course_id.in_(ids))
            .group_by(Enrolment.course_id, Enrolment.status)
        ):
            key = "completed" if st == "completed" else "open" if st in ("enrolled", "in_progress") else st
            counts.setdefault(cid, {}).setdefault(key, 0)
            counts[cid][key] += n
    return {
        "items": [_course_out(c, counts.get(c.id)) for c in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def save_course(db: Session, ctx: AuthContext, data: dict, course_id: uuid.UUID | None = None) -> dict:
    _manage(ctx)
    _feature(db, ctx, write=True)
    c = _course(db, ctx, course_id, lock=True) if course_id else Course(tenant_id=ctx.tenant_id, created_by=ctx.user_id)
    if course_id is None:
        db.add(c)
    for k in (
        "title",
        "description",
        "category",
        "format",
        "duration_hours",
        "provider",
        "url",
        "certificate_validity_months",
    ):
        if k in data:
            setattr(c, k, data[k])
    if "skills" in data:
        c.skills = [{"skill": s["skill"].strip().lower(), "level": s["level"]} for s in data["skills"]]
    if "status" in data and data["status"]:
        c.status = data["status"]
    db.flush()
    audit_service.record(db, ctx=ctx, action="learning.course_saved", resource_type="course", resource_id=c.id)
    db.commit()
    return _course_out(c)


def _enrolment_out(e: Enrolment, course: Course, emp_name: str | None, today: date) -> dict:
    return {
        "id": e.id,
        "course_id": course.id,
        "course_title": course.title,
        "employee_id": e.employee_id,
        "employee_name": emp_name,
        "source": e.source,
        "due_date": e.due_date,
        "overdue": bool(e.due_date and e.due_date < today and e.status in ("enrolled", "in_progress")),
        "status": e.status,
        "progress": e.progress,
        "completed_at": e.completed_at,
        "score": e.score,
        "certificate_number": e.certificate_number,
        "certificate_expires_on": e.certificate_expires_on,
    }


def _can_assign(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> None:
    if ctx.has(Perm.LEARNING_MANAGE):
        return
    if approval_service.in_reporting_line(db, ctx, employee_id):
        return
    raise PermissionDeniedError("You can assign training to your reporting line only")


def enrol(db: Session, ctx: AuthContext, course_id: uuid.UUID, data: dict) -> list[dict]:
    """Self-enrolment (no ``employee_ids``) or assignment to employees/a department."""
    _feature(db, ctx, write=True)
    c = _course(db, ctx, course_id)
    if c.status != "published":
        raise ConflictError("Only published courses can be taken", code="not_published")
    targets: list[uuid.UUID] = list(data.get("employee_ids") or [])
    if data.get("department_id"):
        if not ctx.has(Perm.LEARNING_MANAGE):
            raise PermissionDeniedError("Only HR assigns training to a whole department")
        if not db.scalar(
            select(Department.id).where(Department.id == data["department_id"], Department.tenant_id == ctx.tenant_id)
        ):
            raise ValidationFailedError("Unknown department")
        targets += list(
            db.scalars(
                select(Employee.id).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.department_id == data["department_id"],
                    Employee.archived_at.is_(None),
                    Employee.status != EmployeeStatus.EXITED,
                )
            )
        )
    self_enrol = not targets
    if self_enrol:
        if ctx.employee_id is None:
            raise ValidationFailedError("Your account has no employee record")
        targets = [ctx.employee_id]
    targets = list(dict.fromkeys(targets))
    if len(targets) > 5000:
        raise ValidationFailedError("Assign at most 5,000 people at once")
    valid = set(db.scalars(select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, Employee.id.in_(targets))))
    if len(valid) != len(targets):
        raise ValidationFailedError("Unknown employee")
    if not self_enrol:
        for emp_id in targets:
            if emp_id != ctx.employee_id:
                _can_assign(db, ctx, emp_id)
    created: list[Enrolment] = []
    for emp_id in targets:
        e = Enrolment(
            tenant_id=ctx.tenant_id,
            course_id=c.id,
            employee_id=emp_id,
            source="self" if self_enrol or emp_id == ctx.employee_id else "assigned",
            assigned_by=None if self_enrol else ctx.user_id,
            due_date=data.get("due_date"),
        )
        try:
            with db.begin_nested():
                db.add(e)
                db.flush()
            created.append(e)
        except IntegrityError:  # already has an open attempt: skipped, not an error for bulk assignment
            if self_enrol:
                raise ConflictError("You are already enrolled", code="already_enrolled") from None
    users = [
        approval_service.user_for_employee(db, ctx.tenant_id, e.employee_id) for e in created if e.source == "assigned"
    ]
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=users,
        type="learning.assigned",
        title=f"Training assigned: {c.title}",
        resource_type="course",
        resource_id=c.id,
        link="/learning",
        dedupe_key=f"learn-assign:{c.id}:{_now():%Y%m%d%H}",
        exclude_user=ctx.user_id,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="learning.enrolled",
        resource_type="course",
        resource_id=c.id,
        metadata={"count": len(created), "self": self_enrol},
    )
    db.commit()
    today = _today(db, ctx.tenant_id)
    names = performance_service._names(db, {e.employee_id for e in created})
    return [_enrolment_out(e, c, names.get(e.employee_id), today) for e in created]


def _enrolment(db: Session, ctx: AuthContext, enrolment_id: uuid.UUID) -> tuple[Enrolment, Course, str]:
    e = db.scalar(
        select(Enrolment).where(Enrolment.id == enrolment_id, Enrolment.tenant_id == ctx.tenant_id).with_for_update()
    )
    if e is None:
        raise NotFoundError("Enrolment not found")
    if e.employee_id == ctx.employee_id:
        rel = "self"
    elif ctx.has(Perm.LEARNING_MANAGE) or ctx.has(Perm.LEARNING_READ_ALL):
        rel = "hr"
    elif approval_service.in_reporting_line(db, ctx, e.employee_id):
        rel = "manager"
    else:
        raise NotFoundError("Enrolment not found")
    return e, db.get_one(Course, e.course_id), rel


def update_enrolment(db: Session, ctx: AuthContext, enrolment_id: uuid.UUID, data: dict) -> dict:
    """Progress, completion (with optional score) or cancellation."""
    _feature(db, ctx, write=True)
    e, c, rel = _enrolment(db, ctx, enrolment_id)
    if rel == "hr" and not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You can read but not change training records")
    if e.status in ("completed", "cancelled"):
        raise ConflictError("This attempt is closed", code="closed")
    action = data["action"]
    today = _today(db, ctx.tenant_id)
    if action == "progress":
        e.progress = data["progress"]
        e.status = "in_progress" if e.progress > 0 else e.status
    elif action == "complete":
        from app.services import assessment_service, course_content_service  # noqa: PLC0415 - import cycle

        # A required, published assessment is the only way to complete its course.
        if assessment_service.requires_pass(db, c.id):
            raise ConflictError("Pass the course assessment to complete it", code="assessment_required")
        if rel == "self" and course_content_service.missing_required(db, e):
            raise ConflictError("Finish the required course content first", code="content_incomplete")
        e.score = data.get("score")
        complete_enrolment(db, ctx, e, c, verified_by=None if rel == "self" else ctx.user_id)
    elif action == "cancel":
        if rel == "self" and e.source == "assigned":
            raise PermissionDeniedError("Assigned training can only be cancelled by whoever assigned it or HR")
        e.status = "cancelled"
    else:
        raise ValidationFailedError("Unknown action")
    audit_service.record(
        db,
        ctx=ctx,
        action=f"learning.enrolment_{action}",
        resource_type="course_enrolment",
        resource_id=e.id,
        metadata={"employee_id": str(e.employee_id), "course_id": str(c.id)},
    )
    db.commit()
    return _enrolment_out(e, c, performance_service._names(db, {e.employee_id}).get(e.employee_id), today)


def complete_enrolment(
    db: Session, ctx: AuthContext, e: Enrolment, c: Course, *, verified_by: uuid.UUID | None
) -> None:
    """Close an attempt as completed: certificate, skills and learning paths (no commit)."""
    from app.services import learning_path_service  # noqa: PLC0415 - import cycle

    today = _today(db, ctx.tenant_id)
    e.status, e.progress, e.completed_at = "completed", 100, _now()
    e.certificate_number = f"CERT-{_now():%Y}-{secrets.token_hex(5).upper()}"
    if c.certificate_validity_months:
        e.certificate_expires_on = add_months(today, c.certificate_validity_months)
    e.verified_by = verified_by
    for s in c.skills or []:
        performance_service.record_skill(
            db, ctx.tenant_id, e.employee_id, s["skill"], int(s["level"]), "course", raise_only=True
        )
    learning_path_service.on_course_completed(db, ctx.tenant_id, e.employee_id, c.id)


def list_enrolments(
    db: Session,
    ctx: AuthContext,
    *,
    scope: str,
    employee_id: uuid.UUID | None,
    course_id: uuid.UUID | None,
    status: str | None,
    overdue: bool,
    page: int,
    page_size: int,
) -> dict:
    """Training history: own (default), team (reporting line), all (``learning:read:all``)."""
    _feature(db, ctx)
    cond: list[Any] = [Enrolment.tenant_id == ctx.tenant_id]
    if employee_id:
        if not db.scalar(select(Employee.id).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id)):
            raise NotFoundError("Employee not found")
        if employee_id != ctx.employee_id and not (
            ctx.has(Perm.LEARNING_READ_ALL)
            or ctx.has(Perm.LEARNING_MANAGE)
            or approval_service.in_reporting_line(db, ctx, employee_id)
        ):
            raise NotFoundError("Employee not found")
        cond.append(Enrolment.employee_id == employee_id)
    elif scope == "all" and (ctx.has(Perm.LEARNING_READ_ALL) or ctx.has(Perm.LEARNING_MANAGE)):
        pass
    elif scope == "team" and ctx.employee_id:
        cond.append(Enrolment.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    else:
        cond.append(Enrolment.employee_id == (ctx.employee_id or uuid.uuid4()))
    if course_id:
        cond.append(Enrolment.course_id == course_id)
    if status:
        cond.append(Enrolment.status == status)
    today = _today(db, ctx.tenant_id)
    if overdue:
        cond += [Enrolment.status.in_(("enrolled", "in_progress")), Enrolment.due_date < today]
    total = db.scalar(select(func.count()).select_from(Enrolment).where(*cond)) or 0
    rows = db.execute(
        select(Enrolment, Course, Employee.first_name, Employee.last_name)
        .join(Course, Course.id == Enrolment.course_id)
        .join(Employee, Employee.id == Enrolment.employee_id)
        .where(*cond)
        .order_by(Enrolment.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [_enrolment_out(e, c, f"{first} {last}", today) for e, c, first, last in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def team_dashboard(db: Session, ctx: AuthContext) -> dict:
    """Manager view: completion and overdue training across the reporting line (HR: company)."""
    _feature(db, ctx)
    cond: list[Any] = [Enrolment.tenant_id == ctx.tenant_id]
    if ctx.has(Perm.LEARNING_READ_ALL) or ctx.has(Perm.LEARNING_MANAGE):
        scope = "company"
    elif ctx.employee_id:
        scope = "team"
        cond.append(Enrolment.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    else:
        raise PermissionDeniedError("No team to show")
    today = _today(db, ctx.tenant_id)
    is_open = Enrolment.status.in_(("enrolled", "in_progress"))
    total, completed, open_, overdue = db.execute(
        select(
            func.count().filter(Enrolment.status != "cancelled"),
            func.count().filter(Enrolment.status == "completed"),
            func.count().filter(is_open),
            func.count().filter(and_(is_open, Enrolment.due_date < today)),
        ).where(*cond)
    ).one()
    by_course = db.execute(
        select(
            Course.title,
            func.count().filter(Enrolment.status != "cancelled"),
            func.count().filter(Enrolment.status == "completed"),
        )
        .join(Course, Course.id == Enrolment.course_id)
        .where(*cond)
        .group_by(Course.title)
        .order_by(func.count().desc())
        .limit(20)
    ).all()
    return {
        "scope": scope,
        "assigned": total,
        "completed": completed,
        "open": open_,
        "overdue": overdue,
        "completion_rate": round(100 * completed / total, 1) if total else None,
        "by_course": [{"course": t, "assigned": a, "completed": d} for t, a, d in by_course],
    }
