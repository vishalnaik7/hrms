"""Attendance: policies, clock-in/out, daily summaries, corrections, dashboard and the
daily finalisation job.

Rules:
- Punches are append-only. Clock-in and clock-out take a per-employee advisory lock, so two
  simultaneous clock-ins cannot both succeed; a second clock-in while clocked in, or a
  clock-out while not clocked in, is refused.
- The work date of a punch is the company-local date, except that a punch shortly after
  midnight belongs to the previous day while that day's overnight shift runs (see
  ``schedule_service.Resolver.work_date_for``). A clock-out always closes the open session
  on that session's work date.
- The daily summary is derived from the effective (non-voided) punches, the employee's
  schedule, approved leave and the attendance policy in force on that date, and can be
  recalculated at any time.
- Status (first match): pending correction → on leave (full day) → holiday / weekly off
  (without work) → missing punch (a session left open after the day ended) → absent (no
  work on a past working day) → half day (worked ≥ half-day threshold but < full day, or
  half-day leave) → late (arrived after start + grace) → present.
- Corrections never edit punches: approval voids the punches being replaced (kept, with the
  correction id) and adds new ``correction`` punches. The original values are stored on the
  request. Employees cannot review their own corrections.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, false, func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    AttendanceCorrection,
    AttendancePolicy,
    AttendancePunch,
    AttendanceStatus,
    DailyAttendance,
    Employee,
    EmployeeStatus,
    LeaveRequest,
    OvertimeRequest,
    Tenant,
    TenantStatus,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.time import (
    AttendanceDashboard,
    AttendanceDayDetail,
    AttendancePolicyOut,
    AttendancePolicyWrite,
    CorrectionCreate,
    CorrectionOut,
    DailyAttendanceOut,
    PunchOut,
    ReviewDecision,
    TodayStatus,
)
from app.services import approval_service, audit_service, notification_service, schedule_service
from app.services.schedule_service import Resolver, Schedule, default_policy, local_today

S = AttendanceStatus
ALL = (Perm.ATTENDANCE_READ_ALL,)
TEAM = (Perm.ATTENDANCE_READ_TEAM,)
SELF = (Perm.ATTENDANCE_PUNCH,)
# A session left open longer than this is not closed by a clock-out: it needs a correction.
MAX_SESSION = timedelta(hours=20)


def _now() -> datetime:
    return schedule_service.now_utc()


# --- Policies ---------------------------------------------------------------------------


def _policy_out(p: AttendancePolicy, *, is_default: bool = False) -> AttendancePolicyOut:
    data = {k: getattr(p, k) for k in AttendancePolicyWrite.model_fields}
    return AttendancePolicyOut(id=p.id, is_default=is_default, created_at=getattr(p, "created_at", None), **data)


def list_policies(db: Session, ctx: AuthContext) -> list[AttendancePolicyOut]:
    rows = db.scalars(
        select(AttendancePolicy)
        .where(AttendancePolicy.tenant_id == ctx.tenant_id)
        .order_by(AttendancePolicy.effective_from.desc())
    ).all()
    return [_policy_out(p) for p in rows]


def current_policy(db: Session, ctx: AuthContext) -> AttendancePolicyOut:
    today = local_today(db, ctx.tenant_id)
    p = db.scalar(
        select(AttendancePolicy)
        .where(AttendancePolicy.tenant_id == ctx.tenant_id, AttendancePolicy.effective_from <= today)
        .order_by(AttendancePolicy.effective_from.desc())
        .limit(1)
    )
    return _policy_out(p) if p else _policy_out(default_policy(ctx.tenant_id), is_default=True)


def save_policy(db: Session, ctx: AuthContext, data: AttendancePolicyWrite) -> AttendancePolicyOut:
    """Add a policy version. A version starting on the same date as an existing one replaces
    it only if that version has not taken effect yet; past versions are history."""
    today = local_today(db, ctx.tenant_id)
    existing = db.scalar(
        select(AttendancePolicy).where(
            AttendancePolicy.tenant_id == ctx.tenant_id, AttendancePolicy.effective_from == data.effective_from
        )
    )
    values = data.model_dump()
    if existing is not None:
        if existing.effective_from <= today:
            raise ConflictError(
                "A policy version already took effect on this date. Start the change on a later date.",
                code="policy_in_effect",
            )
        before = {k: getattr(existing, k) for k in values}
        for k, v in values.items():
            setattr(existing, k, v)
        policy = existing
        audit_service.record(
            db,
            action="attendance_policy.updated",
            resource_type="attendance_policy",
            resource_id=policy.id,
            ctx=ctx,
            metadata={"changes": audit_service.diff(_jsonable(before), _jsonable(values))},
        )
    else:
        policy = AttendancePolicy(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **values)
        db.add(policy)
        db.flush()
        audit_service.record(
            db,
            action="attendance_policy.created",
            resource_type="attendance_policy",
            resource_id=policy.id,
            ctx=ctx,
            metadata=_jsonable(values),
        )
    db.commit()
    return _policy_out(policy)


def _jsonable(values: dict[str, Any]) -> dict[str, Any]:
    return {
        k: (v.isoformat() if hasattr(v, "isoformat") else str(v) if isinstance(v, Decimal) else v)
        for k, v in values.items()
    }


# --- Daily calculation ------------------------------------------------------------------


def _effective_punches(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, day: date) -> list[AttendancePunch]:
    return list(
        db.scalars(
            select(AttendancePunch)
            .where(
                AttendancePunch.tenant_id == tenant_id,
                AttendancePunch.employee_id == employee_id,
                AttendancePunch.work_date == day,
                AttendancePunch.voided_at.is_(None),
            )
            .order_by(AttendancePunch.occurred_at, AttendancePunch.id)
        )
    )


def _approved_leave(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, day: date) -> LeaveRequest | None:
    return db.scalar(
        select(LeaveRequest)
        .where(
            LeaveRequest.tenant_id == tenant_id,
            LeaveRequest.employee_id == employee_id,
            LeaveRequest.status == "approved",
            LeaveRequest.start_date <= day,
            LeaveRequest.end_date >= day,
        )
        .limit(1)
    )


def leave_fraction(req: LeaveRequest, day: date) -> Decimal:
    """How much of ``day`` the request covers: 1 or 0.5."""
    session = "full"
    if day == req.start_date and req.start_session != "full":
        session = req.start_session
    if day == req.end_date and req.end_session != "full":
        session = req.end_session
    return Decimal("1") if session == "full" else Decimal("0.5")


def _sessions(punches: list[AttendancePunch]) -> tuple[list[tuple[datetime, datetime]], datetime | None]:
    """Pair punches into (in, out) sessions; returns the sessions and an open clock-in."""
    sessions: list[tuple[datetime, datetime]] = []
    open_in: datetime | None = None
    for p in punches:
        if p.kind == "in":
            if open_in is None:
                open_in = p.occurred_at
        elif open_in is not None:
            sessions.append((open_in, p.occurred_at))
            open_in = None
    return sessions, open_in


def calculate(
    *,
    schedule: Schedule,
    punches: list[AttendancePunch],
    leave: LeaveRequest | None,
    pending_correction: bool,
    day_over: bool,
) -> dict[str, Any]:
    """Pure calculation of a daily summary's fields (no database access)."""
    policy = schedule.policy
    sessions, open_in = _sessions(punches)
    worked = sum(int((out - inn).total_seconds() // 60) for inn, out in sessions)
    gaps = sum(int((sessions[i + 1][0] - sessions[i][1]).total_seconds() // 60) for i in range(len(sessions) - 1))
    if len(sessions) == 1 and policy.auto_break_minutes and worked > 360:
        worked -= policy.auto_break_minutes
        gaps += policy.auto_break_minutes
    first_in = min((p.occurred_at for p in punches if p.kind == "in"), default=None)
    last_out = max((p.occurred_at for p in punches if p.kind == "out"), default=None)
    is_open = open_in is not None
    leave_days = leave_fraction(leave, schedule.work_date) if leave else Decimal("0")

    late = 0
    early = 0
    if schedule.is_working_day and schedule.start and first_in:
        delta = int((first_in - schedule.start).total_seconds() // 60)
        if delta > schedule.grace_minutes:
            late = delta
    if schedule.is_working_day and schedule.end and last_out and not is_open:
        delta = int((schedule.end - last_out).total_seconds() // 60)
        if delta > policy.early_departure_grace_minutes:
            early = delta

    overtime = 0
    if policy.overtime_enabled and worked > 0:
        if schedule.is_working_day:
            extra = worked - schedule.scheduled_minutes
            if extra >= policy.overtime_threshold_minutes and extra > 0:
                overtime = extra
        elif policy.overtime_on_days_off:
            overtime = worked
        overtime = min(overtime, policy.overtime_daily_cap_minutes)

    if pending_correction:
        status = S.PENDING_CORRECTION
    elif leave is not None and leave_days == 1:
        status = S.ON_LEAVE
    elif not schedule.is_working_day and not punches:
        status = S.HOLIDAY if schedule.day_type == "holiday" else S.WEEKLY_OFF
    elif is_open and day_over:
        status = S.MISSING_PUNCH
    elif not punches:
        status = S.ABSENT if leave_days == 0 else S.HALF_DAY
    elif not schedule.is_working_day:
        status = S.PRESENT
    elif is_open:
        status = S.LATE if late else S.PRESENT
    elif leave_days == Decimal("0.5"):
        status = S.HALF_DAY if worked >= policy.half_day_minutes else S.ABSENT
    elif worked >= policy.full_day_minutes:
        status = S.LATE if late else S.PRESENT
    elif worked >= policy.half_day_minutes:
        status = S.HALF_DAY
    else:
        status = S.ABSENT

    return {
        "is_working_day": schedule.is_working_day,
        "scheduled_start": schedule.start,
        "scheduled_end": schedule.end,
        "scheduled_minutes": schedule.scheduled_minutes,
        "first_in": first_in,
        "last_out": last_out,
        "is_open": is_open,
        "worked_minutes": max(worked, 0),
        "break_minutes": max(gaps, 0),
        "late_minutes": late,
        "early_departure_minutes": early,
        "overtime_eligible_minutes": overtime if not is_open else 0,
        "status": str(status),
        "leave_request_id": leave.id if leave else None,
        "leave_days": leave_days,
        "shift_template_id": schedule.shift.id if schedule.shift else None,
        "policy_id": policy.id,
    }


def recalculate(
    db: Session,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    day: date,
    *,
    resolver: Resolver | None = None,
    today: date | None = None,
) -> DailyAttendance | None:
    """Recalculate (create, update or remove) one employee's summary for one day."""
    resolver = resolver or Resolver(db, tenant_id)
    today = today or local_today(db, tenant_id)
    schedule = resolver.for_day(employee_id, day)
    punches = _effective_punches(db, tenant_id, employee_id, day)
    leave = _approved_leave(db, tenant_id, employee_id, day)
    pending = (
        db.scalar(
            select(AttendanceCorrection.id).where(
                AttendanceCorrection.tenant_id == tenant_id,
                AttendanceCorrection.employee_id == employee_id,
                AttendanceCorrection.work_date == day,
                AttendanceCorrection.status == "pending",
            )
        )
        is not None
    )
    has_correction = (
        db.scalar(
            select(AttendanceCorrection.id)
            .where(
                AttendanceCorrection.tenant_id == tenant_id,
                AttendanceCorrection.employee_id == employee_id,
                AttendanceCorrection.work_date == day,
                AttendanceCorrection.status == "approved",
            )
            .limit(1)
        )
        is not None
    )
    day_over = day < today or (schedule.end is not None and _now() > schedule.end + timedelta(hours=4))
    summary = db.scalar(
        select(DailyAttendance).where(DailyAttendance.employee_id == employee_id, DailyAttendance.work_date == day)
    )
    # Today and later: no row until there is something to show.
    if day >= today and not punches and leave is None and not pending:
        if summary is not None:
            db.delete(summary)
            db.flush()
        return None
    values = calculate(schedule=schedule, punches=punches, leave=leave, pending_correction=pending, day_over=day_over)
    values["has_correction"] = has_correction
    if summary is None:
        summary = DailyAttendance(tenant_id=tenant_id, employee_id=employee_id, work_date=day, **values)
        summary.calculated_at = datetime.now(UTC)
        db.add(summary)
    elif any(getattr(summary, k) != v for k, v in values.items()):
        # calculated_at moves only on a real change (payroll detects changed inputs with it).
        for k, v in values.items():
            setattr(summary, k, v)
        summary.calculated_at = datetime.now(UTC)
    db.flush()
    return summary


def recalculate_range(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, start: date, end: date) -> None:
    """Recalculate days up to today (used after leave decisions and policy changes)."""
    today = local_today(db, tenant_id)
    resolver = Resolver(db, tenant_id)
    resolver.preload([employee_id], start, end)
    day = start
    while day <= min(end, today):
        recalculate(db, tenant_id, employee_id, day, resolver=resolver, today=today)
        day += timedelta(days=1)


# --- Clock-in / clock-out ---------------------------------------------------------------


def _own_employee(db: Session, ctx: AuthContext) -> Employee:
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    emp = db.scalar(select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id == ctx.employee_id))
    if emp is None or emp.archived_at is not None or emp.status == EmployeeStatus.EXITED:
        raise PermissionDeniedError("Your employee record is not active", code="employee_inactive")
    return emp


def _open_punch(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> AttendancePunch | None:
    last = db.scalar(
        select(AttendancePunch)
        .where(
            AttendancePunch.tenant_id == tenant_id,
            AttendancePunch.employee_id == employee_id,
            AttendancePunch.voided_at.is_(None),
        )
        .order_by(AttendancePunch.occurred_at.desc(), AttendancePunch.id.desc())
        .limit(1)
    )
    return last if last is not None and last.kind == "in" else None


def _summary_out(
    s: DailyAttendance | None, emp: Employee | None = None, shift_name: str | None = None
) -> DailyAttendanceOut | None:
    if s is None:
        return None
    out = DailyAttendanceOut.model_validate(s)
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    out.shift_name = shift_name
    return out


def punch(db: Session, ctx: AuthContext, kind: str, source: str = "web") -> TodayStatus:
    emp = _own_employee(db, ctx)
    # Companies that require selfie/location checks (Strength plan) use the verified punch.
    from app.services import verification_service

    verification_service.check_plain_punch_allowed(db, ctx, emp)
    record_punch(db, ctx, emp, kind, source)
    db.commit()
    return today_status(db, ctx)


def record_punch(db: Session, ctx: AuthContext, emp: Employee, kind: str, source: str) -> AttendancePunch:
    """Add a punch and recalculate the day (not committed)."""
    approval_service.lock(db, ctx.tenant_id, emp.id, "punch")
    now = _now()
    resolver = Resolver(db, ctx.tenant_id)
    open_punch = _open_punch(db, ctx.tenant_id, emp.id)
    if open_punch is not None and now - open_punch.occurred_at > MAX_SESSION:
        open_punch = None  # stale: left open on an earlier day, treated as a missing punch
    if kind == "in":
        if open_punch is not None:
            raise ConflictError("You are already clocked in", code="already_clocked_in")
        work_date = resolver.work_date_for(emp.id, now)
        if work_date < emp.date_of_joining:
            raise ValidationFailedError("You cannot clock in before your date of joining")
    else:
        if open_punch is None:
            raise ConflictError("You are not clocked in", code="not_clocked_in")
        work_date = open_punch.work_date
    p = AttendancePunch(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        kind=kind,
        occurred_at=now,
        work_date=work_date,
        source=source,
        created_by=ctx.user_id,
    )
    db.add(p)
    db.flush()
    recalculate(db, ctx.tenant_id, emp.id, work_date, resolver=resolver)
    audit_service.record(
        db,
        action=f"attendance.clock_{kind}",
        resource_type="attendance",
        resource_id=p.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "work_date": work_date.isoformat(), "source": source},
    )
    return p


def today_status(db: Session, ctx: AuthContext) -> TodayStatus:
    emp = _own_employee(db, ctx)
    resolver = Resolver(db, ctx.tenant_id)
    open_punch = _open_punch(db, ctx.tenant_id, emp.id)
    if open_punch is not None and _now() - open_punch.occurred_at > MAX_SESSION:
        open_punch = None
    work_date = open_punch.work_date if open_punch else resolver.work_date_for(emp.id, _now())
    schedule = resolver.for_day(emp.id, work_date)
    summary = db.scalar(
        select(DailyAttendance).where(DailyAttendance.employee_id == emp.id, DailyAttendance.work_date == work_date)
    )
    punches = db.scalars(
        select(AttendancePunch)
        .where(
            AttendancePunch.tenant_id == ctx.tenant_id,
            AttendancePunch.employee_id == emp.id,
            AttendancePunch.work_date == work_date,
        )
        .order_by(AttendancePunch.occurred_at)
    ).all()
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == ctx.tenant_id)) or "UTC"
    return TodayStatus(
        work_date=work_date,
        clocked_in=open_punch is not None,
        can_clock_in=open_punch is None,
        can_clock_out=open_punch is not None,
        summary=_summary_out(summary, shift_name=schedule.shift.name if schedule.shift else None),
        punches=[PunchOut.model_validate(p) for p in punches],
        schedule=schedule.to_out(),
        time_zone=tz,
    )


# --- Reading attendance -----------------------------------------------------------------


def _visible(ctx: AuthContext) -> Any:
    return approval_service.visibility(
        ctx, DailyAttendance.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF
    )


def list_attendance(
    db: Session,
    ctx: AuthContext,
    *,
    start: date,
    end: date,
    employee_id: uuid.UUID | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 50,
) -> Page[DailyAttendanceOut]:
    if (end - start).days > 92:
        raise ValidationFailedError("Choose a range of at most 3 months")
    conds = [DailyAttendance.tenant_id == ctx.tenant_id, _visible(ctx), DailyAttendance.work_date.between(start, end)]
    if employee_id:
        conds.append(DailyAttendance.employee_id == employee_id)
    if status:
        conds.append(DailyAttendance.status == status)
    # Phase 17 (measured on a 50k-employee company, 31 days, page 10): the total no longer joins
    # employees unless a department filter needs it (index-only scan; 231 ms -> 9 ms as the table
    # owner, about 45 ms as hrms_app under RLS). The page
    # is chosen on a narrow (id, date, name) projection, served by the covering index from
    # migrations 0038/0039 (0039 adds tenant_id so it also works under RLS), and only those rows are
    # loaded in full (as hrms_app: 155 ms -> 110 ms for the page). ``id`` breaks ties,
    # so pages are stable when names repeat.
    if department_id:
        count_stmt = (
            select(func.count())
            .select_from(DailyAttendance)
            .join(Employee, Employee.id == DailyAttendance.employee_id)
            .where(*conds, Employee.department_id == department_id)
        )
    else:
        count_stmt = select(func.count()).select_from(DailyAttendance).where(*conds)
    total = db.scalar(count_stmt) or 0
    page_ids = (
        select(DailyAttendance.id)
        .join(Employee, Employee.id == DailyAttendance.employee_id)
        .where(*conds, *([Employee.department_id == department_id] if department_id else []))
        .order_by(DailyAttendance.work_date.desc(), Employee.last_name, Employee.first_name, DailyAttendance.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    ids = list(db.scalars(page_ids))
    order = {i: n for n, i in enumerate(ids)}
    rows = (
        sorted(
            db.execute(
                select(DailyAttendance, Employee)
                .join(Employee, Employee.id == DailyAttendance.employee_id)
                .where(DailyAttendance.tenant_id == ctx.tenant_id, DailyAttendance.id.in_(ids))
            ).all(),
            key=lambda r: order[r[0].id],
        )
        if ids
        else []
    )
    items = [_summary_out(s, e) for s, e in rows]
    return Page.build([i for i in items if i], total, page, page_size)


def day_detail(db: Session, ctx: AuthContext, employee_id: uuid.UUID, day: date) -> AttendanceDayDetail:
    if not approval_service.can_view(db, ctx, employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Employee not found")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    summary = db.scalar(
        select(DailyAttendance).where(DailyAttendance.employee_id == employee_id, DailyAttendance.work_date == day)
    )
    punches = db.scalars(
        select(AttendancePunch)
        .where(
            AttendancePunch.tenant_id == ctx.tenant_id,
            AttendancePunch.employee_id == employee_id,
            AttendancePunch.work_date == day,
        )
        .order_by(AttendancePunch.occurred_at, AttendancePunch.id)
    ).all()
    corrections = db.scalars(
        select(AttendanceCorrection)
        .where(
            AttendanceCorrection.tenant_id == ctx.tenant_id,
            AttendanceCorrection.employee_id == employee_id,
            AttendanceCorrection.work_date == day,
        )
        .order_by(AttendanceCorrection.created_at.desc())
    ).all()
    return AttendanceDayDetail(
        summary=_summary_out(summary, emp),
        punches=[PunchOut.model_validate(p) for p in punches],
        corrections=[_correction_out(c, emp) for c in corrections],
    )


def dashboard(db: Session, ctx: AuthContext) -> AttendanceDashboard:
    today = local_today(db, ctx.tenant_id)
    emp_vis = approval_service.visibility(ctx, Employee.id, all_perms=ALL, team_perms=TEAM, self_perms=())
    active = and_(
        Employee.tenant_id == ctx.tenant_id,
        Employee.archived_at.is_(None),
        Employee.status != EmployeeStatus.EXITED,
        Employee.date_of_joining <= today,
        emp_vis,
    )
    headcount = db.scalar(select(func.count()).select_from(Employee).where(active)) or 0
    counts: dict[str, int] = {
        status: n
        for status, n in db.execute(
            select(DailyAttendance.status, func.count())
            .join(Employee, Employee.id == DailyAttendance.employee_id)
            .where(active, DailyAttendance.work_date == today)
            .group_by(DailyAttendance.status)
        ).all()
    }
    clocked_in_now = (
        db.scalar(
            select(func.count())
            .select_from(DailyAttendance)
            .join(Employee, Employee.id == DailyAttendance.employee_id)
            .where(active, DailyAttendance.work_date == today, DailyAttendance.is_open)
        )
        or 0
    )
    missing_yesterday = (
        db.scalar(
            select(func.count())
            .select_from(DailyAttendance)
            .join(Employee, Employee.id == DailyAttendance.employee_id)
            .where(
                active,
                DailyAttendance.work_date == today - timedelta(days=1),
                DailyAttendance.status == S.MISSING_PUNCH,
            )
        )
        or 0
    )
    # Working-day schedule for today is resolved for those without a row (bounded by headcount).
    with_row = sum(counts.values())
    no_row_ids = db.scalars(
        select(Employee.id)
        .where(
            active,
            ~Employee.id.in_(
                select(DailyAttendance.employee_id).where(
                    DailyAttendance.tenant_id == ctx.tenant_id, DailyAttendance.work_date == today
                )
            ),
        )
        .limit(5000)
    ).all()
    resolver = Resolver(db, ctx.tenant_id)
    resolver.preload(list(no_row_ids), today, today)
    off = sum(1 for e in no_row_ids if not resolver.for_day(e, today).is_working_day)
    not_clocked_in = max(headcount - with_row - off, 0)

    def pending(model: Any) -> int:
        vis = approval_service.visibility(
            ctx, model.employee_id, all_perms=ALL + (Perm.LEAVE_READ_ALL,), team_perms=TEAM, self_perms=()
        )
        return (
            db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.tenant_id == ctx.tenant_id, model.status == "pending", vis)
            )
            or 0
        )

    return AttendanceDashboard(
        work_date=today,
        headcount=headcount,
        present=counts.get(S.PRESENT, 0) + counts.get(S.HALF_DAY, 0),
        late=counts.get(S.LATE, 0),
        on_leave=counts.get(S.ON_LEAVE, 0),
        not_clocked_in=not_clocked_in,
        clocked_in_now=clocked_in_now,
        holiday_or_off=off + counts.get(S.HOLIDAY, 0) + counts.get(S.WEEKLY_OFF, 0),
        missing_punch_yesterday=missing_yesterday,
        pending_corrections=pending(AttendanceCorrection),
        pending_leave=pending(LeaveRequest),
        pending_overtime=pending(OvertimeRequest),
    )


def export_rows(db: Session, ctx: AuthContext, *, start: date, end: date) -> Iterator[list[Any]]:
    if (end - start).days > 92:
        raise ValidationFailedError("Choose a range of at most 3 months")
    yield [
        "Date",
        "Employee code",
        "Employee",
        "Status",
        "First in",
        "Last out",
        "Worked minutes",
        "Late minutes",
        "Early departure minutes",
        "Overtime-eligible minutes",
        "Leave days",
    ]
    stmt = (
        select(DailyAttendance, Employee)
        .join(Employee, Employee.id == DailyAttendance.employee_id)
        .where(DailyAttendance.tenant_id == ctx.tenant_id, _visible(ctx), DailyAttendance.work_date.between(start, end))
        .order_by(DailyAttendance.work_date, Employee.employee_code)
        .execution_options(yield_per=1000)
    )
    for s, e in db.execute(stmt):
        yield [
            s.work_date.isoformat(),
            e.employee_code,
            e.full_name,
            s.status,
            s.first_in.isoformat() if s.first_in else "",
            s.last_out.isoformat() if s.last_out else "",
            s.worked_minutes,
            s.late_minutes,
            s.early_departure_minutes,
            s.overtime_eligible_minutes,
            str(s.leave_days),
        ]


def record_export(db: Session, ctx: AuthContext, start: date, end: date) -> None:
    audit_service.record(
        db,
        action="attendance.exported",
        resource_type="attendance",
        ctx=ctx,
        metadata={"from": start.isoformat(), "to": end.isoformat()},
    )
    db.commit()


# --- Corrections ------------------------------------------------------------------------


def _correction_out(c: AttendanceCorrection, emp: Employee | None) -> CorrectionOut:
    out = CorrectionOut.model_validate(c)
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    return out


def _punch_snapshot(p: AttendancePunch) -> dict[str, Any]:
    return {"id": p.id, "kind": p.kind, "at": p.occurred_at.isoformat(), "source": p.source}


def request_correction(db: Session, ctx: AuthContext, data: CorrectionCreate) -> CorrectionOut:
    employee_id = data.employee_id or ctx.employee_id
    if employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    if employee_id != ctx.employee_id and not ctx.has(Perm.ATTENDANCE_MANAGE):
        raise PermissionDeniedError("You can only request corrections of your own attendance")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    today = local_today(db, ctx.tenant_id)
    if data.work_date > today:
        raise ValidationFailedError("You cannot correct a future day")
    if data.work_date < emp.date_of_joining:
        raise ValidationFailedError("This day is before the employee's date of joining")
    now = _now()
    for value in (data.requested_in, data.requested_out):
        if value is None:
            continue
        if value > now:
            raise ValidationFailedError("Corrected times cannot be in the future")
        local = value.astimezone(Resolver(db, ctx.tenant_id).zone).date()
        if not (data.work_date <= local <= data.work_date + timedelta(days=1)):
            raise ValidationFailedError("Corrected times must fall on the work day (or the next morning)")
    approval_service.lock(db, ctx.tenant_id, employee_id, "correction", data.work_date)
    if db.scalar(
        select(AttendanceCorrection.id).where(
            AttendanceCorrection.tenant_id == ctx.tenant_id,
            AttendanceCorrection.employee_id == employee_id,
            AttendanceCorrection.work_date == data.work_date,
            AttendanceCorrection.status == "pending",
        )
    ):
        raise ConflictError("A correction for this day is already waiting for review", code="correction_pending")
    punches = _effective_punches(db, ctx.tenant_id, employee_id, data.work_date)
    summary = db.scalar(
        select(DailyAttendance).where(
            DailyAttendance.employee_id == employee_id, DailyAttendance.work_date == data.work_date
        )
    )
    original = {
        "punches": [_punch_snapshot(p) for p in punches],
        "status": summary.status if summary else None,
        "worked_minutes": summary.worked_minutes if summary else 0,
    }
    c = AttendanceCorrection(
        tenant_id=ctx.tenant_id,
        employee_id=employee_id,
        work_date=data.work_date,
        requested_in=data.requested_in,
        requested_out=data.requested_out,
        reason=data.reason,
        original=original,
        requested_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="attendance_correction",
        subject_id=c.id,
        action="submitted",
        comment=data.reason,
    )
    recalculate(db, ctx.tenant_id, employee_id, data.work_date)
    audit_service.record(
        db,
        action="attendance.correction_requested",
        resource_type="attendance_correction",
        resource_id=c.id,
        ctx=ctx,
        metadata={"employee_id": str(employee_id), "work_date": data.work_date.isoformat()},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, employee_id)],
        type="attendance.correction_requested",
        title=f"Attendance correction from {emp.full_name}",
        body=f"For {data.work_date.isoformat()}: {data.reason}",
        resource_type="attendance_correction",
        resource_id=c.id,
        link="/attendance/approvals",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _correction_out(c, emp)


def list_corrections(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    mine: bool = False,
    page: int = 1,
    page_size: int = 25,
) -> Page[CorrectionOut]:
    if mine:
        vis = AttendanceCorrection.employee_id == ctx.employee_id if ctx.employee_id else false()
    else:
        vis = approval_service.visibility(
            ctx,
            AttendanceCorrection.employee_id,
            all_perms=ALL,
            team_perms=(Perm.ATTENDANCE_CORRECT, *TEAM),
            self_perms=SELF,
        )
    stmt = (
        select(AttendanceCorrection, Employee)
        .join(Employee, Employee.id == AttendanceCorrection.employee_id)
        .where(AttendanceCorrection.tenant_id == ctx.tenant_id, vis)
    )
    if status:
        stmt = stmt.where(AttendanceCorrection.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(AttendanceCorrection.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page.build([_correction_out(c, e) for c, e in rows], total, page, page_size)


def review_correction(db: Session, ctx: AuthContext, correction_id: uuid.UUID, data: ReviewDecision) -> CorrectionOut:
    c = db.scalar(
        select(AttendanceCorrection).where(
            AttendanceCorrection.tenant_id == ctx.tenant_id, AttendanceCorrection.id == correction_id
        )
    )
    if c is None:
        raise NotFoundError("Correction not found")
    approval_service.check_reviewer(
        db,
        ctx,
        c.employee_id,
        approve_perm=Perm.ATTENDANCE_CORRECT,
        all_perm=Perm.ATTENDANCE_READ_ALL,
        label="attendance correction",
    )
    approval_service.lock(db, ctx.tenant_id, c.employee_id, "correction", c.work_date)
    db.refresh(c, with_for_update=True)
    if c.status != "pending":
        raise ConflictError("This correction has already been reviewed", code="already_reviewed")
    now = _now()
    c.status = "approved" if data.approve else "rejected"
    c.reviewed_by, c.reviewed_at, c.review_comment = ctx.user_id, now, data.comment
    if data.approve:
        _apply_correction(db, ctx, c, now)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="attendance_correction",
        subject_id=c.id,
        action=c.status,
        comment=data.comment,
    )
    db.flush()
    recalculate(db, ctx.tenant_id, c.employee_id, c.work_date)
    audit_service.record(
        db,
        action=f"attendance.correction_{c.status}",
        resource_type="attendance_correction",
        resource_id=c.id,
        ctx=ctx,
        metadata={"employee_id": str(c.employee_id), "work_date": c.work_date.isoformat()},
    )
    emp = db.get(Employee, c.employee_id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, c.employee_id)],
        type=f"attendance.correction_{c.status}",
        title=f"Attendance correction {c.status}",
        body=f"For {c.work_date.isoformat()}" + (f": {data.comment}" if data.comment else ""),
        resource_type="attendance_correction",
        resource_id=c.id,
        link="/attendance",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _correction_out(c, emp)


def _apply_correction(db: Session, ctx: AuthContext, c: AttendanceCorrection, now: datetime) -> None:
    punches = _effective_punches(db, ctx.tenant_id, c.employee_id, c.work_date)
    if c.requested_in and c.requested_out:
        replaced = punches
    else:
        replaced = []
        if c.requested_in:
            ins = [p for p in punches if p.kind == "in"]
            replaced += ins[:1]
        if c.requested_out:
            outs = [p for p in punches if p.kind == "out"]
            replaced += outs[-1:]
    for p in replaced:
        p.voided_at = now
        p.voided_by_correction_id = c.id
    for kind, at in (("in", c.requested_in), ("out", c.requested_out)):
        if at is not None:
            db.add(
                AttendancePunch(
                    tenant_id=ctx.tenant_id,
                    employee_id=c.employee_id,
                    kind=kind,
                    occurred_at=at,
                    work_date=c.work_date,
                    source="correction",
                    correction_request_id=c.id,
                    created_by=ctx.user_id,
                )
            )
    db.flush()


def cancel_correction(db: Session, ctx: AuthContext, correction_id: uuid.UUID) -> CorrectionOut:
    c = db.scalar(
        select(AttendanceCorrection).where(
            AttendanceCorrection.tenant_id == ctx.tenant_id, AttendanceCorrection.id == correction_id
        )
    )
    if c is None or c.employee_id != ctx.employee_id:
        raise NotFoundError("Correction not found")
    if c.status != "pending":
        raise ConflictError("Only pending corrections can be cancelled", code="already_reviewed")
    c.status = "cancelled"
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type="attendance_correction", subject_id=c.id, action="cancelled"
    )
    db.flush()
    recalculate(db, ctx.tenant_id, c.employee_id, c.work_date)
    audit_service.record(
        db,
        action="attendance.correction_cancelled",
        resource_type="attendance_correction",
        resource_id=c.id,
        ctx=ctx,
        metadata={"employee_id": str(c.employee_id)},
    )
    db.commit()
    return _correction_out(c, db.get(Employee, c.employee_id))


def recalculate_for(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None, start: date, end: date) -> int:
    """HR action after policy, shift or calendar changes. Bounded to 31 days."""
    if (end - start).days > 31 or end < start:
        raise ValidationFailedError("Recalculate at most 31 days at a time")
    today = local_today(db, ctx.tenant_id)
    ids = (
        [employee_id]
        if employee_id
        else list(
            db.scalars(select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None)))
        )
    )
    count = 0
    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start : chunk_start + 500]
        resolver = Resolver(db, ctx.tenant_id)
        resolver.preload(chunk, start, end)
        for emp_id in chunk:
            day = start
            while day <= min(end, today):
                recalculate(db, ctx.tenant_id, emp_id, day, resolver=resolver, today=today)
                count += 1
                day += timedelta(days=1)
        db.flush()
    audit_service.record(
        db,
        action="attendance.recalculated",
        resource_type="attendance",
        ctx=ctx,
        metadata={
            "employee_id": str(employee_id) if employee_id else None,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "days": count,
        },
    )
    db.commit()
    return count


# --- Daily finalisation (worker) --------------------------------------------------------


def finalize_day(db: Session, tenant_id: uuid.UUID, day: date, *, batch_size: int = 500) -> int:
    """Create or refresh summaries for every active employee for ``day`` (absent, weekly off,
    holiday, missing punch...). Idempotent; commits per batch."""
    today = local_today(db, tenant_id)
    if day >= today:
        return 0
    last_id: uuid.UUID | None = None
    done = 0
    while True:
        stmt = select(Employee.id).where(
            Employee.tenant_id == tenant_id,
            Employee.archived_at.is_(None),
            Employee.date_of_joining <= day,
            Employee.status != EmployeeStatus.EXITED,
        )
        if last_id is not None:
            stmt = stmt.where(Employee.id > last_id)
        ids = list(db.scalars(stmt.order_by(Employee.id).limit(batch_size)))
        if not ids:
            break
        resolver = Resolver(db, tenant_id)
        resolver.preload(ids, day, day)
        for emp_id in ids:
            recalculate(db, tenant_id, emp_id, day, resolver=resolver, today=today)
        db.commit()
        done += len(ids)
        last_id = ids[-1]
    return done


def finalize_yesterday_all(db: Session) -> int:
    """Worker job: finalise the previous company-local day once per tenant and day."""
    total = 0
    for tenant_id in db.scalars(select(Tenant.id).where(Tenant.status == TenantStatus.ACTIVE)).all():
        day = local_today(db, tenant_id) - timedelta(days=1)
        if approval_service.claim_daily_run(db, tenant_id, "attendance_finalize", day):
            try:
                total += finalize_day(db, tenant_id, day)
            except Exception:
                approval_service.release_daily_run(db, tenant_id, "attendance_finalize", day)
                raise
    return total
