"""Shift templates, shift assignments, work calendars, holidays and the resolution of an
employee's schedule for a day.

Resolution for (employee, date), all in the company time zone (``tenants.timezone``):
1. Calendar: the employee's calendar assignment in force on the date, else their location's,
   else the company default calendar, else Monday–Friday.
2. A holiday on that calendar makes the day a non-working "holiday".
3. Shift: the employee's shift assignment in force on the date, else the assignment of a
   team they belong to (the most recently started), else the attendance policy's default
   schedule. A shift with ``days_of_week`` decides working days itself; otherwise the
   calendar's work week does.
4. ``end_time <= start_time`` means the shift ends the next day (overnight); the whole
   shift belongs to the work date it starts on.
5. A **published roster** entry for the day (Phase 19) takes precedence over steps 3 and the work
   week: a rostered shift makes the day a working day on that shift (even on a holiday), a
   rostered day off makes it a weekly off. Draft roster entries have no effect.

Overlapping assignments for the same employee or team are refused, so at most one applies.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models import (
    AttendancePolicy,
    CalendarAssignment,
    CompanyHoliday,
    CompanyProfile,
    Employee,
    Location,
    RosterEntry,
    ShiftAssignment,
    ShiftTemplate,
    Team,
    TeamMembership,
    Tenant,
    WorkCalendar,
)
from app.schemas.employee import EmployeeRef
from app.schemas.time import (
    CalendarAssignmentOut,
    CalendarAssignmentWrite,
    CalendarOut,
    CalendarUpdate,
    CalendarWrite,
    HolidayOut,
    HolidayWrite,
    RefOut,
    ScheduleDay,
    ShiftAssignmentOut,
    ShiftAssignmentWrite,
    ShiftOut,
    ShiftUpdate,
    ShiftWrite,
)
from app.services import audit_service

DEFAULT_WORK_WEEK = (1, 2, 3, 4, 5)


def now_utc() -> datetime:
    """The clock used by attendance and leave rules (one place, so tests can fix it)."""
    return datetime.now(UTC)


def tenant_zone(db: Session, tenant_id: uuid.UUID) -> ZoneInfo:
    name = db.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id)) or "UTC"
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def local_today(db: Session, tenant_id: uuid.UUID) -> date:
    return now_utc().astimezone(tenant_zone(db, tenant_id)).date()


def minutes_between(start: time, end: time) -> int:
    s, e = start.hour * 60 + start.minute, end.hour * 60 + end.minute
    return e - s if e > s else e + 1440 - s


def default_policy(tenant_id: uuid.UUID) -> AttendancePolicy:
    """The built-in policy used until a company saves its own (not persisted)."""
    return AttendancePolicy(
        id=None,
        tenant_id=tenant_id,
        effective_from=date(2000, 1, 1),
        default_shift_start=time(9, 0),
        default_shift_end=time(18, 0),
        default_break_minutes=60,
        grace_minutes=10,
        early_departure_grace_minutes=10,
        half_day_minutes=240,
        full_day_minutes=420,
        auto_break_minutes=60,
        overtime_enabled=True,
        overtime_threshold_minutes=30,
        overtime_daily_cap_minutes=240,
        overtime_on_days_off=True,
        overtime_rate_multiplier=Decimal("1.50"),
    )


# --- Resolution -------------------------------------------------------------------------


@dataclass
class Schedule:
    work_date: date
    is_working_day: bool
    day_type: str  # working | weekly_off | holiday
    holiday_name: str | None
    shift: ShiftTemplate | None
    start: datetime | None
    end: datetime | None
    scheduled_minutes: int
    break_minutes: int
    grace_minutes: int
    calendar_name: str | None
    policy: AttendancePolicy

    def to_out(self) -> ScheduleDay:
        return ScheduleDay(
            work_date=self.work_date,
            is_working_day=self.is_working_day,
            day_type=self.day_type,
            holiday_name=self.holiday_name,
            shift_id=self.shift.id if self.shift else None,
            shift_name=self.shift.name if self.shift else None,
            scheduled_start=self.start,
            scheduled_end=self.end,
            scheduled_minutes=self.scheduled_minutes,
            calendar_name=self.calendar_name,
        )


@dataclass
class Resolver:
    """Resolves schedules for many employees and days with a bounded number of queries.
    ``preload`` loads assignments for a batch of employees over a date range."""

    db: Session
    tenant_id: uuid.UUID
    zone: ZoneInfo = field(init=False)
    _policies: list[AttendancePolicy] = field(init=False)
    _calendars: dict[uuid.UUID, WorkCalendar] = field(init=False)
    _default_calendar: WorkCalendar | None = field(init=False)
    _holidays: dict[tuple[uuid.UUID, date], str] = field(default_factory=dict, init=False)
    _holiday_range: tuple[date, date] | None = field(default=None, init=False)
    _shifts: dict[uuid.UUID, ShiftTemplate] = field(init=False)
    _employees: dict[uuid.UUID, Employee] = field(default_factory=dict, init=False)
    _emp_shift: dict[uuid.UUID, list[ShiftAssignment]] = field(default_factory=dict, init=False)
    _team_shift: dict[uuid.UUID, list[ShiftAssignment]] = field(default_factory=dict, init=False)
    _teams_of: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict, init=False)
    _emp_cal: dict[uuid.UUID, list[CalendarAssignment]] = field(default_factory=dict, init=False)
    _loc_cal: dict[uuid.UUID, list[CalendarAssignment]] = field(default_factory=dict, init=False)
    _loaded: set[uuid.UUID] = field(default_factory=set, init=False)
    _company_week: tuple[int, ...] = field(default=DEFAULT_WORK_WEEK, init=False)
    # Published roster days: (employee, date) -> shift id, or None for a rostered day off.
    _roster: dict[tuple[uuid.UUID, date], uuid.UUID | None] = field(default_factory=dict, init=False)
    _roster_range: dict[uuid.UUID, tuple[date, date]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        db, tid = self.db, self.tenant_id
        self.zone = tenant_zone(db, tid)
        week = db.scalar(select(CompanyProfile.work_week).where(CompanyProfile.tenant_id == tid))
        if week:
            self._company_week = tuple(week)
        self._policies = list(
            db.scalars(
                select(AttendancePolicy)
                .where(AttendancePolicy.tenant_id == tid)
                .order_by(AttendancePolicy.effective_from.desc())
            )
        )
        cals = db.scalars(select(WorkCalendar).where(WorkCalendar.tenant_id == tid)).all()
        self._calendars = {c.id: c for c in cals}
        self._default_calendar = next((c for c in cals if c.is_default and c.status == "active"), None)
        self._shifts = {s.id: s for s in db.scalars(select(ShiftTemplate).where(ShiftTemplate.tenant_id == tid))}
        for a in db.scalars(
            select(CalendarAssignment).where(
                CalendarAssignment.tenant_id == tid, CalendarAssignment.location_id.is_not(None)
            )
        ):
            self._loc_cal.setdefault(a.location_id, []).append(a)  # type: ignore[arg-type]
        for sa_ in db.scalars(
            select(ShiftAssignment).where(ShiftAssignment.tenant_id == tid, ShiftAssignment.team_id.is_not(None))
        ):
            self._team_shift.setdefault(sa_.team_id, []).append(sa_)  # type: ignore[arg-type]

    def policy_on(self, day: date) -> AttendancePolicy:
        for p in self._policies:
            if p.effective_from <= day:
                return p
        return default_policy(self.tenant_id)

    def _load_holidays(self, start: date, end: date) -> None:
        if self._holiday_range and self._holiday_range[0] <= start and end <= self._holiday_range[1]:
            return
        lo = min(start, self._holiday_range[0]) if self._holiday_range else start
        hi = max(end, self._holiday_range[1]) if self._holiday_range else end
        rows = self.db.execute(
            select(CompanyHoliday.calendar_id, CompanyHoliday.holiday_date, CompanyHoliday.name).where(
                CompanyHoliday.tenant_id == self.tenant_id,
                CompanyHoliday.holiday_date.between(lo, hi),
            )
        ).all()
        self._holidays = {(r.calendar_id, r.holiday_date): r.name for r in rows}
        self._holiday_range = (lo, hi)

    def _load_roster(self, employee_ids: list[uuid.UUID], start: date, end: date) -> None:
        ids = [
            e
            for e in employee_ids
            if not (e in self._roster_range and self._roster_range[e][0] <= start and end <= self._roster_range[e][1])
        ]
        if not ids:
            return
        for emp, day, kind, shift in self.db.execute(
            select(
                RosterEntry.employee_id,
                RosterEntry.work_date,
                RosterEntry.published_kind,
                RosterEntry.published_shift_id,
            ).where(
                RosterEntry.tenant_id == self.tenant_id,
                RosterEntry.employee_id.in_(ids),
                RosterEntry.published_kind.is_not(None),
                RosterEntry.work_date.between(start, end),
            )
        ).tuples():
            self._roster[(emp, day)] = shift if kind == "shift" else None
        for e in ids:
            old = self._roster_range.get(e)
            joined = old and start <= old[1] + timedelta(days=1) and end >= old[0] - timedelta(days=1)
            self._roster_range[e] = (min(start, old[0]), max(end, old[1])) if old and joined else (start, end)

    def preload(self, employee_ids: list[uuid.UUID], start: date, end: date) -> None:
        self._load_roster(employee_ids, start - timedelta(days=1), end + timedelta(days=1))
        ids = [e for e in employee_ids if e not in self._loaded]
        self._load_holidays(start, end)
        if not ids:
            return
        db, tid = self.db, self.tenant_id
        for emp in db.scalars(select(Employee).where(Employee.tenant_id == tid, Employee.id.in_(ids))):
            self._employees[emp.id] = emp
        for sa_ in db.scalars(
            select(ShiftAssignment).where(ShiftAssignment.tenant_id == tid, ShiftAssignment.employee_id.in_(ids))
        ):
            self._emp_shift.setdefault(sa_.employee_id, []).append(sa_)  # type: ignore[arg-type]
        for ca in db.scalars(
            select(CalendarAssignment).where(
                CalendarAssignment.tenant_id == tid, CalendarAssignment.employee_id.in_(ids)
            )
        ):
            self._emp_cal.setdefault(ca.employee_id, []).append(ca)  # type: ignore[arg-type]
        for tm in db.execute(
            select(TeamMembership.employee_id, TeamMembership.team_id).where(
                TeamMembership.tenant_id == tid, TeamMembership.employee_id.in_(ids)
            )
        ):
            self._teams_of.setdefault(tm.employee_id, []).append(tm.team_id)
        self._loaded.update(ids)

    @staticmethod
    def _in_force(rows: list[Any], day: date) -> Any | None:
        live = [r for r in rows if r.effective_from <= day and (r.effective_to is None or r.effective_to >= day)]
        return max(live, key=lambda r: r.effective_from) if live else None

    def for_day(self, employee_id: uuid.UUID, day: date) -> Schedule:
        if employee_id not in self._loaded:
            self.preload([employee_id], day - timedelta(days=1), day + timedelta(days=1))
        self._load_holidays(day, day)
        emp = self._employees.get(employee_id)
        policy = self.policy_on(day)

        assigned = self._in_force(self._emp_cal.get(employee_id, []), day)
        if assigned is None and emp and emp.location_id:
            assigned = self._in_force(self._loc_cal.get(emp.location_id, []), day)
        calendar = self._calendars.get(assigned.calendar_id) if assigned else None
        if calendar is None or calendar.status != "active":
            calendar = self._default_calendar

        shift: ShiftTemplate | None = None
        if a := self._in_force(self._emp_shift.get(employee_id, []), day):
            shift = self._shifts.get(a.shift_template_id)
        else:
            team_rows = [r for t in self._teams_of.get(employee_id, []) for r in self._team_shift.get(t, [])]
            if a := self._in_force(team_rows, day):
                shift = self._shifts.get(a.shift_template_id)
        if shift is not None and shift.status != "active":
            shift = None

        holiday = self._holidays.get((calendar.id, day)) if calendar else None
        work_week = tuple(calendar.work_week) if calendar else self._company_week
        if shift is not None and shift.days_of_week:
            work_week = tuple(shift.days_of_week)
        weekday = day.isoweekday()
        covered = self._roster_range.get(employee_id)
        if covered is None or not covered[0] <= day <= covered[1]:
            self._load_roster([employee_id], day - timedelta(days=31), day + timedelta(days=31))
        rostered = (employee_id, day) in self._roster
        rostered_shift = self._shifts.get(self._roster[(employee_id, day)]) if rostered else None  # type: ignore[arg-type]
        if rostered and rostered_shift is not None:
            shift, day_type = rostered_shift, "working"
        elif rostered:
            day_type = "holiday" if holiday else "weekly_off"
        elif holiday:
            day_type = "holiday"
        elif weekday in work_week:
            day_type = "working"
        else:
            day_type = "weekly_off"

        start_t = shift.start_time if shift else policy.default_shift_start
        end_t = shift.end_time if shift else policy.default_shift_end
        break_m = shift.break_minutes if shift else policy.default_break_minutes
        grace = shift.grace_minutes if shift and shift.grace_minutes is not None else policy.grace_minutes
        start = datetime.combine(day, start_t, self.zone)
        end_day = day if end_t > start_t else day + timedelta(days=1)
        end = datetime.combine(end_day, end_t, self.zone)
        working = day_type == "working"
        return Schedule(
            work_date=day,
            is_working_day=working,
            day_type=day_type,
            holiday_name=holiday,
            shift=shift,
            start=start if working else None,
            end=end if working else None,
            scheduled_minutes=max(minutes_between(start_t, end_t) - break_m, 0) if working else 0,
            break_minutes=break_m,
            grace_minutes=grace,
            calendar_name=calendar.name if calendar else None,
            policy=policy,
        )

    def work_date_for(self, employee_id: uuid.UUID, moment: datetime) -> date:
        """The work date a punch at ``moment`` belongs to. A punch shortly after midnight
        belongs to the previous day while that day's overnight shift is still running."""
        local = moment.astimezone(self.zone)
        today = local.date()
        yesterday = self.for_day(employee_id, today - timedelta(days=1))
        if yesterday.shift is not None and yesterday.shift.end_time <= yesterday.shift.start_time:
            end = datetime.combine(today, yesterday.shift.end_time, self.zone)
            if local <= end + timedelta(hours=2):
                return yesterday.work_date
        return today


def schedule_range(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, start: date, end: date) -> list[Schedule]:
    resolver = Resolver(db, tenant_id)
    resolver.preload([employee_id], start, end)
    days = (end - start).days
    return [resolver.for_day(employee_id, start + timedelta(days=i)) for i in range(days + 1)]


# --- Shift templates --------------------------------------------------------------------


def _shift_out(s: ShiftTemplate) -> ShiftOut:
    return ShiftOut(
        id=s.id,
        name=s.name,
        code=s.code,
        start_time=s.start_time,
        end_time=s.end_time,
        break_minutes=s.break_minutes,
        days_of_week=list(s.days_of_week or []),
        grace_minutes=s.grace_minutes,
        color=s.color,
        status=s.status,
        overnight=s.end_time <= s.start_time,
        duration_minutes=minutes_between(s.start_time, s.end_time),
    )


def _shift(db: Session, tenant_id: uuid.UUID, shift_id: uuid.UUID) -> ShiftTemplate:
    s = db.scalar(select(ShiftTemplate).where(ShiftTemplate.tenant_id == tenant_id, ShiftTemplate.id == shift_id))
    if s is None:
        raise NotFoundError("Shift not found")
    return s


def list_shifts(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[ShiftOut]:
    stmt = select(ShiftTemplate).where(ShiftTemplate.tenant_id == ctx.tenant_id)
    if not include_inactive:
        stmt = stmt.where(ShiftTemplate.status == "active")
    return [_shift_out(s) for s in db.scalars(stmt.order_by(ShiftTemplate.start_time, ShiftTemplate.name))]


def _flush_unique(db: Session, obj: object, message: str) -> None:
    try:
        with db.begin_nested():
            db.add(obj)
            db.flush()
    except IntegrityError:
        raise ConflictError(message) from None


def create_shift(db: Session, ctx: AuthContext, data: ShiftWrite) -> ShiftOut:
    exists = db.scalar(
        select(ShiftTemplate.id).where(
            ShiftTemplate.tenant_id == ctx.tenant_id,
            or_(
                func.lower(ShiftTemplate.code) == data.code.lower(), func.lower(ShiftTemplate.name) == data.name.lower()
            ),
        )
    )
    if exists:
        raise ConflictError("A shift with this name or code already exists")
    shift = ShiftTemplate(tenant_id=ctx.tenant_id, **data.model_dump())
    _flush_unique(db, shift, "A shift with this name or code already exists")
    audit_service.record(
        db,
        action="shift.created",
        resource_type="shift",
        resource_id=shift.id,
        ctx=ctx,
        metadata={"name": shift.name, "start": str(shift.start_time), "end": str(shift.end_time)},
    )
    db.commit()
    return _shift_out(shift)


def update_shift(db: Session, ctx: AuthContext, shift_id: uuid.UUID, data: ShiftUpdate) -> ShiftOut:
    shift = _shift(db, ctx.tenant_id, shift_id)
    values = data.model_dump(exclude_unset=True)
    before = {k: getattr(shift, k) for k in values}
    for k, v in values.items():
        setattr(shift, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A shift with this name already exists") from None
    audit_service.record(
        db,
        action="shift.updated",
        resource_type="shift",
        resource_id=shift.id,
        ctx=ctx,
        metadata={"changes": audit_service.diff(before, values)},
    )
    db.commit()
    return _shift_out(shift)


# --- Shift assignments ------------------------------------------------------------------


def _check_overlap(
    db: Session,
    model: Any,
    column: Any,
    target: uuid.UUID,
    start: date,
    end: date | None,
    tenant_id: uuid.UUID,
    what: str,
) -> None:
    stmt = select(model).where(
        model.tenant_id == tenant_id,
        column == target,
        or_(model.effective_to.is_(None), model.effective_to >= start),
    )
    if end is not None:
        stmt = stmt.where(model.effective_from <= end)
    clash = db.scalars(stmt.limit(1)).first()
    if clash is not None:
        until = clash.effective_to.isoformat() if clash.effective_to else "open-ended"
        raise ConflictError(
            f"This {what} already has an assignment from {clash.effective_from.isoformat()} to {until}. "
            "End it before the new one starts.",
            code="assignment_overlap",
            details={"assignment_id": str(clash.id)},
        )


def _ref(obj: Any) -> RefOut | None:
    return RefOut(id=obj.id, name=obj.name) if obj is not None else None


def _assignment_out(db: Session, a: ShiftAssignment) -> ShiftAssignmentOut:
    shift = db.get(ShiftTemplate, a.shift_template_id)
    emp = db.get(Employee, a.employee_id) if a.employee_id else None
    team = db.get(Team, a.team_id) if a.team_id else None
    return ShiftAssignmentOut(
        id=a.id,
        shift=RefOut(id=shift.id, name=shift.name),  # type: ignore[union-attr]
        employee=EmployeeRef.model_validate(emp) if emp else None,
        team=_ref(team),
        effective_from=a.effective_from,
        effective_to=a.effective_to,
    )


def list_assignments(
    db: Session,
    ctx: AuthContext,
    *,
    employee_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
    active_on: date | None = None,
) -> list[ShiftAssignmentOut]:
    stmt = select(ShiftAssignment).where(ShiftAssignment.tenant_id == ctx.tenant_id)
    if employee_id:
        stmt = stmt.where(ShiftAssignment.employee_id == employee_id)
    if team_id:
        stmt = stmt.where(ShiftAssignment.team_id == team_id)
    if active_on:
        stmt = stmt.where(
            ShiftAssignment.effective_from <= active_on,
            or_(ShiftAssignment.effective_to.is_(None), ShiftAssignment.effective_to >= active_on),
        )
    rows = db.scalars(stmt.order_by(ShiftAssignment.effective_from.desc()).limit(500))
    return [_assignment_out(db, a) for a in rows]


def create_assignment(db: Session, ctx: AuthContext, data: ShiftAssignmentWrite) -> ShiftAssignmentOut:
    shift = _shift(db, ctx.tenant_id, data.shift_template_id)
    if shift.status != "active":
        raise ValidationFailedError("This shift is inactive")
    if data.employee_id:
        if (
            db.scalar(
                select(Employee.id).where(
                    Employee.tenant_id == ctx.tenant_id, Employee.id == data.employee_id, Employee.archived_at.is_(None)
                )
            )
            is None
        ):
            raise NotFoundError("Employee not found")
        _check_overlap(
            db,
            ShiftAssignment,
            ShiftAssignment.employee_id,
            data.employee_id,
            data.effective_from,
            data.effective_to,
            ctx.tenant_id,
            "employee",
        )
    else:
        if db.scalar(select(Team.id).where(Team.tenant_id == ctx.tenant_id, Team.id == data.team_id)) is None:
            raise NotFoundError("Team not found")
        _check_overlap(
            db,
            ShiftAssignment,
            ShiftAssignment.team_id,
            data.team_id,  # type: ignore[arg-type]
            data.effective_from,
            data.effective_to,
            ctx.tenant_id,
            "team",
        )
    a = ShiftAssignment(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data.model_dump())
    db.add(a)
    db.flush()
    audit_service.record(
        db,
        action="shift.assigned",
        resource_type="shift_assignment",
        resource_id=a.id,
        ctx=ctx,
        metadata={
            "shift_id": str(shift.id),
            "employee_id": str(data.employee_id) if data.employee_id else None,
            "team_id": str(data.team_id) if data.team_id else None,
            "from": data.effective_from.isoformat(),
            "to": data.effective_to.isoformat() if data.effective_to else None,
        },
    )
    db.commit()
    return _assignment_out(db, a)


def end_assignment(db: Session, ctx: AuthContext, assignment_id: uuid.UUID, effective_to: date) -> ShiftAssignmentOut:
    a = db.scalar(
        select(ShiftAssignment).where(ShiftAssignment.tenant_id == ctx.tenant_id, ShiftAssignment.id == assignment_id)
    )
    if a is None:
        raise NotFoundError("Assignment not found")
    if effective_to < a.effective_from:
        # Never started: remove it entirely.
        audit_service.record(
            db, action="shift.assignment_removed", resource_type="shift_assignment", resource_id=a.id, ctx=ctx
        )
        out = _assignment_out(db, a)
        db.delete(a)
        db.commit()
        return out
    a.effective_to = effective_to
    audit_service.record(
        db,
        action="shift.assignment_ended",
        resource_type="shift_assignment",
        resource_id=a.id,
        ctx=ctx,
        metadata={"to": effective_to.isoformat()},
    )
    db.commit()
    return _assignment_out(db, a)


# --- Calendars and holidays -------------------------------------------------------------


def _calendar(db: Session, tenant_id: uuid.UUID, calendar_id: uuid.UUID) -> WorkCalendar:
    c = db.scalar(select(WorkCalendar).where(WorkCalendar.tenant_id == tenant_id, WorkCalendar.id == calendar_id))
    if c is None:
        raise NotFoundError("Calendar not found")
    return c


def _calendar_out(db: Session, c: WorkCalendar) -> CalendarOut:
    count = db.scalar(select(func.count()).select_from(CompanyHoliday).where(CompanyHoliday.calendar_id == c.id))
    return CalendarOut(
        id=c.id,
        name=c.name,
        work_week=list(c.work_week),
        is_default=c.is_default,
        status=c.status,
        holiday_count=count or 0,
    )


def list_calendars(db: Session, ctx: AuthContext) -> list[CalendarOut]:
    rows = db.scalars(select(WorkCalendar).where(WorkCalendar.tenant_id == ctx.tenant_id).order_by(WorkCalendar.name))
    return [_calendar_out(db, c) for c in rows]


def _clear_default(db: Session, tenant_id: uuid.UUID, keep: uuid.UUID | None) -> None:
    for c in db.scalars(select(WorkCalendar).where(WorkCalendar.tenant_id == tenant_id, WorkCalendar.is_default)):
        if c.id != keep:
            c.is_default = False
    db.flush()


def create_calendar(db: Session, ctx: AuthContext, data: CalendarWrite) -> CalendarOut:
    if db.scalar(
        select(WorkCalendar.id).where(
            WorkCalendar.tenant_id == ctx.tenant_id, func.lower(WorkCalendar.name) == data.name.lower()
        )
    ):
        raise ConflictError("A calendar with this name already exists")
    has_default = db.scalar(
        select(WorkCalendar.id).where(WorkCalendar.tenant_id == ctx.tenant_id, WorkCalendar.is_default)
    )
    if data.is_default:
        _clear_default(db, ctx.tenant_id, None)
    cal = WorkCalendar(
        tenant_id=ctx.tenant_id, name=data.name, work_week=data.work_week, is_default=data.is_default or not has_default
    )
    _flush_unique(db, cal, "A calendar with this name already exists")
    audit_service.record(
        db,
        action="calendar.created",
        resource_type="work_calendar",
        resource_id=cal.id,
        ctx=ctx,
        metadata={"name": cal.name, "work_week": cal.work_week, "default": cal.is_default},
    )
    db.commit()
    return _calendar_out(db, cal)


def update_calendar(db: Session, ctx: AuthContext, calendar_id: uuid.UUID, data: CalendarUpdate) -> CalendarOut:
    cal = _calendar(db, ctx.tenant_id, calendar_id)
    values = data.model_dump(exclude_unset=True)
    if values.get("is_default") is False and cal.is_default:
        raise ValidationFailedError("Make another calendar the default instead")
    if values.get("status") == "inactive" and cal.is_default:
        raise ValidationFailedError("The default calendar cannot be deactivated")
    if values.get("is_default"):
        _clear_default(db, ctx.tenant_id, cal.id)
    before = {k: getattr(cal, k) for k in values}
    for k, v in values.items():
        setattr(cal, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A calendar with this name already exists") from None
    audit_service.record(
        db,
        action="calendar.updated",
        resource_type="work_calendar",
        resource_id=cal.id,
        ctx=ctx,
        metadata={"changes": audit_service.diff(before, values)},
    )
    db.commit()
    return _calendar_out(db, cal)


def list_holidays(db: Session, ctx: AuthContext, calendar_id: uuid.UUID, year: int | None = None) -> list[HolidayOut]:
    _calendar(db, ctx.tenant_id, calendar_id)
    stmt = select(CompanyHoliday).where(
        CompanyHoliday.tenant_id == ctx.tenant_id, CompanyHoliday.calendar_id == calendar_id
    )
    if year:
        stmt = stmt.where(CompanyHoliday.holiday_date.between(date(year, 1, 1), date(year, 12, 31)))
    return [HolidayOut.model_validate(h) for h in db.scalars(stmt.order_by(CompanyHoliday.holiday_date))]


def add_holiday(db: Session, ctx: AuthContext, calendar_id: uuid.UUID, data: HolidayWrite) -> HolidayOut:
    _calendar(db, ctx.tenant_id, calendar_id)
    if db.scalar(
        select(CompanyHoliday.id).where(
            CompanyHoliday.calendar_id == calendar_id, CompanyHoliday.holiday_date == data.holiday_date
        )
    ):
        raise ConflictError("This calendar already has a holiday on that date")
    h = CompanyHoliday(tenant_id=ctx.tenant_id, calendar_id=calendar_id, **data.model_dump())
    _flush_unique(db, h, "This calendar already has a holiday on that date")
    audit_service.record(
        db,
        action="holiday.added",
        resource_type="work_calendar",
        resource_id=calendar_id,
        ctx=ctx,
        metadata={"date": data.holiday_date.isoformat(), "name": data.name},
    )
    db.commit()
    return HolidayOut.model_validate(h)


def remove_holiday(db: Session, ctx: AuthContext, holiday_id: uuid.UUID) -> None:
    h = db.scalar(
        select(CompanyHoliday).where(CompanyHoliday.tenant_id == ctx.tenant_id, CompanyHoliday.id == holiday_id)
    )
    if h is None:
        raise NotFoundError("Holiday not found")
    audit_service.record(
        db,
        action="holiday.removed",
        resource_type="work_calendar",
        resource_id=h.calendar_id,
        ctx=ctx,
        metadata={"date": h.holiday_date.isoformat(), "name": h.name},
    )
    db.delete(h)
    db.commit()


def _cal_assignment_out(db: Session, a: CalendarAssignment) -> CalendarAssignmentOut:
    cal = db.get(WorkCalendar, a.calendar_id)
    emp = db.get(Employee, a.employee_id) if a.employee_id else None
    loc = db.get(Location, a.location_id) if a.location_id else None
    return CalendarAssignmentOut(
        id=a.id,
        calendar=RefOut(id=cal.id, name=cal.name),  # type: ignore[union-attr]
        employee=EmployeeRef.model_validate(emp) if emp else None,
        location=_ref(loc),
        effective_from=a.effective_from,
        effective_to=a.effective_to,
    )


def list_calendar_assignments(db: Session, ctx: AuthContext) -> list[CalendarAssignmentOut]:
    rows = db.scalars(
        select(CalendarAssignment)
        .where(CalendarAssignment.tenant_id == ctx.tenant_id)
        .order_by(CalendarAssignment.effective_from.desc())
        .limit(500)
    )
    return [_cal_assignment_out(db, a) for a in rows]


def assign_calendar(db: Session, ctx: AuthContext, data: CalendarAssignmentWrite) -> CalendarAssignmentOut:
    _calendar(db, ctx.tenant_id, data.calendar_id)
    if data.employee_id:
        if (
            db.scalar(select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, Employee.id == data.employee_id))
            is None
        ):
            raise NotFoundError("Employee not found")
        _check_overlap(
            db,
            CalendarAssignment,
            CalendarAssignment.employee_id,
            data.employee_id,
            data.effective_from,
            data.effective_to,
            ctx.tenant_id,
            "employee",
        )
    else:
        if (
            db.scalar(select(Location.id).where(Location.tenant_id == ctx.tenant_id, Location.id == data.location_id))
            is None
        ):
            raise NotFoundError("Location not found")
        _check_overlap(
            db,
            CalendarAssignment,
            CalendarAssignment.location_id,
            data.location_id,  # type: ignore[arg-type]
            data.effective_from,
            data.effective_to,
            ctx.tenant_id,
            "location",
        )
    a = CalendarAssignment(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data.model_dump())
    db.add(a)
    db.flush()
    audit_service.record(
        db,
        action="calendar.assigned",
        resource_type="calendar_assignment",
        resource_id=a.id,
        ctx=ctx,
        metadata={"calendar_id": str(data.calendar_id)},
    )
    db.commit()
    return _cal_assignment_out(db, a)


def remove_calendar_assignment(db: Session, ctx: AuthContext, assignment_id: uuid.UUID) -> None:
    a = db.scalar(
        select(CalendarAssignment).where(
            CalendarAssignment.tenant_id == ctx.tenant_id, CalendarAssignment.id == assignment_id
        )
    )
    if a is None:
        raise NotFoundError("Assignment not found")
    audit_service.record(
        db, action="calendar.assignment_removed", resource_type="calendar_assignment", resource_id=a.id, ctx=ctx
    )
    db.delete(a)
    db.commit()
