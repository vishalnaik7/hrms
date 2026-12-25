"""Headcount planning (Phase 8, feature ``growth.headcount_planning``).

Scenarios hold planned positions and manually entered expected departures for a period and an
optional set of departments/locations. Lifecycle: draft → submitted → approved | rejected
(rejected scenarios can be edited and resubmitted) → archived. Every submission and decision
stores a snapshot. Approval needs ``headcount:approve`` and is never allowed to the person who
created or submitted the scenario. Budgets are visible and editable only with
``headcount:budget``.

Planning never creates employees or job openings. "Filled" means HR linked a real employee to a
planned position. Metrics (also returned as text with every summary):

- Active employees: employees in scope who have joined by the date and have not left (exit date
  of a completed or finalised offboarding; employees marked exited without one are excluded).
- Planned positions: sum of planned counts of positions with status "planned".
- Filled positions: employees linked to those positions. Open = planned − filled.
- Approved headcount: the active employees recorded when the scenario was approved (baseline)
  plus its planned positions. Remaining capacity = approved headcount − active employees today.
- Forecast for a month: baseline + planned hires with a target start date by month end −
  expected departures entered for months up to it. It is arithmetic on entered numbers, not a
  prediction about any person.
"""

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Department,
    Designation,
    Employee,
    ExpectedDeparture,
    HeadcountScenario,
    HeadcountScenarioVersion,
    Location,
    MembershipStatus,
    OffboardingRecord,
    Permission,
    PlannedPosition,
    PositionFill,
    TenantMembership,
    User,
    role_permissions,
)
from app.schemas.headcount import (
    CompareRow,
    DecisionIn,
    DepartureOut,
    DeparturesIn,
    FillIn,
    FillOut,
    HistoryOut,
    MetricRow,
    MonthPoint,
    PipelineRow,
    PositionOut,
    PositionWrite,
    ScenarioDetail,
    ScenarioOut,
    ScenarioWrite,
    SubmitIn,
    SummaryOut,
)
from app.services import approval_service, audit_service, notification_service

EDITABLE = ("draft", "rejected")
MAX_PERIOD_DAYS = 366 * 3
DEFINITIONS = {
    "active_employees": "Employees in scope who have joined and not left on the date shown.",
    "planned_positions": "Sum of planned counts of positions with status “planned”.",
    "filled_positions": "Real employees HR linked to those positions.",
    "open_positions": "Planned positions minus filled positions.",
    "approved_headcount": "Active employees when the scenario was approved, plus its planned positions.",
    "remaining_capacity": "Approved headcount minus active employees today (negative = over plan).",
    "forecast": "Baseline + planned hires started by month end − expected departures entered up to that month. "
    "Arithmetic on entered numbers, not a prediction about any person.",
    "actual": "Active employees in scope at month end (past and current months only).",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today  # noqa: PLC0415 - import cycle

    return company_today(db, tenant_id)


def _need(ctx: AuthContext, perm: Perm, message: str) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError(message)


def _pairs(rows: Any) -> dict[Any, Any]:
    return {k: v for k, v in rows}


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _month_end(d: date) -> date:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


# --- Actual headcount ---------------------------------------------------------------------


def _exit_date() -> Any:
    return (
        select(func.min(OffboardingRecord.exit_date))
        .where(
            OffboardingRecord.employee_id == Employee.id,
            OffboardingRecord.status != "cancelled",
            or_(OffboardingRecord.status == "completed", OffboardingRecord.finalized_at.is_not(None)),
        )
        .correlate(Employee)
        .scalar_subquery()
    )


def _in_post_on(d: date) -> list[Any]:
    ex = _exit_date()
    return [
        Employee.archived_at.is_(None),
        Employee.date_of_joining <= d,
        or_(and_(ex.is_(None), Employee.status != "exited"), ex > d),
    ]


def _scope(tenant_id: uuid.UUID, dept_ids: list, loc_ids: list) -> list[Any]:
    c: list[Any] = [Employee.tenant_id == tenant_id]
    if dept_ids:
        c.append(Employee.department_id.in_([uuid.UUID(str(x)) for x in dept_ids]))
    if loc_ids:
        c.append(Employee.location_id.in_([uuid.UUID(str(x)) for x in loc_ids]))
    return c


def _actual(db: Session, scope: list[Any], d: date, by: Any = None) -> Any:
    if by is None:
        return db.scalar(select(func.count()).select_from(Employee).where(*scope, *_in_post_on(d))) or 0
    return _pairs(db.execute(select(by, func.count()).where(*scope, *_in_post_on(d)).group_by(by)).all())


# --- Loading and output -------------------------------------------------------------------


def _load(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, *, lock: bool = False) -> HeadcountScenario:
    stmt = select(HeadcountScenario).where(
        HeadcountScenario.id == scenario_id, HeadcountScenario.tenant_id == ctx.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    s = db.scalar(stmt)
    if s is None:
        raise NotFoundError("Scenario not found")
    return s


def _names(db: Session, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return _pairs(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all())


def _can_decide(ctx: AuthContext, s: HeadcountScenario) -> bool:
    return (
        s.status == "submitted"
        and ctx.has(Perm.HEADCOUNT_APPROVE)
        and ctx.user_id not in (s.created_by, s.submitted_by)
    )


def _totals(db: Session, scenario_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, Decimal]]:
    rows = db.execute(
        select(
            PlannedPosition.scenario_id,
            func.coalesce(func.sum(PlannedPosition.planned_count), 0),
            func.coalesce(func.sum(PlannedPosition.budget_amount * PlannedPosition.planned_count), 0),
        )
        .where(PlannedPosition.scenario_id.in_(scenario_ids), PlannedPosition.status == "planned")
        .group_by(PlannedPosition.scenario_id)
    ).all()
    return {sid: (int(n), Decimal(b)) for sid, n, b in rows}


def _out(db: Session, ctx: AuthContext, s: HeadcountScenario, totals: dict, names: dict) -> dict:
    n, budget = totals.get(s.id, (0, Decimal("0")))
    show_budget = ctx.has(Perm.HEADCOUNT_BUDGET)
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description,
        "assumptions": s.assumptions,
        "period_start": s.period_start,
        "period_end": s.period_end,
        "department_ids": s.department_ids,
        "location_ids": s.location_ids,
        "status": s.status,
        "version": s.version,
        "baseline_headcount": s.baseline_headcount,
        "created_by": names.get(s.created_by),
        "submitted_by": names.get(s.submitted_by),
        "submitted_at": s.submitted_at,
        "decided_by": names.get(s.decided_by),
        "decided_at": s.decided_at,
        "decision_comment": s.decision_comment,
        "planned_total": n,
        "budget_total": budget if show_budget else None,
        "budget_visible": show_budget,
        "can_decide": _can_decide(ctx, s),
        "created_at": s.created_at,
        "updated_at": s.updated_at,
    }


def list_scenarios(db: Session, ctx: AuthContext, *, status: str | None) -> list[ScenarioOut]:
    _need(ctx, Perm.HEADCOUNT_READ, "You cannot view headcount plans")
    stmt = select(HeadcountScenario).where(HeadcountScenario.tenant_id == ctx.tenant_id)
    if status:
        stmt = stmt.where(HeadcountScenario.status == status)
    rows = list(db.scalars(stmt.order_by(HeadcountScenario.period_start.desc(), HeadcountScenario.name).limit(500)))
    totals = _totals(db, [s.id for s in rows])
    names = _names(db, {u for s in rows for u in (s.created_by, s.submitted_by, s.decided_by)})
    return [ScenarioOut(**_out(db, ctx, s, totals, names)) for s in rows]


def _positions(db: Session, ctx: AuthContext, s: HeadcountScenario) -> list[PositionOut]:
    show_budget = ctx.has(Perm.HEADCOUNT_BUDGET)
    rows = db.execute(
        select(PlannedPosition, Department.name, Location.name)
        .outerjoin(Department, Department.id == PlannedPosition.department_id)
        .outerjoin(Location, Location.id == PlannedPosition.location_id)
        .where(PlannedPosition.scenario_id == s.id)
        .order_by(PlannedPosition.target_start_date, PlannedPosition.title)
    ).all()
    fills: dict[uuid.UUID, list[FillOut]] = defaultdict(list)
    for f, e in db.execute(
        select(PositionFill, Employee)
        .join(Employee, Employee.id == PositionFill.employee_id)
        .where(PositionFill.scenario_id == s.id)
        .order_by(PositionFill.filled_at)
    ).all():
        fills[f.position_id].append(
            FillOut(employee_id=e.id, employee_name=e.full_name, employee_code=e.employee_code, filled_at=f.filled_at)
        )
    return [
        PositionOut(
            id=p.id,
            title=p.title,
            department_id=p.department_id,
            department=dname,
            location_id=p.location_id,
            location=lname,
            designation_id=p.designation_id,
            employment_type=p.employment_type,
            planned_count=p.planned_count,
            filled_count=len(fills[p.id]),
            target_start_date=p.target_start_date,
            budget_amount=p.budget_amount if show_budget else None,
            budget_currency=p.budget_currency if show_budget else None,
            status=p.status,
            notes=p.notes,
            manager_employee_id=p.manager_employee_id,
            fills=fills[p.id],
        )
        for p, dname, lname in rows
    ]


def get_scenario(db: Session, ctx: AuthContext, scenario_id: uuid.UUID) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_READ, "You cannot view headcount plans")
    s = _load(db, ctx, scenario_id)
    deps = db.execute(
        select(ExpectedDeparture, Department.name)
        .outerjoin(Department, Department.id == ExpectedDeparture.department_id)
        .where(ExpectedDeparture.scenario_id == s.id)
        .order_by(ExpectedDeparture.month)
    ).all()
    versions = list(
        db.scalars(
            select(HeadcountScenarioVersion)
            .where(HeadcountScenarioVersion.scenario_id == s.id)
            .order_by(HeadcountScenarioVersion.id)
        )
    )
    names = _names(db, {s.created_by, s.submitted_by, s.decided_by, *(v.actor_user_id for v in versions)})
    return ScenarioDetail(
        **_out(db, ctx, s, _totals(db, [s.id]), names),
        positions=_positions(db, ctx, s),
        departures=[
            DepartureOut(month=d.month, department_id=d.department_id, department=n, departures=d.departures)
            for d, n in deps
        ],
        history=[
            HistoryOut(
                version=v.version,
                event=v.event,
                actor=names.get(v.actor_user_id),
                comment=v.comment,
                created_at=v.created_at,
            )
            for v in versions
        ],
    )


# --- Validation -----------------------------------------------------------------------------


def _check_refs(db: Session, ctx: AuthContext, model: Any, ids: list, field: str) -> None:
    ids = [i for i in ids if i]
    if not ids:
        return
    found = set(db.scalars(select(model.id).where(model.tenant_id == ctx.tenant_id, model.id.in_(ids))))
    if found != set(ids):
        raise ValidationFailedError("Invalid reference", details=[{"field": field, "message": "Unknown value"}])


def _check_period(start: date, end: date) -> None:
    if end < start:
        raise ValidationFailedError(
            "The period ends before it starts", details=[{"field": "period_end", "message": "Before the start"}]
        )
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ValidationFailedError(
            "Plan at most three years at a time", details=[{"field": "period_end", "message": "Too long"}]
        )


def _editable(s: HeadcountScenario) -> None:
    if s.status not in EDITABLE:
        raise ConflictError(f"A {s.status} scenario cannot be edited; clone it instead", code="not_editable")


# --- Scenarios ------------------------------------------------------------------------------


def create_scenario(db: Session, ctx: AuthContext, data: ScenarioWrite) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    _check_period(data.period_start, data.period_end)
    _check_refs(db, ctx, Department, data.department_ids, "department_ids")
    _check_refs(db, ctx, Location, data.location_ids, "location_ids")
    s = HeadcountScenario(
        tenant_id=ctx.tenant_id,
        name=data.name.strip(),
        description=data.description,
        assumptions=data.assumptions,
        period_start=data.period_start,
        period_end=data.period_end,
        department_ids=[str(i) for i in dict.fromkeys(data.department_ids)],
        location_ids=[str(i) for i in dict.fromkeys(data.location_ids)],
        created_by=ctx.user_id,
    )
    db.add(s)
    db.flush()
    audit_service.record(
        db, ctx=ctx, action="headcount.scenario_created", resource_type="headcount_scenario", resource_id=s.id
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def update_scenario(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, data: ScenarioWrite) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    _editable(s)
    _check_period(data.period_start, data.period_end)
    _check_refs(db, ctx, Department, data.department_ids, "department_ids")
    _check_refs(db, ctx, Location, data.location_ids, "location_ids")
    s.name, s.description, s.assumptions = data.name.strip(), data.description, data.assumptions
    s.period_start, s.period_end = data.period_start, data.period_end
    s.department_ids = [str(i) for i in dict.fromkeys(data.department_ids)]
    s.location_ids = [str(i) for i in dict.fromkeys(data.location_ids)]
    s.status = "draft"
    audit_service.record(
        db, ctx=ctx, action="headcount.scenario_edited", resource_type="headcount_scenario", resource_id=s.id
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def _apply_position(
    db: Session, ctx: AuthContext, s: HeadcountScenario, p: PlannedPosition, data: PositionWrite
) -> None:
    _check_refs(db, ctx, Department, [data.department_id], "department_id")
    _check_refs(db, ctx, Location, [data.location_id], "location_id")
    _check_refs(db, ctx, Designation, [data.designation_id], "designation_id")
    _check_refs(db, ctx, Employee, [data.manager_employee_id], "manager_employee_id")
    if not s.period_start <= data.target_start_date <= s.period_end:
        raise ValidationFailedError(
            "The start date is outside the scenario period",
            details=[{"field": "target_start_date", "message": "Outside the period"}],
        )
    budget_sent = data.budget_amount is not None or data.budget_currency is not None
    if ctx.has(Perm.HEADCOUNT_BUDGET):
        if (data.budget_amount is None) != (data.budget_currency is None):
            raise ValidationFailedError(
                "Give both a budget amount and its currency",
                details=[{"field": "budget_currency", "message": "Required"}],
            )
        p.budget_amount, p.budget_currency = data.budget_amount, data.budget_currency
    elif budget_sent:
        raise PermissionDeniedError("You cannot set position budgets")
    p.title, p.department_id, p.location_id = data.title.strip(), data.department_id, data.location_id
    p.designation_id, p.employment_type, p.planned_count = data.designation_id, data.employment_type, data.planned_count
    p.target_start_date, p.status, p.notes = data.target_start_date, data.status, data.notes
    p.manager_employee_id = data.manager_employee_id


def add_position(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, data: PositionWrite) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    _editable(s)
    if (
        db.scalar(select(func.count()).select_from(PlannedPosition).where(PlannedPosition.scenario_id == s.id)) or 0
    ) >= 500:
        raise ConflictError("A scenario holds at most 500 positions", code="too_many")
    p = PlannedPosition(
        tenant_id=ctx.tenant_id, scenario_id=s.id, planned_count=1, target_start_date=s.period_start, title=""
    )
    _apply_position(db, ctx, s, p, data)
    db.add(p)
    s.status = "draft"
    db.commit()
    return get_scenario(db, ctx, s.id)


def _position(db: Session, s: HeadcountScenario, position_id: uuid.UUID) -> PlannedPosition:
    p = db.scalar(select(PlannedPosition).where(PlannedPosition.id == position_id, PlannedPosition.scenario_id == s.id))
    if p is None:
        raise NotFoundError("Position not found")
    return p


def update_position(
    db: Session, ctx: AuthContext, scenario_id: uuid.UUID, position_id: uuid.UUID, data: PositionWrite
) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    _editable(s)
    _apply_position(db, ctx, s, _position(db, s, position_id), data)
    s.status = "draft"
    db.commit()
    return get_scenario(db, ctx, s.id)


def delete_position(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, position_id: uuid.UUID) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    _editable(s)
    db.delete(_position(db, s, position_id))
    s.status = "draft"
    db.commit()
    return get_scenario(db, ctx, s.id)


def set_departures(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, data: DeparturesIn) -> ScenarioDetail:
    """Replace the expected departures (planning numbers per month and optional department)."""
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    _editable(s)
    _check_refs(db, ctx, Department, [i.department_id for i in data.items], "department_id")
    seen = set()
    for i in data.items:
        month = _month_start(i.month)
        if not _month_start(s.period_start) <= month <= s.period_end:
            raise ValidationFailedError(
                "A month is outside the scenario period", details=[{"field": "month", "message": str(month)}]
            )
        if (month, i.department_id) in seen:
            raise ValidationFailedError(
                "A month and department appear twice", details=[{"field": "month", "message": str(month)}]
            )
        seen.add((month, i.department_id))
    db.execute(delete(ExpectedDeparture).where(ExpectedDeparture.scenario_id == s.id))
    db.add_all(
        ExpectedDeparture(
            tenant_id=ctx.tenant_id,
            scenario_id=s.id,
            month=_month_start(i.month),
            department_id=i.department_id,
            departures=i.departures,
        )
        for i in data.items
        if i.departures
    )
    s.status = "draft"
    db.commit()
    return get_scenario(db, ctx, s.id)


def _snapshot(db: Session, ctx: AuthContext, s: HeadcountScenario, event: str, comment: str | None) -> None:
    positions = db.scalars(select(PlannedPosition).where(PlannedPosition.scenario_id == s.id)).all()
    deps = db.scalars(select(ExpectedDeparture).where(ExpectedDeparture.scenario_id == s.id)).all()
    snapshot = {
        "name": s.name,
        "period": [s.period_start.isoformat(), s.period_end.isoformat()],
        "department_ids": s.department_ids,
        "location_ids": s.location_ids,
        "assumptions": s.assumptions,
        "baseline_headcount": s.baseline_headcount,
        "positions": [
            {
                "title": p.title,
                "department_id": str(p.department_id) if p.department_id else None,
                "planned_count": p.planned_count,
                "target_start_date": p.target_start_date.isoformat(),
                "status": p.status,
                "budget_amount": str(p.budget_amount) if p.budget_amount is not None else None,
                "budget_currency": p.budget_currency,
            }
            for p in positions
        ],
        "departures": [
            {
                "month": d.month.isoformat(),
                "department_id": str(d.department_id) if d.department_id else None,
                "departures": d.departures,
            }
            for d in deps
        ],
    }
    db.add(
        HeadcountScenarioVersion(
            tenant_id=ctx.tenant_id,
            scenario_id=s.id,
            version=s.version,
            event=event,
            snapshot=snapshot,
            actor_user_id=ctx.user_id,
            comment=comment,
        )
    )
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="headcount_scenario",
        subject_id=s.id,
        action=event,
        comment=comment,
    )


def _approvers(db: Session, tenant_id: uuid.UUID) -> list[uuid.UUID]:
    roles = (
        select(role_permissions.c.role_id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(Permission.code == Perm.HEADCOUNT_APPROVE.value)
    )
    return list(
        db.scalars(
            select(TenantMembership.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
                TenantMembership.role_id.in_(roles),
            )
            .limit(100)
        )
    )


def submit(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, data: SubmitIn) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    if s.status not in EDITABLE:
        raise ConflictError("Only draft or rejected scenarios can be submitted", code="not_editable")
    if not db.scalar(select(PlannedPosition.id).where(PlannedPosition.scenario_id == s.id).limit(1)) and not db.scalar(
        select(ExpectedDeparture.id).where(ExpectedDeparture.scenario_id == s.id).limit(1)
    ):
        raise ValidationFailedError("Add planned positions or expected departures before submitting")
    if s.submitted_at is not None:
        s.version += 1
    s.status, s.submitted_by, s.submitted_at = "submitted", ctx.user_id, _now()
    s.decided_by = s.decided_at = s.decision_comment = None
    _snapshot(db, ctx, s, "submitted", data.comment)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=_approvers(db, ctx.tenant_id),
        exclude_user=ctx.user_id,
        type="headcount.submitted",
        title="A headcount plan is waiting for approval",
        body=s.name,
        resource_type="headcount_scenario",
        resource_id=s.id,
        link=f"/headcount/scenarios/{s.id}",
        dedupe_key=f"headcount:{s.id}:{s.version}:submitted",
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="headcount.scenario_submitted",
        resource_type="headcount_scenario",
        resource_id=s.id,
        metadata={"version": s.version},
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def decide(db: Session, ctx: AuthContext, scenario_id: uuid.UUID, data: DecisionIn) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_APPROVE, "You cannot approve headcount plans")
    s = _load(db, ctx, scenario_id, lock=True)
    if s.status != "submitted":
        raise ConflictError("Only submitted scenarios can be decided", code="not_submitted")
    if ctx.user_id in (s.created_by, s.submitted_by):
        raise PermissionDeniedError("You cannot approve a scenario you created or submitted", code="self_approval")
    if not data.approve and not (data.comment and data.comment.strip()):
        raise ValidationFailedError("Give a reason for the rejection")
    s.status = "approved" if data.approve else "rejected"
    s.decided_by, s.decided_at, s.decision_comment = ctx.user_id, _now(), data.comment
    if data.approve:
        s.baseline_headcount = _actual(
            db, _scope(ctx.tenant_id, s.department_ids, s.location_ids), _today(db, ctx.tenant_id)
        )
    _snapshot(db, ctx, s, s.status, data.comment)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[s.submitted_by, s.created_by],
        type=f"headcount.{s.status}",
        title=f"Headcount plan {s.status}",
        body=s.name,
        resource_type="headcount_scenario",
        resource_id=s.id,
        link=f"/headcount/scenarios/{s.id}",
        dedupe_key=f"headcount:{s.id}:{s.version}:{s.status}",
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"headcount.scenario_{s.status}",
        resource_type="headcount_scenario",
        resource_id=s.id,
        metadata={"version": s.version},
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def archive(db: Session, ctx: AuthContext, scenario_id: uuid.UUID) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    if s.status == "archived":
        raise ConflictError("Already archived", code="archived")
    if s.status == "submitted":
        raise ConflictError("A scenario waiting for approval cannot be archived", code="submitted")
    s.status = "archived"
    audit_service.record(
        db, ctx=ctx, action="headcount.scenario_archived", resource_type="headcount_scenario", resource_id=s.id
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def clone(db: Session, ctx: AuthContext, scenario_id: uuid.UUID) -> ScenarioDetail:
    """A new draft with the same period, scope, positions and departures (for "what if")."""
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    src = _load(db, ctx, scenario_id)
    s = HeadcountScenario(
        tenant_id=ctx.tenant_id,
        name=f"{src.name} (copy)"[:120],
        description=src.description,
        assumptions=src.assumptions,
        period_start=src.period_start,
        period_end=src.period_end,
        department_ids=list(src.department_ids),
        location_ids=list(src.location_ids),
        created_by=ctx.user_id,
    )
    db.add(s)
    db.flush()
    for p in db.scalars(select(PlannedPosition).where(PlannedPosition.scenario_id == src.id)):
        db.add(
            PlannedPosition(
                tenant_id=ctx.tenant_id,
                scenario_id=s.id,
                **{
                    k: getattr(p, k)
                    for k in (
                        "title",
                        "department_id",
                        "location_id",
                        "designation_id",
                        "employment_type",
                        "planned_count",
                        "target_start_date",
                        "budget_amount",
                        "budget_currency",
                        "status",
                        "notes",
                        "manager_employee_id",
                    )
                },
            )
        )
    for d in db.scalars(select(ExpectedDeparture).where(ExpectedDeparture.scenario_id == src.id)):
        db.add(
            ExpectedDeparture(
                tenant_id=ctx.tenant_id,
                scenario_id=s.id,
                month=d.month,
                department_id=d.department_id,
                departures=d.departures,
            )
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="headcount.scenario_cloned",
        resource_type="headcount_scenario",
        resource_id=s.id,
        metadata={"from": str(src.id)},
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


# --- Fills ------------------------------------------------------------------------------------


def add_fill(
    db: Session, ctx: AuthContext, scenario_id: uuid.UUID, position_id: uuid.UUID, data: FillIn
) -> ScenarioDetail:
    """Link a real, existing employee to an approved position (creates nothing else)."""
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    if s.status != "approved":
        raise ConflictError("Positions can be filled only in an approved scenario", code="not_approved")
    p = _position(db, s, position_id)
    if p.status != "planned":
        raise ConflictError("This position is not open", code="not_planned")
    emp = db.scalar(select(Employee).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None or emp.archived_at is not None:
        raise NotFoundError("Employee not found")
    filled = db.scalar(select(func.count()).select_from(PositionFill).where(PositionFill.position_id == p.id)) or 0
    if filled >= p.planned_count:
        raise ConflictError("This position is already filled", code="filled")
    if db.scalar(select(PositionFill.id).where(PositionFill.scenario_id == s.id, PositionFill.employee_id == emp.id)):
        raise ConflictError("This employee already fills a position in this scenario", code="already_filled")
    db.add(
        PositionFill(
            tenant_id=ctx.tenant_id, scenario_id=s.id, position_id=p.id, employee_id=emp.id, filled_by=ctx.user_id
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="headcount.position_filled",
        resource_type="headcount_scenario",
        resource_id=s.id,
        metadata={"position_id": str(p.id), "employee_id": str(emp.id)},
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


def remove_fill(
    db: Session, ctx: AuthContext, scenario_id: uuid.UUID, position_id: uuid.UUID, employee_id: uuid.UUID
) -> ScenarioDetail:
    _need(ctx, Perm.HEADCOUNT_MANAGE, "You cannot plan headcount")
    s = _load(db, ctx, scenario_id, lock=True)
    f = db.scalar(
        select(PositionFill).where(
            PositionFill.scenario_id == s.id,
            PositionFill.position_id == position_id,
            PositionFill.employee_id == employee_id,
        )
    )
    if f is None:
        raise NotFoundError("Not filled by this employee")
    db.delete(f)
    audit_service.record(
        db,
        ctx=ctx,
        action="headcount.fill_removed",
        resource_type="headcount_scenario",
        resource_id=s.id,
        metadata={"position_id": str(position_id), "employee_id": str(employee_id)},
    )
    db.commit()
    return get_scenario(db, ctx, s.id)


# --- Dashboard ------------------------------------------------------------------------------


def _metric(key: str, label: str, active: int, planned: int, filled: int, baseline: int | None) -> MetricRow:
    approved = baseline + planned if baseline is not None else None
    return MetricRow(
        key=key,
        label=label,
        approved_headcount=approved,
        active_employees=active,
        planned_positions=planned,
        filled_positions=filled,
        open_positions=max(planned - filled, 0),
        remaining_capacity=approved - active if approved is not None else None,
    )


def summary(db: Session, ctx: AuthContext, scenario_id: uuid.UUID | None) -> SummaryOut:
    _need(ctx, Perm.HEADCOUNT_READ, "You cannot view headcount plans")
    today = _today(db, ctx.tenant_id)
    if scenario_id:
        s: HeadcountScenario | None = _load(db, ctx, scenario_id)
    else:
        # The approved plan covering today (latest decision first).
        s = db.scalar(
            select(HeadcountScenario)
            .where(
                HeadcountScenario.tenant_id == ctx.tenant_id,
                HeadcountScenario.status == "approved",
                HeadcountScenario.period_start <= today,
                HeadcountScenario.period_end >= today,
            )
            .order_by(HeadcountScenario.decided_at.desc())
            .limit(1)
        )
    scope = _scope(ctx.tenant_id, s.department_ids if s else [], s.location_ids if s else [])
    active_total = _actual(db, scope, today)
    by_dept_active = _actual(db, scope, today, Employee.department_id)
    by_loc_active = _actual(db, scope, today, Employee.location_id)

    positions = (
        db.execute(
            select(PlannedPosition, func.count(PositionFill.id))
            .outerjoin(PositionFill, PositionFill.position_id == PlannedPosition.id)
            .where(PlannedPosition.scenario_id == s.id, PlannedPosition.status == "planned")
            .group_by(PlannedPosition.id)
        ).all()
        if s
        else []
    )
    planned_d: dict = defaultdict(int)
    filled_d: dict = defaultdict(int)
    planned_l: dict = defaultdict(int)
    filled_l: dict = defaultdict(int)
    for p, nf in positions:
        planned_d[p.department_id] += p.planned_count
        filled_d[p.department_id] += min(nf, p.planned_count)
        planned_l[p.location_id] += p.planned_count
        filled_l[p.location_id] += min(nf, p.planned_count)
    planned_total = sum(planned_d.values())
    filled_total = sum(filled_d.values())
    baseline = s.baseline_headcount if s and s.status in ("approved", "archived") else None

    dept_names = _pairs(
        db.execute(select(Department.id, Department.name).where(Department.tenant_id == ctx.tenant_id)).all()
    )
    loc_names = _pairs(db.execute(select(Location.id, Location.name).where(Location.tenant_id == ctx.tenant_id)).all())
    by_department = [
        _metric(
            str(k) if k else "none",
            dept_names.get(k, "No department"),
            by_dept_active.get(k, 0),
            planned_d[k],
            filled_d[k],
            None,
        )
        for k in sorted(set(by_dept_active) | set(planned_d), key=lambda k: dept_names.get(k, "~"))
    ]
    by_location = [
        _metric(
            str(k) if k else "none",
            loc_names.get(k, "No location"),
            by_loc_active.get(k, 0),
            planned_l[k],
            filled_l[k],
            None,
        )
        for k in sorted(set(by_loc_active) | set(planned_l), key=lambda k: loc_names.get(k, "~"))
    ]

    months: list[MonthPoint] = []
    if s:
        hires: dict[date, int] = defaultdict(int)
        for p, _ in positions:
            hires[_month_start(p.target_start_date)] += p.planned_count
        leaves: dict[date, int] = defaultdict(int)
        for m, n in db.execute(
            select(ExpectedDeparture.month, func.sum(ExpectedDeparture.departures))
            .where(ExpectedDeparture.scenario_id == s.id)
            .group_by(ExpectedDeparture.month)
        ).all():
            leaves[m] += int(n)
        base = baseline if baseline is not None else _actual(db, scope, min(today, s.period_start))
        cum_h = cum_l = 0
        m = _month_start(s.period_start)
        while m <= s.period_end and len(months) < 37:
            cum_h += hires[m]
            cum_l += leaves[m]
            end = min(_month_end(m), s.period_end)
            months.append(
                MonthPoint(
                    month=m,
                    actual=_actual(db, scope, min(end, today)) if m <= today else None,
                    forecast=base + cum_h - cum_l,
                    planned_hires=hires[m],
                    expected_departures=leaves[m],
                )
            )
            m = _month_end(m) + timedelta(days=1)

    return SummaryOut(
        scenario_id=s.id if s else None,
        scenario_name=s.name if s else None,
        as_of=today,
        totals=_metric("total", "Total", active_total, planned_total, filled_total, baseline),
        by_department=by_department,
        by_location=by_location,
        months=months,
        definitions=DEFINITIONS,
        **_pipeline(db, ctx, s),
    )


def _pipeline(db: Session, ctx: AuthContext, s: HeadcountScenario | None) -> dict[str, Any]:
    """Open requisitions, vacancies and accepted-but-not-joined offers per department (Phase 11),
    from Recruitment. Counts only — no candidate or salary data. Needs the Recruitment add-on."""
    from app.billing import entitlements  # noqa: PLC0415
    from app.billing.features import RECRUITMENT  # noqa: PLC0415
    from app.models import Application, Department, JobRequisition, Offer  # noqa: PLC0415

    if not entitlements.allowed(db, ctx.tenant_id, RECRUITMENT):
        return {"recruitment_pipeline_unavailable": "not_in_plan"}
    filters = [JobRequisition.tenant_id == ctx.tenant_id]
    if s and s.department_ids:
        filters.append(JobRequisition.department_id.in_([uuid.UUID(str(d)) for d in s.department_ids]))
    open_rows = db.execute(
        select(JobRequisition.department_id, func.count(), func.coalesce(func.sum(JobRequisition.vacancies), 0))
        .where(*filters, JobRequisition.status.in_(("approved", "published", "paused")))
        .group_by(JobRequisition.department_id)
    ).all()
    accepted = _pairs(
        db.execute(
            select(JobRequisition.department_id, func.count())
            .select_from(Offer)
            .join(Application, Application.id == Offer.application_id)
            .join(JobRequisition, JobRequisition.id == Application.requisition_id)
            .where(*filters, Offer.status == "accepted", Offer.preboarding_record_id.is_(None))
            .group_by(JobRequisition.department_id)
        ).all()
    )
    depts = {d for d, *_ in open_rows} | set(accepted)
    names = _pairs(
        db.execute(select(Department.id, Department.name).where(Department.id.in_([d for d in depts if d]))).all()
    )
    by_dept = {d: (n, int(v)) for d, n, v in open_rows}
    rows = [
        PipelineRow(
            department_id=d,
            department=names.get(d, "No department") if d else "No department",
            open_requisitions=by_dept.get(d, (0, 0))[0],
            open_vacancies=by_dept.get(d, (0, 0))[1],
            accepted_offers_not_handed_over=accepted.get(d, 0),
        )
        for d in depts
    ]
    return {"recruitment_pipeline": sorted(rows, key=lambda r: r.department)}


def compare(db: Session, ctx: AuthContext, ids: list[uuid.UUID]) -> list[CompareRow]:
    _need(ctx, Perm.HEADCOUNT_READ, "You cannot view headcount plans")
    if not 2 <= len(set(ids)) <= 4:
        raise ValidationFailedError("Compare two to four scenarios")
    today = _today(db, ctx.tenant_id)
    show_budget = ctx.has(Perm.HEADCOUNT_BUDGET)
    dept_names = _pairs(
        db.execute(select(Department.id, Department.name).where(Department.tenant_id == ctx.tenant_id)).all()
    )
    out = []
    for sid in dict.fromkeys(ids):
        s = _load(db, ctx, sid)
        scope = _scope(ctx.tenant_id, s.department_ids, s.location_ids)
        base = (
            s.baseline_headcount if s.baseline_headcount is not None else _actual(db, scope, min(today, s.period_start))
        )
        positions = db.scalars(
            select(PlannedPosition).where(PlannedPosition.scenario_id == s.id, PlannedPosition.status == "planned")
        ).all()
        departures = db.scalar(
            select(func.coalesce(func.sum(ExpectedDeparture.departures), 0)).where(
                ExpectedDeparture.scenario_id == s.id
            )
        )
        by_dept: dict[str, int] = defaultdict(int)
        for p in positions:
            by_dept[dept_names.get(p.department_id, "No department")] += p.planned_count
        hires = sum(p.planned_count for p in positions)
        budget = sum(
            (p.budget_amount * p.planned_count for p in positions if p.budget_amount is not None), Decimal("0")
        )
        out.append(
            CompareRow(
                id=s.id,
                name=s.name,
                status=s.status,
                period_start=s.period_start,
                period_end=s.period_end,
                baseline=base,
                planned_hires=hires,
                expected_departures=int(departures or 0),
                forecast_end=base + hires - int(departures or 0),
                budget_total=budget if show_budget else None,
                by_department=dict(by_dept),
            )
        )
    return out
