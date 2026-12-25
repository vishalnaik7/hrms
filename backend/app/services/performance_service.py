"""Performance management (Phase 14). Models and principles: ``app.models.performance``.

Who sees what (always inside the caller's company):
- the employee: their own goals, reviews (their self assessment always; the manager assessment and
  final rating only once the review is completed), feedback aggregated without names, and their
  improvement plans once active;
- managers: the goals, reviews and plans of their reporting line; only the direct manager recorded
  on a review writes its manager assessment;
- ``performance:read:all``: everything, including who gave 360 feedback;
- ``performance:manage``: cycles, calibration, plans for anyone, skill requirements.
Nobody calibrates or manages their own review. Every change is in the review history and/or the
audit log. Anything else returns 404 so other people's records cannot be probed.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Uuid, and_, delete, func, insert, literal, or_, select
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import PERF_GOALS, PERF_REVIEWS
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Department,
    Designation,
    Employee,
    EmployeeSkill,
    EmployeeStatus,
    Goal,
    ImprovementPlan,
    ImprovementPlanCheckin,
    KeyResult,
    MembershipStatus,
    PerformanceCycle,
    PerformanceReview,
    ReviewEvent,
    ReviewFeedback,
    SkillRequirement,
    TenantMembership,
    User,
)
from app.repositories.employee_repository import reporting_line_ids
from app.services import approval_service, audit_service, notification_service

FEEDBACK_MIN_RESPONSES = 3
MAX_FEEDBACK_REQUESTS = 10


def _now() -> datetime:
    return datetime.now(UTC)


# --- Access -----------------------------------------------------------------------------


def _employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


def relation(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> str | None:
    """'self', 'manager' (reporting line), 'hr' (read all) or None."""
    if ctx.employee_id == employee_id:
        return "self"
    if ctx.has(Perm.PERFORMANCE_READ_ALL) or ctx.has(Perm.PERFORMANCE_MANAGE):
        return "hr"
    if approval_service.in_reporting_line(db, ctx, employee_id):
        return "manager"
    return None


def _require_relation(db: Session, ctx: AuthContext, employee_id: uuid.UUID, what: str) -> str:
    rel = relation(db, ctx, employee_id)
    if rel is None:
        raise NotFoundError(f"{what} not found")
    return rel


def _require_writer(db: Session, ctx: AuthContext, employee_id: uuid.UUID, what: str) -> str:
    """Who may change an employee's goals and similar records: the employee, their reporting line,
    or ``performance:manage``. ``performance:read:all`` alone is read-only (an auditor role must not
    be able to edit goals)."""
    rel = _require_relation(db, ctx, employee_id, what)
    if rel == "self" or ctx.has(Perm.PERFORMANCE_MANAGE):
        return rel
    if rel == "manager" or approval_service.in_reporting_line(db, ctx, employee_id):
        return "manager"
    raise PermissionDeniedError(f"You can read but not change this {what.lower()}")


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.PERFORMANCE_MANAGE):
        raise PermissionDeniedError("You cannot manage performance cycles")


def _feature(db: Session, ctx: AuthContext, feature: str, *, write: bool = False) -> None:
    entitlements.ensure(db, ctx.tenant_id, feature, write=write)


def _skills_feature(db: Session, ctx: AuthContext, *, write: bool = False) -> None:
    """Skills and skill gaps serve both performance reviews and learning: either feature opens them."""
    from app.billing.features import LEARNING  # noqa: PLC0415

    ents = entitlements.load(db, ctx.tenant_id)
    for key in (PERF_REVIEWS, LEARNING):
        if entitlements.decide(db, ents, key, write=write).allowed:
            return
    entitlements.ensure(db, ctx.tenant_id, PERF_REVIEWS, write=write)  # raises with the usual details


def _names(db: Session, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_(ids)))}


# --- Goals and OKRs ---------------------------------------------------------------------


def _progress(krs: list[KeyResult]) -> int:
    if not krs:
        return 0
    parts = []
    for kr in krs:
        span = Decimal(kr.target_value) - Decimal(kr.start_value)
        done = (Decimal(kr.current_value) - Decimal(kr.start_value)) / span if span else Decimal(0)
        parts.append(max(Decimal(0), min(Decimal(1), done)))
    return int(round(sum(parts) / len(parts) * 100))


def _goal_out(db: Session, g: Goal, names: dict | None = None, krs: list[KeyResult] | None = None) -> dict:
    if krs is None:
        krs = list(db.scalars(select(KeyResult).where(KeyResult.goal_id == g.id).order_by(KeyResult.position)))
    names = names if names is not None else _names(db, {g.employee_id})
    return {
        "id": g.id,
        "employee_id": g.employee_id,
        "employee_name": names.get(g.employee_id),
        "cycle_id": g.cycle_id,
        "parent_goal_id": g.parent_goal_id,
        "title": g.title,
        "description": g.description,
        "weight": g.weight,
        "status": g.status,
        "progress": g.progress,
        "due_date": g.due_date,
        "completed_at": g.completed_at,
        "version": g.version,
        "key_results": [
            {
                "id": k.id,
                "title": k.title,
                "start_value": Decimal(k.start_value),
                "target_value": Decimal(k.target_value),
                "current_value": Decimal(k.current_value),
                "unit": k.unit,
            }
            for k in krs
        ],
    }


def list_goals(
    db: Session, ctx: AuthContext, *, employee_id: uuid.UUID | None, cycle_id: uuid.UUID | None, scope: str
) -> list[dict]:
    _feature(db, ctx, PERF_GOALS)
    cond: list[Any] = [Goal.tenant_id == ctx.tenant_id]
    if employee_id:
        _employee(db, ctx, employee_id)  # unknown or another company's employee: 404, like every read
        _require_relation(db, ctx, employee_id, "Employee")
        cond.append(Goal.employee_id == employee_id)
    elif scope == "team":
        if ctx.employee_id is None:
            return []
        cond.append(Goal.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    elif scope == "all" and (ctx.has(Perm.PERFORMANCE_READ_ALL) or ctx.has(Perm.PERFORMANCE_MANAGE)):
        pass
    else:
        if ctx.employee_id is None:
            return []
        cond.append(Goal.employee_id == ctx.employee_id)
    if cycle_id:
        cond.append(Goal.cycle_id == cycle_id)
    goals = db.scalars(select(Goal).where(*cond).order_by(Goal.created_at.desc()).limit(500)).all()
    names = _names(db, {g.employee_id for g in goals})
    # Key results of every listed goal in one query (was one query per goal).
    krs: dict[uuid.UUID, list[KeyResult]] = {g.id: [] for g in goals}
    if goals:
        for kr in db.scalars(
            select(KeyResult).where(KeyResult.goal_id.in_(list(krs))).order_by(KeyResult.goal_id, KeyResult.position)
        ):
            krs[kr.goal_id].append(kr)
    return [_goal_out(db, g, names, krs[g.id]) for g in goals]


def _check_parent(db: Session, ctx: AuthContext, parent_id: uuid.UUID | None, own_id: uuid.UUID | None = None) -> None:
    if parent_id is None:
        return
    if parent_id == own_id:
        raise ValidationFailedError("A goal cannot align to itself")
    if db.scalar(select(Goal.id).where(Goal.id == parent_id, Goal.tenant_id == ctx.tenant_id)) is None:
        raise ValidationFailedError("Unknown parent goal", details=[{"field": "parent_goal_id"}])


def _set_key_results(db: Session, ctx: AuthContext, g: Goal, items: list[dict]) -> None:
    existing = {k.id: k for k in db.scalars(select(KeyResult).where(KeyResult.goal_id == g.id))}
    keep: set[uuid.UUID] = set()
    for i, item in enumerate(items):
        if item["target_value"] == item.get("start_value", 0):
            raise ValidationFailedError("A key result's target must differ from its start value")
        kr = existing.get(item["id"]) if item.get("id") else None
        if kr is None:
            kr = KeyResult(tenant_id=ctx.tenant_id, goal_id=g.id)
            db.add(kr)
        kr.title, kr.unit, kr.position = item["title"], item.get("unit"), i
        kr.start_value, kr.target_value = item.get("start_value", 0), item["target_value"]
        kr.current_value = item.get("current_value", kr.current_value or item.get("start_value", 0))
        db.flush()
        keep.add(kr.id)
    for kid, kr in existing.items():
        if kid not in keep:
            db.delete(kr)
    db.flush()
    krs = db.scalars(select(KeyResult).where(KeyResult.goal_id == g.id)).all()
    if krs:
        g.progress = _progress(list(krs))


def create_goal(db: Session, ctx: AuthContext, data: dict) -> dict:
    _feature(db, ctx, PERF_GOALS, write=True)
    employee_id = data.get("employee_id") or ctx.employee_id
    if employee_id is None:
        raise ValidationFailedError("Choose the employee")
    _employee(db, ctx, employee_id)
    _require_writer(db, ctx, employee_id, "Employee")
    _check_parent(db, ctx, data.get("parent_goal_id"))
    if data.get("cycle_id") and not db.scalar(
        select(PerformanceCycle.id).where(
            PerformanceCycle.id == data["cycle_id"], PerformanceCycle.tenant_id == ctx.tenant_id
        )
    ):
        raise ValidationFailedError("Unknown cycle", details=[{"field": "cycle_id"}])
    g = Goal(
        tenant_id=ctx.tenant_id,
        employee_id=employee_id,
        cycle_id=data.get("cycle_id"),
        parent_goal_id=data.get("parent_goal_id"),
        title=data["title"],
        description=data.get("description") or "",
        weight=data.get("weight", 0),
        due_date=data.get("due_date"),
        status="active",
        created_by=ctx.user_id,
    )
    db.add(g)
    db.flush()
    _set_key_results(db, ctx, g, data.get("key_results") or [])
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.goal_created",
        resource_type="goal",
        resource_id=g.id,
        metadata={"employee_id": str(employee_id)},
    )
    db.commit()
    return _goal_out(db, g)


def _goal(db: Session, ctx: AuthContext, goal_id: uuid.UUID, *, lock: bool = False) -> tuple[Goal, str]:
    stmt = select(Goal).where(Goal.id == goal_id, Goal.tenant_id == ctx.tenant_id)
    g = db.scalar(stmt.with_for_update() if lock else stmt)
    if g is None:
        raise NotFoundError("Goal not found")
    return g, _require_relation(db, ctx, g.employee_id, "Goal")


def update_goal(db: Session, ctx: AuthContext, goal_id: uuid.UUID, data: dict) -> dict:
    _feature(db, ctx, PERF_GOALS, write=True)
    g, _rel = _goal(db, ctx, goal_id, lock=True)
    _require_writer(db, ctx, g.employee_id, "Goal")
    if data.get("version") is not None and data["version"] != g.version:
        raise ConflictError("The goal changed meanwhile; reload it", code="stale_version")
    reopening = data.get("status") == "active"
    if g.status in ("completed", "cancelled") and not reopening and set(data) - {"version", "status"}:
        raise ConflictError("A closed goal cannot be edited; reopen it first", code="closed")
    for field in ("title", "description", "weight", "due_date"):
        if field in data and data[field] is not None:
            setattr(g, field, data[field])
    if "parent_goal_id" in data:
        _check_parent(db, ctx, data["parent_goal_id"], g.id)
        g.parent_goal_id = data["parent_goal_id"]
    if "key_results" in data and data["key_results"] is not None:
        _set_key_results(db, ctx, g, data["key_results"])
    elif "progress" in data and data["progress"] is not None:
        if db.scalar(select(func.count()).where(KeyResult.goal_id == g.id)):
            raise ValidationFailedError("Progress of an OKR comes from its key results")
        g.progress = data["progress"]
    if "status" in data and data["status"]:
        g.status = data["status"]
        g.completed_at = _now() if g.status == "completed" else None
        if g.status == "completed":
            g.progress = 100 if not db.scalar(select(func.count()).where(KeyResult.goal_id == g.id)) else g.progress
    g.version += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.goal_updated",
        resource_type="goal",
        resource_id=g.id,
        metadata={"fields": sorted(k for k in data if k != "version")},
    )
    db.commit()
    return _goal_out(db, g)


# --- Cycles -----------------------------------------------------------------------------


def _cycle_out(db: Session, c: PerformanceCycle) -> dict:
    counts: dict[str, int] = dict(
        db.execute(
            select(PerformanceReview.status, func.count())
            .where(PerformanceReview.cycle_id == c.id)
            .group_by(PerformanceReview.status)
        )
        .tuples()
        .all()
    )
    return {
        "id": c.id,
        "name": c.name,
        "kind": c.kind,
        "period_start": c.period_start,
        "period_end": c.period_end,
        "self_review_due": c.self_review_due,
        "manager_review_due": c.manager_review_due,
        "status": c.status,
        "competencies": c.competencies,
        "department_ids": c.department_ids,
        "reviews": {k: int(v) for k, v in counts.items()},
    }


def _cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, *, lock: bool = False) -> PerformanceCycle:
    stmt = select(PerformanceCycle).where(PerformanceCycle.id == cycle_id, PerformanceCycle.tenant_id == ctx.tenant_id)
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Cycle not found")
    return c


def list_cycles(db: Session, ctx: AuthContext) -> list[dict]:
    _feature(db, ctx, PERF_REVIEWS)
    cond: list[Any] = [PerformanceCycle.tenant_id == ctx.tenant_id]
    if not ctx.has(Perm.PERFORMANCE_MANAGE):
        cond.append(PerformanceCycle.status != "draft")
    rows = db.scalars(select(PerformanceCycle).where(*cond).order_by(PerformanceCycle.period_start.desc())).all()
    return [_cycle_out(db, c) for c in rows]


def _validate_cycle(db: Session, ctx: AuthContext, data: dict) -> None:
    if data["period_end"] < data["period_start"]:
        raise ValidationFailedError("The period ends before it starts")
    keys = [c["key"] for c in data.get("competencies") or []]
    if len(keys) != len(set(keys)):
        raise ValidationFailedError("Competency keys must be unique")
    for dep in data.get("department_ids") or []:
        if not db.scalar(select(Department.id).where(Department.id == dep, Department.tenant_id == ctx.tenant_id)):
            raise ValidationFailedError("Unknown department", details=[{"field": "department_ids"}])


def save_cycle(db: Session, ctx: AuthContext, data: dict, cycle_id: uuid.UUID | None = None) -> dict:
    _manage(ctx)
    _feature(db, ctx, PERF_REVIEWS, write=True)
    _validate_cycle(db, ctx, data)
    if cycle_id:
        c = _cycle(db, ctx, cycle_id, lock=True)
        if c.status != "draft":
            raise ConflictError("Only a draft cycle can be edited", code="not_draft")
    else:
        c = PerformanceCycle(tenant_id=ctx.tenant_id, created_by=ctx.user_id, status="draft")
        db.add(c)
    for k in ("name", "kind", "period_start", "period_end", "self_review_due", "manager_review_due"):
        setattr(c, k, data.get(k))
    c.competencies = [dict(x) for x in data.get("competencies") or []]
    c.department_ids = [str(x) for x in data.get("department_ids") or []]
    db.flush()
    audit_service.record(
        db, ctx=ctx, action="performance.cycle_saved", resource_type="performance_cycle", resource_id=c.id
    )
    db.commit()
    return _cycle_out(db, c)


def _event(
    db: Session, ctx: AuthContext | None, r: PerformanceReview, action: str, from_s: str | None, note: str | None = None
) -> None:
    db.add(
        ReviewEvent(
            tenant_id=r.tenant_id,
            review_id=r.id,
            actor_user_id=ctx.user_id if ctx else None,
            action=action,
            from_status=from_s,
            to_status=r.status,
            note=note,
        )
    )


def cycle_action(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, action: str) -> dict:
    """launch (draft → active: one review per active employee in scope), calibrate (active →
    calibration), close (calibration → closed)."""
    _manage(ctx)
    _feature(db, ctx, PERF_REVIEWS, write=True)
    c = _cycle(db, ctx, cycle_id, lock=True)
    allowed = {
        "launch": ("draft", "active"),
        "calibrate": ("active", "calibration"),
        "close": ("calibration", "closed"),
    }
    if action not in allowed:
        raise NotFoundError("Unknown action")
    source, target = allowed[action]
    if c.status != source:
        raise ConflictError(f"A {c.status} cycle cannot be {action}ed", code="invalid_transition")
    if action == "launch":
        cond = [
            Employee.tenant_id == ctx.tenant_id,
            Employee.archived_at.is_(None),
            Employee.status != EmployeeStatus.EXITED,
        ]
        if c.department_ids:
            cond.append(Employee.department_id.in_([uuid.UUID(d) for d in c.department_ids]))
        # One INSERT … SELECT: launching for 50,000 employees is a single statement.
        db.execute(
            insert(PerformanceReview).from_select(
                ["id", "tenant_id", "cycle_id", "employee_id", "manager_employee_id", "status"],
                select(
                    func.gen_random_uuid(),
                    Employee.tenant_id,
                    literal(c.id, Uuid),
                    Employee.id,
                    Employee.manager_id,
                    literal("self_review"),
                ).where(*cond),
            )
        )
        db.flush()
        users = db.scalars(
            select(TenantMembership.user_id)
            .join(PerformanceReview, PerformanceReview.employee_id == TenantMembership.employee_id)
            .where(
                PerformanceReview.cycle_id == c.id,
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        ).all()
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=users,
            type="performance.cycle_launched",
            title=f"Performance review {c.name}: your self assessment is open",
            resource_type="performance_cycle",
            resource_id=c.id,
            link="/performance",
            dedupe_key=f"perf-launch:{c.id}",
        )
    if action == "close":
        open_reviews = db.scalar(
            select(func.count()).where(PerformanceReview.cycle_id == c.id, PerformanceReview.status != "completed")
        )
        if open_reviews:
            raise ConflictError(f"{open_reviews} reviews are not completed yet", code="reviews_open")
    c.status = target
    audit_service.record(
        db, ctx=ctx, action=f"performance.cycle_{action}", resource_type="performance_cycle", resource_id=c.id
    )
    db.commit()
    return _cycle_out(db, c)


# --- Reviews ----------------------------------------------------------------------------


def _review(
    db: Session, ctx: AuthContext, review_id: uuid.UUID, *, lock: bool = False
) -> tuple[PerformanceReview, str]:
    stmt = select(PerformanceReview).where(
        PerformanceReview.id == review_id, PerformanceReview.tenant_id == ctx.tenant_id
    )
    r = db.scalar(stmt.with_for_update() if lock else stmt)
    if r is None:
        raise NotFoundError("Review not found")
    rel = relation(db, ctx, r.employee_id)
    if rel is None and r.manager_employee_id == ctx.employee_id and ctx.employee_id is not None:
        rel = "manager"
    if rel is None:
        raise NotFoundError("Review not found")
    return r, rel


def _feedback_view(db: Session, r: PerformanceReview, rel: str) -> dict:
    rows = db.execute(
        select(ReviewFeedback, User.full_name)
        .join(User, User.id == ReviewFeedback.reviewer_user_id)
        .where(ReviewFeedback.review_id == r.id)
        .order_by(ReviewFeedback.created_at)
    ).all()
    submitted = [f for f, _n in rows if f.status == "submitted"]
    out: dict[str, Any] = {
        "requested": len(rows),
        "submitted": len(submitted),
        "min_responses": FEEDBACK_MIN_RESPONSES,
        "visible": rel == "hr" or len(submitted) >= FEEDBACK_MIN_RESPONSES,
        "averages": {},
        "comments": [],
        "reviewers": None,
    }
    if out["visible"]:
        sums: dict[str, list[int]] = {}
        for f in submitted:
            for k, v in (f.ratings or {}).items():
                sums.setdefault(k, []).append(int(v))
        out["averages"] = {k: round(sum(v) / len(v), 2) for k, v in sums.items()}
        # Sorted, not in submission order, so the order cannot reveal who wrote what.
        out["comments"] = sorted(f.comments for f in submitted if f.comments)
    if rel == "hr":
        out["reviewers"] = [
            {"name": name, "relationship": f.relationship, "status": f.status, "submitted_at": f.submitted_at}
            for f, name in rows
        ]
    return out


def review_out(db: Session, ctx: AuthContext, r: PerformanceReview, rel: str) -> dict:
    c = db.get_one(PerformanceCycle, r.cycle_id)
    names = _names(db, {r.employee_id, r.manager_employee_id})
    done = r.status == "completed"
    is_subject = rel == "self"
    show_manager = not is_subject or done
    history = db.scalars(
        select(ReviewEvent).where(ReviewEvent.review_id == r.id).order_by(ReviewEvent.created_at, ReviewEvent.id)
    ).all()
    return {
        "id": r.id,
        "cycle": {"id": c.id, "name": c.name, "status": c.status, "competencies": c.competencies},
        "employee_id": r.employee_id,
        "employee_name": names.get(r.employee_id),
        "manager_employee_id": r.manager_employee_id,
        "manager_name": names.get(r.manager_employee_id),
        "status": r.status,
        "my_role": rel,
        "self_assessment": r.self_assessment if (is_subject or r.self_submitted_at) else None,
        "self_submitted_at": r.self_submitted_at,
        "manager_assessment": r.manager_assessment if show_manager else None,
        "manager_rating": r.manager_rating if show_manager else None,
        "manager_submitted_at": r.manager_submitted_at,
        "final_rating": r.final_rating if (not is_subject or done) else None,
        "calibration_note": r.calibration_note if rel == "hr" else None,
        "acknowledged_at": r.acknowledged_at,
        "version": r.version,
        "feedback": _feedback_view(db, r, rel),
        "history": [
            {"action": h.action, "from_status": h.from_status, "to_status": h.to_status, "at": h.created_at}
            for h in history
        ],
    }


def list_reviews(
    db: Session,
    ctx: AuthContext,
    *,
    cycle_id: uuid.UUID | None,
    scope: str,
    status: str | None,
    page: int,
    page_size: int,
) -> dict:
    _feature(db, ctx, PERF_REVIEWS)
    cond: list[Any] = [PerformanceReview.tenant_id == ctx.tenant_id]
    if scope == "all" and (ctx.has(Perm.PERFORMANCE_READ_ALL) or ctx.has(Perm.PERFORMANCE_MANAGE)):
        pass
    elif scope == "team":
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        cond.append(
            or_(
                PerformanceReview.manager_employee_id == ctx.employee_id,
                PerformanceReview.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
            )
        )
    else:
        cond.append(PerformanceReview.employee_id == (ctx.employee_id or uuid.uuid4()))
    if cycle_id:
        cond.append(PerformanceReview.cycle_id == cycle_id)
    if status:
        cond.append(PerformanceReview.status == status)
    total = db.scalar(select(func.count()).select_from(PerformanceReview).where(*cond)) or 0
    rows = db.execute(
        select(PerformanceReview, PerformanceCycle.name, Employee.first_name, Employee.last_name)
        .join(PerformanceCycle, PerformanceCycle.id == PerformanceReview.cycle_id)
        .join(Employee, Employee.id == PerformanceReview.employee_id)
        .where(*cond)
        .order_by(PerformanceCycle.period_start.desc(), Employee.first_name, Employee.last_name)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    own = scope not in ("all", "team")
    items = [
        {
            "id": r.id,
            "cycle_id": r.cycle_id,
            "cycle_name": cname,
            "employee_id": r.employee_id,
            "employee_name": f"{first} {last}",
            "status": r.status,
            "manager_rating": None if own and r.status != "completed" else r.manager_rating,
            "final_rating": None if own and r.status != "completed" else r.final_rating,
        }
        for r, cname, first, last in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_review(db: Session, ctx: AuthContext, review_id: uuid.UUID) -> dict:
    _feature(db, ctx, PERF_REVIEWS)
    r, rel = _review(db, ctx, review_id)
    return review_out(db, ctx, r, rel)


def _check_competencies(c: PerformanceCycle, ratings: dict[str, int]) -> None:
    keys = {x["key"] for x in c.competencies or []}
    unknown = set(ratings) - keys
    if unknown:
        raise ValidationFailedError("Unknown competencies: " + ", ".join(sorted(unknown)))
    if keys and set(ratings) != keys:
        raise ValidationFailedError("Rate every competency of this cycle")


def submit_self(db: Session, ctx: AuthContext, review_id: uuid.UUID, data: dict) -> dict:
    _feature(db, ctx, PERF_REVIEWS, write=True)
    r, rel = _review(db, ctx, review_id, lock=True)
    if rel != "self":
        raise PermissionDeniedError("Only the employee writes the self assessment")
    c = db.get_one(PerformanceCycle, r.cycle_id)
    if c.status != "active" or r.status != "self_review":
        raise ConflictError("The self assessment is closed", code="invalid_transition")
    _check_competencies(c, data["competencies"])
    r.self_assessment = {"summary": data["summary"], "competencies": data["competencies"]}
    r.self_submitted_at, r.status, r.version = _now(), "manager_review", r.version + 1
    _event(db, ctx, r, "self_submitted", "self_review")
    mgr_user = (
        approval_service.user_for_employee(db, ctx.tenant_id, r.manager_employee_id) if r.manager_employee_id else None
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[mgr_user],
        type="performance.self_submitted",
        title="A self assessment is ready for your review",
        resource_type="performance_review",
        resource_id=r.id,
        link=f"/performance/reviews/{r.id}",
        dedupe_key=f"perf-self:{r.id}",
    )
    db.commit()
    return review_out(db, ctx, r, rel)


def submit_manager(db: Session, ctx: AuthContext, review_id: uuid.UUID, data: dict) -> dict:
    _feature(db, ctx, PERF_REVIEWS, write=True)
    r, rel = _review(db, ctx, review_id, lock=True)
    direct = ctx.employee_id is not None and r.manager_employee_id == ctx.employee_id
    no_manager_hr = r.manager_employee_id is None and ctx.has(Perm.PERFORMANCE_MANAGE) and rel == "hr"
    if not (direct or no_manager_hr) or rel == "self":
        raise PermissionDeniedError("Only the employee's manager writes the manager assessment")
    c = db.get_one(PerformanceCycle, r.cycle_id)
    if c.status != "active" or r.status != "manager_review":
        raise ConflictError("The manager assessment is not open", code="invalid_transition")
    _check_competencies(c, data["competencies"])
    r.manager_assessment = {"summary": data["summary"], "competencies": data["competencies"]}
    r.manager_rating, r.manager_submitted_at = data["rating"], _now()
    r.status, r.version = "calibration", r.version + 1
    _event(db, ctx, r, "manager_submitted", "manager_review")
    audit_service.record(
        db, ctx=ctx, action="performance.manager_assessed", resource_type="performance_review", resource_id=r.id
    )
    db.commit()
    return review_out(db, ctx, r, rel if rel != "self" else "manager")


def calibrate(db: Session, ctx: AuthContext, review_id: uuid.UUID, final_rating: int, note: str | None) -> dict:
    """HR sets the final rating. A change from the manager's rating needs a reason."""
    _manage(ctx)
    _feature(db, ctx, PERF_REVIEWS, write=True)
    r, rel = _review(db, ctx, review_id, lock=True)
    if rel == "self":
        raise PermissionDeniedError("You cannot calibrate your own review", code="self_approval")
    c = db.get_one(PerformanceCycle, r.cycle_id)
    if c.status not in ("active", "calibration") or r.status not in ("calibration", "completed"):
        raise ConflictError("This review is not ready for calibration", code="invalid_transition")
    if final_rating != r.manager_rating and not (note and note.strip()):
        raise ValidationFailedError("Explain why the final rating differs from the manager's rating")
    previous = r.status
    before = r.final_rating
    r.final_rating, r.calibration_note = final_rating, (note or None)
    r.calibrated_by, r.calibrated_at = ctx.user_id, _now()
    r.status, r.version = "completed", r.version + 1
    _event(db, ctx, r, "calibrated", previous, note)
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.calibrated",
        resource_type="performance_review",
        resource_id=r.id,
        metadata={"manager_rating": r.manager_rating, "final_rating": final_rating, "previous_final": before},
    )
    emp_user = approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[emp_user],
        type="performance.review_completed",
        title="Your performance review is complete",
        resource_type="performance_review",
        resource_id=r.id,
        link=f"/performance/reviews/{r.id}",
        dedupe_key=f"perf-done:{r.id}:{r.version}",
    )
    db.commit()
    return review_out(db, ctx, r, rel)


def acknowledge(db: Session, ctx: AuthContext, review_id: uuid.UUID) -> dict:
    _feature(db, ctx, PERF_REVIEWS, write=True)
    r, rel = _review(db, ctx, review_id, lock=True)
    if rel != "self" or r.status != "completed":
        raise ConflictError("Only a completed review can be acknowledged by its employee", code="invalid_transition")
    if r.acknowledged_at is None:
        r.acknowledged_at = _now()
        _event(db, ctx, r, "acknowledged", r.status)
        db.commit()
    return review_out(db, ctx, r, rel)


def calibration_view(db: Session, ctx: AuthContext, cycle_id: uuid.UUID) -> dict:
    """Rating distribution (manager vs final) overall and per department, for calibration."""
    if not (ctx.has(Perm.PERFORMANCE_MANAGE) or ctx.has(Perm.PERFORMANCE_READ_ALL)):
        raise PermissionDeniedError("You cannot view calibration")
    _feature(db, ctx, PERF_REVIEWS)
    c = _cycle(db, ctx, cycle_id)
    base = [PerformanceReview.cycle_id == c.id, PerformanceReview.tenant_id == ctx.tenant_id]
    manager: dict[int | None, int] = dict(
        db.execute(
            select(PerformanceReview.manager_rating, func.count())
            .where(*base, PerformanceReview.manager_rating.is_not(None))
            .group_by(PerformanceReview.manager_rating)
        )
        .tuples()
        .all()
    )
    final: dict[int | None, int] = dict(
        db.execute(
            select(PerformanceReview.final_rating, func.count())
            .where(*base, PerformanceReview.final_rating.is_not(None))
            .group_by(PerformanceReview.final_rating)
        )
        .tuples()
        .all()
    )
    by_dept = db.execute(
        select(
            func.coalesce(Department.name, "No department"),
            func.count(),
            func.avg(PerformanceReview.manager_rating),
            func.avg(PerformanceReview.final_rating),
        )
        .select_from(PerformanceReview)
        .join(Employee, Employee.id == PerformanceReview.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*base)
        .group_by(Department.name)
        .order_by(Department.name)
    ).all()
    return {
        "cycle_id": c.id,
        "manager_distribution": {str(k): int(v) for k, v in manager.items()},
        "final_distribution": {str(k): int(v) for k, v in final.items()},
        "by_department": [
            {
                "department": d,
                "reviews": int(n),
                "avg_manager_rating": round(float(m), 2) if m is not None else None,
                "avg_final_rating": round(float(f), 2) if f is not None else None,
            }
            for d, n, m, f in by_dept
        ],
        "changed_in_calibration": db.scalar(
            select(func.count()).where(
                *base,
                PerformanceReview.final_rating.is_not(None),
                PerformanceReview.final_rating != PerformanceReview.manager_rating,
            )
        )
        or 0,
    }


# --- 360 feedback -----------------------------------------------------------------------


def request_feedback(
    db: Session, ctx: AuthContext, review_id: uuid.UUID, user_ids: list[uuid.UUID], relationship: str
) -> dict:
    _feature(db, ctx, PERF_REVIEWS, write=True)
    r, rel = _review(db, ctx, review_id, lock=True)
    if rel == "hr" and not (
        ctx.has(Perm.PERFORMANCE_MANAGE)
        or (ctx.employee_id is not None and r.manager_employee_id == ctx.employee_id)
        or approval_service.in_reporting_line(db, ctx, r.employee_id)
    ):
        raise PermissionDeniedError("You can read but not change this review")
    c = db.get_one(PerformanceCycle, r.cycle_id)
    if c.status != "active":
        raise ConflictError("Feedback can be requested while the cycle is active", code="invalid_transition")
    subject_user = approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)
    existing = db.scalar(select(func.count()).where(ReviewFeedback.review_id == r.id)) or 0
    if existing + len(user_ids) > MAX_FEEDBACK_REQUESTS:
        raise ValidationFailedError(f"At most {MAX_FEEDBACK_REQUESTS} people can give feedback for one review")
    active = set(
        db.scalars(
            select(TenantMembership.user_id).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.user_id.in_(user_ids),
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
    )
    added = 0
    for uid in dict.fromkeys(user_ids):
        if uid not in active:
            raise ValidationFailedError("Feedback can only be requested from active colleagues")
        if uid == subject_user:
            raise ValidationFailedError("The employee cannot give 360 feedback on their own review")
        if db.scalar(
            select(ReviewFeedback.id).where(ReviewFeedback.review_id == r.id, ReviewFeedback.reviewer_user_id == uid)
        ):
            continue
        db.add(
            ReviewFeedback(
                tenant_id=ctx.tenant_id,
                review_id=r.id,
                reviewer_user_id=uid,
                relationship=relationship,
                requested_by=ctx.user_id,
            )
        )
        added += 1
    db.flush()
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=list(active),
        type="performance.feedback_requested",
        title="A colleague asked for your feedback",
        resource_type="performance_review",
        resource_id=r.id,
        link="/performance?tab=feedback",
        dedupe_key=f"perf-fb:{r.id}",
        exclude_user=ctx.user_id,
    )
    _event(db, ctx, r, "feedback_requested", r.status, f"{added} people")
    db.commit()
    return review_out(db, ctx, r, rel)


def feedback_candidates(db: Session, ctx: AuthContext, review_id: uuid.UUID, q: str) -> list[dict]:
    """Active colleagues to ask for 360 feedback: name and department only, at most 20, needs at
    least 2 characters (no browsing the whole company)."""
    r, _rel = _review(db, ctx, review_id)
    term = q.strip().replace("%", "").replace("_", "")
    if len(term) < 2:
        return []
    like = f"%{term}%"
    rows = db.execute(
        select(TenantMembership.user_id, Employee.first_name, Employee.last_name, Department.name)
        .join(Employee, Employee.id == TenantMembership.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
            Employee.id != r.employee_id,
            or_(Employee.first_name.ilike(like), Employee.last_name.ilike(like)),
        )
        .order_by(Employee.first_name, Employee.last_name)
        .limit(20)
    ).all()
    return [{"user_id": uid, "name": f"{f} {last}", "department": d} for uid, f, last, d in rows]


def my_feedback_requests(db: Session, ctx: AuthContext) -> list[dict]:
    _feature(db, ctx, PERF_REVIEWS)
    rows = db.execute(
        select(ReviewFeedback, PerformanceReview, PerformanceCycle, Employee.first_name, Employee.last_name)
        .join(PerformanceReview, PerformanceReview.id == ReviewFeedback.review_id)
        .join(PerformanceCycle, PerformanceCycle.id == PerformanceReview.cycle_id)
        .join(Employee, Employee.id == PerformanceReview.employee_id)
        .where(ReviewFeedback.tenant_id == ctx.tenant_id, ReviewFeedback.reviewer_user_id == ctx.user_id)
        .order_by(ReviewFeedback.created_at.desc())
        .limit(200)
    ).all()
    return [
        {
            "id": f.id,
            "review_id": r.id,
            "employee_name": f"{first} {last}",
            "cycle_name": c.name,
            "cycle_status": c.status,
            "competencies": c.competencies,
            "relationship": f.relationship,
            "status": f.status,
            "submitted_at": f.submitted_at,
        }
        for f, r, c, first, last in rows
    ]


def answer_feedback(db: Session, ctx: AuthContext, feedback_id: uuid.UUID, data: dict | None) -> dict:
    """Submit (``data``) or decline (``None``) a feedback request addressed to the caller."""
    _feature(db, ctx, PERF_REVIEWS, write=True)
    f = db.scalar(
        select(ReviewFeedback)
        .where(
            ReviewFeedback.id == feedback_id,
            ReviewFeedback.tenant_id == ctx.tenant_id,
            ReviewFeedback.reviewer_user_id == ctx.user_id,
        )
        .with_for_update()
    )
    if f is None:
        raise NotFoundError("Feedback request not found")
    if f.status != "requested":
        raise ConflictError("This request was already answered", code="already_answered")
    r = db.get_one(PerformanceReview, f.review_id)
    c = db.get_one(PerformanceCycle, r.cycle_id)
    if c.status != "active":
        raise ConflictError("The cycle no longer accepts feedback", code="closed")
    if data is None:
        f.status = "declined"
    else:
        _check_competencies(c, data["ratings"])
        f.ratings, f.comments = data["ratings"], (data.get("comments") or None)
        f.status, f.submitted_at = "submitted", _now()
    db.commit()
    return {"id": f.id, "status": f.status}


# --- Improvement plans ------------------------------------------------------------------


def _plan_checkins(db: Session, plan_ids: list[uuid.UUID]) -> dict[uuid.UUID, list]:
    out: dict[uuid.UUID, list] = {pid: [] for pid in plan_ids}
    if plan_ids:
        for c, name in db.execute(
            select(ImprovementPlanCheckin, User.full_name)
            .outerjoin(User, User.id == ImprovementPlanCheckin.author_user_id)
            .where(ImprovementPlanCheckin.plan_id.in_(plan_ids))
            .order_by(ImprovementPlanCheckin.id)
        ):
            out[c.plan_id].append((c, name))
    return out


def _plan_out(
    db: Session, p: ImprovementPlan, rel: str, *, names: dict | None = None, checkins: list | None = None
) -> dict:
    if checkins is None:
        checkins = _plan_checkins(db, [p.id])[p.id]
    if names is None:
        names = _names(db, {p.employee_id})
    return {
        "id": p.id,
        "employee_id": p.employee_id,
        "employee_name": names.get(p.employee_id),
        "review_id": p.review_id,
        "reason": p.reason,
        "objectives": p.objectives,
        "start_date": p.start_date,
        "end_date": p.end_date,
        "status": p.status,
        "outcome_note": p.outcome_note,
        "employee_acknowledged_at": p.employee_acknowledged_at,
        "my_role": rel,
        "checkins": [{"author": name, "note": c.note, "at": c.created_at} for c, name in checkins],
    }


def _plan(db: Session, ctx: AuthContext, plan_id: uuid.UUID, *, lock: bool = False) -> tuple[ImprovementPlan, str]:
    stmt = select(ImprovementPlan).where(ImprovementPlan.id == plan_id, ImprovementPlan.tenant_id == ctx.tenant_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None:
        raise NotFoundError("Plan not found")
    rel = relation(db, ctx, p.employee_id)
    if rel is None or (rel == "self" and p.status == "draft"):
        raise NotFoundError("Plan not found")
    return p, rel


def _can_own_plans(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> None:
    rel = relation(db, ctx, employee_id)
    if rel == "self":
        raise PermissionDeniedError("Only HR or the employee's manager manages improvement plans")
    if ctx.has(Perm.PERFORMANCE_MANAGE) or rel == "manager":
        return
    # A read-all user who is also in the employee's reporting line still manages as their manager.
    if rel == "hr" and approval_service.in_reporting_line(db, ctx, employee_id):
        return
    raise PermissionDeniedError("Only HR or the employee's manager manages improvement plans")


def get_plan(db: Session, ctx: AuthContext, plan_id: uuid.UUID) -> dict:
    _feature(db, ctx, PERF_REVIEWS)
    p, rel = _plan(db, ctx, plan_id)
    return _plan_out(db, p, rel)


def list_plans(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None) -> list[dict]:
    _feature(db, ctx, PERF_REVIEWS)
    cond: list[Any] = [ImprovementPlan.tenant_id == ctx.tenant_id]
    if employee_id:
        _employee(db, ctx, employee_id)
        rel = _require_relation(db, ctx, employee_id, "Employee")
        cond.append(ImprovementPlan.employee_id == employee_id)
        if rel == "self":
            cond.append(ImprovementPlan.status != "draft")
    elif ctx.has(Perm.PERFORMANCE_READ_ALL) or ctx.has(Perm.PERFORMANCE_MANAGE):
        pass
    elif ctx.employee_id:
        cond.append(
            or_(
                and_(ImprovementPlan.employee_id == ctx.employee_id, ImprovementPlan.status != "draft"),
                ImprovementPlan.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
            )
        )
    else:
        return []
    plans = db.scalars(
        select(ImprovementPlan).where(*cond).order_by(ImprovementPlan.created_at.desc()).limit(200)
    ).all()
    # Names and check-ins for all listed plans in two queries (was three queries per plan). The
    # role is only "self" for the caller's own plans; anything else listed is reachable as HR or
    # as a manager, and both see the same fields.
    names = _names(db, {p.employee_id for p in plans})
    checkins = _plan_checkins(db, [p.id for p in plans])
    hr = ctx.has(Perm.PERFORMANCE_READ_ALL) or ctx.has(Perm.PERFORMANCE_MANAGE)
    return [
        _plan_out(
            db,
            p,
            "self" if p.employee_id == ctx.employee_id else ("hr" if hr else "manager"),
            names=names,
            checkins=checkins[p.id],
        )
        for p in plans
    ]


def create_plan(db: Session, ctx: AuthContext, data: dict) -> dict:
    _feature(db, ctx, PERF_REVIEWS, write=True)
    _employee(db, ctx, data["employee_id"])
    _can_own_plans(db, ctx, data["employee_id"])
    if data["end_date"] < data["start_date"]:
        raise ValidationFailedError("The plan ends before it starts")
    if data.get("review_id") and not db.scalar(
        select(PerformanceReview.id).where(
            PerformanceReview.id == data["review_id"], PerformanceReview.employee_id == data["employee_id"]
        )
    ):
        raise ValidationFailedError("The review belongs to someone else", details=[{"field": "review_id"}])
    p = ImprovementPlan(
        tenant_id=ctx.tenant_id,
        employee_id=data["employee_id"],
        review_id=data.get("review_id"),
        owner_user_id=ctx.user_id,
        reason=data["reason"],
        objectives=[{**o, "met": None} for o in data["objectives"]],
        start_date=data["start_date"],
        end_date=data["end_date"],
        created_by=ctx.user_id,
    )
    db.add(p)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.pip_created",
        resource_type="improvement_plan",
        resource_id=p.id,
        metadata={"employee_id": str(p.employee_id)},
    )
    db.commit()
    return _plan_out(db, p, relation(db, ctx, p.employee_id) or "hr")


PLAN_ACTIONS = {
    "activate": (("draft",), "active"),
    "extend": (("active", "extended"), "extended"),
    "succeed": (("active", "extended"), "succeeded"),
    "not_met": (("active", "extended"), "not_met"),
    "cancel": (("draft", "active", "extended"), "cancelled"),
}


def plan_action(db: Session, ctx: AuthContext, plan_id: uuid.UUID, action: str, data: dict) -> dict:
    """Lifecycle of a plan. Outcomes are records for people: nothing is changed automatically."""
    _feature(db, ctx, PERF_REVIEWS, write=True)
    if action == "acknowledge":
        p, rel = _plan(db, ctx, plan_id, lock=True)
        if rel != "self":
            raise PermissionDeniedError("Only the employee acknowledges their plan")
        p.employee_acknowledged_at = p.employee_acknowledged_at or _now()
        db.commit()
        return _plan_out(db, p, rel)
    if action == "checkin":
        p, rel = _plan(db, ctx, plan_id, lock=True)
        if rel != "self":
            _can_own_plans(db, ctx, p.employee_id)  # read-all alone cannot write on a plan
        if p.status not in ("active", "extended"):
            raise ConflictError("Check-ins are for active plans", code="invalid_transition")
        note = (data.get("note") or "").strip()
        if not note:
            raise ValidationFailedError("Write a note")
        db.add(
            ImprovementPlanCheckin(tenant_id=ctx.tenant_id, plan_id=p.id, author_user_id=ctx.user_id, note=note[:4000])
        )
        db.commit()
        return _plan_out(db, p, rel)
    if action not in PLAN_ACTIONS:
        raise NotFoundError("Unknown action")
    p, rel = _plan(db, ctx, plan_id, lock=True)
    _can_own_plans(db, ctx, p.employee_id)
    sources, target = PLAN_ACTIONS[action]
    if p.status not in sources:
        raise ConflictError(f"A {p.status} plan cannot be changed this way", code="invalid_transition")
    if action == "extend":
        new_end = data.get("end_date")
        if not new_end or new_end <= p.end_date:
            raise ValidationFailedError("Choose a later end date")
        p.end_date = new_end
    if action in ("succeed", "not_met", "cancel"):
        if not (data.get("note") or "").strip():
            raise ValidationFailedError("Record the outcome")
        p.outcome_note = data["note"]
        if data.get("objectives_met") is not None:
            met = data["objectives_met"]
            p.objectives = [
                {**o, "met": bool(met[i]) if i < len(met) else o.get("met")} for i, o in enumerate(p.objectives)
            ]
    p.status = target
    audit_service.record(
        db, ctx=ctx, action=f"performance.pip_{action}", resource_type="improvement_plan", resource_id=p.id
    )
    if action == "activate":
        emp_user = approval_service.user_for_employee(db, ctx.tenant_id, p.employee_id)
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[emp_user],
            type="performance.pip_started",
            title="An improvement plan was shared with you",
            resource_type="improvement_plan",
            resource_id=p.id,
            link=f"/performance/plans/{p.id}",
            dedupe_key=f"pip:{p.id}",
        )
    db.commit()
    return _plan_out(db, p, rel)


# --- Skills -----------------------------------------------------------------------------


def set_requirements(db: Session, ctx: AuthContext, designation_id: uuid.UUID, items: list[dict]) -> list[dict]:
    _manage(ctx)
    _skills_feature(db, ctx, write=True)
    keys = [it["skill"].strip().lower() for it in items]
    if len(keys) != len(set(keys)):
        raise ValidationFailedError("Each skill can be listed once")
    if not db.scalar(
        select(Designation.id).where(Designation.id == designation_id, Designation.tenant_id == ctx.tenant_id)
    ):
        raise NotFoundError("Designation not found")
    db.execute(
        delete(SkillRequirement).where(
            SkillRequirement.designation_id == designation_id, SkillRequirement.tenant_id == ctx.tenant_id
        )
    )
    for it in items:
        db.add(
            SkillRequirement(
                tenant_id=ctx.tenant_id,
                designation_id=designation_id,
                skill=it["skill"].strip().lower(),
                required_level=it["level"],
            )
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.skill_requirements_set",
        resource_type="designation",
        resource_id=designation_id,
    )
    db.commit()
    return [{"skill": it["skill"].strip().lower(), "level": it["level"]} for it in items]


def set_skill(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, skill: str, level: int, source: str = "manual"
) -> dict:
    _skills_feature(db, ctx, write=True)
    _employee(db, ctx, employee_id)
    rel = relation(db, ctx, employee_id)
    if source == "manual" and not (ctx.has(Perm.PERFORMANCE_MANAGE) or rel == "manager"):
        raise PermissionDeniedError("Only HR or the employee's manager records skill levels")
    record_skill(db, ctx.tenant_id, employee_id, skill, level, source)
    audit_service.record(
        db,
        ctx=ctx,
        action="performance.skill_set",
        resource_type="employee",
        resource_id=employee_id,
        metadata={"skill": skill.strip().lower(), "level": level},
    )
    db.commit()
    return {"skill": skill.strip().lower(), "level": level}


def record_skill(
    db: Session,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    skill: str,
    level: int,
    source: str,
    *,
    raise_only: bool = False,
) -> None:
    """Upsert a skill level. ``raise_only`` keeps a higher existing level (course completions)."""
    key = skill.strip().lower()[:80]
    row = db.scalar(select(EmployeeSkill).where(EmployeeSkill.employee_id == employee_id, EmployeeSkill.skill == key))
    if row is None:
        db.add(EmployeeSkill(tenant_id=tenant_id, employee_id=employee_id, skill=key, level=level, source=source))
    elif not raise_only or level > row.level:
        row.level, row.source = level, source
    db.flush()


def skills_gap(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> dict:
    _skills_feature(db, ctx)
    emp = _employee(db, ctx, employee_id)
    _require_relation(db, ctx, employee_id, "Employee")
    have = {s.skill: s.level for s in db.scalars(select(EmployeeSkill).where(EmployeeSkill.employee_id == emp.id))}
    need = (
        {
            r.skill: r.required_level
            for r in db.scalars(select(SkillRequirement).where(SkillRequirement.designation_id == emp.designation_id))
        }
        if emp.designation_id
        else {}
    )
    gaps = [
        {"skill": k, "required_level": v, "current_level": have.get(k, 0), "gap": v - have.get(k, 0)}
        for k, v in sorted(need.items())
        if have.get(k, 0) < v
    ]
    return {
        "employee_id": emp.id,
        "skills": [{"skill": k, "level": v} for k, v in sorted(have.items())],
        "requirements": [{"skill": k, "level": v} for k, v in sorted(need.items())],
        "gaps": gaps,
    }
