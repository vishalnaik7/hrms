"""Roster planning and shift rotation (Phase 19, modules 1 and 2).

Rosters
    A planner (``rosters:manage``) drafts a roster for a period (at most 63 days), optionally for one
    department: one entry per employee and day, either a shift template or a day off. Entries can
    be typed in or generated from a rotation group. A roster is submitted, then approved or
    rejected by someone holding ``rosters:approve``: for the whole company when they also hold
    ``rosters:manage``, otherwise only when every rostered employee is in their reporting line.
    Nobody approves a roster they created or submitted.

    Approval *publishes* the draft values. Only published values affect schedules (the attendance
    resolver gives them precedence over shift assignments) and attendance already calculated for
    past days is recalculated. An approved roster can be revised (published values stay in force
    until the next approval), cancelled (published values withdrawn) or overridden for a single
    employee/day with a mandatory reason. Every change is a roster event and an audit entry, and
    employees whose published schedule changed are notified.

Conflicts
    Checked on submit and approval (errors block, warnings are shown to the approver): inactive
    shift, day outside employment, approved leave (pending leave is a warning), unavailability
    (warning), minimum rest between shifts, maximum consecutive working days, maximum weekly
    hours, and a day already published by another roster. The rest/consecutive/weekly limits are
    company settings (``roster_rules``), not statutory limits.

Rotation
    A pattern is a cycle of shifts per day, week or calendar month (with rest weekdays). Patterns
    are simulated over two cycles on save and refused if they break the planning rules. A group
    applies a pattern from an anchor date to its members (each with a step offset); applying a
    group to a draft roster fills its entries.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, exists, func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Department,
    Employee,
    EmployeeAvailability,
    LeaveRequest,
    Roster,
    RosterEntry,
    RosterEvent,
    RosterRules,
    RotationGroup,
    RotationGroupMember,
    RotationPattern,
    ShiftTemplate,
    TenantMembership,
)
from app.models.rbac import MembershipStatus
from app.repositories.employee_repository import reporting_line_ids
from app.services import approval_service, audit_service, notification_service
from app.services.schedule_service import Resolver, local_today, minutes_between

MAX_DAYS = 63
MAX_ITEMS = 5000
EDITABLE = ("draft", "rejected")
LIVE_LEAVE = ("approved", "pending")


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext, *perms: Perm) -> None:
    if not ctx.has_any(*perms):
        raise PermissionDeniedError("You do not have permission for roster planning")


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _check_period(start: date, end: date) -> None:
    if end < start:
        raise ValidationFailedError("The period must end on or after its start", code="invalid_period")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValidationFailedError(f"A roster covers at most {MAX_DAYS} days", code="period_too_long")


# --- Planning rules -----------------------------------------------------------------------------


def rules_for(db: Session, tenant_id: uuid.UUID) -> RosterRules:
    row = db.get(RosterRules, tenant_id)
    return row or RosterRules(tenant_id=tenant_id, min_rest_hours=11, max_weekly_hours=48, max_consecutive_days=6)


def _rules_out(r: RosterRules) -> dict[str, Any]:
    return {
        "min_rest_hours": r.min_rest_hours,
        "max_weekly_hours": r.max_weekly_hours,
        "max_consecutive_days": r.max_consecutive_days,
        "note": "Company planning rules. They are not statutory limits; set them to your own policy.",
    }


def get_rules(db: Session, ctx: AuthContext) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)
    return _rules_out(rules_for(db, ctx.tenant_id))


def save_rules(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    row = db.get(RosterRules, ctx.tenant_id)
    before = _rules_out(row) if row else None
    if row is None:
        row = RosterRules(tenant_id=ctx.tenant_id)
        db.add(row)
    row.min_rest_hours = data["min_rest_hours"]
    row.max_weekly_hours = data["max_weekly_hours"]
    row.max_consecutive_days = data["max_consecutive_days"]
    row.updated_by, row.updated_at = ctx.user_id, _now()
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="roster.rules_saved",
        resource_type="roster_rules",
        resource_id=ctx.tenant_id,
        metadata={"before": before and {k: before[k] for k in data}, "after": data},
    )
    db.commit()
    return _rules_out(row)


# --- Shift timing -------------------------------------------------------------------------------


@dataclass
class Slot:
    """One planned day: working or not, and the shift window as naive local datetimes."""

    working: bool
    start: datetime | None = None
    end: datetime | None = None
    minutes: int = 0
    shift_id: uuid.UUID | None = None


def _slot_for(day: date, shift: ShiftTemplate | None) -> Slot:
    if shift is None:
        return Slot(False)
    start = datetime.combine(day, shift.start_time)
    end_day = day if shift.end_time > shift.start_time else day + timedelta(days=1)
    end = datetime.combine(end_day, shift.end_time)
    minutes = max(minutes_between(shift.start_time, shift.end_time) - shift.break_minutes, 0)
    return Slot(True, start, end, minutes, shift.id)


def _rule_issues(days: list[date], slots: dict[date, Slot], rules: RosterRules, report: set[date]) -> list[dict]:
    """Rest, consecutive-day and weekly-hour checks over a continuous run of days. Issues are
    reported only for days in ``report``."""
    issues: list[dict] = []
    run = 0
    prev: Slot | None = None
    for day in days:
        s = slots.get(day) or Slot(False)
        if s.working:
            run += 1
            if prev is not None and prev.working and prev.end and s.start:
                rest = (s.start - prev.end).total_seconds() / 3600
                if rest < rules.min_rest_hours and day in report:
                    issues.append(
                        {
                            "work_date": day,
                            "code": "rest",
                            "severity": "error",
                            "message": f"Only {rest:g} h rest before this shift (minimum {rules.min_rest_hours} h)",
                        }
                    )
            if run > rules.max_consecutive_days and day in report:
                issues.append(
                    {
                        "work_date": day,
                        "code": "consecutive",
                        "severity": "error",
                        "message": f"Day {run} in a row (maximum {rules.max_consecutive_days})",
                    }
                )
        else:
            run = 0
        prev = s
    weeks: dict[date, int] = defaultdict(int)
    for day in days:
        slot = slots.get(day)
        if slot and slot.working:
            weeks[day - timedelta(days=day.isoweekday() - 1)] += slot.minutes
    for monday, minutes in sorted(weeks.items()):
        week = {monday + timedelta(days=i) for i in range(7)}
        if minutes > rules.max_weekly_hours * 60 and week & report:
            issues.append(
                {
                    "work_date": max(d for d in week & report),
                    "code": "weekly_hours",
                    "severity": "error",
                    "message": f"{minutes / 60:g} h planned in the week of {monday} "
                    f"(maximum {rules.max_weekly_hours} h)",
                    "week_start": monday,
                }
            )
    return issues


# --- Rosters: loading and visibility ------------------------------------------------------------


def _roster(db: Session, ctx: AuthContext, roster_id: uuid.UUID, *, lock: bool = False) -> Roster:
    stmt = select(Roster).where(Roster.id == roster_id, Roster.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    r = db.scalar(stmt)
    if r is None or not _can_view(db, ctx, r):
        raise NotFoundError("Roster not found")
    return r


def _entry_employee_ids(db: Session, roster_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(RosterEntry.employee_id).where(RosterEntry.roster_id == roster_id).distinct()))


def _outside_line(db: Session, ctx: AuthContext, r: Roster) -> bool:
    """True if the roster has an employee outside the caller's reporting line."""
    if ctx.employee_id is None:
        return True
    return (
        db.scalar(
            select(
                exists().where(
                    RosterEntry.roster_id == r.id,
                    RosterEntry.employee_id.not_in(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
                )
            )
        )
        or False
    )


def _can_view(db: Session, ctx: AuthContext, r: Roster) -> bool:
    if ctx.has(Perm.ROSTERS_MANAGE):
        return True
    if not ctx.has(Perm.ROSTERS_APPROVE) or ctx.employee_id is None:
        return False
    return (
        db.scalar(
            select(
                exists().where(
                    RosterEntry.roster_id == r.id,
                    RosterEntry.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
                )
            )
        )
        or False
    )


def _can_decide(db: Session, ctx: AuthContext, r: Roster) -> bool:
    if r.status != "submitted" or not ctx.has(Perm.ROSTERS_APPROVE):
        return False
    if ctx.user_id in (r.created_by, r.submitted_by):
        return False
    return ctx.has(Perm.ROSTERS_MANAGE) or not _outside_line(db, ctx, r)


def _event(
    db: Session,
    ctx: AuthContext,
    r: Roster,
    action: str,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    comment: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        RosterEvent(
            tenant_id=r.tenant_id,
            roster_id=r.id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            actor_user_id=ctx.user_id,
            comment=comment,
            data=data,
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"roster.{action}",
        resource_type="roster",
        resource_id=r.id,
        metadata={"from": from_status, "to": to_status, **(data or {})},
    )


def _summary(r: Roster, dept: str | None, counts: dict[uuid.UUID, tuple[int, int]]) -> dict[str, Any]:
    employees, entries = counts.get(r.id, (0, 0))
    return {
        "id": r.id,
        "name": r.name,
        "department_id": r.department_id,
        "department": dept,
        "period_start": r.period_start,
        "period_end": r.period_end,
        "status": r.status,
        "employees": employees,
        "entries": entries,
        "submitted_at": r.submitted_at,
        "decided_at": r.decided_at,
        "published_at": r.published_at,
        "version": r.version,
    }


def list_rosters(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None,
    department_id: uuid.UUID | None,
    start: date | None,
    end: date | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)
    conds: list[Any] = [Roster.tenant_id == ctx.tenant_id]
    if status:
        conds.append(Roster.status == status)
    if department_id:
        conds.append(Roster.department_id == department_id)
    if start:
        conds.append(Roster.period_end >= start)
    if end:
        conds.append(Roster.period_start <= end)
    if not ctx.has(Perm.ROSTERS_MANAGE):
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        conds.append(
            exists().where(
                RosterEntry.roster_id == Roster.id,
                RosterEntry.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
            )
        )
    total = db.scalar(select(func.count()).select_from(Roster).where(*conds)) or 0
    rows = db.execute(
        select(Roster, Department.name)
        .outerjoin(Department, Department.id == Roster.department_id)
        .where(*conds)
        .order_by(Roster.period_start.desc(), Roster.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    ids = [r.id for r, _ in rows]
    counts: dict[uuid.UUID, tuple[int, int]] = {}
    if ids:
        for rid, emps, n in db.execute(
            select(RosterEntry.roster_id, func.count(RosterEntry.employee_id.distinct()), func.count())
            .where(RosterEntry.roster_id.in_(ids), RosterEntry.kind.is_not(None))
            .group_by(RosterEntry.roster_id)
        ).tuples():
            counts[rid] = (emps, n)
    return {
        "items": [_summary(r, dept, counts) for r, dept in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _check_department(db: Session, ctx: AuthContext, department_id: uuid.UUID | None) -> None:
    if department_id is None:
        return
    if (
        db.scalar(select(Department.id).where(Department.id == department_id, Department.tenant_id == ctx.tenant_id))
        is None
    ):
        raise ValidationFailedError("Department not found", code="unknown_department")


def create_roster(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    _check_period(data["period_start"], data["period_end"])
    _check_department(db, ctx, data.get("department_id"))
    r = Roster(
        tenant_id=ctx.tenant_id,
        name=data["name"].strip(),
        department_id=data.get("department_id"),
        period_start=data["period_start"],
        period_end=data["period_end"],
        note=data.get("note"),
        status="draft",
        created_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    _event(db, ctx, r, "created", to_status="draft")
    db.commit()
    return get_roster(db, ctx, r.id)


def update_roster(db: Session, ctx: AuthContext, roster_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status not in EDITABLE:
        raise ConflictError(f"A {r.status} roster cannot be changed", code="not_editable")
    if data.get("version") is not None and data["version"] != r.version:
        raise ConflictError("The roster was changed by someone else; reload it", code="stale_version")
    if "name" in data and data["name"]:
        r.name = data["name"].strip()
    if "note" in data:
        r.note = data["note"]
    r.version += 1
    db.flush()
    _event(db, ctx, r, "updated")
    db.commit()
    return get_roster(db, ctx, r.id)


# --- Entries ------------------------------------------------------------------------------------


def _active_shifts(db: Session, tenant_id: uuid.UUID) -> dict[uuid.UUID, ShiftTemplate]:
    return {s.id: s for s in db.scalars(select(ShiftTemplate).where(ShiftTemplate.tenant_id == tenant_id))}


def _employees(db: Session, tenant_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[uuid.UUID, Employee]:
    if not ids:
        return {}
    return {
        e.id: e
        for e in db.scalars(
            select(Employee).where(
                Employee.tenant_id == tenant_id, Employee.id.in_(ids), Employee.archived_at.is_(None)
            )
        )
    }


def _start_editing(db: Session, ctx: AuthContext, r: Roster) -> None:
    if r.status not in EDITABLE:
        raise ConflictError(
            f"A {r.status} roster cannot be edited" + ("; revise it first" if r.status == "approved" else ""),
            code="not_editable",
        )
    if r.status == "rejected":
        _event(db, ctx, r, "reopened", from_status="rejected", to_status="draft")
        r.status = "draft"


def set_entries(
    db: Session,
    ctx: AuthContext,
    roster_id: uuid.UUID,
    items: list[dict[str, Any]],
    remove: list[dict[str, Any]],
) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    if len(items) + len(remove) > MAX_ITEMS:
        raise ValidationFailedError(f"At most {MAX_ITEMS} changes per request", code="too_many")
    r = _roster(db, ctx, roster_id, lock=True)
    _start_editing(db, ctx, r)
    shifts = _active_shifts(db, ctx.tenant_id)
    emps = _employees(db, ctx.tenant_id, {i["employee_id"] for i in items})
    errors: list[dict[str, Any]] = []
    for n, it in enumerate(items):
        emp = emps.get(it["employee_id"])
        if emp is None:
            errors.append({"index": n, "message": "Employee not found"})
        elif r.department_id and emp.department_id != r.department_id:
            errors.append({"index": n, "message": f"{emp.full_name} is not in this roster's department"})
        if not r.period_start <= it["work_date"] <= r.period_end:
            errors.append({"index": n, "message": "The date is outside the roster period"})
        if it["kind"] == "shift":
            s = shifts.get(it.get("shift_template_id"))  # type: ignore[arg-type]
            if s is None or s.status != "active":
                errors.append({"index": n, "message": "Choose an active shift"})
        elif it.get("shift_template_id"):
            errors.append({"index": n, "message": "A day off has no shift"})
    if errors:
        raise ValidationFailedError("Some roster entries are invalid", details=errors[:50])
    existing = {
        (e.employee_id, e.work_date): e for e in db.scalars(select(RosterEntry).where(RosterEntry.roster_id == r.id))
    }
    changed = 0
    for it in items:
        key = (it["employee_id"], it["work_date"])
        shift_id = it.get("shift_template_id") if it["kind"] == "shift" else None
        e = existing.get(key)
        if e is None:
            e = RosterEntry(
                tenant_id=ctx.tenant_id,
                roster_id=r.id,
                employee_id=key[0],
                work_date=key[1],
                kind=it["kind"],
                shift_template_id=shift_id,
                source="manual",
                note=it.get("note"),
            )
            db.add(e)
            existing[key] = e
            changed += 1
        elif (e.kind, e.shift_template_id) != (it["kind"], shift_id) or e.note != it.get("note"):
            e.kind, e.shift_template_id, e.source, e.note = it["kind"], shift_id, "manual", it.get("note")
            changed += 1
    removed = 0
    for it in remove:
        e = existing.get((it["employee_id"], it["work_date"]))
        if e is None:
            continue
        if e.published_kind is not None:
            # Still published: withdrawn from the draft, removed from the schedule on approval.
            e.kind, e.shift_template_id = None, None
        else:
            db.delete(e)
        removed += 1
    r.version += 1
    db.flush()
    if changed or removed:
        _event(db, ctx, r, "entries_changed", data={"changed": changed, "removed": removed})
    db.commit()
    return {"changed": changed, "removed": removed, "version": r.version}


# --- Conflicts ----------------------------------------------------------------------------------


def _conflicts(db: Session, r: Roster) -> list[dict[str, Any]]:
    tid = r.tenant_id
    rules = rules_for(db, tid)
    entries = list(db.scalars(select(RosterEntry).where(RosterEntry.roster_id == r.id, RosterEntry.kind.is_not(None))))
    if not entries:
        return []
    shifts = _active_shifts(db, tid)
    by_emp: dict[uuid.UUID, dict[date, RosterEntry]] = defaultdict(dict)
    for e in entries:
        by_emp[e.employee_id][e.work_date] = e
    emp_ids = list(by_emp)
    emps = _employees(db, tid, set(emp_ids))
    lo = r.period_start - timedelta(days=rules.max_consecutive_days + 1)
    lo = min(lo, r.period_start - timedelta(days=r.period_start.isoweekday() - 1))
    hi = r.period_end + timedelta(days=7 - r.period_end.isoweekday())
    hi = max(hi, r.period_end + timedelta(days=1))
    resolver = Resolver(db, tid)
    resolver.preload(emp_ids, lo, hi)
    span = _days(lo, hi)
    period = set(_days(r.period_start, r.period_end))

    leave: dict[uuid.UUID, list[tuple[date, date, str]]] = defaultdict(list)
    for emp_id, l_start, l_end, l_status in db.execute(
        select(LeaveRequest.employee_id, LeaveRequest.start_date, LeaveRequest.end_date, LeaveRequest.status).where(
            LeaveRequest.tenant_id == tid,
            LeaveRequest.employee_id.in_(emp_ids),
            LeaveRequest.status.in_(LIVE_LEAVE),
            LeaveRequest.start_date <= r.period_end,
            LeaveRequest.end_date >= r.period_start,
        )
    ).tuples():
        leave[emp_id].append((l_start, l_end, l_status))
    avail: dict[uuid.UUID, list[EmployeeAvailability]] = defaultdict(list)
    for a in db.scalars(
        select(EmployeeAvailability).where(
            EmployeeAvailability.tenant_id == tid,
            EmployeeAvailability.employee_id.in_(emp_ids),
            EmployeeAvailability.status == "active",
            EmployeeAvailability.start_date <= r.period_end,
            EmployeeAvailability.end_date >= r.period_start,
        )
    ):
        avail[a.employee_id].append(a)
    elsewhere = set(
        db.execute(
            select(RosterEntry.employee_id, RosterEntry.work_date).where(
                RosterEntry.tenant_id == tid,
                RosterEntry.roster_id != r.id,
                RosterEntry.published_kind.is_not(None),
                RosterEntry.employee_id.in_(emp_ids),
                RosterEntry.work_date.between(r.period_start, r.period_end),
            )
        ).tuples()
    )

    issues: list[dict[str, Any]] = []
    for emp_id, plan in by_emp.items():
        emp = emps.get(emp_id)
        name = emp.full_name if emp else "Unknown employee"
        found: list[dict[str, Any]] = []
        slots: dict[date, Slot] = {}
        for day in span:
            pe = plan.get(day)
            if pe is not None:
                shift = shifts.get(pe.shift_template_id) if pe.shift_template_id else None
                slots[day] = _slot_for(day, shift) if pe.kind == "shift" else Slot(False)
                if pe.kind == "shift" and (shift is None or shift.status != "active"):
                    found.append(
                        {
                            "work_date": day,
                            "code": "inactive_shift",
                            "severity": "error",
                            "message": "The shift is inactive",
                        }
                    )
            else:
                sched = resolver.for_day(emp_id, day)
                slots[day] = _slot_for(day, sched.shift) if sched.is_working_day else Slot(False)
                if sched.is_working_day and sched.shift is None and sched.start and sched.end:
                    s0, e0 = sched.start.replace(tzinfo=None), sched.end.replace(tzinfo=None)
                    slots[day] = Slot(True, s0, e0, sched.scheduled_minutes)
        for day, e in sorted(plan.items()):
            if emp is None or day < emp.date_of_joining or emp.status == "exited":
                found.append(
                    {
                        "work_date": day,
                        "code": "not_employed",
                        "severity": "error",
                        "message": "Not employed on this day",
                    }
                )
            if (emp_id, day) in elsewhere:
                found.append(
                    {
                        "work_date": day,
                        "code": "published_elsewhere",
                        "severity": "error",
                        "message": "Already published by another roster",
                    }
                )
            if e.kind != "shift":
                continue
            for s, en, st in leave.get(emp_id, []):
                if s <= day <= en:
                    found.append(
                        {
                            "work_date": day,
                            "code": "on_leave" if st == "approved" else "leave_pending",
                            "severity": "error" if st == "approved" else "warning",
                            "message": "On approved leave" if st == "approved" else "Has a pending leave request",
                        }
                    )
            for a in avail.get(emp_id, []):
                if a.start_date <= day <= a.end_date:
                    if a.kind == "unavailable":
                        found.append(
                            {
                                "work_date": day,
                                "code": "unavailable",
                                "severity": "warning",
                                "message": "Marked unavailable",
                            }
                        )
                    elif a.kind == "preferred_off":
                        found.append(
                            {
                                "work_date": day,
                                "code": "preference",
                                "severity": "warning",
                                "message": "Prefers a day off",
                            }
                        )
                    elif a.shift_template_id != e.shift_template_id:
                        found.append(
                            {
                                "work_date": day,
                                "code": "preference",
                                "severity": "warning",
                                "message": "Prefers a different shift",
                            }
                        )
        found.extend(_rule_issues(span, slots, rules, period & set(plan)))
        for f in found:
            f["employee_id"] = emp_id
            f["employee_name"] = name
        issues.extend(found)
    issues.sort(key=lambda i: (i["employee_name"], i["work_date"], i["code"]))
    return issues


def conflicts(db: Session, ctx: AuthContext, roster_id: uuid.UUID) -> dict[str, Any]:
    r = _roster(db, ctx, roster_id)
    items = _conflicts(db, r)
    return {
        "items": items,
        "errors": sum(1 for i in items if i["severity"] == "error"),
        "warnings": sum(1 for i in items if i["severity"] == "warning"),
    }


def _block_on_errors(items: list[dict[str, Any]]) -> None:
    errors = [i for i in items if i["severity"] == "error"]
    if errors:
        raise ConflictError(
            f"The roster has {len(errors)} conflict(s) to fix first",
            code="roster_conflicts",
            details=[
                {"employee_id": str(i["employee_id"]), "work_date": i["work_date"].isoformat(), "code": i["code"]}
                for i in errors[:50]
            ],
        )


# --- Detail -------------------------------------------------------------------------------------


def get_roster(
    db: Session, ctx: AuthContext, roster_id: uuid.UUID, *, page: int = 1, page_size: int = 100
) -> dict[str, Any]:
    r = _roster(db, ctx, roster_id)
    entries = list(db.scalars(select(RosterEntry).where(RosterEntry.roster_id == r.id)))
    emp_ids: set[uuid.UUID] = {e.employee_id for e in entries}
    if r.department_id and r.status in EDITABLE:
        emp_ids |= set(
            db.scalars(
                select(Employee.id).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.department_id == r.department_id,
                    Employee.archived_at.is_(None),
                    Employee.status != "exited",
                    Employee.date_of_joining <= r.period_end,
                )
            )
        )
    emps = sorted(_employees(db, ctx.tenant_id, emp_ids).values(), key=lambda e: (e.first_name, e.last_name))
    total = len(emps)
    emps = emps[(page - 1) * page_size : page * page_size]
    by_emp: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    for e in sorted(entries, key=lambda x: x.work_date):
        by_emp[e.employee_id].append(
            {
                "work_date": e.work_date,
                "kind": e.kind,
                "shift_template_id": e.shift_template_id,
                "source": e.source,
                "note": e.note,
                "published_kind": e.published_kind,
                "published_shift_id": e.published_shift_id,
            }
        )
    dept = db.scalar(select(Department.name).where(Department.id == r.department_id)) if r.department_id else None
    shifts = [
        {
            "id": s.id,
            "name": s.name,
            "code": s.code,
            "start_time": s.start_time,
            "end_time": s.end_time,
            "color": s.color,
            "status": s.status,
        }
        for s in sorted(_active_shifts(db, ctx.tenant_id).values(), key=lambda s: s.name)
    ]
    manage = ctx.has(Perm.ROSTERS_MANAGE)
    return {
        **_summary(r, dept, {}),
        "note": r.note,
        "decision_comment": r.decision_comment,
        "employees_total": total,
        "page": page,
        "page_size": page_size,
        "rows": [
            {
                "employee_id": e.id,
                "employee_name": e.full_name,
                "employee_code": e.employee_code,
                "entries": by_emp.get(e.id, []),
            }
            for e in emps
        ],
        "shifts": shifts,
        "can_edit": manage and r.status in EDITABLE,
        "can_submit": manage and r.status == "draft",
        "can_decide": _can_decide(db, ctx, r),
        "can_revise": manage and r.status == "approved",
        "can_cancel": manage and r.status != "cancelled",
        "can_override": manage and r.status == "approved",
    }


# --- Lifecycle ----------------------------------------------------------------------------------


def _user_ids_for(db: Session, tenant_id: uuid.UUID, employee_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    if not employee_ids:
        return {}
    return {
        emp: user
        for user, emp in db.execute(
            select(TenantMembership.user_id, TenantMembership.employee_id).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.employee_id.in_(employee_ids),
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        ).tuples()
        if emp is not None
    }


def submit(db: Session, ctx: AuthContext, roster_id: uuid.UUID, comment: str | None) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status != "draft":
        raise ConflictError(f"A {r.status} roster cannot be submitted", code="invalid_status")
    count = db.scalar(
        select(func.count())
        .select_from(RosterEntry)
        .where(RosterEntry.roster_id == r.id, RosterEntry.kind.is_not(None))
    )
    withdrawn = db.scalar(
        select(func.count()).select_from(RosterEntry).where(RosterEntry.roster_id == r.id, RosterEntry.kind.is_(None))
    )
    if not count and not withdrawn:
        raise ConflictError("Add at least one roster entry before submitting", code="empty_roster")
    _block_on_errors(_conflicts(db, r))
    r.status, r.submitted_by, r.submitted_at = "submitted", ctx.user_id, _now()
    r.version += 1
    _event(db, ctx, r, "submitted", from_status="draft", to_status="submitted", comment=comment)
    managers = set(
        db.scalars(
            select(Employee.manager_id).where(
                Employee.id.in_(select(RosterEntry.employee_id).where(RosterEntry.roster_id == r.id)),
                Employee.manager_id.is_not(None),
            )
        )
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=list(_user_ids_for(db, ctx.tenant_id, {m for m in managers if m}).values())[:50],
        type="attendance.roster_submitted",
        title=f"Roster to review: {r.name}",
        body=f"{r.period_start} to {r.period_end}",
        resource_type="roster",
        resource_id=r.id,
        link=f"/rosters/{r.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return get_roster(db, ctx, r.id)


def _recalculate(db: Session, tenant_id: uuid.UUID, changes: dict[uuid.UUID, set[date]]) -> None:
    from app.services import attendance_service

    today = local_today(db, tenant_id)
    for emp_id, days in changes.items():
        past = sorted(d for d in days if d <= today)
        if past:
            attendance_service.recalculate_range(db, tenant_id, emp_id, past[0], past[-1])


def _notify_changes(db: Session, ctx: AuthContext, r: Roster, changes: dict[uuid.UUID, set[date]], title: str) -> None:
    users = _user_ids_for(db, ctx.tenant_id, set(changes))
    for emp_id, days in changes.items():
        user = users.get(emp_id)
        if user is None:
            continue
        first, last = min(days), max(days)
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[user],
            type="attendance.roster_published",
            title=title,
            body=f"{len(days)} day(s) between {first} and {last}",
            resource_type="roster",
            resource_id=r.id,
            link="/rosters/me",
            exclude_user=ctx.user_id,
        )


def decide(db: Session, ctx: AuthContext, roster_id: uuid.UUID, approve: bool, comment: str | None) -> dict[str, Any]:
    if not ctx.has(Perm.ROSTERS_APPROVE):
        raise PermissionDeniedError("You cannot approve rosters")
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status != "submitted":
        raise ConflictError(f"A {r.status} roster cannot be decided", code="invalid_status")
    if ctx.user_id in (r.created_by, r.submitted_by):
        raise PermissionDeniedError("You cannot approve or reject a roster you prepared", code="self_approval")
    if not ctx.has(Perm.ROSTERS_MANAGE) and _outside_line(db, ctx, r):
        raise PermissionDeniedError(
            "This roster includes employees outside your reporting line", code="outside_reporting_line"
        )
    if not approve:
        if not comment or len(comment.strip()) < 3:
            raise ValidationFailedError("Give a reason for the rejection", code="comment_required")
        r.status, r.decided_by, r.decided_at, r.decision_comment = "rejected", ctx.user_id, _now(), comment
        r.version += 1
        _event(db, ctx, r, "rejected", from_status="submitted", to_status="rejected", comment=comment)
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[r.submitted_by],
            type="attendance.roster_rejected",
            title=f"Roster returned: {r.name}",
            body=comment,
            resource_type="roster",
            resource_id=r.id,
            link=f"/rosters/{r.id}",
        )
        db.commit()
        return get_roster(db, ctx, r.id)

    _block_on_errors(_conflicts(db, r))
    changes: dict[uuid.UUID, set[date]] = defaultdict(set)
    now = _now()
    for e in db.scalars(select(RosterEntry).where(RosterEntry.roster_id == r.id).with_for_update()):
        before = (e.published_kind, e.published_shift_id)
        if e.kind is None:
            db.delete(e)
            changes[e.employee_id].add(e.work_date)
            continue
        after = (e.kind, e.shift_template_id)
        if before != after:
            e.published_kind, e.published_shift_id, e.published_at = e.kind, e.shift_template_id, now
            changes[e.employee_id].add(e.work_date)
    try:
        db.flush()
    except Exception as exc:  # the published-day unique index
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            db.rollback()
            raise ConflictError(
                "Some days are already published by another roster", code="published_elsewhere"
            ) from None
        raise
    r.status, r.decided_by, r.decided_at, r.decision_comment = "approved", ctx.user_id, now, comment
    r.published_at = now
    r.version += 1
    _event(
        db,
        ctx,
        r,
        "approved",
        from_status="submitted",
        to_status="approved",
        comment=comment,
        data={"employees_changed": len(changes), "days_changed": sum(len(d) for d in changes.values())},
    )
    _recalculate(db, ctx.tenant_id, changes)
    _notify_changes(db, ctx, r, changes, f"Your roster was published: {r.name}")
    db.commit()
    return get_roster(db, ctx, r.id)


def revise(db: Session, ctx: AuthContext, roster_id: uuid.UUID, reason: str) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status != "approved":
        raise ConflictError("Only an approved roster can be revised", code="invalid_status")
    r.status = "draft"
    r.version += 1
    _event(db, ctx, r, "revised", from_status="approved", to_status="draft", comment=reason)
    db.commit()
    return get_roster(db, ctx, r.id)


def cancel(db: Session, ctx: AuthContext, roster_id: uuid.UUID, reason: str) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status == "cancelled":
        raise ConflictError("The roster is already cancelled", code="invalid_status")
    changes: dict[uuid.UUID, set[date]] = defaultdict(set)
    for e in db.scalars(
        select(RosterEntry)
        .where(RosterEntry.roster_id == r.id, RosterEntry.published_kind.is_not(None))
        .with_for_update()
    ):
        e.published_kind, e.published_shift_id, e.published_at = None, None, None
        changes[e.employee_id].add(e.work_date)
    before = r.status
    r.status = "cancelled"
    r.version += 1
    db.flush()
    _event(
        db,
        ctx,
        r,
        "cancelled",
        from_status=before,
        to_status="cancelled",
        comment=reason,
        data={"days_withdrawn": sum(len(d) for d in changes.values())},
    )
    _recalculate(db, ctx.tenant_id, changes)
    _notify_changes(db, ctx, r, changes, f"A published roster was withdrawn: {r.name}")
    db.commit()
    return get_roster(db, ctx, r.id)


def override(db: Session, ctx: AuthContext, roster_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Change one published day immediately (an authorised exception, with a reason)."""
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    if r.status != "approved":
        raise ConflictError("Overrides apply to approved rosters; edit the draft instead", code="invalid_status")
    day: date = data["work_date"]
    if not r.period_start <= day <= r.period_end:
        raise ValidationFailedError("The date is outside the roster period", code="outside_period")
    emp = _employees(db, ctx.tenant_id, {data["employee_id"]}).get(data["employee_id"])
    if emp is None or (r.department_id and emp.department_id != r.department_id):
        raise ValidationFailedError("Employee not found in this roster", code="unknown_employee")
    if day < emp.date_of_joining or emp.status == "exited":
        raise ValidationFailedError("The employee is not employed on this day", code="not_employed")
    kind = data["kind"]
    shift_id = data.get("shift_template_id") if kind == "shift" else None
    if kind == "shift":
        s = _active_shifts(db, ctx.tenant_id).get(shift_id)  # type: ignore[arg-type]
        if s is None or s.status != "active":
            raise ValidationFailedError("Choose an active shift", code="invalid_shift")
    taken = db.scalar(
        select(RosterEntry.roster_id).where(
            RosterEntry.tenant_id == ctx.tenant_id,
            RosterEntry.employee_id == emp.id,
            RosterEntry.work_date == day,
            RosterEntry.published_kind.is_not(None),
            RosterEntry.roster_id != r.id,
        )
    )
    if taken is not None:
        raise ConflictError("This day is published by another roster", code="published_elsewhere")
    e = db.scalar(
        select(RosterEntry)
        .where(RosterEntry.roster_id == r.id, RosterEntry.employee_id == emp.id, RosterEntry.work_date == day)
        .with_for_update()
    )
    before = None
    if e is not None:
        before = {
            "kind": e.published_kind,
            "shift_template_id": str(e.published_shift_id) if e.published_shift_id else None,
        }
    if e is None:
        e = RosterEntry(tenant_id=ctx.tenant_id, roster_id=r.id, employee_id=emp.id, work_date=day)
        db.add(e)
    now = _now()
    e.kind, e.shift_template_id, e.source = kind, shift_id, "override"
    e.published_kind, e.published_shift_id, e.published_at = kind, shift_id, now
    e.note = data["reason"][:300]
    db.flush()
    # Rule check after the change: warnings are recorded, never silently ignored.
    warnings = [
        i["code"]
        for i in _conflicts(db, r)
        if i["employee_id"] == emp.id and i["work_date"] == day and i["code"] not in ("published_elsewhere",)
    ]
    r.version += 1
    _event(
        db,
        ctx,
        r,
        "override",
        comment=data["reason"],
        data={
            "employee_id": str(emp.id),
            "work_date": day.isoformat(),
            "before": before,
            "after": {"kind": kind, "shift_template_id": str(shift_id) if shift_id else None},
            "rule_warnings": warnings,
        },
    )
    _recalculate(db, ctx.tenant_id, {emp.id: {day}})
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, emp.id)],
        type="attendance.roster_changed",
        title=f"Your schedule changed on {day}",
        body="Day off" if kind == "off" else "New shift assigned",
        resource_type="roster",
        resource_id=r.id,
        link="/rosters/me",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return {
        "employee_id": emp.id,
        "work_date": day,
        "kind": kind,
        "shift_template_id": shift_id,
        "rule_warnings": warnings,
    }


def history(db: Session, ctx: AuthContext, roster_id: uuid.UUID) -> list[dict[str, Any]]:
    r = _roster(db, ctx, roster_id)
    rows = db.execute(
        select(RosterEvent, TenantMembership.user_id)
        .outerjoin(
            TenantMembership,
            and_(TenantMembership.user_id == RosterEvent.actor_user_id, TenantMembership.tenant_id == ctx.tenant_id),
        )
        .where(RosterEvent.roster_id == r.id, RosterEvent.tenant_id == ctx.tenant_id)
        .order_by(RosterEvent.created_at, RosterEvent.id)
    ).all()
    from app.models import User

    names = dict(
        db.execute(
            select(User.id, User.full_name).where(User.id.in_({ev.actor_user_id for ev, _ in rows if ev.actor_user_id}))
        )
        .tuples()
        .all()
    )
    return [
        {
            "id": ev.id,
            "action": ev.action,
            "from_status": ev.from_status,
            "to_status": ev.to_status,
            "actor": names.get(ev.actor_user_id) if ev.actor_user_id else None,
            "comment": ev.comment,
            "data": ev.data,
            "created_at": ev.created_at,
        }
        for ev, _ in rows
    ]


# --- Published schedules ------------------------------------------------------------------------


def my_schedule(db: Session, ctx: AuthContext, start: date, end: date) -> list[dict[str, Any]]:
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    _check_period(start, end)
    resolver = Resolver(db, ctx.tenant_id)
    resolver.preload([ctx.employee_id], start, end)
    rostered = {
        d: k
        for d, k in db.execute(
            select(RosterEntry.work_date, RosterEntry.published_kind).where(
                RosterEntry.tenant_id == ctx.tenant_id,
                RosterEntry.employee_id == ctx.employee_id,
                RosterEntry.published_kind.is_not(None),
                RosterEntry.work_date.between(start, end),
            )
        ).tuples()
    }
    out = []
    for day in _days(start, end):
        s = resolver.for_day(ctx.employee_id, day)
        out.append(
            {
                **s.to_out().model_dump(),
                "source": "roster" if day in rostered else ("assignment" if s.shift else "calendar"),
            }
        )
    return out


def team_schedule(db: Session, ctx: AuthContext, start: date, end: date, page: int, page_size: int) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)
    _check_period(start, end)
    conds: list[Any] = [
        Employee.tenant_id == ctx.tenant_id,
        Employee.archived_at.is_(None),
        Employee.status != "exited",
    ]
    if not ctx.has(Perm.ROSTERS_MANAGE):
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        conds.append(Employee.id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    total = db.scalar(select(func.count()).select_from(Employee).where(*conds)) or 0
    emps = list(
        db.scalars(
            select(Employee)
            .where(*conds)
            .order_by(Employee.first_name, Employee.last_name)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    resolver = Resolver(db, ctx.tenant_id)
    resolver.preload([e.id for e in emps], start, end)
    items = []
    for e in emps:
        days = []
        for day in _days(start, end):
            s = resolver.for_day(e.id, day)
            days.append(
                {
                    "work_date": day,
                    "day_type": s.day_type,
                    "shift_id": s.shift.id if s.shift and s.is_working_day else None,
                    "shift_name": s.shift.name if s.shift and s.is_working_day else None,
                }
            )
        items.append({"employee_id": e.id, "employee_name": e.full_name, "days": days})
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# --- Availability -------------------------------------------------------------------------------


def _availability_out(a: EmployeeAvailability) -> dict[str, Any]:
    return {
        "id": a.id,
        "employee_id": a.employee_id,
        "start_date": a.start_date,
        "end_date": a.end_date,
        "kind": a.kind,
        "shift_template_id": a.shift_template_id,
        "note": a.note,
        "status": a.status,
        "created_at": a.created_at,
    }


def _availability_target(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None, *, write: bool) -> uuid.UUID:
    if employee_id is None or employee_id == ctx.employee_id:
        if ctx.employee_id is None:
            raise ConflictError("Your account is not linked to an employee", code="no_employee")
        return ctx.employee_id
    if ctx.has(Perm.ROSTERS_MANAGE):
        approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
        return employee_id
    if not write and ctx.has(Perm.ROSTERS_APPROVE) and approval_service.in_reporting_line(db, ctx, employee_id):
        return employee_id
    raise NotFoundError("Employee not found")


def list_availability(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID | None, start: date | None, end: date | None
) -> list[dict[str, Any]]:
    target = _availability_target(db, ctx, employee_id, write=False)
    conds: list[Any] = [EmployeeAvailability.tenant_id == ctx.tenant_id, EmployeeAvailability.employee_id == target]
    if start:
        conds.append(EmployeeAvailability.end_date >= start)
    if end:
        conds.append(EmployeeAvailability.start_date <= end)
    rows = db.scalars(
        select(EmployeeAvailability).where(*conds).order_by(EmployeeAvailability.start_date.desc()).limit(200)
    )
    return [_availability_out(a) for a in rows]


def add_availability(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    target = _availability_target(db, ctx, data.get("employee_id"), write=True)
    if data["end_date"] < data["start_date"] or (data["end_date"] - data["start_date"]).days > 90:
        raise ValidationFailedError("Give a range of at most 91 days", code="invalid_period")
    if data["start_date"] < local_today(db, ctx.tenant_id):
        raise ValidationFailedError("Availability is for today or later", code="past_date")
    shift_id = data.get("shift_template_id") if data["kind"] == "preferred_shift" else None
    if data["kind"] == "preferred_shift":
        s = _active_shifts(db, ctx.tenant_id).get(shift_id)  # type: ignore[arg-type]
        if s is None or s.status != "active":
            raise ValidationFailedError("Choose an active shift", code="invalid_shift")
    a = EmployeeAvailability(
        tenant_id=ctx.tenant_id,
        employee_id=target,
        start_date=data["start_date"],
        end_date=data["end_date"],
        kind=data["kind"],
        shift_template_id=shift_id,
        note=data.get("note"),
        created_by=ctx.user_id,
    )
    db.add(a)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="roster.availability_added",
        resource_type="employee_availability",
        resource_id=a.id,
        metadata={"employee_id": str(target), "kind": a.kind},
    )
    db.commit()
    return _availability_out(a)


def withdraw_availability(db: Session, ctx: AuthContext, availability_id: uuid.UUID) -> dict[str, Any]:
    a = db.scalar(
        select(EmployeeAvailability)
        .where(EmployeeAvailability.id == availability_id, EmployeeAvailability.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if a is None or (a.employee_id != ctx.employee_id and not ctx.has(Perm.ROSTERS_MANAGE)):
        raise NotFoundError("Availability not found")
    if a.status != "active":
        raise ConflictError("Already withdrawn", code="invalid_status")
    a.status = "withdrawn"
    audit_service.record(
        db, ctx=ctx, action="roster.availability_withdrawn", resource_type="employee_availability", resource_id=a.id
    )
    db.commit()
    return _availability_out(a)


# --- Rotation patterns --------------------------------------------------------------------------


def step_for(pattern: RotationPattern, anchor: date, offset: int, day: date) -> tuple[bool, str | None]:
    """(applies, shift id or None for a day off) for ``day``; nothing before the anchor."""
    if day < anchor or not pattern.steps:
        return False, None
    n = len(pattern.steps)
    if pattern.unit == "day":
        return True, pattern.steps[((day - anchor).days + offset) % n]
    if pattern.unit == "week":
        idx = ((day - anchor).days // 7 + offset) % n
    else:
        idx = ((day.year - anchor.year) * 12 + day.month - anchor.month + offset) % n
    shift = pattern.steps[idx]
    if shift is None or day.isoweekday() in (pattern.rest_days or []):
        return True, None
    return True, shift


def _pattern_out(p: RotationPattern) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "unit": p.unit,
        "steps": p.steps,
        "rest_days": list(p.rest_days or []),
        "status": p.status,
        "updated_at": p.updated_at,
    }


def _validate_steps(
    db: Session, ctx: AuthContext, unit: str, steps: list[Any], rest_days: list[int]
) -> list[str | None]:
    if not 1 <= len(steps) <= 62:
        raise ValidationFailedError("A pattern has 1 to 62 steps", code="invalid_steps")
    if any(d not in range(1, 8) for d in rest_days) or len(set(rest_days)) != len(rest_days):
        raise ValidationFailedError("Rest days are ISO weekdays 1-7", code="invalid_rest_days")
    if unit != "day" and len(rest_days) == 7:
        raise ValidationFailedError("A pattern needs at least one working day", code="invalid_rest_days")
    shifts = _active_shifts(db, ctx.tenant_id)
    out: list[str | None] = []
    for s in steps:
        if s is None:
            out.append(None)
            continue
        sid = uuid.UUID(str(s))
        shift = shifts.get(sid)
        if shift is None or shift.status != "active":
            raise ValidationFailedError("Every step must be an active shift or a day off", code="invalid_steps")
        out.append(str(sid))
    if all(s is None for s in out):
        raise ValidationFailedError("A pattern needs at least one shift", code="invalid_steps")
    return out


def simulate(
    db: Session, ctx: AuthContext, unit: str, steps: list[str | None], rest_days: list[int]
) -> list[dict[str, Any]]:
    """Rule issues of a pattern over two cycles from a Monday (one issue per code)."""
    shifts = _active_shifts(db, ctx.tenant_id)
    p = RotationPattern(unit=unit, steps=steps, rest_days=rest_days)
    anchor = date(2024, 1, 1)  # a Monday; the result does not depend on the year
    if unit == "day":
        length = 2 * len(steps) + 7
    elif unit == "week":
        length = 2 * len(steps) * 7 + 7
    else:
        length = 2 * len(steps) * 31 + 7
    days = _days(anchor, anchor + timedelta(days=length - 1))
    slots: dict[date, Slot] = {}
    for day in days:
        _, sid = step_for(p, anchor, 0, day)
        slots[day] = _slot_for(day, shifts.get(uuid.UUID(sid))) if sid else Slot(False)
    seen: dict[str, dict[str, Any]] = {}
    for issue in _rule_issues(days, slots, rules_for(db, ctx.tenant_id), set(days)):
        seen.setdefault(issue["code"], {"code": issue["code"], "message": issue["message"]})
    return list(seen.values())


def list_patterns(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx, Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)
    rows = db.scalars(
        select(RotationPattern).where(RotationPattern.tenant_id == ctx.tenant_id).order_by(RotationPattern.name)
    )
    return [_pattern_out(p) for p in rows]


def validate_pattern(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    steps = _validate_steps(db, ctx, data["unit"], data["steps"], data.get("rest_days") or [])
    issues = simulate(db, ctx, data["unit"], steps, data.get("rest_days") or [])
    return {"valid": not issues, "issues": issues}


def save_pattern(db: Session, ctx: AuthContext, pattern_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    rest = data.get("rest_days") or []
    steps = _validate_steps(db, ctx, data["unit"], data["steps"], rest)
    issues = simulate(db, ctx, data["unit"], steps, rest)
    if issues:
        raise ValidationFailedError(
            "The pattern breaks the company's planning rules", code="pattern_breaks_rules", details=issues
        )
    _name_free(db, RotationPattern, ctx, data["name"], pattern_id, "A pattern with this name already exists")
    if pattern_id is None:
        p = RotationPattern(tenant_id=ctx.tenant_id, created_by=ctx.user_id)
        db.add(p)
    else:
        found = db.scalar(
            select(RotationPattern)
            .where(RotationPattern.id == pattern_id, RotationPattern.tenant_id == ctx.tenant_id)
            .with_for_update()
        )
        if found is None:
            raise NotFoundError("Pattern not found")
        p = found
    p.name, p.unit, p.steps, p.rest_days = data["name"].strip(), data["unit"], steps, rest
    p.status = data.get("status") or p.status or "active"
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="rotation.pattern_saved",
        resource_type="rotation_pattern",
        resource_id=p.id,
        metadata={"unit": p.unit, "steps": len(steps), "created": pattern_id is None},
    )
    db.commit()
    return _pattern_out(p)


def _name_free(db: Session, model: Any, ctx: AuthContext, name: str, own_id: uuid.UUID | None, message: str) -> None:
    """Refuse a name another row of the company already uses (checked before any change)."""
    stmt = select(model.id).where(model.tenant_id == ctx.tenant_id, func.lower(model.name) == name.strip().lower())
    if own_id is not None:
        stmt = stmt.where(model.id != own_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise ConflictError(message, code="duplicate")


# --- Rotation groups ----------------------------------------------------------------------------


def _group_out(db: Session, g: RotationGroup) -> dict[str, Any]:
    members = db.execute(
        select(RotationGroupMember, Employee.first_name, Employee.last_name, Employee.display_name)
        .join(Employee, Employee.id == RotationGroupMember.employee_id)
        .where(RotationGroupMember.group_id == g.id)
        .order_by(Employee.first_name)
    ).all()
    return {
        "id": g.id,
        "name": g.name,
        "pattern_id": g.pattern_id,
        "anchor_date": g.anchor_date,
        "department_id": g.department_id,
        "status": g.status,
        "members": [
            {
                "employee_id": m.employee_id,
                "employee_name": display or f"{first} {last}",
                "step_offset": m.step_offset,
            }
            for m, first, last, display in members
        ],
    }


def list_groups(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx, Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)
    rows = db.scalars(
        select(RotationGroup).where(RotationGroup.tenant_id == ctx.tenant_id).order_by(RotationGroup.name)
    )
    return [_group_out(db, g) for g in rows]


def save_group(db: Session, ctx: AuthContext, group_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    pattern = db.scalar(
        select(RotationPattern).where(
            RotationPattern.id == data["pattern_id"], RotationPattern.tenant_id == ctx.tenant_id
        )
    )
    if pattern is None:
        raise ValidationFailedError("Pattern not found", code="unknown_pattern")
    _check_department(db, ctx, data.get("department_id"))
    _name_free(db, RotationGroup, ctx, data["name"], group_id, "A rotation group with this name already exists")
    if group_id is None:
        g = RotationGroup(tenant_id=ctx.tenant_id, created_by=ctx.user_id)
        db.add(g)
    else:
        found = db.scalar(
            select(RotationGroup)
            .where(RotationGroup.id == group_id, RotationGroup.tenant_id == ctx.tenant_id)
            .with_for_update()
        )
        if found is None:
            raise NotFoundError("Rotation group not found")
        g = found
    g.name, g.pattern_id, g.anchor_date = data["name"].strip(), pattern.id, data["anchor_date"]
    g.department_id = data.get("department_id")
    g.status = data.get("status") or g.status or "active"
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="rotation.group_saved",
        resource_type="rotation_group",
        resource_id=g.id,
        metadata={"pattern_id": str(pattern.id), "created": group_id is None},
    )
    db.commit()
    return _group_out(db, g)


def set_members(db: Session, ctx: AuthContext, group_id: uuid.UUID, members: list[dict[str, Any]]) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    g = db.scalar(
        select(RotationGroup)
        .where(RotationGroup.id == group_id, RotationGroup.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if g is None:
        raise NotFoundError("Rotation group not found")
    if len(members) > 1000:
        raise ValidationFailedError("At most 1000 members", code="too_many")
    ids = {m["employee_id"] for m in members}
    if len(ids) != len(members):
        raise ValidationFailedError("An employee is listed twice", code="duplicate_member")
    emps = _employees(db, ctx.tenant_id, ids)
    missing = ids - set(emps)
    if missing:
        raise ValidationFailedError("Employee not found", code="unknown_employee")
    if g.department_id and any(e.department_id != g.department_id for e in emps.values()):
        raise ValidationFailedError("Members must belong to the group's department", code="wrong_department")
    elsewhere = db.execute(
        select(RotationGroupMember.employee_id, RotationGroup.name)
        .join(RotationGroup, RotationGroup.id == RotationGroupMember.group_id)
        .where(
            RotationGroupMember.tenant_id == ctx.tenant_id,
            RotationGroupMember.employee_id.in_(ids),
            RotationGroupMember.group_id != g.id,
        )
    ).all()
    if elsewhere:
        raise ConflictError(
            "Some employees already follow another rotation",
            code="in_other_group",
            details=[{"employee_id": str(e), "group": n} for e, n in elsewhere[:50]],
        )
    db.execute(delete(RotationGroupMember).where(RotationGroupMember.group_id == g.id))
    for m in members:
        db.add(
            RotationGroupMember(
                tenant_id=ctx.tenant_id,
                group_id=g.id,
                employee_id=m["employee_id"],
                step_offset=m.get("step_offset", 0),
            )
        )
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="rotation.members_set",
        resource_type="rotation_group",
        resource_id=g.id,
        metadata={"members": len(members)},
    )
    db.commit()
    return _group_out(db, g)


def apply_rotation(
    db: Session, ctx: AuthContext, roster_id: uuid.UUID, group_id: uuid.UUID, overwrite: bool
) -> dict[str, Any]:
    _require(ctx, Perm.ROSTERS_MANAGE)
    r = _roster(db, ctx, roster_id, lock=True)
    _start_editing(db, ctx, r)
    g = db.scalar(select(RotationGroup).where(RotationGroup.id == group_id, RotationGroup.tenant_id == ctx.tenant_id))
    if g is None:
        raise NotFoundError("Rotation group not found")
    pattern = db.get(RotationPattern, g.pattern_id)
    if g.status != "active" or pattern is None or pattern.status != "active":
        raise ConflictError("The group or its pattern is inactive", code="inactive")
    members = list(db.scalars(select(RotationGroupMember).where(RotationGroupMember.group_id == g.id)))
    emps = _employees(db, ctx.tenant_id, {m.employee_id for m in members})
    existing = {
        (e.employee_id, e.work_date): e for e in db.scalars(select(RosterEntry).where(RosterEntry.roster_id == r.id))
    }
    shifts = _active_shifts(db, ctx.tenant_id)
    created = updated = skipped = 0
    outside = 0
    for m in members:
        emp = emps.get(m.employee_id)
        if emp is None or (r.department_id and emp.department_id != r.department_id):
            outside += 1
            continue
        for day in _days(r.period_start, r.period_end):
            applies, sid = step_for(pattern, g.anchor_date, m.step_offset, day)
            if not applies:
                continue
            shift_id = uuid.UUID(sid) if sid else None
            if shift_id and (shifts.get(shift_id) is None or shifts[shift_id].status != "active"):
                skipped += 1
                continue
            kind = "shift" if shift_id else "off"
            e = existing.get((emp.id, day))
            if e is None:
                db.add(
                    RosterEntry(
                        tenant_id=ctx.tenant_id,
                        roster_id=r.id,
                        employee_id=emp.id,
                        work_date=day,
                        kind=kind,
                        shift_template_id=shift_id,
                        source="rotation",
                    )
                )
                created += 1
            elif e.kind is not None and e.source == "manual" and not overwrite:
                skipped += 1
            elif (e.kind, e.shift_template_id) != (kind, shift_id):
                e.kind, e.shift_template_id, e.source = kind, shift_id, "rotation"
                updated += 1
    r.version += 1
    db.flush()
    result = {"created": created, "updated": updated, "skipped": skipped, "outside_department": outside}
    _event(db, ctx, r, "rotation_applied", data={"group_id": str(g.id), **result})
    db.commit()
    return result
