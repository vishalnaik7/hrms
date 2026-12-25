"""Weekly timesheets and billable hours (Phase 18), built on the project time entries.

- A **timesheet** is one person's Monday–Sunday week of ``time_entries``. Time is logged as
  before (``POST /tasks/{id}/time`` or the timesheet screen); the week is then submitted.
- Draft and rejected weeks are editable. Submitted and approved weeks are locked, and no time can
  be added or changed before the company **lock date**. ``timesheets:manage`` can reopen an
  approved week (with a reason, audited).
- **Approval**: ``timesheets:approve`` for the reporting line or ``timesheets:manage`` for everyone,
  never one's own week (also a database check). A rejection needs a comment.
- **Billable hours** count only entries flagged billable **in approved timesheets**. Submitted,
  draft and rejected time is reported separately as *not billable yet*. Amounts use the most
  specific hourly **billing rate** in force on the work date (person on project, then project,
  then person); time without a rate is shown as unrated, never priced at a guessed rate.
  Rates and amounts need ``projects:budget``.
"""

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    BillingRate,
    Project,
    ProjectMember,
    ProjectTaskStatus,
    Task,
    TimeEntry,
    Timesheet,
    TimesheetEvent,
    TimesheetSettings,
    User,
)
from app.services import approval_service, audit_service, notification_service

LOCKED = ("submitted", "approved")
EDIT_ROLES = ("owner", "manager", "member")
CENT = Decimal("0.01")


def _now() -> datetime:
    return datetime.now(UTC)


def week_of(day: date) -> date:
    return day - timedelta(days=day.isoweekday() - 1)


def _m(v: Decimal | None) -> str | None:
    return None if v is None else str(v)


# --- Locks -------------------------------------------------------------------------------------------


def settings(db: Session, tenant_id: uuid.UUID) -> TimesheetSettings | None:
    return db.get(TimesheetSettings, tenant_id)


def editable_sheet(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID, day: date) -> Timesheet | None:
    """Raise if time on ``day`` may not be changed; return the week's draft/rejected sheet, if any."""
    s = settings(db, tenant_id)
    if s is not None and s.lock_before is not None and day < s.lock_before:
        raise ConflictError(f"Time before {s.lock_before} is locked", code="period_locked")
    sheet = db.scalar(
        select(Timesheet).where(
            Timesheet.tenant_id == tenant_id, Timesheet.user_id == user_id, Timesheet.week_start == week_of(day)
        )
    )
    if sheet is not None and sheet.status in LOCKED:
        raise ConflictError(f"The week of {sheet.week_start} is {sheet.status}", code="week_locked")
    return sheet


def get_settings(db: Session, ctx: AuthContext) -> dict[str, Any]:
    s = settings(db, ctx.tenant_id)
    return {"lock_before": s.lock_before if s else None, "updated_at": s.updated_at if s else None}


def save_settings(db: Session, ctx: AuthContext, lock_before: date | None) -> dict[str, Any]:
    if not ctx.has(Perm.TIMESHEETS_MANAGE):
        raise PermissionDeniedError("Setting the timesheet lock date needs the timesheet manage permission")
    s = settings(db, ctx.tenant_id)
    before = s.lock_before if s else None
    if s is None:
        s = TimesheetSettings(tenant_id=ctx.tenant_id)
        db.add(s)
    s.lock_before, s.updated_by = lock_before, ctx.user_id
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="timesheet.lock_date_set",
        resource_type="timesheet_settings",
        resource_id=ctx.tenant_id,
        metadata={"from": str(before) if before else None, "to": str(lock_before) if lock_before else None},
    )
    db.commit()
    return get_settings(db, ctx)


# --- Entries ------------------------------------------------------------------------------------------


def _entry_rows(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID, start: date) -> list[Any]:
    return list(
        db.execute(
            select(TimeEntry, Task.number, Task.title, Project.key, Project.name, Project.client_name)
            .join(Task, Task.id == TimeEntry.task_id)
            .join(Project, Project.id == TimeEntry.project_id)
            .where(
                TimeEntry.tenant_id == tenant_id,
                TimeEntry.user_id == user_id,
                TimeEntry.work_date >= start,
                TimeEntry.work_date <= start + timedelta(days=6),
            )
            .order_by(TimeEntry.work_date, Project.key, Task.number)
        ).all()
    )


def _entry_out(row: Any) -> dict[str, Any]:
    e, number, title, key, pname, client = row
    return {
        "id": e.id,
        "task_id": e.task_id,
        "task": f"{key}-{number} {title}",
        "project_id": e.project_id,
        "project": pname,
        "client_name": client,
        "work_date": e.work_date,
        "minutes": e.minutes,
        "billable": e.billable,
        "note": e.note,
    }


def _sheet_out(db: Session, sheet: Timesheet | None, user_id: uuid.UUID, start: date, tenant_id: uuid.UUID) -> dict:
    rows = _entry_rows(db, tenant_id, user_id, start)
    per_day = {(start + timedelta(days=i)).isoformat(): 0 for i in range(7)}
    for r in rows:
        per_day[r[0].work_date.isoformat()] += r[0].minutes
    user = db.get(User, user_id)
    return {
        "id": sheet.id if sheet else None,
        "user_id": user_id,
        "user_name": user.full_name if user else None,
        "employee_id": sheet.employee_id if sheet else None,
        "week_start": start,
        "week_end": start + timedelta(days=6),
        "status": sheet.status if sheet else "draft",
        "total_minutes": sum(r[0].minutes for r in rows),
        "billable_minutes": sum(r[0].minutes for r in rows if r[0].billable),
        "per_day": per_day,
        "entries": [_entry_out(r) for r in rows],
        "submitted_at": sheet.submitted_at if sheet else None,
        "decided_by": sheet.decided_by if sheet else None,
        "decided_at": sheet.decided_at if sheet else None,
        "decision_comment": sheet.decision_comment if sheet else None,
        "version": sheet.version if sheet else None,
        "editable": (sheet is None or sheet.status not in LOCKED),
    }


def _monday(day: date) -> date:
    if day.isoweekday() != 1:
        raise ValidationFailedError("A week starts on a Monday", details=[{"field": "week_start"}])
    return day


def my_week(db: Session, ctx: AuthContext, week_start: date) -> dict[str, Any]:
    start = _monday(week_start)
    sheet = db.scalar(
        select(Timesheet).where(
            Timesheet.tenant_id == ctx.tenant_id, Timesheet.user_id == ctx.user_id, Timesheet.week_start == start
        )
    )
    out = _sheet_out(db, sheet, ctx.user_id, start, ctx.tenant_id)
    s = settings(db, ctx.tenant_id)
    out["lock_before"] = s.lock_before if s else None
    return out


def loggable_tasks(db: Session, ctx: AuthContext, q: str | None = None) -> list[dict[str, Any]]:
    """Open tasks in time-tracking projects where the user may log time."""
    stmt = (
        select(Task.id, Task.number, Task.title, Project.id, Project.key, Project.name, Project.billable_default)
        .join(Project, Project.id == Task.project_id)
        .join(ProjectMember, and_(ProjectMember.project_id == Project.id, ProjectMember.user_id == ctx.user_id))
        .outerjoin(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(
            Task.tenant_id == ctx.tenant_id,
            Project.track_time.is_(True),
            Project.archived_at.is_(None),
            ProjectMember.role.in_(EDIT_ROLES),
            or_(ProjectTaskStatus.category.is_(None), ProjectTaskStatus.category != "done"),
        )
    )
    if q:
        stmt = stmt.where(or_(Task.title.ilike(f"%{q}%"), Project.name.ilike(f"%{q}%")))
    return [
        {
            "task_id": tid,
            "task": f"{key}-{num} {title}",
            "project_id": pid,
            "project": pname,
            "billable_default": bd,
        }
        for tid, num, title, pid, key, pname, bd in db.execute(stmt.order_by(Project.key, Task.number).limit(200))
    ]


def _own_entry(db: Session, ctx: AuthContext, entry_id: uuid.UUID) -> TimeEntry:
    e = db.scalar(
        select(TimeEntry)
        .where(TimeEntry.id == entry_id, TimeEntry.tenant_id == ctx.tenant_id, TimeEntry.user_id == ctx.user_id)
        .with_for_update()
    )
    if e is None:
        raise NotFoundError("Time entry not found")
    return e


def update_entry(db: Session, ctx: AuthContext, entry_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    e = _own_entry(db, ctx, entry_id)
    editable_sheet(db, ctx.tenant_id, ctx.user_id, e.work_date)
    for key in ("minutes", "note", "billable"):
        if key in data and data[key] is not None:
            setattr(e, key, data[key])
    db.commit()
    return my_week(db, ctx, week_of(e.work_date))


def delete_entry(db: Session, ctx: AuthContext, entry_id: uuid.UUID) -> dict[str, Any]:
    e = _own_entry(db, ctx, entry_id)
    editable_sheet(db, ctx.tenant_id, ctx.user_id, e.work_date)
    start = week_of(e.work_date)
    db.delete(e)
    db.commit()
    return my_week(db, ctx, start)


# --- Workflow ----------------------------------------------------------------------------------------


def _event(db: Session, ctx: AuthContext, sheet: Timesheet, action: str, frm: str | None, comment: str | None = None):
    db.add(
        TimesheetEvent(
            tenant_id=ctx.tenant_id,
            timesheet_id=sheet.id,
            action=action,
            from_status=frm,
            to_status=sheet.status,
            actor_user_id=ctx.user_id,
            comment=comment,
        )
    )


def _totals(db: Session, sheet: Timesheet) -> None:
    total, billable = db.execute(
        select(
            func.coalesce(func.sum(TimeEntry.minutes), 0),
            func.coalesce(func.sum(TimeEntry.minutes).filter(TimeEntry.billable.is_(True)), 0),
        ).where(
            TimeEntry.tenant_id == sheet.tenant_id,
            TimeEntry.user_id == sheet.user_id,
            TimeEntry.work_date >= sheet.week_start,
            TimeEntry.work_date <= sheet.week_start + timedelta(days=6),
        )
    ).one()
    sheet.total_minutes, sheet.billable_minutes = int(total), int(billable)


def submit(db: Session, ctx: AuthContext, week_start: date, version: int | None = None) -> dict[str, Any]:
    if not ctx.has(Perm.TIMESHEETS_SUBMIT):
        raise PermissionDeniedError("You cannot submit timesheets")
    start = _monday(week_start)
    approval_service.lock(db, ctx.tenant_id, ctx.user_id, start, "timesheet")
    sheet = db.scalar(
        select(Timesheet)
        .where(Timesheet.tenant_id == ctx.tenant_id, Timesheet.user_id == ctx.user_id, Timesheet.week_start == start)
        .with_for_update()
    )
    if sheet is not None and version is not None and sheet.version != version:
        raise ConflictError("The timesheet changed; reload it", code="stale_version")
    if sheet is not None and sheet.status in LOCKED:
        raise ConflictError(f"This week is already {sheet.status}", code="week_locked")
    if sheet is None:
        sheet = Timesheet(
            tenant_id=ctx.tenant_id, user_id=ctx.user_id, employee_id=ctx.employee_id, week_start=start, status="draft"
        )
        db.add(sheet)
        db.flush()
    _totals(db, sheet)
    if sheet.total_minutes == 0:
        raise ValidationFailedError("Log some time in the week before submitting")
    db.query(TimeEntry).filter(
        TimeEntry.tenant_id == ctx.tenant_id,
        TimeEntry.user_id == ctx.user_id,
        TimeEntry.work_date >= start,
        TimeEntry.work_date <= start + timedelta(days=6),
    ).update({"timesheet_id": sheet.id}, synchronize_session=False)
    before = sheet.status
    sheet.status, sheet.submitted_at = "submitted", _now()
    sheet.decided_by = sheet.decided_at = sheet.decision_comment = None
    _event(db, ctx, sheet, "resubmitted" if before == "rejected" else "submitted", before)
    audit_service.record(db, ctx=ctx, action="timesheet.submitted", resource_type="timesheet", resource_id=sheet.id)
    if ctx.employee_id:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[approval_service.manager_user(db, ctx.tenant_id, ctx.employee_id)],
            type="timesheet.submitted",
            title="Timesheet waiting for approval",
            body=f"Week of {start.isoformat()}",
            resource_type="timesheet",
            resource_id=sheet.id,
            link="/timesheets/approvals",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return _sheet_out(db, sheet, sheet.user_id, start, ctx.tenant_id)


def _sheet(db: Session, ctx: AuthContext, sheet_id: uuid.UUID, *, lock: bool = False) -> Timesheet:
    stmt = select(Timesheet).where(Timesheet.id == sheet_id, Timesheet.tenant_id == ctx.tenant_id)
    sheet = db.scalar(stmt.with_for_update() if lock else stmt)
    if sheet is None:
        raise NotFoundError("Timesheet not found")
    return sheet


def _can_see(db: Session, ctx: AuthContext, sheet: Timesheet) -> bool:
    if sheet.user_id == ctx.user_id or ctx.has(Perm.TIMESHEETS_MANAGE):
        return True
    return bool(
        sheet.employee_id
        and ctx.has(Perm.TIMESHEETS_APPROVE)
        and approval_service.in_reporting_line(db, ctx, sheet.employee_id)
    )


def get_sheet(db: Session, ctx: AuthContext, sheet_id: uuid.UUID) -> dict[str, Any]:
    sheet = _sheet(db, ctx, sheet_id)
    if not _can_see(db, ctx, sheet):
        raise NotFoundError("Timesheet not found")
    out = _sheet_out(db, sheet, sheet.user_id, sheet.week_start, ctx.tenant_id)
    out["events"] = [
        {
            "action": e.action,
            "from_status": e.from_status,
            "to_status": e.to_status,
            "actor_user_id": e.actor_user_id,
            "comment": e.comment,
            "created_at": e.created_at,
        }
        for e in db.scalars(
            select(TimesheetEvent).where(TimesheetEvent.timesheet_id == sheet.id).order_by(TimesheetEvent.id)
        )
    ]
    return out


def list_sheets(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    week_start: date | None = None,
    employee_id: uuid.UUID | None = None,
    mine: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    stmt = select(Timesheet, User.full_name).join(User, User.id == Timesheet.user_id)
    stmt = stmt.where(Timesheet.tenant_id == ctx.tenant_id)
    if mine:
        stmt = stmt.where(Timesheet.user_id == ctx.user_id)
    else:
        stmt = stmt.where(
            or_(
                Timesheet.user_id == ctx.user_id,
                approval_service.visibility(
                    ctx,
                    Timesheet.employee_id,
                    all_perms=[Perm.TIMESHEETS_MANAGE],
                    team_perms=[Perm.TIMESHEETS_APPROVE],
                    self_perms=[],
                ),
            )
        )
    if status:
        stmt = stmt.where(Timesheet.status == status)
    if week_start:
        stmt = stmt.where(Timesheet.week_start == week_start)
    if employee_id:
        stmt = stmt.where(Timesheet.employee_id == employee_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(Timesheet.week_start.desc(), User.full_name).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": s.id,
                "user_id": s.user_id,
                "user_name": name,
                "employee_id": s.employee_id,
                "week_start": s.week_start,
                "status": s.status,
                "total_minutes": s.total_minutes,
                "billable_minutes": s.billable_minutes,
                "submitted_at": s.submitted_at,
                "decided_at": s.decided_at,
                "can_decide": s.status == "submitted" and s.user_id != ctx.user_id,
            }
            for s, name in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def decide(db: Session, ctx: AuthContext, sheet_id: uuid.UUID, approve: bool, comment: str | None) -> dict[str, Any]:
    sheet = _sheet(db, ctx, sheet_id, lock=True)
    if sheet.user_id == ctx.user_id:
        raise PermissionDeniedError("You cannot approve or reject your own timesheet", code="self_approval")
    if sheet.employee_id is None:
        if not ctx.has(Perm.TIMESHEETS_MANAGE):
            raise NotFoundError("Timesheet not found")
    else:
        approval_service.check_reviewer(
            db,
            ctx,
            sheet.employee_id,
            approve_perm=Perm.TIMESHEETS_APPROVE,
            all_perm=Perm.TIMESHEETS_MANAGE,
            label="timesheets",
        )
    if sheet.status != "submitted":
        raise ConflictError("This timesheet is not waiting for a decision", code="not_submitted")
    if not approve and not (comment and comment.strip()):
        raise ValidationFailedError("Give a reason for rejecting", details=[{"field": "comment"}])
    _totals(db, sheet)
    before = sheet.status
    sheet.status = "approved" if approve else "rejected"
    sheet.decided_by, sheet.decided_at = ctx.user_id, _now()
    sheet.decision_comment = comment.strip() if comment else None
    _event(db, ctx, sheet, sheet.status, before, sheet.decision_comment)
    audit_service.record(
        db, ctx=ctx, action=f"timesheet.{sheet.status}", resource_type="timesheet", resource_id=sheet.id
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[sheet.user_id],
        type=f"timesheet.{sheet.status}",
        title=f"Timesheet {sheet.status}",
        body=f"Week of {sheet.week_start.isoformat()}",
        resource_type="timesheet",
        resource_id=sheet.id,
        link=f"/timesheets?week={sheet.week_start.isoformat()}",
    )
    db.commit()
    return _sheet_out(db, sheet, sheet.user_id, sheet.week_start, ctx.tenant_id)


def reopen(db: Session, ctx: AuthContext, sheet_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not ctx.has(Perm.TIMESHEETS_MANAGE):
        raise PermissionDeniedError("Reopening a timesheet needs the timesheet manage permission")
    sheet = _sheet(db, ctx, sheet_id, lock=True)
    if sheet.status not in LOCKED:
        raise ConflictError("Only a submitted or approved timesheet can be reopened", code="not_locked")
    s = settings(db, ctx.tenant_id)
    if s and s.lock_before and sheet.week_start < s.lock_before:
        raise ConflictError("The week is before the company lock date", code="period_locked")
    before = sheet.status
    sheet.status = "draft"
    _event(db, ctx, sheet, "reopened", before, reason.strip())
    audit_service.record(
        db,
        ctx=ctx,
        action="timesheet.reopened",
        resource_type="timesheet",
        resource_id=sheet.id,
        metadata={"from": before},
    )
    db.commit()
    return _sheet_out(db, sheet, sheet.user_id, sheet.week_start, ctx.tenant_id)


# --- Billing rates ------------------------------------------------------------------------------------


def _need_budget(ctx: AuthContext) -> None:
    if not ctx.has(Perm.PROJECTS_BUDGET):
        raise PermissionDeniedError("Billing rates and amounts need the project budget permission")


def _rate_out(db: Session, r: BillingRate) -> dict[str, Any]:
    p = db.get(Project, r.project_id) if r.project_id else None
    u = db.get(User, r.user_id) if r.user_id else None
    return {
        "id": r.id,
        "project_id": r.project_id,
        "project": p.name if p else None,
        "user_id": r.user_id,
        "user": u.full_name if u else None,
        "hourly_rate": _m(r.hourly_rate),
        "currency": r.currency,
        "effective_from": r.effective_from,
        "created_at": r.created_at,
    }


def list_rates(db: Session, ctx: AuthContext, project_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    _need_budget(ctx)
    stmt = select(BillingRate).where(BillingRate.tenant_id == ctx.tenant_id)
    if project_id:
        stmt = stmt.where(BillingRate.project_id == project_id)
    return [
        _rate_out(db, r)
        for r in db.scalars(stmt.order_by(BillingRate.project_id, BillingRate.user_id, BillingRate.effective_from))
    ]


def create_rate(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need_budget(ctx)
    if data.get("project_id") is None and data.get("user_id") is None:
        raise ValidationFailedError("Give a project, a person or both", details=[{"field": "project_id"}])
    if data.get("project_id") and not db.scalar(
        select(Project.id).where(Project.id == data["project_id"], Project.tenant_id == ctx.tenant_id)
    ):
        raise ValidationFailedError("Unknown project", details=[{"field": "project_id"}])
    if data.get("user_id") and not _is_member(db, ctx.tenant_id, data["user_id"]):
        raise ValidationFailedError("Unknown person", details=[{"field": "user_id"}])
    if db.scalar(
        select(BillingRate.id).where(
            BillingRate.tenant_id == ctx.tenant_id,
            BillingRate.project_id.is_(None)
            if data.get("project_id") is None
            else BillingRate.project_id == data["project_id"],
            BillingRate.user_id.is_(None) if data.get("user_id") is None else BillingRate.user_id == data["user_id"],
            BillingRate.effective_from == data["effective_from"],
        )
    ):
        raise ConflictError("A rate for this target already starts on that date", code="rate_exists")
    r = BillingRate(
        tenant_id=ctx.tenant_id,
        project_id=data.get("project_id"),
        user_id=data.get("user_id"),
        hourly_rate=data["hourly_rate"],
        currency=data["currency"],
        effective_from=data["effective_from"],
        created_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="billing_rate.created",
        resource_type="billing_rate",
        resource_id=r.id,
        metadata={"project_id": str(r.project_id) if r.project_id else None, "from": str(r.effective_from)},
    )
    db.commit()
    return _rate_out(db, r)


def _is_member(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    from app.models import TenantMembership  # noqa: PLC0415

    return (
        db.scalar(
            select(TenantMembership.user_id).where(
                TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == user_id
            )
        )
        is not None
    )


def delete_rate(db: Session, ctx: AuthContext, rate_id: uuid.UUID) -> None:
    _need_budget(ctx)
    r = db.scalar(select(BillingRate).where(BillingRate.id == rate_id, BillingRate.tenant_id == ctx.tenant_id))
    if r is None:
        raise NotFoundError("Billing rate not found")
    db.delete(r)
    audit_service.record(db, ctx=ctx, action="billing_rate.deleted", resource_type="billing_rate", resource_id=rate_id)
    db.commit()


def _rate_for(rates: list[BillingRate], project_id: uuid.UUID, user_id: uuid.UUID, day: date) -> BillingRate | None:
    for match in (
        lambda r: r.project_id == project_id and r.user_id == user_id,
        lambda r: r.project_id == project_id and r.user_id is None,
        lambda r: r.project_id is None and r.user_id == user_id,
    ):
        found = [r for r in rates if match(r) and r.effective_from <= day]
        if found:
            return max(found, key=lambda r: r.effective_from)
    return None


# --- Billable report ----------------------------------------------------------------------------------


def billable_report(
    db: Session,
    ctx: AuthContext,
    *,
    date_from: date,
    date_to: date,
    group_by: str = "project",
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Billable hours from **approved** timesheets only. Amounts need ``projects:budget``."""
    if not (ctx.has(Perm.PROJECTS_BUDGET) or ctx.has(Perm.TIMESHEETS_MANAGE)):
        raise PermissionDeniedError("The billable-hours report needs the project budget or timesheet manage permission")
    if date_to < date_from or (date_to - date_from).days > 366:
        raise ValidationFailedError("Choose a range of at most one year", details=[{"field": "to"}])
    priced = ctx.has(Perm.PROJECTS_BUDGET)
    stmt = (
        select(TimeEntry, Project.name, Project.client_name, User.full_name)
        .join(Project, Project.id == TimeEntry.project_id)
        .join(User, User.id == TimeEntry.user_id)
        .where(
            TimeEntry.tenant_id == ctx.tenant_id,
            TimeEntry.billable.is_(True),
            TimeEntry.work_date >= date_from,
            TimeEntry.work_date <= date_to,
        )
    )
    if project_id:
        stmt = stmt.where(TimeEntry.project_id == project_id)
    rates = list(db.scalars(select(BillingRate).where(BillingRate.tenant_id == ctx.tenant_id))) if priced else []
    approved = set(
        db.execute(
            select(Timesheet.user_id, Timesheet.week_start).where(
                Timesheet.tenant_id == ctx.tenant_id,
                Timesheet.status == "approved",
                Timesheet.week_start >= week_of(date_from),
                Timesheet.week_start <= date_to,
            )
        ).all()
    )
    groups: dict[str, dict[str, Any]] = {}
    pending = 0
    for e, pname, client, uname in db.execute(stmt):
        if (e.user_id, week_of(e.work_date)) not in approved:
            pending += e.minutes
            continue
        key, label = {
            "project": (str(e.project_id), pname),
            "employee": (str(e.user_id), uname),
            "client": (client or "", client or "No client"),
        }[group_by]
        g = groups.setdefault(
            key, {"key": key, "label": label, "minutes": 0, "unrated_minutes": 0, "amounts": defaultdict(Decimal)}
        )
        g["minutes"] += e.minutes
        if priced:
            rate = _rate_for(rates, e.project_id, e.user_id, e.work_date)
            if rate is None:
                g["unrated_minutes"] += e.minutes
            else:
                g["amounts"][rate.currency] += rate.hourly_rate * e.minutes / 60
    items = []
    for g in sorted(groups.values(), key=lambda x: (-x["minutes"], x["label"] or "")):
        items.append(
            {
                "key": g["key"],
                "label": g["label"],
                "hours": _m((Decimal(g["minutes"]) / 60).quantize(CENT)),
                "minutes": g["minutes"],
                "unrated_minutes": g["unrated_minutes"] if priced else None,
                "amounts": {c: _m(a.quantize(CENT)) for c, a in g["amounts"].items()} if priced else None,
            }
        )
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for g in groups.values():
        for c, a in g["amounts"].items():
            totals[c] += a
    return {
        "from": date_from,
        "to": date_to,
        "group_by": group_by,
        "priced": priced,
        "items": items,
        "approved_billable_minutes": sum(g["minutes"] for g in groups.values()),
        "not_yet_billable_minutes": pending,
        "totals": {c: _m(a.quantize(CENT)) for c, a in totals.items()} if priced else None,
        "note": "Only billable time in approved timesheets is counted. Time in draft, submitted or "
        "rejected weeks is shown as not yet billable.",
    }


def billable_rows(db: Session, ctx: AuthContext, **kw: Any) -> tuple[list[str], list[list[Any]]]:
    rep = billable_report(db, ctx, **kw)
    cols = ["Group", "Hours", "Unrated minutes", "Amounts"]
    rows = [
        [
            i["label"],
            i["hours"],
            i["unrated_minutes"] if i["unrated_minutes"] is not None else "",
            "; ".join(f"{c} {a}" for c, a in (i["amounts"] or {}).items()),
        ]
        for i in rep["items"]
    ]
    return cols, rows
