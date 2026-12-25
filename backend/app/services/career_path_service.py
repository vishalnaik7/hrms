"""Career paths (Phase 19, module 10).

HR (``performance:manage``) describes paths as steps from one designation to the next, with the
time in role and the latest rating the company expects; skill needs come from the target
designation's skill requirements. An employee sees the next steps from their own designation and
a checklist against their own records (time in role, latest calibrated rating, skill levels). The
checklist is guidance only: it never changes a designation, and "not met" or "unknown" is shown
as such rather than estimated. Employees can say they are interested in a step; their manager and
HR see it and can respond.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    AuditLog,
    CareerInterest,
    CareerPath,
    CareerPathStep,
    Designation,
    Employee,
    EmployeeSkill,
    PerformanceReview,
    SkillRequirement,
)
from app.services import approval_service, audit_service, notification_service
from app.services.schedule_service import local_today


def _now() -> datetime:
    return datetime.now(UTC)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.PERFORMANCE_MANAGE):
        raise PermissionDeniedError("You cannot manage career paths")


def _designations(db: Session, tenant_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(
        db.execute(
            select(Designation.id, Designation.title).where(Designation.tenant_id == tenant_id, Designation.id.in_(ids))
        )
        .tuples()
        .all()
    )


def _path(db: Session, ctx: AuthContext, path_id: uuid.UUID) -> CareerPath:
    p = db.scalar(select(CareerPath).where(CareerPath.id == path_id, CareerPath.tenant_id == ctx.tenant_id))
    if p is None:
        raise NotFoundError("Career path not found")
    return p


def _path_out(db: Session, p: CareerPath) -> dict[str, Any]:
    steps = list(
        db.scalars(select(CareerPathStep).where(CareerPathStep.path_id == p.id).order_by(CareerPathStep.position))
    )
    names = _designations(
        db, p.tenant_id, {s.from_designation_id for s in steps} | {s.to_designation_id for s in steps}
    )
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "status": p.status,
        "steps": [
            {
                "id": s.id,
                "from_designation_id": s.from_designation_id,
                "from_designation": names.get(s.from_designation_id),
                "to_designation_id": s.to_designation_id,
                "to_designation": names.get(s.to_designation_id),
                "min_months_in_role": s.min_months_in_role,
                "min_rating": s.min_rating,
                "expectations": s.expectations,
                "position": s.position,
            }
            for s in steps
        ],
        "updated_at": p.updated_at,
    }


def list_paths(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _manage(ctx)
    return [
        _path_out(db, p)
        for p in db.scalars(select(CareerPath).where(CareerPath.tenant_id == ctx.tenant_id).order_by(CareerPath.name))
    ]


def save_path(db: Session, ctx: AuthContext, path_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    name = data["name"].strip()
    if db.scalar(
        select(CareerPath.id).where(
            CareerPath.tenant_id == ctx.tenant_id, CareerPath.name == name, CareerPath.id != path_id
        )
    ):
        raise ConflictError("A career path with this name already exists", code="duplicate_name")
    if path_id is None:
        p = CareerPath(tenant_id=ctx.tenant_id, name=name, created_by=ctx.user_id)
        db.add(p)
    else:
        p = _path(db, ctx, path_id)
    p.name, p.description = name, (data.get("description") or "").strip() or None
    if data.get("status"):
        p.status = data["status"]
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="career_path.saved",
        resource_type="career_path",
        resource_id=p.id,
        metadata={"status": p.status},
    )
    db.commit()
    return _path_out(db, p)


def add_step(db: Session, ctx: AuthContext, path_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    p = _path(db, ctx, path_id)
    ids = {data["from_designation_id"], data["to_designation_id"]}
    if len(ids) != 2:
        raise ValidationFailedError("A step must lead to a different designation", code="same_designation")
    if len(_designations(db, ctx.tenant_id, ids)) != 2:
        raise NotFoundError("Designation not found")
    position = len(list(db.scalars(select(CareerPathStep.id).where(CareerPathStep.path_id == p.id))))
    try:
        with db.begin_nested():
            s = CareerPathStep(
                tenant_id=ctx.tenant_id,
                path_id=p.id,
                from_designation_id=data["from_designation_id"],
                to_designation_id=data["to_designation_id"],
                min_months_in_role=data.get("min_months_in_role") or 0,
                min_rating=data.get("min_rating"),
                expectations=(data.get("expectations") or "").strip() or None,
                position=position,
            )
            db.add(s)
            db.flush()
    except IntegrityError:
        raise ConflictError("This step is already in the path", code="duplicate_step") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="career_path.step_added",
        resource_type="career_path",
        resource_id=p.id,
        metadata={"step_id": str(s.id)},
    )
    db.commit()
    return _path_out(db, p)


def remove_step(db: Session, ctx: AuthContext, path_id: uuid.UUID, step_id: uuid.UUID) -> dict[str, Any]:
    _manage(ctx)
    p = _path(db, ctx, path_id)
    s = db.scalar(select(CareerPathStep).where(CareerPathStep.id == step_id, CareerPathStep.path_id == p.id))
    if s is None:
        raise NotFoundError("Step not found")
    db.delete(s)
    audit_service.record(
        db,
        ctx=ctx,
        action="career_path.step_removed",
        resource_type="career_path",
        resource_id=p.id,
        metadata={"step_id": str(step_id)},
    )
    db.commit()
    return _path_out(db, p)


# --- An employee's next steps -------------------------------------------------------------------


def _in_role_since(db: Session, emp: Employee) -> date:
    """When the current designation started: the last audited designation change, else joining."""
    last = db.scalar(
        select(AuditLog.created_at)
        .where(
            AuditLog.tenant_id == emp.tenant_id,
            AuditLog.resource_type == "employee",
            AuditLog.resource_id == str(emp.id),
            AuditLog.action == "employee.updated",
            AuditLog.meta.has_key("designation_id"),
        )
        .order_by(AuditLog.created_at.desc())
        .limit(1)
    )
    return last.date() if last else emp.date_of_joining


def _months(start: date, end: date) -> int:
    return max(0, (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0))


def _can_view(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> bool:
    if employee_id == ctx.employee_id:
        return True
    if ctx.has_any(Perm.PERFORMANCE_MANAGE, Perm.PERFORMANCE_READ_ALL):
        return True
    return ctx.has(Perm.EMPLOYEES_READ_TEAM) and approval_service.in_reporting_line(db, ctx, employee_id)


def next_steps(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None) -> dict[str, Any]:
    target = employee_id or ctx.employee_id
    if target is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, target)
    if not _can_view(db, ctx, emp.id):
        raise NotFoundError("Employee not found")
    today = local_today(db, ctx.tenant_id)
    since = _in_role_since(db, emp)
    months = _months(since, today)
    latest = db.execute(
        select(PerformanceReview.final_rating, PerformanceReview.updated_at)
        .where(
            PerformanceReview.tenant_id == ctx.tenant_id,
            PerformanceReview.employee_id == emp.id,
            PerformanceReview.status == "completed",
            PerformanceReview.final_rating.is_not(None),
        )
        .order_by(PerformanceReview.updated_at.desc())
        .limit(1)
    ).first()
    rating = latest[0] if latest else None
    skills = dict(
        db.execute(select(EmployeeSkill.skill, EmployeeSkill.level).where(EmployeeSkill.employee_id == emp.id))
        .tuples()
        .all()
    )
    current = _designations(db, ctx.tenant_id, {emp.designation_id}) if emp.designation_id else {}
    steps: list[dict[str, Any]] = []
    if emp.designation_id:
        rows = db.execute(
            select(CareerPathStep, CareerPath.name)
            .join(CareerPath, CareerPath.id == CareerPathStep.path_id)
            .where(
                CareerPathStep.tenant_id == ctx.tenant_id,
                CareerPathStep.from_designation_id == emp.designation_id,
                CareerPath.status == "active",
            )
            .order_by(CareerPath.name, CareerPathStep.position)
        ).all()
        names = _designations(db, ctx.tenant_id, {s.to_designation_id for s, _ in rows})
        reqs: dict[uuid.UUID, list[tuple[str, int]]] = {}
        for des_id, skill, level in db.execute(
            select(SkillRequirement.designation_id, SkillRequirement.skill, SkillRequirement.required_level).where(
                SkillRequirement.tenant_id == ctx.tenant_id,
                SkillRequirement.designation_id.in_({s.to_designation_id for s, _ in rows} or {uuid.UUID(int=0)}),
            )
        ).tuples():
            reqs.setdefault(des_id, []).append((skill, level))
        interests = {
            i.step_id: i
            for i in db.scalars(
                select(CareerInterest).where(CareerInterest.employee_id == emp.id, CareerInterest.status == "open")
            )
        }
        for s, path_name in rows:
            checks = [
                {
                    "item": "time_in_role",
                    "label": f"At least {s.min_months_in_role} months in the current role",
                    "status": "met" if months >= s.min_months_in_role else "not_met",
                    "detail": f"{months} months",
                }
            ]
            if s.min_rating is not None:
                checks.append(
                    {
                        "item": "rating",
                        "label": f"Latest final rating of at least {s.min_rating}",
                        "status": "unknown" if rating is None else ("met" if rating >= s.min_rating else "not_met"),
                        "detail": "No completed review yet" if rating is None else f"Latest: {rating}",
                    }
                )
            gaps = []
            for skill, level in sorted(reqs.get(s.to_designation_id, [])):
                have = skills.get(skill)
                checks.append(
                    {
                        "item": "skill",
                        "label": f"{skill} at level {level}",
                        "status": "unknown" if have is None else ("met" if have >= level else "not_met"),
                        "detail": "Not assessed yet" if have is None else f"Current level {have}",
                    }
                )
                if have is None or have < level:
                    gaps.append({"skill": skill, "required": level, "current": have})
            interest = interests.get(s.id)
            steps.append(
                {
                    "step_id": s.id,
                    "path": path_name,
                    "to_designation_id": s.to_designation_id,
                    "to_designation": names.get(s.to_designation_id),
                    "expectations": s.expectations,
                    "checks": checks,
                    "met": sum(1 for c in checks if c["status"] == "met"),
                    "total": len(checks),
                    "skill_gaps": gaps,
                    "interest": {"id": interest.id, "note": interest.note, "created_at": interest.created_at}
                    if interest
                    else None,
                }
            )
    return {
        "employee_id": emp.id,
        "employee_name": emp.full_name,
        "designation": current.get(emp.designation_id) if emp.designation_id else None,
        "in_role_since": since,
        "months_in_role": months,
        "latest_rating": rating,
        "steps": steps,
        "note": "Guidance only. Meeting every item does not mean a promotion, and promotions are decided by "
        "people through the usual process.",
    }


def express_interest(db: Session, ctx: AuthContext, step_id: uuid.UUID, note: str | None) -> dict[str, Any]:
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, ctx.employee_id)
    s = db.scalar(
        select(CareerPathStep)
        .join(CareerPath, CareerPath.id == CareerPathStep.path_id)
        .where(
            CareerPathStep.id == step_id,
            CareerPathStep.tenant_id == ctx.tenant_id,
            CareerPath.status == "active",
            CareerPathStep.from_designation_id == emp.designation_id,
        )
    )
    if s is None:
        raise NotFoundError("This step is not open to you")
    try:
        with db.begin_nested():
            i = CareerInterest(
                tenant_id=ctx.tenant_id, employee_id=emp.id, step_id=s.id, note=(note or "").strip() or None
            )
            db.add(i)
            db.flush()
    except IntegrityError:
        raise ConflictError(
            "You have already said you are interested in this step", code="duplicate_interest"
        ) from None
    manager_user = approval_service.manager_user(db, ctx.tenant_id, emp.id)
    if manager_user:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[manager_user],
            type="performance.career_interest",
            title=f"{emp.full_name} is interested in a next career step",
            body=None,
            resource_type="career_interest",
            resource_id=i.id,
            link="/career-paths?tab=interests",
            exclude_user=ctx.user_id,
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="career_path.interest",
        resource_type="career_interest",
        resource_id=i.id,
        metadata={"step_id": str(s.id)},
    )
    db.commit()
    return {"id": i.id, "status": i.status}


def withdraw_interest(db: Session, ctx: AuthContext, interest_id: uuid.UUID) -> dict[str, Any]:
    i = db.scalar(
        select(CareerInterest).where(CareerInterest.id == interest_id, CareerInterest.tenant_id == ctx.tenant_id)
    )
    if i is None or i.employee_id != ctx.employee_id:
        raise NotFoundError("Interest not found")
    if i.status == "open":
        i.status = "withdrawn"
        db.commit()
    return {"id": i.id, "status": i.status}


def list_interests(db: Session, ctx: AuthContext, status: str | None) -> list[dict[str, Any]]:
    """Interests from the reporting line (managers) or everyone (HR)."""
    conds: list[Any] = [CareerInterest.tenant_id == ctx.tenant_id]
    if ctx.has_any(Perm.PERFORMANCE_MANAGE, Perm.PERFORMANCE_READ_ALL):
        pass
    elif ctx.has(Perm.EMPLOYEES_READ_TEAM) and ctx.employee_id:
        from app.repositories.employee_repository import reporting_line_ids

        conds.append(CareerInterest.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    else:
        raise PermissionDeniedError("You cannot see career interests")
    if ctx.employee_id:
        conds.append(CareerInterest.employee_id != ctx.employee_id)
    if status:
        conds.append(CareerInterest.status == status)
    rows = db.execute(
        select(CareerInterest, Employee, CareerPathStep)
        .join(Employee, Employee.id == CareerInterest.employee_id)
        .join(CareerPathStep, CareerPathStep.id == CareerInterest.step_id)
        .where(*conds)
        .order_by(CareerInterest.created_at.desc())
        .limit(200)
    ).all()
    names = _designations(db, ctx.tenant_id, {s.to_designation_id for _, _, s in rows})
    return [
        {
            "id": i.id,
            "employee_id": e.id,
            "employee_name": e.full_name,
            "to_designation": names.get(s.to_designation_id),
            "note": i.note,
            "status": i.status,
            "response": i.response,
            "created_at": i.created_at,
            "responded_at": i.responded_at,
        }
        for i, e, s in rows
    ]


def respond(db: Session, ctx: AuthContext, interest_id: uuid.UUID, response: str) -> dict[str, Any]:
    i = db.scalar(
        select(CareerInterest).where(CareerInterest.id == interest_id, CareerInterest.tenant_id == ctx.tenant_id)
    )
    if i is None or i.employee_id == ctx.employee_id:
        raise NotFoundError("Interest not found")
    allowed = ctx.has(Perm.PERFORMANCE_MANAGE) or (
        ctx.has(Perm.EMPLOYEES_READ_TEAM) and approval_service.in_reporting_line(db, ctx, i.employee_id)
    )
    if not allowed:
        raise NotFoundError("Interest not found")
    if i.status != "open":
        raise ConflictError("This interest is closed", code="already_closed")
    i.status, i.response, i.responded_by, i.responded_at = "discussed", response.strip(), ctx.user_id, _now()
    user = approval_service.user_for_employee(db, ctx.tenant_id, i.employee_id)
    if user:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[user],
            type="performance.career_interest_response",
            title="Your career interest has a response",
            body=None,
            resource_type="career_interest",
            resource_id=i.id,
            link="/career-paths",
            exclude_user=ctx.user_id,
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="career_path.interest_responded",
        resource_type="career_interest",
        resource_id=i.id,
        metadata={},
    )
    db.commit()
    return {"id": i.id, "status": i.status}
