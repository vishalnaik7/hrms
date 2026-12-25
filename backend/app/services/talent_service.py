"""The 9-box talent grid (Phase 19, module 9).

Two axes, both from authorised assessment data and nothing else:

* **Performance**: the *final* (calibrated) rating of the employee's review in the chosen cycle,
  only once the review is completed: 1–2 low, 3 medium, 4–5 high.
* **Potential**: a reviewer's assessment (1 low, 2 medium, 3 high) with a written reason, made by
  the employee's line (``talent:assess``) or by HR (``talent:calibrate``) and only counted once
  submitted; a calibrated value replaces it.

Employees missing either are listed as *not placed* with the reason; nobody is estimated,
defaulted or placed automatically. The grid is never shown to the employees on it.
"""

import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Department, Employee, PerformanceCycle, PerformanceReview, PotentialAssessment, User
from app.repositories.employee_repository import reporting_line_ids
from app.services import approval_service, audit_service

LEVEL = {1: "low", 2: "medium", 3: "high"}
# (performance, potential) → box label. Neutral wording: a box describes a combination of two
# assessments, not a verdict on a person.
BOXES: dict[tuple[int, int], str] = {
    (1, 3): "High potential, performance below expectations",
    (2, 3): "High potential, growing performance",
    (3, 3): "High potential, high performance",
    (1, 2): "Moderate potential, performance below expectations",
    (2, 2): "Core contributor",
    (3, 2): "High performer, moderate potential",
    (1, 1): "Performance and potential both need attention",
    (2, 1): "Solid contributor, limited stated potential",
    (3, 1): "Trusted professional",
}


def _now() -> datetime:
    return datetime.now(UTC)


def performance_band(final_rating: int | None) -> int | None:
    if final_rating is None:
        return None
    return 1 if final_rating <= 2 else (2 if final_rating == 3 else 3)


def _require(ctx: AuthContext) -> None:
    if not ctx.has_any(Perm.TALENT_ASSESS, Perm.TALENT_CALIBRATE):
        raise PermissionDeniedError("You cannot run talent reviews")


def _cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID) -> PerformanceCycle:
    c = db.scalar(
        select(PerformanceCycle).where(PerformanceCycle.id == cycle_id, PerformanceCycle.tenant_id == ctx.tenant_id)
    )
    if c is None:
        raise NotFoundError("Performance cycle not found")
    return c


def _scope(ctx: AuthContext) -> Any:
    """None = everyone (calibrators); otherwise a select of the reporting line (False: nobody)."""
    if ctx.has(Perm.TALENT_CALIBRATE):
        return None
    if ctx.employee_id is None:
        return False
    return reporting_line_ids(ctx.tenant_id, ctx.employee_id)


def _can_assess(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> bool:
    if employee_id == ctx.employee_id:
        return False
    if ctx.has(Perm.TALENT_CALIBRATE):
        return True
    return ctx.has(Perm.TALENT_ASSESS) and approval_service.in_reporting_line(db, ctx, employee_id)


def cycles(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx)
    rows = db.scalars(
        select(PerformanceCycle)
        .where(PerformanceCycle.tenant_id == ctx.tenant_id, PerformanceCycle.status != "draft")
        .order_by(PerformanceCycle.period_end.desc())
    )
    return [{"id": c.id, "name": c.name, "status": c.status, "period_end": c.period_end} for c in rows]


def grid(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, department_id: uuid.UUID | None = None) -> dict[str, Any]:
    _require(ctx)
    c = _cycle(db, ctx, cycle_id)
    scope = _scope(ctx)
    conds: list[Any] = [PerformanceReview.cycle_id == c.id, PerformanceReview.tenant_id == ctx.tenant_id]
    if scope is False:
        conds.append(PerformanceReview.employee_id.is_(None))
    elif scope is not None:
        conds.append(PerformanceReview.employee_id.in_(scope))
    if department_id:
        conds.append(Employee.department_id == department_id)
    # The employee never sees their own placement, whatever their permissions.
    if ctx.employee_id:
        conds.append(PerformanceReview.employee_id != ctx.employee_id)
    rows = db.execute(
        select(PerformanceReview, Employee, Department.name, PotentialAssessment)
        .join(Employee, Employee.id == PerformanceReview.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(
            PotentialAssessment,
            (PotentialAssessment.cycle_id == PerformanceReview.cycle_id)
            & (PotentialAssessment.employee_id == PerformanceReview.employee_id),
        )
        .where(*conds)
        .order_by(Employee.first_name, Employee.last_name)
    ).all()
    placed: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    for review, emp, dept, pa in rows:
        perf = performance_band(review.final_rating) if review.status == "completed" else None
        potential = None
        if pa is not None and pa.status in ("submitted", "calibrated"):
            potential = pa.calibrated_potential or pa.potential
        person = {
            "employee_id": emp.id,
            "employee_name": emp.full_name,
            "employee_code": emp.employee_code,
            "department": dept,
            "final_rating": review.final_rating if review.status == "completed" else None,
            "potential": potential,
            "potential_status": pa.status if pa else None,
            "calibrated": bool(pa and pa.status == "calibrated"),
        }
        if perf is None or potential is None:
            reasons = []
            if perf is None:
                reasons.append("no completed review with a final rating")
            if potential is None:
                reasons.append("no submitted potential assessment")
            unplaced.append({**person, "reason": "; ".join(reasons)})
            continue
        placed.append({**person, "performance": perf, "box": BOXES[(perf, potential)]})
    counts = Counter((p["performance"], p["potential"]) for p in placed)
    return {
        "cycle": {"id": c.id, "name": c.name, "status": c.status},
        "boxes": [
            {
                "performance": perf,
                "potential": pot,
                "performance_level": LEVEL[perf],
                "potential_level": LEVEL[pot],
                "label": label,
                "count": counts.get((perf, pot), 0),
            }
            for (perf, pot), label in BOXES.items()
        ],
        "placed": placed,
        "not_placed": unplaced,
        "rules": "Performance: completed review's final rating (1-2 low, 3 medium, 4-5 high). "
        "Potential: submitted or calibrated assessment. No one is placed without both.",
    }


def _assessment(
    db: Session, ctx: AuthContext, cycle_id: uuid.UUID, employee_id: uuid.UUID
) -> PotentialAssessment | None:
    return db.scalar(
        select(PotentialAssessment)
        .where(
            PotentialAssessment.cycle_id == cycle_id,
            PotentialAssessment.employee_id == employee_id,
            PotentialAssessment.tenant_id == ctx.tenant_id,
        )
        .with_for_update()
    )


def _out(db: Session, pa: PotentialAssessment) -> dict[str, Any]:
    names = dict(
        db.execute(
            select(User.id, User.full_name).where(User.id.in_({u for u in (pa.assessed_by, pa.calibrated_by) if u}))
        )
        .tuples()
        .all()
    )
    return {
        "id": pa.id,
        "cycle_id": pa.cycle_id,
        "employee_id": pa.employee_id,
        "potential": pa.potential,
        "rationale": pa.rationale,
        "status": pa.status,
        "assessed_by": names.get(pa.assessed_by) if pa.assessed_by else None,
        "submitted_at": pa.submitted_at,
        "calibrated_potential": pa.calibrated_potential,
        "calibration_note": pa.calibration_note,
        "calibrated_by": names.get(pa.calibrated_by) if pa.calibrated_by else None,
        "calibrated_at": pa.calibrated_at,
        "version": pa.version,
    }


def get_assessment(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, employee_id: uuid.UUID) -> dict[str, Any] | None:
    _require(ctx)
    _cycle(db, ctx, cycle_id)
    approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    if not _can_assess(db, ctx, employee_id):
        raise NotFoundError("Employee not found")
    pa = _assessment(db, ctx, cycle_id, employee_id)
    return _out(db, pa) if pa else None


def assess(
    db: Session, ctx: AuthContext, cycle_id: uuid.UUID, employee_id: uuid.UUID, data: dict[str, Any]
) -> dict[str, Any]:
    _require(ctx)
    c = _cycle(db, ctx, cycle_id)
    if c.status == "draft":
        raise ConflictError("This cycle has not started", code="cycle_not_started")
    approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    if employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot assess your own potential", code="self_assessment")
    if not _can_assess(db, ctx, employee_id):
        raise NotFoundError("Employee not found")
    rationale = data["rationale"].strip()
    if len(rationale) < 10:
        raise ValidationFailedError("Explain the assessment in at least 10 characters", code="rationale_required")
    pa = _assessment(db, ctx, c.id, employee_id)
    if pa is not None and pa.status != "draft":
        raise ConflictError("This assessment was submitted; a calibrator can still adjust it", code="already_submitted")
    if pa is not None and data.get("version") is not None and data["version"] != pa.version:
        raise ConflictError("Someone else changed this assessment; reload it", code="stale")
    if pa is None:
        try:
            with db.begin_nested():
                pa = PotentialAssessment(
                    tenant_id=ctx.tenant_id,
                    cycle_id=c.id,
                    employee_id=employee_id,
                    potential=data["potential"],
                    rationale=rationale,
                )
                db.add(pa)
                db.flush()
        except IntegrityError:
            raise ConflictError("Someone else just started this assessment; reload it", code="stale") from None
    pa.potential, pa.rationale, pa.assessed_by = data["potential"], rationale, ctx.user_id
    pa.version += 1
    if data.get("submit"):
        pa.status, pa.submitted_at = "submitted", _now()
    audit_service.record(
        db,
        ctx=ctx,
        action="talent.potential_submitted" if pa.status == "submitted" else "talent.potential_saved",
        resource_type="employee",
        resource_id=employee_id,
        metadata={"cycle_id": str(c.id), "potential": pa.potential},
    )
    db.commit()
    return _out(db, pa)


def calibrate(
    db: Session, ctx: AuthContext, cycle_id: uuid.UUID, employee_id: uuid.UUID, potential: int, note: str
) -> dict[str, Any]:
    if not ctx.has(Perm.TALENT_CALIBRATE):
        raise PermissionDeniedError("You cannot calibrate talent assessments")
    _cycle(db, ctx, cycle_id)
    approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    if employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot calibrate your own assessment", code="self_assessment")
    if not note.strip():
        raise ValidationFailedError("Say why the assessment is calibrated", code="comment_required")
    pa = _assessment(db, ctx, cycle_id, employee_id)
    if pa is None or pa.status == "draft":
        raise ConflictError("Only submitted assessments can be calibrated", code="not_submitted")
    before = pa.calibrated_potential or pa.potential
    pa.calibrated_potential, pa.calibration_note = potential, note.strip()
    pa.calibrated_by, pa.calibrated_at, pa.status = ctx.user_id, _now(), "calibrated"
    pa.version += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="talent.potential_calibrated",
        resource_type="employee",
        resource_id=employee_id,
        metadata={"cycle_id": str(cycle_id), "from": before, "to": potential},
    )
    db.commit()
    return _out(db, pa)
