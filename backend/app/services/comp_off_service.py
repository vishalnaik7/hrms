"""Compensatory off (Phase 19, module 4), built on the leave and attendance modules.

Eligibility (``comp_off_settings``, ``leave:manage``): the company chooses the comp-off leave type,
how long credits stay valid, the minutes worked for a half and a full day, which days qualify
(weekly off, holiday, and optionally extra minutes on a working day) and how soon after the
day a claim must be made.

Claims are validated against **recorded attendance**, never against what the employee types:
the day's attendance summary must show the minutes, the day type comes from the schedule
resolver (published rosters included), the day must not be on leave, and a day already claimed
as overtime cannot also earn comp-off. A manager approves (``leave:approve`` for the reporting
line, ``leave:manage`` for everyone; never one's own).

Approval credits the days to the leave ledger (kind ``accrual``, period key ``CO<date>``), so they
are used through ordinary leave requests on the comp-off type. Credits expire after the
validity period: the daily job expires what is left of each credit, oldest first (FIFO), as an
``expiry`` ledger row (period key ``COX<date>``). Both keys are unique in the ledger, so retries of
the job never credit or expire twice. HR can revoke an approved credit with a reason while
enough balance remains (``reversal``, ``COR<date>``).
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CompOffRequest,
    CompOffSettings,
    DailyAttendance,
    Employee,
    LeaveBalanceTransaction,
    LeavePolicy,
    LeaveType,
    OvertimeRequest,
    Tenant,
)
from app.services import approval_service, audit_service, leave_service, notification_service
from app.services.schedule_service import Resolver, local_today

HALF, FULL = Decimal("0.5"), Decimal("1.0")
SETTING_FIELDS = (
    "enabled",
    "validity_days",
    "half_day_minutes",
    "full_day_minutes",
    "allow_weekly_off",
    "allow_holiday",
    "allow_working_day_extra",
    "working_day_extra_minutes",
    "request_window_days",
)


def _now() -> datetime:
    return datetime.now(UTC)


def _key(prefix: str, day: date) -> str:
    return f"{prefix}{day:%Y%m%d}"


# --- Settings -----------------------------------------------------------------------------------


def settings_for(db: Session, tenant_id: uuid.UUID) -> CompOffSettings | None:
    return db.get(CompOffSettings, tenant_id)


def _settings_out(db: Session, s: CompOffSettings | None) -> dict[str, Any]:
    if s is None:
        return {
            "enabled": False,
            "leave_type_id": None,
            "leave_type": None,
            "validity_days": 90,
            "half_day_minutes": 240,
            "full_day_minutes": 480,
            "allow_weekly_off": True,
            "allow_holiday": True,
            "allow_working_day_extra": False,
            "working_day_extra_minutes": 240,
            "request_window_days": 30,
            "updated_at": None,
        }
    name = db.scalar(select(LeaveType.name).where(LeaveType.id == s.leave_type_id)) if s.leave_type_id else None
    return {
        **{f: getattr(s, f) for f in SETTING_FIELDS},
        "leave_type_id": s.leave_type_id,
        "leave_type": name,
        "updated_at": s.updated_at,
    }


def get_settings(db: Session, ctx: AuthContext) -> dict[str, Any]:
    return _settings_out(db, settings_for(db, ctx.tenant_id))


def _comp_off_type(db: Session, ctx: AuthContext) -> LeaveType:
    """The company's 'Compensatory off' leave type, created (with a no-accrual policy) if missing."""
    t = db.scalar(select(LeaveType).where(LeaveType.tenant_id == ctx.tenant_id, LeaveType.code == "COMP_OFF"))
    if t is None:
        t = LeaveType(
            tenant_id=ctx.tenant_id,
            name="Compensatory off",
            code="COMP_OFF",
            description="Days earned for approved extra work; used like any other leave.",
            is_paid=True,
            allow_half_day=True,
            status="active",
        )
        db.add(t)
        db.flush()
    if leave_service.policy_on(db, t.id, local_today(db, ctx.tenant_id)) is None:
        db.add(
            LeavePolicy(
                tenant_id=ctx.tenant_id,
                leave_type_id=t.id,
                effective_from=date(2000, 1, 1),
                annual_entitlement=Decimal("0"),
                accrual_frequency="none",
                carry_forward_max=Decimal("0"),
                created_by=ctx.user_id,
            )
        )
        db.flush()
    return t


def save_settings(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.LEAVE_MANAGE):
        raise PermissionDeniedError("Comp-off settings need the leave manage permission")
    if data["full_day_minutes"] <= data["half_day_minutes"]:
        raise ValidationFailedError("A full day needs more minutes than a half day", code="invalid_minutes")
    if data.get("create_leave_type"):
        t = _comp_off_type(db, ctx)
    elif data.get("leave_type_id"):
        found = db.scalar(
            select(LeaveType).where(LeaveType.id == data["leave_type_id"], LeaveType.tenant_id == ctx.tenant_id)
        )
        if found is None:
            raise ValidationFailedError("Leave type not found", code="unknown_leave_type")
        t = found
        policy = leave_service.policy_on(db, t.id, local_today(db, ctx.tenant_id))
        if policy is None or policy.accrual_frequency != "none" or policy.annual_entitlement != 0:
            raise ValidationFailedError(
                "The comp-off leave type needs a policy without accrual (entitlement 0, accrual none), "
                "so that only approved comp-off credits its balance",
                code="leave_type_accrues",
            )
        if not t.is_paid:
            raise ValidationFailedError("The comp-off leave type must track a balance (paid)", code="leave_type_unpaid")
    elif data.get("enabled"):
        raise ValidationFailedError("Choose the comp-off leave type", code="leave_type_required")
    else:
        t = None
    s = settings_for(db, ctx.tenant_id)
    before = _settings_out(db, s)
    if s is None:
        s = CompOffSettings(tenant_id=ctx.tenant_id)
        db.add(s)
    for f in SETTING_FIELDS:
        setattr(s, f, data[f])
    if t is not None:
        s.leave_type_id = t.id
    s.updated_by, s.updated_at = ctx.user_id, _now()
    db.flush()
    after = _settings_out(db, s)
    audit_service.record(
        db,
        ctx=ctx,
        action="comp_off.settings_saved",
        resource_type="comp_off_settings",
        resource_id=ctx.tenant_id,
        metadata={
            k: {"from": str(before[k]), "to": str(after[k])}
            for k in after
            if before.get(k) != after[k] and k != "updated_at"
        },
    )
    db.commit()
    return after


def _active_settings(db: Session, tenant_id: uuid.UUID) -> CompOffSettings:
    s = settings_for(db, tenant_id)
    if s is None or not s.enabled or s.leave_type_id is None:
        raise ConflictError("Compensatory off is not enabled for your company", code="comp_off_disabled")
    return s


# --- Eligibility --------------------------------------------------------------------------------


def _assess(db: Session, s: CompOffSettings, emp: Employee, day: date, resolver: Resolver) -> dict[str, Any]:
    """What the recorded attendance supports for ``day`` (never raises)."""
    tid = emp.tenant_id
    today = local_today(db, tid)
    out: dict[str, Any] = {"work_date": day, "eligible": False, "max_days": None, "reason": None}
    summary = db.scalar(
        select(DailyAttendance).where(
            DailyAttendance.tenant_id == tid, DailyAttendance.employee_id == emp.id, DailyAttendance.work_date == day
        )
    )
    sched = resolver.for_day(emp.id, day)
    out["day_type"] = sched.day_type
    out["worked_minutes"] = summary.worked_minutes if summary else 0
    out["scheduled_minutes"] = sched.scheduled_minutes
    if day >= today:
        out["reason"] = "Claims are made after the day has ended"
    elif (today - day).days > s.request_window_days:
        out["reason"] = f"Claims must be made within {s.request_window_days} days"
    elif day < emp.date_of_joining:
        out["reason"] = "Before the date of joining"
    elif summary is None or summary.worked_minutes <= 0:
        out["reason"] = "No recorded attendance on this day"
    elif summary.is_open:
        out["reason"] = "The day's attendance is incomplete (no clock-out)"
    elif summary.leave_days and summary.leave_days > 0:
        out["reason"] = "On leave that day"
    elif sched.day_type == "weekly_off" and not s.allow_weekly_off:
        out["reason"] = "Weekly offs do not earn comp-off"
    elif sched.day_type == "holiday" and not s.allow_holiday:
        out["reason"] = "Holidays do not earn comp-off"
    elif sched.day_type == "working" and not s.allow_working_day_extra:
        out["reason"] = "Working days do not earn comp-off"
    else:
        qualifying = summary.worked_minutes
        if sched.day_type == "working":
            qualifying = max(summary.worked_minutes - sched.scheduled_minutes, 0)
            if qualifying < s.working_day_extra_minutes:
                out["reason"] = f"Needs at least {s.working_day_extra_minutes} extra minutes"
                out["extra_minutes"] = qualifying
                return out
        out["extra_minutes"] = qualifying
        overtime = db.scalar(
            select(OvertimeRequest.id).where(
                OvertimeRequest.tenant_id == tid,
                OvertimeRequest.employee_id == emp.id,
                OvertimeRequest.work_date == day,
                OvertimeRequest.status.in_(("pending", "approved")),
            )
        )
        if overtime is not None:
            out["reason"] = "Already claimed as overtime"
        elif qualifying >= s.full_day_minutes:
            out["eligible"], out["max_days"] = True, FULL
        elif qualifying >= s.half_day_minutes:
            out["eligible"], out["max_days"] = True, HALF
        else:
            out["reason"] = f"Needs at least {s.half_day_minutes} qualifying minutes"
    return out


def _public(found: dict[str, Any]) -> dict[str, Any]:
    """An assessment in JSON-safe form (error details and listings)."""
    max_days = found.get("max_days")
    return {**found, "work_date": found["work_date"].isoformat(), "max_days": str(max_days) if max_days else None}


def _own_employee(db: Session, ctx: AuthContext) -> Employee:
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    return approval_service.employee_or_404(db, ctx.tenant_id, ctx.employee_id)


def eligible_days(db: Session, ctx: AuthContext) -> dict[str, Any]:
    if not ctx.has(Perm.LEAVE_REQUEST):
        raise PermissionDeniedError("You cannot request comp-off")
    s = _active_settings(db, ctx.tenant_id)
    emp = _own_employee(db, ctx)
    today = local_today(db, ctx.tenant_id)
    start = max(today - timedelta(days=s.request_window_days), emp.date_of_joining)
    claimed = set(
        db.scalars(
            select(CompOffRequest.work_date).where(
                CompOffRequest.tenant_id == ctx.tenant_id,
                CompOffRequest.employee_id == emp.id,
                CompOffRequest.status.in_(("pending", "approved")),
            )
        )
    )
    worked = list(
        db.scalars(
            select(DailyAttendance.work_date).where(
                DailyAttendance.tenant_id == ctx.tenant_id,
                DailyAttendance.employee_id == emp.id,
                DailyAttendance.work_date.between(start, today - timedelta(days=1)),
                DailyAttendance.worked_minutes > 0,
            )
        )
    )
    resolver = Resolver(db, ctx.tenant_id)
    resolver.preload([emp.id], start, today)
    items = [_assess(db, s, emp, d, resolver) for d in sorted(worked, reverse=True) if d not in claimed]
    return {"items": [_public(i) for i in items if i["eligible"]], "checked_days": len(items)}


# --- Requests -----------------------------------------------------------------------------------


def _out(r: CompOffRequest, emp: Employee | None = None) -> dict[str, Any]:
    return {
        "id": r.id,
        "employee_id": r.employee_id,
        "employee_name": emp.full_name if emp else None,
        "work_date": r.work_date,
        "day_type": r.day_type,
        "worked_minutes": r.worked_minutes,
        "extra_minutes": r.extra_minutes,
        "days": r.days,
        "reason": r.reason,
        "status": r.status,
        "review_comment": r.review_comment,
        "reviewed_at": r.reviewed_at,
        "expires_on": r.expires_on,
        "expired_days": r.expired_days,
        "created_at": r.created_at,
    }


def create_request(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.LEAVE_REQUEST):
        raise PermissionDeniedError("You cannot request comp-off")
    s = _active_settings(db, ctx.tenant_id)
    emp = _own_employee(db, ctx)
    approval_service.lock(db, ctx.tenant_id, emp.id, "comp_off")
    days = Decimal(str(data["days"]))
    if days not in (HALF, FULL):
        raise ValidationFailedError("Request a half or a full day", code="invalid_days")
    resolver = Resolver(db, ctx.tenant_id)
    found = _assess(db, s, emp, data["work_date"], resolver)
    if not found["eligible"]:
        raise ValidationFailedError(found["reason"] or "Not eligible", code="not_eligible", details=_public(found))
    if days > found["max_days"]:
        raise ValidationFailedError(
            f"The recorded attendance supports {found['max_days']} day(s)", code="too_many_days", details=_public(found)
        )
    taken = db.scalar(
        select(CompOffRequest.id).where(
            CompOffRequest.tenant_id == ctx.tenant_id,
            CompOffRequest.employee_id == emp.id,
            CompOffRequest.work_date == data["work_date"],
            CompOffRequest.status.in_(("pending", "approved")),
        )
    )
    if taken is not None:
        raise ConflictError("This day is already claimed", code="duplicate_claim")
    r = CompOffRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        work_date=data["work_date"],
        day_type=found["day_type"],
        worked_minutes=found["worked_minutes"],
        extra_minutes=found["extra_minutes"],
        days=days,
        reason=data["reason"].strip(),
        leave_type_id=s.leave_type_id,
        created_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="comp_off.requested",
        resource_type="comp_off_request",
        resource_id=r.id,
        metadata={"work_date": r.work_date.isoformat(), "days": str(days), "day_type": r.day_type},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, emp.id)],
        type="leave.comp_off_requested",
        title=f"Comp-off request from {emp.full_name}",
        body=f"{days} day(s) for {r.work_date}",
        resource_type="comp_off_request",
        resource_id=r.id,
        link="/comp-off",
    )
    db.commit()
    return _out(r, emp)


def list_requests(
    db: Session, ctx: AuthContext, *, scope: str, status: str | None, page: int, page_size: int
) -> dict[str, Any]:
    conds: list[Any] = [CompOffRequest.tenant_id == ctx.tenant_id]
    if scope == "mine":
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        conds.append(CompOffRequest.employee_id == ctx.employee_id)
    else:
        if not ctx.has_any(Perm.LEAVE_APPROVE, Perm.LEAVE_MANAGE, Perm.LEAVE_READ_ALL):
            raise PermissionDeniedError("You cannot see other people's comp-off")
        conds.append(
            approval_service.visibility(
                ctx,
                CompOffRequest.employee_id,
                all_perms=[Perm.LEAVE_MANAGE, Perm.LEAVE_READ_ALL],
                team_perms=[Perm.LEAVE_APPROVE],
                self_perms=[],
            )
        )
        if ctx.employee_id:
            conds.append(CompOffRequest.employee_id != ctx.employee_id)
    if status:
        conds.append(CompOffRequest.status == status)
    total = db.scalar(select(func.count()).select_from(CompOffRequest).where(*conds)) or 0
    rows = db.execute(
        select(CompOffRequest, Employee)
        .join(Employee, Employee.id == CompOffRequest.employee_id)
        .where(*conds)
        .order_by(CompOffRequest.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {"items": [_out(r, e) for r, e in rows], "total": total, "page": page, "page_size": page_size}


def _request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> CompOffRequest:
    r = db.scalar(
        select(CompOffRequest)
        .where(CompOffRequest.id == request_id, CompOffRequest.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if r is None:
        raise NotFoundError("Comp-off request not found")
    return r


def decide(db: Session, ctx: AuthContext, request_id: uuid.UUID, approve: bool, comment: str | None) -> dict[str, Any]:
    r = _request(db, ctx, request_id)
    approval_service.check_reviewer(
        db, ctx, r.employee_id, approve_perm=Perm.LEAVE_APPROVE, all_perm=Perm.LEAVE_MANAGE, label="comp-off request"
    )
    if r.status != "pending":
        raise ConflictError(f"The request is already {r.status}", code="invalid_status")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, r.employee_id)
    now = _now()
    if not approve:
        if not comment or len(comment.strip()) < 3:
            raise ValidationFailedError("Give a reason for the rejection", code="comment_required")
        r.status = "rejected"
    else:
        s = _active_settings(db, ctx.tenant_id)
        # Attendance may have been corrected since the claim: check again.
        found = _assess(db, s, emp, r.work_date, Resolver(db, ctx.tenant_id))
        if not found["eligible"] or r.days > found["max_days"]:
            raise ConflictError(
                "The recorded attendance no longer supports this claim", code="not_eligible", details=_public(found)
            )
        r.status = "approved"
        r.leave_type_id = s.leave_type_id
        r.expires_on = r.work_date + timedelta(days=s.validity_days)
        leave_service._insert_period(
            db,
            {
                "tenant_id": ctx.tenant_id,
                "employee_id": r.employee_id,
                "leave_type_id": s.leave_type_id,
                "kind": "accrual",
                "days": r.days,
                "effective_date": local_today(db, ctx.tenant_id),
                "period_key": _key("CO", r.work_date),
                "note": f"Comp-off for {r.work_date}",
                "created_by": ctx.user_id,
            },
        )
    r.reviewed_by, r.reviewed_at, r.review_comment = ctx.user_id, now, comment
    r.version += 1
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action=f"comp_off.{r.status}",
        resource_type="comp_off_request",
        resource_id=r.id,
        metadata={"days": str(r.days), "expires_on": r.expires_on.isoformat() if r.expires_on else None},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)],
        type=f"leave.comp_off_{r.status}",
        title=f"Comp-off {r.status} for {r.work_date}",
        body=comment,
        resource_type="comp_off_request",
        resource_id=r.id,
        link="/comp-off",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _out(r, emp)


def cancel(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> dict[str, Any]:
    r = _request(db, ctx, request_id)
    if r.employee_id != ctx.employee_id:
        raise NotFoundError("Comp-off request not found")
    if r.status != "pending":
        raise ConflictError("Only a pending request can be cancelled", code="invalid_status")
    r.status = "cancelled"
    r.version += 1
    audit_service.record(db, ctx=ctx, action="comp_off.cancelled", resource_type="comp_off_request", resource_id=r.id)
    db.commit()
    return _out(r)


def _remaining_lots(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> Decimal:
    stmt = select(func.coalesce(func.sum(CompOffRequest.days - CompOffRequest.expired_days), 0)).where(
        CompOffRequest.tenant_id == tenant_id,
        CompOffRequest.employee_id == employee_id,
        CompOffRequest.status == "approved",
        CompOffRequest.expired_at.is_(None),
    )
    if exclude:
        stmt = stmt.where(CompOffRequest.id != exclude)
    return Decimal(db.scalar(stmt) or 0)


def revoke(db: Session, ctx: AuthContext, request_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not ctx.has(Perm.LEAVE_MANAGE):
        raise PermissionDeniedError("Revoking comp-off needs the leave manage permission")
    r = _request(db, ctx, request_id)
    if r.status != "approved" or r.expired_at is not None:
        raise ConflictError("Only an approved, unexpired credit can be revoked", code="invalid_status")
    if r.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot revoke your own comp-off", code="self_approval")
    assert r.leave_type_id is not None
    approval_service.lock(db, ctx.tenant_id, r.employee_id, r.leave_type_id, "leave")
    available = leave_service.balance(db, r.employee_id, r.leave_type_id) - leave_service.pending_days(
        db, r.employee_id, r.leave_type_id
    )
    if available < r.days:
        raise ConflictError(f"Only {available} day(s) are unused; the credit has already been used", code="credit_used")
    leave_service._insert_period(
        db,
        {
            "tenant_id": ctx.tenant_id,
            "employee_id": r.employee_id,
            "leave_type_id": r.leave_type_id,
            "kind": "reversal",
            "days": -r.days,
            "effective_date": local_today(db, ctx.tenant_id),
            "period_key": _key("COR", r.work_date),
            "note": f"Comp-off for {r.work_date} revoked",
            "created_by": ctx.user_id,
        },
    )
    r.status, r.review_comment = "revoked", reason
    r.version += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="comp_off.revoked",
        resource_type="comp_off_request",
        resource_id=r.id,
        metadata={"days": str(r.days)},
    )
    db.commit()
    return _out(r)


# --- Balance and usage --------------------------------------------------------------------------


def balance(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None) -> dict[str, Any]:
    target = employee_id or ctx.employee_id
    if target is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    approval_service.employee_or_404(db, ctx.tenant_id, target)
    if not approval_service.can_view(
        db,
        ctx,
        target,
        all_perms=[Perm.LEAVE_MANAGE, Perm.LEAVE_READ_ALL],
        team_perms=[Perm.LEAVE_APPROVE],
        self_perms=[Perm.LEAVE_REQUEST],
    ):
        raise NotFoundError("Employee not found")
    s = settings_for(db, ctx.tenant_id)
    if s is None or s.leave_type_id is None:
        return {"enabled": False, "balance": "0", "credits": [], "usage": []}
    credits = db.scalars(
        select(CompOffRequest)
        .where(
            CompOffRequest.tenant_id == ctx.tenant_id,
            CompOffRequest.employee_id == target,
            CompOffRequest.status.in_(("approved", "revoked")),
        )
        .order_by(CompOffRequest.work_date.desc())
        .limit(100)
    )
    usage = db.scalars(
        select(LeaveBalanceTransaction)
        .where(
            LeaveBalanceTransaction.tenant_id == ctx.tenant_id,
            LeaveBalanceTransaction.employee_id == target,
            LeaveBalanceTransaction.leave_type_id == s.leave_type_id,
        )
        .order_by(LeaveBalanceTransaction.effective_date.desc(), LeaveBalanceTransaction.id.desc())
        .limit(200)
    )
    return {
        "enabled": s.enabled,
        "leave_type_id": s.leave_type_id,
        "balance": str(leave_service.balance(db, target, s.leave_type_id)),
        "credits": [_out(c) for c in credits],
        "usage": [{"kind": t.kind, "days": t.days, "effective_date": t.effective_date, "note": t.note} for t in usage],
    }


# --- Expiry (worker) ----------------------------------------------------------------------------


def expire_for_tenant(db: Session, tenant_id: uuid.UUID, as_of: date) -> int:
    """Expire what is left of credits whose validity ended before ``as_of`` (FIFO). Idempotent."""
    s = settings_for(db, tenant_id)
    if s is None or s.leave_type_id is None:
        return 0
    due = list(
        db.scalars(
            select(CompOffRequest)
            .where(
                CompOffRequest.tenant_id == tenant_id,
                CompOffRequest.status == "approved",
                CompOffRequest.expired_at.is_(None),
                CompOffRequest.expires_on < as_of,
            )
            .order_by(CompOffRequest.employee_id, CompOffRequest.expires_on, CompOffRequest.work_date)
            .with_for_update(skip_locked=True)
        )
    )
    expired = 0
    by_emp: dict[uuid.UUID, list[CompOffRequest]] = {}
    for r in due:
        by_emp.setdefault(r.employee_id, []).append(r)
    for emp_id, lots in by_emp.items():
        type_id = lots[0].leave_type_id or s.leave_type_id
        bal = leave_service.balance(db, emp_id, type_id)
        newer = _remaining_lots(db, tenant_id, emp_id) - sum((lot.days for lot in lots), Decimal("0"))
        for lot in lots:
            amount = max(Decimal("0"), min(lot.days, bal - max(newer, Decimal("0"))))
            if amount > 0 and leave_service._insert_period(
                db,
                {
                    "tenant_id": tenant_id,
                    "employee_id": emp_id,
                    "leave_type_id": type_id,
                    "kind": "expiry",
                    "days": -amount,
                    "effective_date": (lot.expires_on or as_of) + timedelta(days=1),
                    "period_key": _key("COX", lot.work_date),
                    "note": f"Unused comp-off for {lot.work_date} expired",
                    "created_by": None,
                },
            ):
                bal -= amount
                expired += 1
            lot.expired_days, lot.expired_at = amount, _now()
            audit_service.record(
                db,
                action="comp_off.expired",
                resource_type="comp_off_request",
                resource_id=lot.id,
                tenant_id=tenant_id,
                metadata={"days": str(amount)},
            )
    db.commit()
    return expired


def run_expiry(db: Session) -> int:
    """Worker (system scope): every active company with comp-off configured."""
    total = 0
    for tenant_id in db.scalars(
        select(CompOffSettings.tenant_id)
        .join(Tenant, Tenant.id == CompOffSettings.tenant_id)
        .where(Tenant.status == "active", CompOffSettings.leave_type_id.is_not(None))
    ).all():
        total += expire_for_tenant(db, tenant_id, local_today(db, tenant_id))
    return total
