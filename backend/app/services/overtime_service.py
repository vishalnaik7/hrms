"""Overtime eligibility, claims, approvals and summaries.

- Eligibility comes from the day's attendance summary (``overtime_eligible_minutes``),
  calculated by the attendance policy: extra time beyond the schedule above the threshold,
  or all work on days off when the policy allows, capped per day. Claims above the eligible
  minutes, on open days or for days without attendance are refused.
- One pending or approved claim per employee and day (partial unique index).
- Approved records are immutable. A reviewer corrects one by superseding it: the original is
  marked ``superseded`` and a new approved record links back to it. Records already paid
  by an approved payroll run cannot be corrected (use a payroll adjustment).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import DailyAttendance, Employee, OvertimeRequest
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.time import (
    OvertimeCorrection,
    OvertimeCreate,
    OvertimeDecision,
    OvertimeEligibility,
    OvertimeOut,
    OvertimeSummaryRow,
)
from app.services import approval_service, audit_service, notification_service
from app.services.schedule_service import local_today

ALL = (Perm.ATTENDANCE_READ_ALL,)
TEAM = (Perm.OVERTIME_APPROVE,)
SELF = (Perm.OVERTIME_REQUEST,)


def _out(r: OvertimeRequest, emp: Employee | None) -> OvertimeOut:
    out = OvertimeOut.model_validate(r)
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    return out


def eligibility(db: Session, ctx: AuthContext, work_date: date) -> OvertimeEligibility:
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    summary = db.scalar(
        select(DailyAttendance).where(
            DailyAttendance.employee_id == ctx.employee_id, DailyAttendance.work_date == work_date
        )
    )
    claimed = (
        db.scalar(
            select(OvertimeRequest.id).where(
                OvertimeRequest.employee_id == ctx.employee_id,
                OvertimeRequest.work_date == work_date,
                OvertimeRequest.status.in_(("pending", "approved")),
            )
        )
        is not None
    )
    reason = None
    if summary is None:
        reason = "No attendance recorded for this day"
    elif summary.is_open:
        reason = "Clock out before claiming overtime"
    elif summary.overtime_eligible_minutes == 0:
        reason = "No overtime-eligible time on this day under the attendance policy"
    return OvertimeEligibility(
        work_date=work_date,
        eligible_minutes=summary.overtime_eligible_minutes if summary else 0,
        already_claimed=claimed,
        reason=reason,
    )


def create(db: Session, ctx: AuthContext, data: OvertimeCreate) -> OvertimeOut:
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    if data.work_date > local_today(db, ctx.tenant_id):
        raise ValidationFailedError("Overtime can only be claimed for days already worked")
    approval_service.lock(db, ctx.tenant_id, ctx.employee_id, "overtime", data.work_date)
    info = eligibility(db, ctx, data.work_date)
    if info.already_claimed:
        raise ConflictError("Overtime for this day has already been claimed", code="overtime_exists")
    if info.reason:
        raise ValidationFailedError(info.reason, code="not_eligible")
    if data.claimed_minutes > info.eligible_minutes:
        raise ValidationFailedError(
            f"At most {info.eligible_minutes} minute(s) are eligible on this day",
            code="over_eligible",
            details={"eligible_minutes": info.eligible_minutes},
        )
    summary_id = db.scalar(
        select(DailyAttendance.id).where(
            DailyAttendance.employee_id == ctx.employee_id, DailyAttendance.work_date == data.work_date
        )
    )
    r = OvertimeRequest(
        tenant_id=ctx.tenant_id,
        employee_id=ctx.employee_id,
        work_date=data.work_date,
        attendance_id=summary_id,
        claimed_minutes=data.claimed_minutes,
        eligible_minutes=info.eligible_minutes,
        reason=data.reason,
        requested_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(r)
            db.flush()
    except IntegrityError:
        raise ConflictError("Overtime for this day has already been claimed", code="overtime_exists") from None
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="overtime_request",
        subject_id=r.id,
        action="submitted",
        comment=data.reason,
        data={"minutes": data.claimed_minutes},
    )
    audit_service.record(
        db,
        action="overtime.requested",
        resource_type="overtime_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={
            "employee_id": str(ctx.employee_id),
            "minutes": data.claimed_minutes,
            "work_date": data.work_date.isoformat(),
        },
    )
    emp = db.get(Employee, ctx.employee_id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, ctx.employee_id)],
        type="overtime.requested",
        title=f"Overtime claim from {emp.full_name if emp else 'an employee'}",
        body=f"{data.claimed_minutes} minute(s) on {data.work_date.isoformat()}",
        resource_type="overtime_request",
        resource_id=r.id,
        link="/attendance/approvals?tab=overtime",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _out(r, emp)


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool = False,
    status: str | None = None,
    start: date | None = None,
    end: date | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Page[OvertimeOut]:
    if mine:
        if ctx.employee_id is None:
            return Page.build([], 0, page, page_size)
        vis = OvertimeRequest.employee_id == ctx.employee_id
    else:
        vis = approval_service.visibility(
            ctx, OvertimeRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF
        )
    stmt = (
        select(OvertimeRequest, Employee)
        .join(Employee, Employee.id == OvertimeRequest.employee_id)
        .where(OvertimeRequest.tenant_id == ctx.tenant_id, vis)
    )
    if status:
        stmt = stmt.where(OvertimeRequest.status == status)
    if start:
        stmt = stmt.where(OvertimeRequest.work_date >= start)
    if end:
        stmt = stmt.where(OvertimeRequest.work_date <= end)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(OvertimeRequest.work_date.desc(), OvertimeRequest.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page.build([_out(r, e) for r, e in rows], total, page, page_size)


def _request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> OvertimeRequest:
    r = db.scalar(
        select(OvertimeRequest).where(OvertimeRequest.tenant_id == ctx.tenant_id, OvertimeRequest.id == request_id)
    )
    if r is None:
        raise NotFoundError("Overtime request not found")
    return r


def decide(db: Session, ctx: AuthContext, request_id: uuid.UUID, data: OvertimeDecision) -> OvertimeOut:
    r = _request(db, ctx, request_id)
    approval_service.check_reviewer(
        db,
        ctx,
        r.employee_id,
        approve_perm=Perm.OVERTIME_APPROVE,
        all_perm=Perm.ATTENDANCE_READ_ALL,
        label="overtime request",
    )
    approval_service.lock(db, ctx.tenant_id, r.employee_id, "overtime", r.work_date)
    db.refresh(r, with_for_update=True)
    if r.status != "pending":
        raise ConflictError("This overtime request has already been decided", code="already_reviewed")
    if data.approve:
        minutes = data.approved_minutes if data.approved_minutes is not None else r.claimed_minutes
        if minutes > r.claimed_minutes:
            raise ValidationFailedError("You cannot approve more than was claimed")
        r.approved_minutes, r.status = minutes, "approved"
    else:
        r.status = "rejected"
    r.reviewed_by, r.reviewed_at, r.review_comment = ctx.user_id, datetime.now(UTC), data.comment
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="overtime_request",
        subject_id=r.id,
        action=r.status,
        comment=data.comment,
        data={"approved_minutes": r.approved_minutes},
    )
    audit_service.record(
        db,
        action=f"overtime.{r.status}",
        resource_type="overtime_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={"employee_id": str(r.employee_id), "approved_minutes": r.approved_minutes},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)],
        type=f"overtime.{r.status}",
        title=f"Overtime {r.status}",
        body=f"{r.work_date.isoformat()}" + (f": {r.approved_minutes} minute(s)" if r.approved_minutes else ""),
        resource_type="overtime_request",
        resource_id=r.id,
        link="/attendance?tab=overtime",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _out(r, db.get(Employee, r.employee_id))


def correct(db: Session, ctx: AuthContext, request_id: uuid.UUID, data: OvertimeCorrection) -> OvertimeOut:
    r = _request(db, ctx, request_id)
    approval_service.check_reviewer(
        db,
        ctx,
        r.employee_id,
        approve_perm=Perm.OVERTIME_APPROVE,
        all_perm=Perm.ATTENDANCE_READ_ALL,
        label="overtime request",
    )
    approval_service.lock(db, ctx.tenant_id, r.employee_id, "overtime", r.work_date)
    db.refresh(r, with_for_update=True)
    if r.status != "approved":
        raise ConflictError("Only approved overtime can be corrected", code="not_approved")
    if r.payroll_run_id is not None:
        raise ConflictError(
            "This overtime was paid in an approved payroll run. Record a payroll adjustment instead.",
            code="overtime_paid",
        )
    if data.approved_minutes > r.claimed_minutes:
        raise ValidationFailedError("You cannot approve more than was claimed")
    now = datetime.now(UTC)
    r.status = "superseded"
    db.flush()
    new = OvertimeRequest(
        tenant_id=ctx.tenant_id,
        employee_id=r.employee_id,
        work_date=r.work_date,
        attendance_id=r.attendance_id,
        claimed_minutes=r.claimed_minutes,
        eligible_minutes=r.eligible_minutes,
        approved_minutes=data.approved_minutes,
        status="approved",
        reason=r.reason,
        requested_by=r.requested_by,
        reviewed_by=ctx.user_id,
        reviewed_at=now,
        review_comment=data.reason,
        supersedes_id=r.id,
    )
    db.add(new)
    db.flush()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="overtime_request",
        subject_id=r.id,
        action="superseded",
        comment=data.reason,
        data={"replaced_by": str(new.id)},
    )
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="overtime_request",
        subject_id=new.id,
        action="approved",
        comment=data.reason,
        data={"approved_minutes": data.approved_minutes, "supersedes": str(r.id)},
    )
    audit_service.record(
        db,
        action="overtime.corrected",
        resource_type="overtime_request",
        resource_id=new.id,
        ctx=ctx,
        metadata={
            "employee_id": str(r.employee_id),
            "from": r.approved_minutes,
            "to": data.approved_minutes,
            "supersedes": str(r.id),
        },
    )
    db.commit()
    return _out(new, db.get(Employee, new.employee_id))


def cancel(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> OvertimeOut:
    r = _request(db, ctx, request_id)
    if r.employee_id != ctx.employee_id:
        raise NotFoundError("Overtime request not found")
    db.refresh(r, with_for_update=True)
    if r.status != "pending":
        raise ConflictError("Only pending requests can be cancelled", code="already_reviewed")
    r.status = "cancelled"
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type="overtime_request", subject_id=r.id, action="cancelled"
    )
    audit_service.record(
        db,
        action="overtime.cancelled",
        resource_type="overtime_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={"employee_id": str(r.employee_id)},
    )
    db.commit()
    return _out(r, db.get(Employee, r.employee_id))


def summary(db: Session, ctx: AuthContext, start: date, end: date) -> list[OvertimeSummaryRow]:
    vis = approval_service.visibility(ctx, OvertimeRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF)
    rows = db.execute(
        select(
            Employee,
            func.coalesce(
                func.sum(case((OvertimeRequest.status == "approved", OvertimeRequest.approved_minutes), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((OvertimeRequest.status == "pending", OvertimeRequest.claimed_minutes), else_=0)), 0
            ),
            func.count(),
        )
        .join(Employee, Employee.id == OvertimeRequest.employee_id)
        .where(
            OvertimeRequest.tenant_id == ctx.tenant_id,
            vis,
            OvertimeRequest.work_date.between(start, end),
            OvertimeRequest.status.in_(("pending", "approved")),
        )
        .group_by(Employee.id)
        .order_by(Employee.last_name, Employee.first_name)
        .limit(5000)
    ).all()
    return [
        OvertimeSummaryRow(
            employee=EmployeeRef.model_validate(e), approved_minutes=int(a), pending_minutes=int(p), requests=n
        )
        for e, a, p, n in rows
    ]


def export_rows(db: Session, ctx: AuthContext, start: date, end: date) -> Iterator[list[Any]]:
    yield [
        "Employee code",
        "Employee",
        "Work date",
        "Claimed minutes",
        "Eligible minutes",
        "Approved minutes",
        "Status",
        "Reason",
    ]
    vis = approval_service.visibility(ctx, OvertimeRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=())
    stmt = (
        select(OvertimeRequest, Employee)
        .join(Employee, Employee.id == OvertimeRequest.employee_id)
        .where(OvertimeRequest.tenant_id == ctx.tenant_id, vis, OvertimeRequest.work_date.between(start, end))
        .order_by(OvertimeRequest.work_date, Employee.employee_code)
        .execution_options(yield_per=1000)
    )
    for r, e in db.execute(stmt):
        yield [
            e.employee_code,
            e.full_name,
            r.work_date.isoformat(),
            r.claimed_minutes,
            r.eligible_minutes,
            r.approved_minutes if r.approved_minutes is not None else "",
            r.status,
            r.reason,
        ]
