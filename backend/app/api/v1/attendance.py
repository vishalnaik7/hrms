"""Attendance (clock-in/out, daily records, corrections, policies), shifts, work calendars
and overtime."""

import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.billing.features import OVERTIME, SHIFTS, TIME_TRACKING
from app.core.csv_safe import stream_csv
from app.core.errors import NotFoundError, ValidationFailedError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.time import (
    ApprovalOut,
    AttendanceDashboard,
    AttendanceDayDetail,
    AttendancePolicyOut,
    AttendancePolicyWrite,
    CalendarAssignmentOut,
    CalendarAssignmentWrite,
    CalendarOut,
    CalendarUpdate,
    CalendarWrite,
    CorrectionCreate,
    CorrectionOut,
    DailyAttendanceOut,
    HolidayOut,
    HolidayWrite,
    OvertimeCorrection,
    OvertimeCreate,
    OvertimeDecision,
    OvertimeEligibility,
    OvertimeOut,
    OvertimeSummaryRow,
    PunchRequest,
    ReviewDecision,
    ScheduleDay,
    ShiftAssignmentOut,
    ShiftAssignmentWrite,
    ShiftOut,
    ShiftUpdate,
    ShiftWrite,
    TodayStatus,
)
from app.services import approval_service, attendance_service, overtime_service, schedule_service

P = Perm
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
ANY_ATTENDANCE = (P.ATTENDANCE_PUNCH, P.ATTENDANCE_READ_ALL, P.ATTENDANCE_READ_TEAM, P.ATTENDANCE_MANAGE)


def csv_response(filename: str, rows: Iterator[list[Any]]) -> StreamingResponse:
    header = next(rows)
    return StreamingResponse(
        stream_csv(header, rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


def _range(db: DB, ctx: Auth, start: date | None, end: date | None, default_days: int = 30) -> tuple[date, date]:
    end = end or schedule_service.local_today(db, ctx.tenant_id)
    start = start or end - timedelta(days=default_days)
    if end < start:
        raise ValidationFailedError("The end date is before the start date")
    return start, end


# --- Attendance -------------------------------------------------------------------------

router = APIRouter(prefix="/attendance", tags=["attendance"], dependencies=[Depends(require_feature(TIME_TRACKING))])
write = [Depends(require_feature(TIME_TRACKING, write=True))]


@router.get("/today", response_model=TodayStatus, dependencies=[Depends(require(P.ATTENDANCE_PUNCH))])
def today(db: DB, ctx: Auth):
    return attendance_service.today_status(db, ctx)


@router.post("/clock-in", response_model=TodayStatus, dependencies=[Depends(require(P.ATTENDANCE_PUNCH)), *write])
def clock_in(db: DB, ctx: Auth, body: PunchRequest | None = None):
    return attendance_service.punch(db, ctx, "in", (body or PunchRequest()).source)


@router.post("/clock-out", response_model=TodayStatus, dependencies=[Depends(require(P.ATTENDANCE_PUNCH)), *write])
def clock_out(db: DB, ctx: Auth, body: PunchRequest | None = None):
    return attendance_service.punch(db, ctx, "out", (body or PunchRequest()).source)


@router.get("/schedule", response_model=list[ScheduleDay], dependencies=[Depends(require_any(*ANY_ATTENDANCE))])
def schedule(db: DB, ctx: Auth, start: date, end: date, employee_id: uuid.UUID | None = None):
    """The resolved working schedule (shift, working day, holiday) of an employee."""
    target = employee_id or ctx.employee_id
    if target is None:
        raise NotFoundError("Employee not found")
    if (end - start).days > 62 or end < start:
        raise ValidationFailedError("Choose a range of at most two months")
    if not approval_service.can_view(
        db,
        ctx,
        target,
        all_perms=(P.ATTENDANCE_READ_ALL, P.SHIFTS_MANAGE),
        team_perms=(P.ATTENDANCE_READ_TEAM,),
        self_perms=(P.ATTENDANCE_PUNCH,),
    ):
        raise NotFoundError("Employee not found")
    return [s.to_out() for s in schedule_service.schedule_range(db, ctx.tenant_id, target, start, end)]


@router.get("/records", response_model=Page[DailyAttendanceOut], dependencies=[Depends(require_any(*ANY_ATTENDANCE))])
def records(
    db: DB,
    ctx: Auth,
    start: date | None = None,
    end: date | None = None,
    employee_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query(max_length=30)] = None,
    department_id: uuid.UUID | None = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    s, e = _range(db, ctx, start, end)
    return attendance_service.list_attendance(
        db,
        ctx,
        start=s,
        end=e,
        employee_id=employee_id,
        status=status,
        department_id=department_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/records/{employee_id}/{work_date}",
    response_model=AttendanceDayDetail,
    dependencies=[Depends(require_any(*ANY_ATTENDANCE))],
)
def record_detail(employee_id: uuid.UUID, work_date: date, db: DB, ctx: Auth):
    return attendance_service.day_detail(db, ctx, employee_id, work_date)


@router.get(
    "/dashboard",
    response_model=AttendanceDashboard,
    dependencies=[Depends(require_any(P.ATTENDANCE_READ_ALL, P.ATTENDANCE_READ_TEAM))],
)
def dashboard(db: DB, ctx: Auth):
    return attendance_service.dashboard(db, ctx)


@router.get("/export.csv", dependencies=[Depends(require_any(P.ATTENDANCE_READ_ALL, P.ATTENDANCE_READ_TEAM))])
def export(db: DB, ctx: Auth, start: date, end: date):
    rows = attendance_service.export_rows(db, ctx, start=start, end=end)
    response = csv_response(f"attendance-{start}-{end}.csv", rows)
    attendance_service.record_export(db, ctx, start, end)
    return response


@router.post("/recalculate", dependencies=[Depends(require(P.ATTENDANCE_MANAGE)), *write])
def recalculate(db: DB, ctx: Auth, start: date, end: date, employee_id: uuid.UUID | None = None):
    return {"recalculated_days": attendance_service.recalculate_for(db, ctx, employee_id, start, end)}


@router.get(
    "/policies",
    response_model=list[AttendancePolicyOut],
    dependencies=[Depends(require_any(P.ATTENDANCE_MANAGE, P.ATTENDANCE_READ_ALL))],
)
def policies(db: DB, ctx: Auth):
    return attendance_service.list_policies(db, ctx)


@router.get(
    "/policies/current", response_model=AttendancePolicyOut, dependencies=[Depends(require_any(*ANY_ATTENDANCE))]
)
def current_policy(db: DB, ctx: Auth):
    return attendance_service.current_policy(db, ctx)


@router.post(
    "/policies",
    response_model=AttendancePolicyOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(P.ATTENDANCE_MANAGE)), *write],
)
def save_policy(body: AttendancePolicyWrite, db: DB, ctx: Auth):
    return attendance_service.save_policy(db, ctx, body)


@router.post(
    "/corrections",
    response_model=CorrectionOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_any(P.ATTENDANCE_PUNCH, P.ATTENDANCE_MANAGE)), *write],
)
def request_correction(body: CorrectionCreate, db: DB, ctx: Auth):
    return attendance_service.request_correction(db, ctx, body)


@router.get(
    "/corrections",
    response_model=Page[CorrectionOut],
    dependencies=[Depends(require_any(*ANY_ATTENDANCE, P.ATTENDANCE_CORRECT))],
)
def corrections(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Annotated[str | None, Query(max_length=20)] = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return attendance_service.list_corrections(db, ctx, status=status, mine=mine, page=page, page_size=page_size)


@router.post("/corrections/{correction_id}/review", response_model=CorrectionOut, dependencies=write)
def review_correction(correction_id: uuid.UUID, body: ReviewDecision, db: DB, ctx: Auth):
    return attendance_service.review_correction(db, ctx, correction_id, body)


@router.post("/corrections/{correction_id}/cancel", response_model=CorrectionOut, dependencies=write)
def cancel_correction(correction_id: uuid.UUID, db: DB, ctx: Auth):
    return attendance_service.cancel_correction(db, ctx, correction_id)


@router.get("/corrections/{correction_id}/history", response_model=list[ApprovalOut])
def correction_history(correction_id: uuid.UUID, db: DB, ctx: Auth):
    from app.models import AttendanceCorrection

    c = db.get(AttendanceCorrection, correction_id)
    if (
        c is None
        or c.tenant_id != ctx.tenant_id
        or not approval_service.can_view(
            db,
            ctx,
            c.employee_id,
            all_perms=(P.ATTENDANCE_READ_ALL,),
            team_perms=(P.ATTENDANCE_READ_TEAM, P.ATTENDANCE_CORRECT),
            self_perms=(P.ATTENDANCE_PUNCH,),
        )
    ):
        raise NotFoundError("Correction not found")
    return approval_service.history(db, ctx.tenant_id, "attendance_correction", correction_id)


# --- Shifts -----------------------------------------------------------------------------

shifts = APIRouter(prefix="/shifts", tags=["shifts"], dependencies=[Depends(require_feature(SHIFTS))])
shifts_write = [Depends(require_feature(SHIFTS, write=True)), Depends(require(P.SHIFTS_MANAGE))]


@shifts.get("", response_model=list[ShiftOut], dependencies=[Depends(require_any(*ANY_ATTENDANCE, P.SHIFTS_MANAGE))])
def list_shifts(db: DB, ctx: Auth, include_inactive: bool = False):
    return schedule_service.list_shifts(db, ctx, include_inactive=include_inactive)


@shifts.post("", response_model=ShiftOut, status_code=status.HTTP_201_CREATED, dependencies=shifts_write)
def create_shift(body: ShiftWrite, db: DB, ctx: Auth):
    return schedule_service.create_shift(db, ctx, body)


@shifts.get(
    "/assignments",
    response_model=list[ShiftAssignmentOut],
    dependencies=[Depends(require_any(P.SHIFTS_MANAGE, P.ATTENDANCE_READ_ALL))],
)
def list_assignments(
    db: DB,
    ctx: Auth,
    employee_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
    active_on: date | None = None,
):
    return schedule_service.list_assignments(db, ctx, employee_id=employee_id, team_id=team_id, active_on=active_on)


@shifts.post(
    "/assignments", response_model=ShiftAssignmentOut, status_code=status.HTTP_201_CREATED, dependencies=shifts_write
)
def create_assignment(body: ShiftAssignmentWrite, db: DB, ctx: Auth):
    return schedule_service.create_assignment(db, ctx, body)


@shifts.post("/assignments/{assignment_id}/end", response_model=ShiftAssignmentOut, dependencies=shifts_write)
def end_assignment(assignment_id: uuid.UUID, effective_to: date, db: DB, ctx: Auth):
    return schedule_service.end_assignment(db, ctx, assignment_id, effective_to)


@shifts.patch("/{shift_id}", response_model=ShiftOut, dependencies=shifts_write)
def update_shift(shift_id: uuid.UUID, body: ShiftUpdate, db: DB, ctx: Auth):
    return schedule_service.update_shift(db, ctx, shift_id, body)


# --- Calendars and holidays -------------------------------------------------------------

calendars = APIRouter(prefix="/calendars", tags=["calendars"], dependencies=[Depends(require_feature(SHIFTS))])


@calendars.get(
    "",
    response_model=list[CalendarOut],
    dependencies=[Depends(require_any(*ANY_ATTENDANCE, P.SHIFTS_MANAGE, P.LEAVE_REQUEST))],
)
def list_calendars(db: DB, ctx: Auth):
    return schedule_service.list_calendars(db, ctx)


@calendars.post("", response_model=CalendarOut, status_code=status.HTTP_201_CREATED, dependencies=shifts_write)
def create_calendar(body: CalendarWrite, db: DB, ctx: Auth):
    return schedule_service.create_calendar(db, ctx, body)


@calendars.get(
    "/assignments",
    response_model=list[CalendarAssignmentOut],
    dependencies=[Depends(require_any(P.SHIFTS_MANAGE, P.ATTENDANCE_READ_ALL))],
)
def list_calendar_assignments(db: DB, ctx: Auth):
    return schedule_service.list_calendar_assignments(db, ctx)


@calendars.post(
    "/assignments", response_model=CalendarAssignmentOut, status_code=status.HTTP_201_CREATED, dependencies=shifts_write
)
def assign_calendar(body: CalendarAssignmentWrite, db: DB, ctx: Auth):
    return schedule_service.assign_calendar(db, ctx, body)


@calendars.delete("/assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=shifts_write)
def remove_calendar_assignment(assignment_id: uuid.UUID, db: DB, ctx: Auth):
    schedule_service.remove_calendar_assignment(db, ctx, assignment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@calendars.delete("/holidays/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=shifts_write)
def remove_holiday(holiday_id: uuid.UUID, db: DB, ctx: Auth):
    schedule_service.remove_holiday(db, ctx, holiday_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@calendars.patch("/{calendar_id}", response_model=CalendarOut, dependencies=shifts_write)
def update_calendar(calendar_id: uuid.UUID, body: CalendarUpdate, db: DB, ctx: Auth):
    return schedule_service.update_calendar(db, ctx, calendar_id, body)


@calendars.get(
    "/{calendar_id}/holidays",
    response_model=list[HolidayOut],
    dependencies=[Depends(require_any(*ANY_ATTENDANCE, P.SHIFTS_MANAGE, P.LEAVE_REQUEST))],
)
def list_holidays(
    calendar_id: uuid.UUID, db: DB, ctx: Auth, year: Annotated[int | None, Query(ge=2000, le=2100)] = None
):
    return schedule_service.list_holidays(db, ctx, calendar_id, year)


@calendars.post(
    "/{calendar_id}/holidays", response_model=HolidayOut, status_code=status.HTTP_201_CREATED, dependencies=shifts_write
)
def add_holiday(calendar_id: uuid.UUID, body: HolidayWrite, db: DB, ctx: Auth):
    return schedule_service.add_holiday(db, ctx, calendar_id, body)


# --- Overtime ---------------------------------------------------------------------------

overtime = APIRouter(prefix="/overtime", tags=["overtime"], dependencies=[Depends(require_feature(OVERTIME))])
ot_write = [Depends(require_feature(OVERTIME, write=True))]
ANY_OVERTIME = (P.OVERTIME_REQUEST, P.OVERTIME_APPROVE, P.ATTENDANCE_READ_ALL)


@overtime.get("/eligibility", response_model=OvertimeEligibility, dependencies=[Depends(require(P.OVERTIME_REQUEST))])
def eligibility(work_date: date, db: DB, ctx: Auth):
    return overtime_service.eligibility(db, ctx, work_date)


@overtime.post(
    "",
    response_model=OvertimeOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(P.OVERTIME_REQUEST)), *ot_write],
)
def create_overtime(body: OvertimeCreate, db: DB, ctx: Auth):
    return overtime_service.create(db, ctx, body)


@overtime.get("", response_model=Page[OvertimeOut], dependencies=[Depends(require_any(*ANY_OVERTIME))])
def list_overtime(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Annotated[str | None, Query(max_length=20)] = None,
    start: date | None = None,
    end: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return overtime_service.list_requests(
        db, ctx, mine=mine, status=status, start=start, end=end, page=page, page_size=page_size
    )


@overtime.get(
    "/summary",
    response_model=list[OvertimeSummaryRow],
    dependencies=[Depends(require_any(P.OVERTIME_APPROVE, P.ATTENDANCE_READ_ALL))],
)
def overtime_summary(db: DB, ctx: Auth, start: date, end: date):
    if (end - start).days > 92 or end < start:
        raise ValidationFailedError("Choose a range of at most 3 months")
    return overtime_service.summary(db, ctx, start, end)


@overtime.get("/export.csv", dependencies=[Depends(require_any(P.OVERTIME_APPROVE, P.ATTENDANCE_READ_ALL))])
def export_overtime(db: DB, ctx: Auth, start: date, end: date):
    return csv_response(f"overtime-{start}-{end}.csv", overtime_service.export_rows(db, ctx, start, end))


@overtime.post("/{request_id}/decision", response_model=OvertimeOut, dependencies=ot_write)
def decide_overtime(request_id: uuid.UUID, body: OvertimeDecision, db: DB, ctx: Auth):
    return overtime_service.decide(db, ctx, request_id, body)


@overtime.post("/{request_id}/correct", response_model=OvertimeOut, dependencies=ot_write)
def correct_overtime(request_id: uuid.UUID, body: OvertimeCorrection, db: DB, ctx: Auth):
    return overtime_service.correct(db, ctx, request_id, body)


@overtime.post("/{request_id}/cancel", response_model=OvertimeOut, dependencies=ot_write)
def cancel_overtime(request_id: uuid.UUID, db: DB, ctx: Auth):
    return overtime_service.cancel(db, ctx, request_id)


@overtime.get(
    "/{request_id}/history", response_model=list[ApprovalOut], dependencies=[Depends(require_any(*ANY_OVERTIME))]
)
def overtime_history(request_id: uuid.UUID, db: DB, ctx: Auth):
    from app.models import OvertimeRequest

    r = db.get(OvertimeRequest, request_id)
    if (
        r is None
        or r.tenant_id != ctx.tenant_id
        or not approval_service.can_view(
            db,
            ctx,
            r.employee_id,
            all_perms=(P.ATTENDANCE_READ_ALL,),
            team_perms=(P.OVERTIME_APPROVE,),
            self_perms=(P.OVERTIME_REQUEST,),
        )
    ):
        raise NotFoundError("Overtime request not found")
    return approval_service.history(db, ctx.tenant_id, "overtime_request", request_id)
