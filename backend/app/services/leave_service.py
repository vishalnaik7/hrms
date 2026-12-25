"""Leave types, policies, requests, approvals, the balance ledger and the scheduled
accrual, year-end carry-forward and expiry jobs.

Rules:
- A leave type's rules come from the policy version in force on the request's start date.
- Requested days are counted on the employee's schedule: weekly offs and holidays are not
  leave unless the policy counts them; half days count 0.5.
- Balance = sum of ledger rows. Available = balance − pending requests. Paid leave types
  cannot go negative unless the policy allows it.
- Approval takes an advisory lock on (employee, leave type) and re-reads the request with
  ``FOR UPDATE``; a request already decided cannot be decided again, so two approvers
  clicking at once consume the balance once. Overlapping requests are refused.
- Cancelling approved leave adds a ``reversal`` row; nothing is deleted from the ledger.
- Jobs are idempotent per period (``period_key`` unique index): annual accrual (prorated
  for joiners), monthly accrual (cumulative rounding to half days, so a year sums exactly
  to the entitlement), year-end expiry of the unused balance with carry-forward up to the
  policy maximum, and expiry of unused carried days after the configured months.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CompanyHoliday,
    Employee,
    EmployeeStatus,
    LeaveAccrualEvent,
    LeaveAccrualRun,
    LeaveBalanceTransaction,
    LeavePolicy,
    LeaveRequest,
    LeaveType,
    Tenant,
    TenantStatus,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.leave import (
    BalanceAdjustment,
    BalanceOut,
    CalendarEntry,
    LeaveDecision,
    LeavePolicyOut,
    LeavePolicyWrite,
    LeavePreview,
    LeaveRequestCreate,
    LeaveRequestOut,
    LeaveTypeOut,
    LeaveTypeRef,
    LeaveTypeUpdate,
    LeaveTypeWrite,
    LedgerEntry,
    TeamCalendar,
)
from app.services import (
    approval_service,
    attendance_service,
    audit_service,
    leave_year_service,
    notification_service,
    workflow_service,
)
from app.services.schedule_service import Resolver, local_today

ALL = (Perm.LEAVE_READ_ALL,)
TEAM = (Perm.LEAVE_APPROVE,)
SELF = (Perm.LEAVE_REQUEST,)
HALF = Decimal("0.5")
ZERO = Decimal("0")


def _now() -> datetime:
    return datetime.now(UTC)


def round_half(value: Decimal) -> Decimal:
    """Round to the nearest half day (half up)."""
    return (value * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2


# --- Types and policies -----------------------------------------------------------------


def _type(db: Session, tenant_id: uuid.UUID, type_id: uuid.UUID) -> LeaveType:
    t = db.scalar(select(LeaveType).where(LeaveType.tenant_id == tenant_id, LeaveType.id == type_id))
    if t is None:
        raise NotFoundError("Leave type not found")
    return t


def policy_on(db: Session, leave_type_id: uuid.UUID, day: date) -> LeavePolicy | None:
    return db.scalar(
        select(LeavePolicy)
        .where(LeavePolicy.leave_type_id == leave_type_id, LeavePolicy.effective_from <= day)
        .order_by(LeavePolicy.effective_from.desc())
        .limit(1)
    )


def _type_ref(t: LeaveType) -> LeaveTypeRef:
    return LeaveTypeRef(id=t.id, name=t.name, code=t.code, color=t.color, is_paid=t.is_paid)


def _type_out(db: Session, t: LeaveType, today: date) -> LeaveTypeOut:
    out = LeaveTypeOut.model_validate(t)
    p = policy_on(db, t.id, today)
    out.current_policy = LeavePolicyOut.model_validate(p) if p else None
    return out


def list_types(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[LeaveTypeOut]:
    today = local_today(db, ctx.tenant_id)
    stmt = select(LeaveType).where(LeaveType.tenant_id == ctx.tenant_id)
    if not include_inactive:
        stmt = stmt.where(LeaveType.status == "active")
    return [_type_out(db, t, today) for t in db.scalars(stmt.order_by(LeaveType.name))]


def create_type(db: Session, ctx: AuthContext, data: LeaveTypeWrite, policy: LeavePolicyWrite | None) -> LeaveTypeOut:
    if db.scalar(
        select(LeaveType.id).where(
            LeaveType.tenant_id == ctx.tenant_id,
            or_(func.lower(LeaveType.code) == data.code.lower(), func.lower(LeaveType.name) == data.name.lower()),
        )
    ):
        raise ConflictError("A leave type with this name or code already exists")
    t = LeaveType(tenant_id=ctx.tenant_id, **data.model_dump())
    try:
        with db.begin_nested():
            db.add(t)
            db.flush()
    except IntegrityError:
        raise ConflictError("A leave type with this name or code already exists") from None
    if policy is not None:
        db.add(LeavePolicy(tenant_id=ctx.tenant_id, leave_type_id=t.id, created_by=ctx.user_id, **policy.model_dump()))
        db.flush()
    audit_service.record(
        db,
        action="leave_type.created",
        resource_type="leave_type",
        resource_id=t.id,
        ctx=ctx,
        metadata={"name": t.name, "code": t.code, "paid": t.is_paid},
    )
    db.commit()
    return _type_out(db, t, local_today(db, ctx.tenant_id))


def update_type(db: Session, ctx: AuthContext, type_id: uuid.UUID, data: LeaveTypeUpdate) -> LeaveTypeOut:
    t = _type(db, ctx.tenant_id, type_id)
    values = data.model_dump(exclude_unset=True)
    before = {k: getattr(t, k) for k in values}
    for k, v in values.items():
        setattr(t, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A leave type with this name already exists") from None
    audit_service.record(
        db,
        action="leave_type.updated",
        resource_type="leave_type",
        resource_id=t.id,
        ctx=ctx,
        metadata={"changes": audit_service.diff(before, values)},
    )
    db.commit()
    return _type_out(db, t, local_today(db, ctx.tenant_id))


def list_policies(db: Session, ctx: AuthContext, type_id: uuid.UUID) -> list[LeavePolicyOut]:
    _type(db, ctx.tenant_id, type_id)
    rows = db.scalars(
        select(LeavePolicy).where(LeavePolicy.leave_type_id == type_id).order_by(LeavePolicy.effective_from.desc())
    )
    return [LeavePolicyOut.model_validate(p) for p in rows]


def add_policy(db: Session, ctx: AuthContext, type_id: uuid.UUID, data: LeavePolicyWrite) -> LeavePolicyOut:
    """Policy versions are history: a new version starts on a date with no version yet."""
    _type(db, ctx.tenant_id, type_id)
    if db.scalar(
        select(LeavePolicy.id).where(
            LeavePolicy.leave_type_id == type_id, LeavePolicy.effective_from == data.effective_from
        )
    ):
        raise ConflictError("A policy version already starts on this date", code="policy_exists")
    p = LeavePolicy(tenant_id=ctx.tenant_id, leave_type_id=type_id, created_by=ctx.user_id, **data.model_dump())
    db.add(p)
    db.flush()
    audit_service.record(
        db,
        action="leave_policy.created",
        resource_type="leave_type",
        resource_id=type_id,
        ctx=ctx,
        metadata={k: (str(v) if isinstance(v, Decimal | date) else v) for k, v in data.model_dump().items()},
    )
    db.commit()
    return LeavePolicyOut.model_validate(p)


# --- Balances ---------------------------------------------------------------------------


def balance(db: Session, employee_id: uuid.UUID, leave_type_id: uuid.UUID, *, as_of: date | None = None) -> Decimal:
    stmt = select(func.coalesce(func.sum(LeaveBalanceTransaction.days), 0)).where(
        LeaveBalanceTransaction.employee_id == employee_id, LeaveBalanceTransaction.leave_type_id == leave_type_id
    )
    if as_of is not None:
        stmt = stmt.where(LeaveBalanceTransaction.effective_date <= as_of)
    return Decimal(db.scalar(stmt) or 0)


def pending_days(
    db: Session, employee_id: uuid.UUID, leave_type_id: uuid.UUID, exclude: uuid.UUID | None = None
) -> Decimal:
    stmt = select(func.coalesce(func.sum(LeaveRequest.days), 0)).where(
        LeaveRequest.employee_id == employee_id,
        LeaveRequest.leave_type_id == leave_type_id,
        LeaveRequest.status == "pending",
    )
    if exclude is not None:
        stmt = stmt.where(LeaveRequest.id != exclude)
    return Decimal(db.scalar(stmt) or 0)


def balances(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None = None) -> list[BalanceOut]:
    employee_id = employee_id or ctx.employee_id
    if employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    if not approval_service.can_view(db, ctx, employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Employee not found")
    today = local_today(db, ctx.tenant_id)
    year_start = leave_year_service.year_for(db, ctx.tenant_id, today).start
    out = []
    for t in db.scalars(
        select(LeaveType)
        .where(LeaveType.tenant_id == ctx.tenant_id, LeaveType.status == "active")
        .order_by(LeaveType.name)
    ):
        bal = balance(db, employee_id, t.id)
        pend = pending_days(db, employee_id, t.id)
        taken = -Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LeaveBalanceTransaction.days), 0)).where(
                    LeaveBalanceTransaction.employee_id == employee_id,
                    LeaveBalanceTransaction.leave_type_id == t.id,
                    LeaveBalanceTransaction.kind.in_(("consumption", "reversal")),
                    LeaveBalanceTransaction.effective_date >= year_start,
                )
            )
            or 0
        )
        p = policy_on(db, t.id, today)
        out.append(
            BalanceOut(
                leave_type=_type_ref(t),
                balance=bal,
                pending=pend,
                available=bal - pend,
                taken_this_year=taken,
                allow_negative=bool(p and p.allow_negative_balance),
            )
        )
    return out


def ledger(db: Session, ctx: AuthContext, employee_id: uuid.UUID, leave_type_id: uuid.UUID) -> list[LedgerEntry]:
    if not approval_service.can_view(db, ctx, employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Employee not found")
    _type(db, ctx.tenant_id, leave_type_id)
    rows = db.scalars(
        select(LeaveBalanceTransaction)
        .where(
            LeaveBalanceTransaction.tenant_id == ctx.tenant_id,
            LeaveBalanceTransaction.employee_id == employee_id,
            LeaveBalanceTransaction.leave_type_id == leave_type_id,
        )
        .order_by(LeaveBalanceTransaction.effective_date.desc(), LeaveBalanceTransaction.id.desc())
        .limit(500)
    )
    return [LedgerEntry.model_validate(r) for r in rows]


def adjust_balance(db: Session, ctx: AuthContext, data: BalanceAdjustment) -> list[BalanceOut]:
    emp = approval_service.employee_or_404(db, ctx.tenant_id, data.employee_id)
    t = _type(db, ctx.tenant_id, data.leave_type_id)
    approval_service.lock(db, ctx.tenant_id, emp.id, t.id, "leave")
    db.add(
        LeaveBalanceTransaction(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            leave_type_id=t.id,
            kind=data.kind,
            days=data.days,
            effective_date=data.effective_date,
            note=data.note,
            created_by=ctx.user_id,
        )
    )
    db.flush()
    audit_service.record(
        db,
        action="leave.balance_adjusted",
        resource_type="leave_type",
        resource_id=t.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "kind": data.kind, "days": str(data.days), "note": data.note},
    )
    db.commit()
    return balances(db, ctx, emp.id)


# --- Requests ---------------------------------------------------------------------------


def _count_days(
    db: Session, tenant_id: uuid.UUID, emp: Employee, data: LeaveRequestCreate, policy: LeavePolicy | None
) -> tuple[Decimal, list[date], list[dict[str, Any]]]:
    resolver = Resolver(db, tenant_id)
    resolver.preload([emp.id], data.start_date, data.end_date)
    counted: list[date] = []
    excluded: list[dict[str, Any]] = []
    total = ZERO
    day = data.start_date
    count_off = bool(policy and policy.count_non_working_days)
    while day <= data.end_date:
        sched = resolver.for_day(emp.id, day)
        if sched.is_working_day or count_off:
            fraction = Decimal("1")
            if day == data.start_date and data.start_session != "full":
                fraction = HALF
            if day == data.end_date and data.end_session != "full":
                fraction = HALF
            total += fraction
            counted.append(day)
        else:
            excluded.append({"date": day.isoformat(), "reason": sched.day_type, "name": sched.holiday_name})
        day += timedelta(days=1)
    return total, counted, excluded


def _problems(
    db: Session,
    ctx: AuthContext,
    emp: Employee,
    t: LeaveType,
    policy: LeavePolicy | None,
    data: LeaveRequestCreate,
    days: Decimal,
    *,
    hr_override: bool,
    exclude: uuid.UUID | None = None,
) -> tuple[list[str], Decimal | None, Decimal | None]:
    problems: list[str] = []
    today = local_today(db, ctx.tenant_id)
    if t.status != "active":
        problems.append("This leave type is not available")
    if policy is None:
        problems.append("This leave type has no policy for these dates")
    if days <= 0:
        problems.append("The selected dates contain no working days")
    if (data.start_session != "full" or data.end_session != "full") and not t.allow_half_day:
        problems.append("Half days are not allowed for this leave type")
    if data.start_date < emp.date_of_joining:
        problems.append("Leave cannot start before the date of joining")
    bal_before = bal_after = None
    if policy is not None:
        if policy.employment_types and emp.employment_type.value not in policy.employment_types:
            problems.append("This leave type is not available for your employment type")
        if emp.status == EmployeeStatus.PROBATION and not policy.available_during_probation:
            problems.append("This leave type is not available during probation")
        if policy.max_consecutive_days is not None and days > policy.max_consecutive_days:
            problems.append(f"At most {policy.max_consecutive_days} consecutive days can be requested")
        if not hr_override and policy.min_notice_days and (data.start_date - today).days < policy.min_notice_days:
            problems.append(f"Requests need {policy.min_notice_days} day(s) notice")
        if t.is_paid:
            bal_before = balance(db, emp.id, t.id) - pending_days(db, emp.id, t.id, exclude=exclude)
            bal_after = bal_before - days
            if bal_after < 0 and not policy.allow_negative_balance:
                problems.append(f"Not enough balance: {bal_before} day(s) available")
    overlap = db.scalar(
        select(LeaveRequest.id)
        .where(
            LeaveRequest.tenant_id == ctx.tenant_id,
            LeaveRequest.employee_id == emp.id,
            LeaveRequest.status.in_(("pending", "approved")),
            LeaveRequest.start_date <= data.end_date,
            LeaveRequest.end_date >= data.start_date,
            LeaveRequest.id != exclude if exclude else true(),
        )
        .limit(1)
    )
    if overlap:
        problems.append("These dates overlap another leave request")
    return problems, bal_before, bal_after


def _target_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None) -> tuple[Employee, bool]:
    target = employee_id or ctx.employee_id
    if target is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    hr_override = target != ctx.employee_id
    if hr_override and not ctx.has(Perm.LEAVE_MANAGE):
        raise PermissionDeniedError("You can only request leave for yourself")
    if not hr_override and not ctx.has(Perm.LEAVE_REQUEST):
        raise PermissionDeniedError("You cannot request leave")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, target)
    if emp.archived_at is not None or emp.status == EmployeeStatus.EXITED:
        raise ValidationFailedError("This employee is not active")
    return emp, hr_override


def preview(db: Session, ctx: AuthContext, data: LeaveRequestCreate) -> LeavePreview:
    emp, hr_override = _target_employee(db, ctx, data.employee_id)
    t = _type(db, ctx.tenant_id, data.leave_type_id)
    policy = policy_on(db, t.id, data.start_date)
    days, counted, excluded = _count_days(db, ctx.tenant_id, emp, data, policy)
    problems, before, after = _problems(db, ctx, emp, t, policy, data, days, hr_override=hr_override)
    return LeavePreview(
        days=days,
        working_days=counted,
        excluded=excluded,
        balance_before=before,
        balance_after=after,
        problems=problems,
    )


def _policy_for(db: Session, r: LeaveRequest) -> LeavePolicy | None:
    return db.get(LeavePolicy, r.policy_id) if r.policy_id else None


def _request_out(
    r: LeaveRequest, emp: Employee | None, t: LeaveType | None, policy: LeavePolicy | None = None
) -> LeaveRequestOut:
    out = LeaveRequestOut.model_validate(r)
    out.has_attachment = r.attachment_file_id is not None
    out.attachment_required = bool(
        policy and policy.attachment_required_over_days is not None and r.days > policy.attachment_required_over_days
    )
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    out.leave_type = _type_ref(t) if t else None
    return out


def create_request(db: Session, ctx: AuthContext, data: LeaveRequestCreate) -> LeaveRequestOut:
    emp, hr_override = _target_employee(db, ctx, data.employee_id)
    t = _type(db, ctx.tenant_id, data.leave_type_id)
    approval_service.lock(db, ctx.tenant_id, emp.id, t.id, "leave")
    policy = policy_on(db, t.id, data.start_date)
    days, _, _ = _count_days(db, ctx.tenant_id, emp, data, policy)
    problems, _, _ = _problems(db, ctx, emp, t, policy, data, days, hr_override=hr_override)
    if problems:
        raise ValidationFailedError(problems[0], code="leave_not_allowed", details={"problems": problems})
    r = LeaveRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        leave_type_id=t.id,
        policy_id=policy.id if policy else None,
        start_date=data.start_date,
        end_date=data.end_date,
        start_session=data.start_session,
        end_session=data.end_session,
        days=days,
        reason=data.reason,
        requested_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="leave_request",
        subject_id=r.id,
        action="submitted",
        comment=data.reason,
        data={"days": str(days)},
    )
    audit_service.record(
        db,
        action="leave.requested",
        resource_type="leave_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={
            "employee_id": str(emp.id),
            "type": t.code,
            "from": data.start_date.isoformat(),
            "to": data.end_date.isoformat(),
            "days": str(days),
        },
    )
    workflow_service.emit(
        db,
        tenant_id=ctx.tenant_id,
        event_type="leave.submitted",
        subject_type="leave_request",
        subject_id=r.id,
        employee_id=emp.id,
        extra={"leave_type_id": t.id, "days": float(days), "start_date": data.start_date},
        actor_user_id=ctx.user_id,
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, emp.id)],
        type="leave.requested",
        title=f"Leave request from {emp.full_name}",
        body=f"{t.name}: {data.start_date.isoformat()} to {data.end_date.isoformat()} ({days} day(s))",
        resource_type="leave_request",
        resource_id=r.id,
        link="/leave/approvals",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _request_out(r, emp, t, _policy_for(db, r))


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool = False,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Page[LeaveRequestOut]:
    if mine:
        if ctx.employee_id is None:
            return Page.build([], 0, page, page_size)
        vis = LeaveRequest.employee_id == ctx.employee_id
    else:
        vis = approval_service.visibility(
            ctx, LeaveRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF
        )
    stmt = (
        select(LeaveRequest, Employee, LeaveType)
        .join(Employee, Employee.id == LeaveRequest.employee_id)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(LeaveRequest.tenant_id == ctx.tenant_id, vis)
    )
    if status:
        stmt = stmt.where(LeaveRequest.status == status)
    if employee_id:
        stmt = stmt.where(LeaveRequest.employee_id == employee_id)
    if start:
        stmt = stmt.where(LeaveRequest.end_date >= start)
    if end:
        stmt = stmt.where(LeaveRequest.start_date <= end)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(LeaveRequest.start_date.desc(), LeaveRequest.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page.build([_request_out(r, e, t, _policy_for(db, r)) for r, e, t in rows], total, page, page_size)


def _request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> LeaveRequest:
    r = db.scalar(select(LeaveRequest).where(LeaveRequest.tenant_id == ctx.tenant_id, LeaveRequest.id == request_id))
    if r is None:
        raise NotFoundError("Leave request not found")
    return r


def get_request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> LeaveRequestOut:
    r = _request(db, ctx, request_id)
    if not approval_service.can_view(db, ctx, r.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Leave request not found")
    return _request_out(r, db.get(Employee, r.employee_id), db.get(LeaveType, r.leave_type_id), _policy_for(db, r))


def decide(db: Session, ctx: AuthContext, request_id: uuid.UUID, data: LeaveDecision) -> LeaveRequestOut:
    r = _request(db, ctx, request_id)
    approval_service.check_reviewer(
        db, ctx, r.employee_id, approve_perm=Perm.LEAVE_APPROVE, all_perm=Perm.LEAVE_READ_ALL, label="leave request"
    )
    approval_service.lock(db, ctx.tenant_id, r.employee_id, r.leave_type_id, "leave")
    db.refresh(r, with_for_update=True)
    if r.status != "pending":
        raise ConflictError("This leave request has already been decided", code="already_reviewed")
    emp = db.get(Employee, r.employee_id)
    t = db.get(LeaveType, r.leave_type_id)
    assert emp is not None and t is not None
    now = _now()
    if data.approve:
        policy = db.get(LeavePolicy, r.policy_id) if r.policy_id else policy_on(db, t.id, r.start_date)
        if (
            policy is not None
            and policy.attachment_required_over_days is not None
            and r.days > policy.attachment_required_over_days
            and r.attachment_file_id is None
        ):
            raise ConflictError(
                f"Requests over {policy.attachment_required_over_days} day(s) need a supporting document before "
                "approval",
                code="attachment_required",
            )
        if t.is_paid:
            available = balance(db, emp.id, t.id) - pending_days(db, emp.id, t.id, exclude=r.id)
            if available - r.days < 0 and not (policy and policy.allow_negative_balance):
                raise ConflictError(f"Not enough balance: {available} day(s) available", code="insufficient_balance")
        clash = db.scalar(
            select(LeaveRequest.id)
            .where(
                LeaveRequest.tenant_id == ctx.tenant_id,
                LeaveRequest.employee_id == emp.id,
                LeaveRequest.status == "approved",
                LeaveRequest.id != r.id,
                LeaveRequest.start_date <= r.end_date,
                LeaveRequest.end_date >= r.start_date,
            )
            .limit(1)
        )
        if clash:
            raise ConflictError("These dates overlap approved leave", code="leave_overlap")
        db.add(
            LeaveBalanceTransaction(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                leave_type_id=t.id,
                kind="consumption",
                days=-r.days,
                effective_date=r.start_date,
                leave_request_id=r.id,
                created_by=ctx.user_id,
            )
        )
        r.status = "approved"
    else:
        r.status = "rejected"
    r.reviewed_by, r.reviewed_at, r.review_comment = ctx.user_id, now, data.comment
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="leave_request",
        subject_id=r.id,
        action=r.status,
        comment=data.comment,
    )
    db.flush()
    if r.status == "approved":
        attendance_service.recalculate_range(db, ctx.tenant_id, emp.id, r.start_date, r.end_date)
    audit_service.record(
        db,
        action=f"leave.{r.status}",
        resource_type="leave_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "days": str(r.days), "type": t.code},
    )
    if r.status == "approved":
        workflow_service.emit(
            db,
            tenant_id=ctx.tenant_id,
            event_type="leave.approved",
            subject_type="leave_request",
            subject_id=r.id,
            employee_id=emp.id,
            extra={"leave_type_id": t.id, "days": float(r.days), "start_date": r.start_date},
            actor_user_id=ctx.user_id,
        )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, emp.id)],
        type=f"leave.{r.status}",
        title=f"Leave {r.status}",
        body=f"{t.name}: {r.start_date.isoformat()} to {r.end_date.isoformat()}"
        + (f" — {data.comment}" if data.comment else ""),
        resource_type="leave_request",
        resource_id=r.id,
        link="/leave",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _request_out(r, emp, t, _policy_for(db, r))


def cancel(db: Session, ctx: AuthContext, request_id: uuid.UUID, comment: str | None = None) -> LeaveRequestOut:
    """Employees cancel their pending requests and approved leave that has not started;
    ``leave:manage`` may cancel any approved leave (balance is restored by a reversal)."""
    r = _request(db, ctx, request_id)
    own = r.employee_id == ctx.employee_id
    manager = ctx.has(Perm.LEAVE_MANAGE)
    if not own and not manager:
        raise NotFoundError("Leave request not found")
    approval_service.lock(db, ctx.tenant_id, r.employee_id, r.leave_type_id, "leave")
    db.refresh(r, with_for_update=True)
    if r.status not in ("pending", "approved"):
        raise ConflictError("This request can no longer be cancelled", code="not_cancellable")
    today = local_today(db, ctx.tenant_id)
    if r.status == "approved" and not manager and r.start_date <= today:
        raise ConflictError("Leave that has started can only be cancelled by HR", code="leave_started")
    was_approved = r.status == "approved"
    if was_approved:
        db.add(
            LeaveBalanceTransaction(
                tenant_id=ctx.tenant_id,
                employee_id=r.employee_id,
                leave_type_id=r.leave_type_id,
                kind="reversal",
                days=r.days,
                effective_date=r.start_date,
                leave_request_id=r.id,
                created_by=ctx.user_id,
                note="Cancelled leave",
            )
        )
    r.status, r.cancelled_at = "cancelled", _now()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="leave_request",
        subject_id=r.id,
        action="cancelled",
        comment=comment,
    )
    db.flush()
    if was_approved:
        attendance_service.recalculate_range(db, ctx.tenant_id, r.employee_id, r.start_date, r.end_date)
    audit_service.record(
        db,
        action="leave.cancelled",
        resource_type="leave_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={"employee_id": str(r.employee_id), "was_approved": was_approved},
    )
    if not own:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)],
            type="leave.cancelled",
            title="Your leave was cancelled",
            body=comment,
            resource_type="leave_request",
            resource_id=r.id,
            link="/leave",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return _request_out(r, db.get(Employee, r.employee_id), db.get(LeaveType, r.leave_type_id), _policy_for(db, r))


def history(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> list[Any]:
    get_request(db, ctx, request_id)
    return approval_service.history(db, ctx.tenant_id, "leave_request", request_id)


def team_calendar(db: Session, ctx: AuthContext, start: date, end: date) -> TeamCalendar:
    if end < start or (end - start).days > 62:
        raise ValidationFailedError("Choose a range of at most two months")
    vis = approval_service.visibility(ctx, LeaveRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF)
    rows = db.execute(
        select(LeaveRequest, Employee, LeaveType)
        .join(Employee, Employee.id == LeaveRequest.employee_id)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(
            LeaveRequest.tenant_id == ctx.tenant_id,
            vis,
            LeaveRequest.status.in_(("pending", "approved")),
            LeaveRequest.start_date <= end,
            LeaveRequest.end_date >= start,
        )
        .order_by(LeaveRequest.start_date)
        .limit(2000)
    ).all()
    holidays = db.execute(
        select(CompanyHoliday.holiday_date, CompanyHoliday.name)
        .distinct()
        .where(CompanyHoliday.tenant_id == ctx.tenant_id, CompanyHoliday.holiday_date.between(start, end))
        .order_by(CompanyHoliday.holiday_date)
    ).all()
    return TeamCalendar(
        start=start,
        end=end,
        entries=[
            CalendarEntry(
                request_id=r.id,
                employee=EmployeeRef.model_validate(e),
                leave_type=_type_ref(t),
                start_date=r.start_date,
                end_date=r.end_date,
                start_session=r.start_session,
                end_session=r.end_session,
                status=r.status,
            )
            for r, e, t in rows
        ],
        holidays=[{"date": h.holiday_date.isoformat(), "name": h.name} for h in holidays],
    )


def export_rows(db: Session, ctx: AuthContext, start: date, end: date) -> Iterator[list[Any]]:
    yield ["Employee code", "Employee", "Leave type", "Start", "End", "Days", "Status", "Reason"]
    vis = approval_service.visibility(ctx, LeaveRequest.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=())
    stmt = (
        select(LeaveRequest, Employee, LeaveType)
        .join(Employee, Employee.id == LeaveRequest.employee_id)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(
            LeaveRequest.tenant_id == ctx.tenant_id, vis, LeaveRequest.start_date <= end, LeaveRequest.end_date >= start
        )
        .order_by(LeaveRequest.start_date, Employee.employee_code)
        .execution_options(yield_per=1000)
    )
    for r, e, t in db.execute(stmt):
        yield [
            e.employee_code,
            e.full_name,
            t.name,
            r.start_date.isoformat(),
            r.end_date.isoformat(),
            str(r.days),
            r.status,
            r.reason or "",
        ]


# --- Scheduled jobs ---------------------------------------------------------------------
#
# Phase 18: the leave year comes from ``leave_year_service`` (calendar year unless configured);
# every credited period is recorded in ``leave_accrual_events`` (unique per employee, leave type
# and period, so a retried or concurrent job never credits twice), including the part withheld
# because the policy's maximum balance was reached; each pass is logged in ``leave_accrual_runs``.


def _insert_period(db: Session, values: dict[str, Any]) -> bool:
    created = db.execute(
        insert(LeaveBalanceTransaction)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["employee_id", "leave_type_id", "kind", "period_key"],
            index_where=LeaveBalanceTransaction.period_key.is_not(None),
        )
        .returning(LeaveBalanceTransaction.id)
    ).first()
    return created is not None


def _eligible_employees(db: Session, tenant_id: uuid.UUID, policy: LeavePolicy, as_of: date) -> list[Employee]:
    stmt = select(Employee).where(
        Employee.tenant_id == tenant_id,
        Employee.archived_at.is_(None),
        Employee.status != EmployeeStatus.EXITED,
        Employee.date_of_joining <= as_of,
    )
    if policy.employment_types:
        stmt = stmt.where(Employee.employment_type.in_(policy.employment_types))
    return list(db.scalars(stmt.order_by(Employee.id)))


@dataclass(frozen=True)
class Period:
    key: str
    start: date  # ledger effective date
    entitled: Decimal
    basis: str


def _months_from(day: date, end: date) -> int:
    return (end.year - day.year) * 12 + end.month - day.month + 1


def _joiner_fraction(policy: LeavePolicy, joined: date, start: date, end: date, months: int) -> Decimal:
    """Share of a period [start, end] (``months`` long) earned by someone who joined inside it."""
    if joined <= start or policy.proration == "none":
        return Decimal(1)
    if policy.proration == "days":
        full = (leave_year_service.add_months(start, months) - start).days
        return Decimal((end - joined).days + 1) / Decimal(full)
    return Decimal(_months_from(joined, end)) / Decimal(months)


def _leave_year_periods(policy: LeavePolicy, emp: Employee, span: Any, as_of: date) -> list[Period]:
    ent = Decimal(policy.annual_entitlement)
    joined = emp.date_of_joining
    out: list[Period] = []
    if policy.accrual_frequency == "annual":
        start = max(span.start, joined)
        year_share = Decimal(span.months) / 12
        days = round_half(ent * year_share * _joiner_fraction(policy, joined, span.start, span.end, span.months))
        prorated = start > span.start or not span.full
        out.append(Period(span.label, start, days, "annual" + (" (prorated)" if prorated else "")))
    elif policy.accrual_frequency == "quarterly":
        for q in range(4):
            q_start = leave_year_service.add_months(span.start, 3 * q)
            if q_start > span.end or q_start > as_of:
                break
            q_end = min(leave_year_service.add_months(q_start, 3) - timedelta(days=1), span.end)
            if q_end < joined:
                continue
            base = round_half(ent * (q + 1) / 4) - round_half(ent * q / 4)
            share = Decimal(_months_from(q_start, q_end)) / 3
            days = round_half(base * share * _joiner_fraction(policy, joined, q_start, q_end, 3))
            out.append(Period(f"{span.label}-Q{q + 1}", max(q_start, joined), days, f"quarter {q + 1}"))
    else:  # monthly
        for i in range(span.months):
            m_start = leave_year_service.add_months(span.start.replace(day=1), i)
            if m_start > as_of:
                break
            m_end = leave_year_service.add_months(m_start, 1) - timedelta(days=1)
            if m_end < joined:
                continue
            base = round_half(ent * (i + 1) / 12) - round_half(ent * i / 12)
            fraction = _joiner_fraction(policy, joined, m_start, m_end, 1) if policy.proration == "days" else 1
            days = round_half(base * Decimal(fraction))
            out.append(Period(f"{m_start.year}-{m_start.month:02d}", m_start, days, "monthly"))
    return out


def _service_periods(policy: LeavePolicy, emp: Employee, as_of: date) -> list[Period]:
    """Joining-date basis: credits per year of service from the joining date (no proration),
    from the policy's effective date onwards (earlier service is not back-credited)."""
    ent = Decimal(policy.annual_entitlement)
    step = {"annual": 12, "quarterly": 3, "monthly": 1}[policy.accrual_frequency]
    per_year = 12 // step
    prefix = {"annual": "JA", "quarterly": "JQ", "monthly": "JM"}[policy.accrual_frequency]
    out: list[Period] = []
    n = 0
    while True:
        day = leave_year_service.add_months(emp.date_of_joining, step * n)
        if day > as_of:
            break
        if day >= policy.effective_from:
            i = n % per_year
            days = round_half(ent * (i + 1) / per_year) - round_half(ent * i / per_year)
            out.append(Period(f"{prefix}{day.isoformat()}", day, days, f"service {policy.accrual_frequency}"))
        n += 1
    return out


def accrue(db: Session, tenant_id: uuid.UUID, as_of: date, run_id: uuid.UUID | None = None) -> int:
    """Credit accruals due on or before ``as_of`` in the current leave year (idempotent).
    Returns the number of ledger entries created; capped periods are recorded in the history."""
    created, capped = _accrue(db, tenant_id, as_of, run_id)
    return created


def _accrue(db: Session, tenant_id: uuid.UUID, as_of: date, run_id: uuid.UUID | None) -> tuple[int, int]:
    created = capped_count = 0
    span = leave_year_service.year_for(db, tenant_id, as_of)
    leave_year_service.ensure_year(db, tenant_id, span)
    for t in db.scalars(select(LeaveType).where(LeaveType.tenant_id == tenant_id, LeaveType.status == "active")):
        policy = policy_on(db, t.id, as_of)
        if policy is None or policy.accrual_frequency == "none" or policy.annual_entitlement <= 0:
            continue
        employees = _eligible_employees(db, tenant_id, policy, as_of)
        done: set[tuple[uuid.UUID, str]] = set(
            db.execute(
                select(LeaveAccrualEvent.employee_id, LeaveAccrualEvent.period_key).where(
                    LeaveAccrualEvent.tenant_id == tenant_id, LeaveAccrualEvent.leave_type_id == t.id
                )
            )
            .tuples()
            .all()
        )
        # Ledger accruals written before Phase 18 (no history row) count as done too.
        done |= {
            (emp_id, key)
            for emp_id, key in db.execute(
                select(LeaveBalanceTransaction.employee_id, LeaveBalanceTransaction.period_key).where(
                    LeaveBalanceTransaction.tenant_id == tenant_id,
                    LeaveBalanceTransaction.leave_type_id == t.id,
                    LeaveBalanceTransaction.kind == "accrual",
                    LeaveBalanceTransaction.period_key.is_not(None),
                )
            ).tuples()
            if key is not None
        }
        cap = Decimal(policy.max_balance) if policy.max_balance is not None else None
        for emp in employees:
            periods = (
                _service_periods(policy, emp, as_of)
                if policy.accrual_basis == "joining_date"
                else _leave_year_periods(policy, emp, span, as_of)
            )
            todo = [p for p in periods if (emp.id, p.key) not in done and p.entitled > 0]
            if not todo:
                continue
            current = balance(db, emp.id, t.id) if cap is not None else ZERO
            for p in todo:
                credit = p.entitled
                if cap is not None:
                    credit = max(ZERO, min(p.entitled, cap - current))
                was_capped = credit < p.entitled
                event = db.execute(
                    insert(LeaveAccrualEvent)
                    .values(
                        tenant_id=tenant_id,
                        employee_id=emp.id,
                        leave_type_id=t.id,
                        policy_id=policy.id,
                        run_id=run_id,
                        period_key=p.key,
                        period_start=p.start,
                        basis=p.basis,
                        entitled=p.entitled,
                        credited=credit,
                        capped=was_capped,
                    )
                    .on_conflict_do_nothing(index_elements=["employee_id", "leave_type_id", "period_key"])
                    .returning(LeaveAccrualEvent.id)
                ).first()
                if event is None:
                    continue  # another worker got there first
                capped_count += was_capped
                note = f"Accrual {p.key} ({p.basis})"
                if was_capped:
                    note += f", limited by the maximum balance of {cap}"
                if credit > 0 and _insert_period(
                    db,
                    {
                        "tenant_id": tenant_id,
                        "employee_id": emp.id,
                        "leave_type_id": t.id,
                        "kind": "accrual",
                        "days": credit,
                        "effective_date": p.start,
                        "period_key": p.key,
                        "note": note[:500],
                    },
                ):
                    created += 1
                    current += credit
        db.commit()
    return created, capped_count


def close_year(db: Session, tenant_id: uuid.UUID, year: "int | leave_year_service.YearSpan") -> int:
    """Year end: expire the unused balance and carry forward up to the policy maximum.
    ``year`` is a leave year, or a calendar year number (its leave year ending in that year)."""
    span = leave_year_service.year_for(db, tenant_id, date(year, 12, 31)) if isinstance(year, int) else year
    created = 0
    year_end = span.end
    next_start = year_end + timedelta(days=1)
    key = leave_year_service.year_for(db, tenant_id, next_start).label
    for t in db.scalars(select(LeaveType).where(LeaveType.tenant_id == tenant_id)):
        policy = policy_on(db, t.id, year_end)
        if policy is None or policy.accrual_frequency == "none":
            continue
        rows = db.execute(
            select(LeaveBalanceTransaction.employee_id, func.sum(LeaveBalanceTransaction.days))
            .where(
                LeaveBalanceTransaction.tenant_id == tenant_id,
                LeaveBalanceTransaction.leave_type_id == t.id,
                LeaveBalanceTransaction.effective_date <= year_end,
            )
            .group_by(LeaveBalanceTransaction.employee_id)
        ).all()
        for employee_id, total in rows:
            total = Decimal(total or 0)
            if total <= 0:
                continue
            if _insert_period(
                db,
                {
                    "tenant_id": tenant_id,
                    "employee_id": employee_id,
                    "leave_type_id": t.id,
                    "kind": "expiry",
                    "days": -total,
                    "effective_date": next_start,
                    "period_key": key,
                    "note": f"Unused balance of leave year {span.label}",
                },
            ):
                created += 1
                carry = min(total, Decimal(policy.carry_forward_max))
                if carry > 0 and _insert_period(
                    db,
                    {
                        "tenant_id": tenant_id,
                        "employee_id": employee_id,
                        "leave_type_id": t.id,
                        "kind": "carry_forward",
                        "days": carry,
                        "effective_date": next_start,
                        "period_key": key,
                        "note": f"Carried forward from leave year {span.label}",
                    },
                ):
                    created += 1
        db.commit()
    leave_year_service.mark_closed(db, tenant_id, span)
    db.commit()
    return created


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year = day.year + month // 12
    return date(year, month % 12 + 1, 1)


def expire_carry_forward(db: Session, tenant_id: uuid.UUID, as_of: date) -> int:
    """Expire carried days not used within the policy's expiry window (used first)."""
    created = 0
    carried = db.scalars(
        select(LeaveBalanceTransaction).where(
            LeaveBalanceTransaction.tenant_id == tenant_id, LeaveBalanceTransaction.kind == "carry_forward"
        )
    ).all()
    for cf in carried:
        policy = policy_on(db, cf.leave_type_id, cf.effective_date)
        if policy is None or not policy.carry_forward_expiry_months:
            continue
        expires = _add_months(cf.effective_date, policy.carry_forward_expiry_months)
        if expires > as_of:
            continue
        used = -Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LeaveBalanceTransaction.days), 0)).where(
                    LeaveBalanceTransaction.employee_id == cf.employee_id,
                    LeaveBalanceTransaction.leave_type_id == cf.leave_type_id,
                    LeaveBalanceTransaction.kind.in_(("consumption", "reversal")),
                    LeaveBalanceTransaction.effective_date >= cf.effective_date,
                    LeaveBalanceTransaction.effective_date < expires,
                )
            )
            or 0
        )
        remaining = Decimal(cf.days) - max(used, ZERO)
        if remaining > 0 and _insert_period(
            db,
            {
                "tenant_id": tenant_id,
                "employee_id": cf.employee_id,
                "leave_type_id": cf.leave_type_id,
                "kind": "expiry",
                "days": -remaining,
                "effective_date": expires,
                "period_key": f"{cf.period_key}-cf",
                "note": "Carried-forward days not used in time",
            },
        ):
            created += 1
    db.commit()
    return created


def run_for_tenant(
    db: Session, tenant_id: uuid.UUID, today: date, *, trigger: str = "scheduled", user_id: uuid.UUID | None = None
) -> LeaveAccrualRun:
    """One logged pass: close the previous leave year if it ended, accrue, expire carried days."""
    run = LeaveAccrualRun(tenant_id=tenant_id, as_of=today, trigger=trigger, triggered_by=user_id, status="running")
    db.add(run)
    db.commit()
    try:
        span = leave_year_service.year_for(db, tenant_id, today)
        prev = leave_year_service.previous_year(db, tenant_id, span)
        run.year_end_entries = close_year(db, tenant_id, prev)
        run.credited, run.capped = _accrue(db, tenant_id, today, run.id)
        run.expired = expire_carry_forward(db, tenant_id, today)
        run.status = "completed"
    except Exception as exc:
        db.rollback()
        run = db.get(LeaveAccrualRun, run.id) or run
        run.status = "failed"
        run.error = type(exc).__name__[:500]
        run.finished_at = _now()
        db.commit()
        raise
    run.finished_at = _now()
    db.commit()
    return run


def run_jobs(db: Session) -> int:
    """Worker job for all active tenants, once per tenant and day (each step is idempotent)."""
    total = 0
    for tenant_id in db.scalars(select(Tenant.id).where(Tenant.status == TenantStatus.ACTIVE)).all():
        today = local_today(db, tenant_id)
        if not approval_service.claim_daily_run(db, tenant_id, "leave_jobs", today):
            continue
        try:
            run = run_for_tenant(db, tenant_id, today)
            total += run.year_end_entries + run.credited + run.expired
        except Exception:
            approval_service.release_daily_run(db, tenant_id, "leave_jobs", today)
            raise
    return total


# --- Phase 18: accrual administration -------------------------------------------------------


def run_now(db: Session, ctx: AuthContext) -> dict[str, Any]:
    """Run the leave jobs for the company now (idempotent: only missing periods are credited)."""
    approval_service.lock(db, ctx.tenant_id, "leave_jobs_manual")
    today = local_today(db, ctx.tenant_id)
    run = run_for_tenant(db, ctx.tenant_id, today, trigger="manual", user_id=ctx.user_id)
    audit_service.record(
        db,
        action="leave.accrual_run",
        resource_type="leave_accrual_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"credited": run.credited, "capped": run.capped, "year_end": run.year_end_entries},
    )
    db.commit()
    return _run_out(run)


def _run_out(r: LeaveAccrualRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "as_of": r.as_of,
        "trigger": r.trigger,
        "status": r.status,
        "credited": r.credited,
        "capped": r.capped,
        "year_end_entries": r.year_end_entries,
        "expired": r.expired,
        "error": r.error,
        "started_at": r.started_at,
        "finished_at": r.finished_at,
    }


def accrual_runs(db: Session, ctx: AuthContext, page: int, page_size: int) -> dict[str, Any]:
    base = select(LeaveAccrualRun).where(LeaveAccrualRun.tenant_id == ctx.tenant_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.order_by(LeaveAccrualRun.started_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"items": [_run_out(r) for r in rows], "total": total, "page": page, "page_size": page_size}


def accrual_history(
    db: Session,
    ctx: AuthContext,
    employee_id: uuid.UUID,
    leave_type_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    if not approval_service.can_view(db, ctx, employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Employee not found")
    base = (
        select(LeaveAccrualEvent, LeaveType.name)
        .join(LeaveType, LeaveType.id == LeaveAccrualEvent.leave_type_id)
        .where(LeaveAccrualEvent.tenant_id == ctx.tenant_id, LeaveAccrualEvent.employee_id == employee_id)
    )
    if leave_type_id is not None:
        base = base.where(LeaveAccrualEvent.leave_type_id == leave_type_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(LeaveAccrualEvent.period_start.desc(), LeaveAccrualEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": e.id,
                "leave_type_id": e.leave_type_id,
                "leave_type": name,
                "period_key": e.period_key,
                "period_start": e.period_start,
                "basis": e.basis,
                "entitled": str(e.entitled),
                "credited": str(e.credited),
                "capped": e.capped,
                "created_at": e.created_at,
            }
            for e, name in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


ATTACHMENT_PURPOSE = "leave_attachment"


def attach(
    db: Session, ctx: AuthContext, request_id: uuid.UUID, *, data: bytes, filename: str | None
) -> LeaveRequestOut:
    """The requester adds a supporting document (PDF or image, checked by content) to a pending request."""
    import hashlib

    from app.core.config import get_settings
    from app.core.errors import PayloadTooLargeError
    from app.integrations.files import detect_image
    from app.integrations.storage import get_storage, new_key
    from app.models import StoredFile
    from app.services import file_service

    r = _request(db, ctx, request_id)
    if r.employee_id != ctx.employee_id:
        raise NotFoundError("Leave request not found")
    if r.status != "pending":
        raise ConflictError("Attachments can be added to pending requests only", code="not_pending")
    limit = get_settings().receipt_max_bytes
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    file_type = ("application/pdf", "pdf") if data.startswith(b"%PDF-") else None
    if file_type is None and (img := detect_image(data)):
        file_type = (img.content_type, img.extension)
    if file_type is None:
        raise ValidationFailedError("Upload a PDF, PNG, JPEG or WebP file", code="unsupported_file_type")
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=ATTACHMENT_PURPOSE, actor=ctx.user_id)
    key = new_key(ctx.tenant_id, ATTACHMENT_PURPOSE, file_type[1])
    get_storage().put(key, data, file_type[0])
    stored = StoredFile(
        tenant_id=ctx.tenant_id,
        purpose=ATTACHMENT_PURPOSE,
        storage_key=key,
        content_type=file_type[0],
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        original_name=(filename or "")[:255] or None,
        uploaded_by=ctx.user_id,
        **scan,
    )
    db.add(stored)
    db.flush()
    r.attachment_file_id = stored.id
    audit_service.record(
        db,
        action="leave.attachment_added",
        resource_type="leave_request",
        resource_id=r.id,
        ctx=ctx,
        metadata={"employee_id": str(r.employee_id), "size_bytes": len(data)},
    )
    db.commit()
    t = db.get(LeaveType, r.leave_type_id)
    return _request_out(r, db.get(Employee, r.employee_id), t, policy_on(db, r.leave_type_id, r.start_date))


def read_attachment(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> tuple[bytes, str, str]:
    from app.integrations.storage import get_storage
    from app.models import StoredFile
    from app.services import file_service

    r = _request(db, ctx, request_id)
    if not approval_service.can_view(db, ctx, r.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF):
        raise NotFoundError("Leave request not found")
    stored = db.get(StoredFile, r.attachment_file_id) if r.attachment_file_id else None
    if stored is not None:
        file_service.ensure_servable(stored)
    content = get_storage().get(stored.storage_key) if stored else None
    if stored is None or content is None:
        raise NotFoundError("Attachment not found")
    if r.employee_id != ctx.employee_id:
        audit_service.record(
            db,
            action="leave.attachment_viewed",
            resource_type="leave_request",
            resource_id=r.id,
            ctx=ctx,
            metadata={"employee_id": str(r.employee_id)},
        )
        db.commit()
    return content, stored.content_type, f"leave-attachment.{stored.storage_key.rsplit('.', 1)[-1]}"
