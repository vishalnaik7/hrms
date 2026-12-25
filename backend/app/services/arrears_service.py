"""Salary arrears (Phase 3).

An arrear is the difference between what approved payroll paid for past months and what it
should have paid after a backdated salary revision or a corrected attendance/leave record.

- Past months are never recalculated in place. Each locked month is recalculated from the
  run item's stored ``input_snapshot`` (the exact inputs payroll used) with the revised salary
  lines applied from ``effective_from`` and, optionally, today's attendance and unpaid leave.
  The difference is kept per month and per component (``salary_arrear_lines``).
- Only salary components (and overtime when attendance is recalculated) are compared; earlier
  adjustments and statutory deductions are not recalculated. Statutory deductions on the arrear
  are computed by Phase 2 in the month it is paid (see ``PHASE_3_ARREARS_ENGINE.md``: whether a
  past month's PF/ESI wage ceiling should apply instead is a compliance question).
- Lifecycle: calculated → validated → pending_approval → approved → included_in_payroll → paid.
  The approver is never the person who calculated it (database check). Including it creates one
  tagged payroll adjustment per component in an open period; nothing is paid outside payroll.
- A revised structure can also be applied going forward as a new salary configuration starting
  the day after the last approved payroll period.
"""

import uuid
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    PayComponent,
    PayrollBatchJob,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    SalaryArrear,
    SalaryArrearLine,
    SalaryConfiguration,
)
from app.schemas.common import Page
from app.schemas.payroll import SalaryConfigurationWrite, SalaryLineWrite
from app.schemas.settlement import (
    ArrearAction,
    ArrearBatchCreate,
    ArrearCreate,
    ArrearDecision,
    ArrearDetail,
    ArrearInclude,
    ArrearLineOut,
    ArrearOut,
    BatchOut,
)
from app.services import approval_service, audit_service, notification_service, payroll_service
from app.services import settlement_common as common
from app.services.payroll_engine import Adjustment, ComponentLine, PayInputs, Segment, calculate
from app.services.schedule_service import Resolver

P = Perm
ZERO = Decimal("0")
OPEN = ("draft", "calculated", "validated", "pending_approval", "approved")
SUBJECT = "salary_arrear"


def _now() -> datetime:
    return datetime.now(UTC)


# ── recalculation ─────────────────────────────────────────────────────────────


def inputs_from_snapshot(s: dict[str, Any]) -> PayInputs:
    """Rebuild the payroll inputs stored on a run item (inverse of ``PayInputs.snapshot``)."""

    def d(v: str) -> date:
        return date.fromisoformat(v)

    def dec(v: Any) -> Decimal | None:
        return None if v is None else Decimal(str(v))

    segments = tuple(
        Segment(
            start=d(sg["start"]),
            end=d(sg["end"]),
            salary_configuration_id=sg["salary_configuration_id"],
            lines=tuple(
                ComponentLine(
                    code=ln["code"],
                    name=ln["name"],
                    kind=ln["kind"],
                    calculation=ln["calculation"],
                    amount=dec(ln["amount"]),
                    percent=dec(ln["percent"]),
                    prorated=ln["prorated"],
                    is_basic=ln["is_basic"],
                    is_statutory=ln["is_statutory"],
                    order=ln.get("order", 100),
                )
                for ln in sg["lines"]
            ),
        )
        for sg in s["segments"]
    )
    return PayInputs(
        employee_id=s["employee_id"],
        currency=s["currency"],
        rounding=s["rounding"],
        period_start=d(s["period_start"]),
        period_end=d(s["period_end"]),
        day_weights={d(k): Decimal(v) for k, v in s["day_weights"].items()},
        employment_start=d(s["employment_start"]),
        employment_end=d(s["employment_end"]),
        segments=segments,
        unpaid_days={d(k): Decimal(v) for k, v in s.get("unpaid_days", {}).items()},
        overtime_minutes=int(s.get("overtime_minutes", 0)),
        overtime_multiplier=Decimal(str(s.get("overtime_multiplier", "1.5"))),
        standard_monthly_hours=int(s.get("standard_monthly_hours", 208)),
        pay_overtime=bool(s.get("pay_overtime", True)),
        adjustments=tuple(
            Adjustment(id=a["id"], kind=a["kind"], label=a["label"], amount=Decimal(a["amount"]))
            for a in s.get("adjustments", [])
        ),
        warnings=tuple(s.get("warnings", [])),
    )


def revise_segments(
    segments: tuple[Segment, ...], revised: dict[str, ComponentLine], start: date, end: date
) -> tuple[Segment, ...]:
    """Split segments at ``start``/``end`` and apply ``revised`` component lines to the days between.

    Components not in ``revised`` keep the amounts payroll used."""
    if not revised:
        return segments
    out: list[Segment] = []
    for seg in segments:
        pieces = [
            (seg.start, min(seg.end, start - timedelta(days=1)), False),
            (max(seg.start, start), min(seg.end, end), True),
            (max(seg.start, end + timedelta(days=1)), seg.end, False),
        ]
        for lo, hi, inside in pieces:
            if lo > hi:
                continue
            lines = seg.lines
            if inside:
                merged = {ln.code: ln for ln in seg.lines}
                merged.update(revised)
                lines = tuple(sorted(merged.values(), key=lambda x: (x.order, x.code)))
            out.append(replace(seg, start=lo, end=hi, lines=lines))
    return tuple(out)


def _locked_items(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, start: date, end: date
) -> list[tuple[PayrollPeriod, PayrollRun, PayrollRunItem]]:
    """The employee's item in the locked run of each period overlapping [start, end]."""
    rows = db.execute(
        select(PayrollPeriod, PayrollRun, PayrollRunItem)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .join(PayrollRunItem, PayrollRunItem.run_id == PayrollRun.id)
        .where(
            PayrollPeriod.tenant_id == tenant_id,
            PayrollPeriod.end_date >= start,
            PayrollPeriod.start_date <= end,
            PayrollRun.status.in_(common.LOCKED),
            PayrollRunItem.employee_id == employee_id,
        )
        .order_by(PayrollPeriod.start_date, PayrollRun.created_at.desc())
    ).all()
    seen: set[uuid.UUID] = set()
    out = []
    for p, r, i in rows:
        if p.id not in seen:
            seen.add(p.id)
            out.append((p, r, i))
    return out


def _revised_lines(db: Session, tenant_id: uuid.UUID, lines: list[dict[str, Any]] | None) -> dict[str, ComponentLine]:
    if not lines:
        return {}
    ids = [uuid.UUID(str(x["component_id"])) for x in lines]
    if len(set(ids)) != len(ids):
        raise ValidationFailedError("Each component can appear once")
    comps = {
        c.id: c
        for c in db.scalars(select(PayComponent).where(PayComponent.tenant_id == tenant_id, PayComponent.id.in_(ids)))
    }
    out: dict[str, ComponentLine] = {}
    for x in lines:
        c = comps.get(uuid.UUID(str(x["component_id"])))
        if c is None or c.status != "active":
            raise ValidationFailedError("Unknown or inactive pay component")
        amount = Decimal(str(x["amount"])) if x.get("amount") is not None else None
        percent = Decimal(str(x["percent"])) if x.get("percent") is not None else c.default_percent
        if c.calculation == "fixed" and amount is None:
            raise ValidationFailedError(f"Give a monthly amount for {c.name}")
        if c.calculation != "fixed" and percent is None:
            raise ValidationFailedError(f"Give a percentage for {c.name}")
        if c.is_statutory:
            raise ValidationFailedError(f"{c.name} is a statutory component and is calculated by statutory payroll")
        out[c.code] = ComponentLine(
            code=c.code,
            name=c.name,
            kind=c.kind,
            calculation=c.calculation,
            amount=amount if c.calculation == "fixed" else None,
            percent=None if c.calculation == "fixed" else percent,
            prorated=c.prorated,
            is_basic=c.is_basic,
            is_statutory=c.is_statutory,
            order=c.display_order,
        )
    return out


def _base(inputs: PayInputs) -> dict[tuple[str, str], dict[str, Any]]:
    """Salary lines only: earlier adjustments are excluded on both sides of the comparison."""
    result = calculate(replace(inputs, adjustments=(), warnings=()))
    return {(ln["code"], ln["kind"]): ln for ln in result.lines}


def _calculate(db: Session, a: SalaryArrear, emp: Employee) -> None:
    """(Re)build the arrear's lines and totals. Raises if no approved payroll covers the dates."""
    tenant_id = a.tenant_id
    last = common.last_locked_end(db, tenant_id)
    if last is None or a.effective_from > last:
        raise ConflictError(
            "No approved payroll covers these dates. Change the salary or attendance directly; arrears are only for "
            "months already paid.",
            code="nothing_to_recalculate",
        )
    end = min(a.effective_until or last, last)
    revised = _revised_lines(db, tenant_id, a.revised_lines)
    items = _locked_items(db, tenant_id, emp.id, a.effective_from, end)
    if not items:
        raise ConflictError(
            "The employee was not in any approved payroll in these dates", code="nothing_to_recalculate"
        )
    comps = {c.code: c for c in db.scalars(select(PayComponent).where(PayComponent.tenant_id == tenant_id))}
    settings = payroll_service.settings_for(db, tenant_id)
    db.query(SalaryArrearLine).filter(SalaryArrearLine.arrear_id == a.id).delete(synchronize_session=False)
    messages: list[dict[str, Any]] = []
    earn = ded = ZERO
    for period, run, item in items:
        original = inputs_from_snapshot(item.input_snapshot)
        revised_inputs = replace(
            original,
            segments=revise_segments(
                original.segments, revised, max(a.effective_from, period.start_date), min(end, period.end_date)
            ),
        )
        if a.include_attendance:
            resolver = Resolver(db, tenant_id)
            resolver.preload([emp.id], period.start_date, period.end_date)
            now_inputs, _ = payroll_service.build_inputs(db, tenant_id, run, period, emp, settings, resolver)
            revised_inputs = replace(
                revised_inputs,
                day_weights=now_inputs.day_weights,
                unpaid_days=now_inputs.unpaid_days,
                overtime_minutes=now_inputs.overtime_minutes,
            )
        before, after = _base(original), _base(revised_inputs)
        for key in sorted(set(before) | set(after)):
            code, kind = key
            was = Decimal(str(before[key]["amount"])) if key in before else ZERO
            now = Decimal(str(after[key]["amount"])) if key in after else ZERO
            if was == now:
                continue
            comp = comps.get(code)
            name = (after.get(key) or before[key])["name"]
            db.add(
                SalaryArrearLine(
                    tenant_id=tenant_id,
                    arrear_id=a.id,
                    period_id=period.id,
                    period_start=period.start_date,
                    run_item_id=item.id,
                    code=code,
                    name=name,
                    kind=kind,
                    original_amount=was,
                    revised_amount=now,
                    difference=now - was,
                    explanation=_explain(a, original, revised_inputs, period),
                    statutory_bases=list(comp.statutory_bases or []) if comp else [],
                    taxable=comp.taxable if comp else True,
                )
            )
            if kind == "earning":
                earn += now - was
            else:
                ded += now - was
        if item.statutory:
            messages.append(
                {
                    "level": "info",
                    "code": "statutory_in_payment_month",
                    "message": f"{period.name}: statutory deductions on the difference are calculated in the month "
                    "it is paid, not recalculated for this month",
                }
            )
    if earn < 0:
        messages.append(
            {
                "level": "warning",
                "code": "overpaid",
                "message": "The revised salary is lower than what was paid. Including this recovers the "
                "overpayment from the employee's pay: confirm it is agreed and lawful before approving.",
            }
        )
    covered = {p.id for p, _, _ in items}
    gaps = db.scalars(
        select(PayrollPeriod.name)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .where(
            PayrollPeriod.tenant_id == tenant_id,
            PayrollPeriod.end_date >= a.effective_from,
            PayrollPeriod.start_date <= end,
            PayrollRun.status.in_(common.LOCKED),
            PayrollPeriod.id.notin_(covered),
        )
    ).all()
    for name in sorted(set(gaps)):
        messages.append({"level": "info", "code": "not_in_period", "message": f"{name}: not in that payroll"})
    a.total_earnings, a.total_deductions, a.net = earn, ded, earn - ded
    a.messages = messages
    a.status = "calculated"
    a.calculated_at = _now()


def _explain(a: SalaryArrear, original: PayInputs, revised: PayInputs, period: PayrollPeriod) -> str:
    parts = []
    if a.revised_lines:
        parts.append(f"revised salary from {max(a.effective_from, period.start_date).isoformat()}")
    if a.include_attendance:
        o = sum(original.unpaid_days.values(), ZERO)
        n = sum(revised.unpaid_days.values(), ZERO)
        if o != n:
            parts.append(f"unpaid days {o} → {n}")
        if original.overtime_minutes != revised.overtime_minutes:
            parts.append(f"overtime {original.overtime_minutes} → {revised.overtime_minutes} min")
    return ("; ".join(parts) or "recalculated")[:500]


# ── output ────────────────────────────────────────────────────────────────────


def _out(a: SalaryArrear, emp: Employee) -> dict[str, Any]:
    return {
        "id": a.id,
        "number": a.number,
        "employee": common.employee_brief(emp),
        "reason_type": a.reason_type,
        "reason": a.reason,
        "effective_from": a.effective_from,
        "effective_until": a.effective_until,
        "include_attendance": a.include_attendance,
        "apply_going_forward": a.apply_going_forward,
        "status": a.status,
        "target_period_id": a.target_period_id,
        "total_earnings": a.total_earnings,
        "total_deductions": a.total_deductions,
        "net": a.net,
        "messages": a.messages or [],
        "calculated_at": a.calculated_at,
        "approved_at": a.approved_at,
        "rejection_reason": a.rejection_reason,
        "created_at": a.created_at,
        "version": a.version,
    }


def _detail(db: Session, a: SalaryArrear) -> ArrearDetail:
    emp = db.get(Employee, a.employee_id)
    assert emp is not None
    lines = db.scalars(
        select(SalaryArrearLine)
        .where(SalaryArrearLine.arrear_id == a.id)
        .order_by(SalaryArrearLine.period_start, SalaryArrearLine.kind.desc(), SalaryArrearLine.code)
    ).all()
    periods: dict[uuid.UUID, dict[str, Any]] = {}
    for ln in lines:
        p = periods.setdefault(
            ln.period_id,
            {"period_id": ln.period_id, "period_start": ln.period_start, "earnings": ZERO, "deductions": ZERO},
        )
        p["earnings" if ln.kind == "earning" else "deductions"] += ln.difference
    return ArrearDetail(
        **_out(a, emp),
        revised_lines=a.revised_lines,
        lines=[ArrearLineOut.model_validate(ln) for ln in lines],
        periods=[{**p, "net": p["earnings"] - p["deductions"]} for p in periods.values()],
        history=common.history(db, a.tenant_id, SUBJECT, a.id),
    )


def _load(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, *, lock: bool = False) -> SalaryArrear:
    stmt = select(SalaryArrear).where(SalaryArrear.tenant_id == ctx.tenant_id, SalaryArrear.id == arrear_id)
    if lock:
        stmt = stmt.with_for_update()
    a = db.scalar(stmt)
    if a is None:
        raise NotFoundError("Arrear not found")
    return a


def _can_read(ctx: AuthContext) -> None:
    common.need(ctx, P.ARREARS_MANAGE, P.ARREARS_APPROVE)


def get(db: Session, ctx: AuthContext, arrear_id: uuid.UUID) -> ArrearDetail:
    _can_read(ctx)
    return _detail(db, _load(db, ctx, arrear_id))


def list_arrears(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Page[ArrearOut]:
    _can_read(ctx)
    stmt = (
        select(SalaryArrear, Employee)
        .join(Employee, Employee.id == SalaryArrear.employee_id)
        .where(SalaryArrear.tenant_id == ctx.tenant_id)
    )
    if status:
        stmt = stmt.where(SalaryArrear.status == status)
    if employee_id:
        stmt = stmt.where(SalaryArrear.employee_id == employee_id)
    if batch_id:
        stmt = stmt.where(SalaryArrear.batch_id == batch_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(SalaryArrear.created_at.desc(), SalaryArrear.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page[ArrearOut].build(
        items=[ArrearOut(**_out(a, e)) for a, e in rows], total=total, page=page, page_size=page_size
    )


# ── lifecycle ─────────────────────────────────────────────────────────────────


def _new(
    db: Session, ctx: AuthContext, emp: Employee, data: ArrearCreate | ArrearBatchCreate, batch_id: uuid.UUID | None
) -> SalaryArrear:
    revised = getattr(data, "revised_lines", None)
    a = SalaryArrear(
        tenant_id=ctx.tenant_id,
        number=common.next_number(db, ctx.tenant_id, "salary_arrear", "ARR"),
        employee_id=emp.id,
        reason_type=data.reason_type,
        reason=data.reason,
        effective_from=data.effective_from,
        effective_until=data.effective_until,
        revised_lines=[x.model_dump(mode="json") for x in revised] if revised else None,
        include_attendance=data.include_attendance,
        apply_going_forward=getattr(data, "apply_going_forward", False),
        batch_id=batch_id,
        calculated_by=ctx.user_id,
        created_by=ctx.user_id,
    )
    db.add(a)
    db.flush()
    _calculate(db, a, emp)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type=SUBJECT,
        subject_id=a.id,
        action="calculated",
        data={"net": str(a.net)},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="arrears.calculated",
        resource_type=SUBJECT,
        resource_id=a.id,
        metadata={
            "employee_id": str(emp.id),
            "reason_type": a.reason_type,
            "effective_from": a.effective_from.isoformat(),
        },
    )
    return a


def create(db: Session, ctx: AuthContext, data: ArrearCreate) -> ArrearDetail:
    common.need(ctx, P.ARREARS_MANAGE)
    emp = common.employee(db, ctx.tenant_id, data.employee_id)
    a = _new(db, ctx, emp, data, None)
    db.commit()
    return _detail(db, a)


def recalculate(db: Session, ctx: AuthContext, arrear_id: uuid.UUID) -> ArrearDetail:
    common.need(ctx, P.ARREARS_MANAGE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status not in ("draft", "calculated", "validated"):
        raise ConflictError("Only an arrear that is not yet submitted can be recalculated", code="arrear_state")
    emp = common.employee(db, ctx.tenant_id, a.employee_id)
    a.calculated_by = ctx.user_id
    a.validated_by = a.validated_at = None
    _calculate(db, a, emp)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type=SUBJECT,
        subject_id=a.id,
        action="recalculated",
        data={"net": str(a.net)},
    )
    db.commit()
    return _detail(db, a)


def _move(db: Session, ctx: AuthContext, a: SalaryArrear, action: str, comment: str | None) -> None:
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type=SUBJECT, subject_id=a.id, action=action, comment=comment
    )
    audit_service.record(
        db, ctx=ctx, action=f"arrears.{action}", resource_type=SUBJECT, resource_id=a.id, metadata={"status": a.status}
    )


def validate(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, data: ArrearAction) -> ArrearDetail:
    common.need(ctx, P.ARREARS_MANAGE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status != "calculated":
        raise ConflictError("Only a calculated arrear can be validated", code="arrear_state")
    if not db.scalar(select(func.count()).where(SalaryArrearLine.arrear_id == a.id)):
        raise ConflictError("The recalculation found no difference: cancel it instead", code="no_difference")
    a.status, a.validated_by, a.validated_at = "validated", ctx.user_id, _now()
    _move(db, ctx, a, "validated", data.comment)
    db.commit()
    return _detail(db, a)


def submit(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, data: ArrearAction) -> ArrearDetail:
    common.need(ctx, P.ARREARS_MANAGE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status != "validated":
        raise ConflictError("Validate the arrear before submitting it", code="arrear_state")
    a.status = "pending_approval"
    _move(db, ctx, a, "submitted", data.comment)
    approvers = common.permission_holders(db, ctx.tenant_id, P.ARREARS_APPROVE)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=approvers,
        type="arrears.submitted",
        title=f"Salary arrear {a.number} needs approval",
        resource_type=SUBJECT,
        resource_id=a.id,
        link=f"/payroll/arrears/{a.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _detail(db, a)


def decide(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, data: ArrearDecision) -> ArrearDetail:
    common.need(ctx, P.ARREARS_APPROVE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status != "pending_approval":
        raise ConflictError("This arrear is not awaiting approval", code="arrear_state")
    if ctx.user_id in (a.calculated_by, a.validated_by):
        raise PermissionDeniedError("The person who calculated or validated an arrear cannot approve it")
    emp = common.employee(db, ctx.tenant_id, a.employee_id)
    if approval_service.user_for_employee(db, ctx.tenant_id, emp.id) == ctx.user_id:
        raise PermissionDeniedError("You cannot approve your own arrears")
    if data.action == "reject":
        a.status, a.rejection_reason = "rejected", data.comment
        _move(db, ctx, a, "rejected", data.comment)
    else:
        a.status, a.approved_by, a.approved_at = "approved", ctx.user_id, _now()
        _move(db, ctx, a, "approved", data.comment)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[a.calculated_by, a.created_by],
        type=f"arrears.{a.status}",
        title=f"Salary arrear {a.number} {a.status}",
        resource_type=SUBJECT,
        resource_id=a.id,
        link=f"/payroll/arrears/{a.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    if a.status == "approved" and a.apply_going_forward and a.revised_lines:
        _going_forward(db, ctx, a, emp)
    return _detail(db, a)


def _going_forward(db: Session, ctx: AuthContext, a: SalaryArrear, emp: Employee) -> None:
    """Make the revised structure the employee's salary from the first unlocked day."""
    last = common.last_locked_end(db, ctx.tenant_id)
    start = max(a.effective_from, last + timedelta(days=1) if last else a.effective_from)
    current = db.scalar(
        select(SalaryConfiguration)
        .where(SalaryConfiguration.employee_id == emp.id, SalaryConfiguration.effective_from <= start)
        .order_by(SalaryConfiguration.effective_from.desc())
        .limit(1)
    )
    lines: dict[uuid.UUID, SalaryLineWrite] = {}
    if current is not None:
        from app.models import SalaryComponentLine  # noqa: PLC0415

        for ln in db.scalars(
            select(SalaryComponentLine).where(SalaryComponentLine.salary_configuration_id == current.id)
        ):
            lines[ln.component_id] = SalaryLineWrite(component_id=ln.component_id, amount=ln.amount, percent=ln.percent)
    for x in a.revised_lines or []:
        cid = uuid.UUID(str(x["component_id"]))
        lines[cid] = SalaryLineWrite(component_id=cid, amount=x.get("amount"), percent=x.get("percent"))
    try:
        out = payroll_service.create_salary(
            db,
            ctx,
            SalaryConfigurationWrite(
                employee_id=emp.id, effective_from=start, note=f"From arrear {a.number}", lines=list(lines.values())
            ),
        )
    except (ConflictError, ValidationFailedError) as e:
        db.rollback()
        a = db.get(SalaryArrear, a.id) or a
        a.messages = [
            *(a.messages or []),
            {
                "level": "warning",
                "code": "going_forward_failed",
                "message": f"The revised salary was not applied going forward: {e}",
            },
        ]
        db.commit()
        return
    a.going_forward_config_id = out.id
    db.commit()


def include(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, data: ArrearInclude) -> ArrearDetail:
    """Schedule the approved difference in an open payroll period as tagged adjustments."""
    common.need(ctx, P.ARREARS_MANAGE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status != "approved":
        raise ConflictError("Only an approved arrear can be included in payroll", code="arrear_state")
    period = common.open_period(db, ctx.tenant_id, data.period_id)
    lines = db.scalars(select(SalaryArrearLine).where(SalaryArrearLine.arrear_id == a.id)).all()
    # One adjustment per component and direction across all months.
    sums: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"amount": ZERO})
    for ln in lines:
        s = sums[(ln.code, ln.kind)]
        s["amount"] += ln.difference
        s.update(name=ln.name, bases=ln.statutory_bases, taxable=ln.taxable)
    created = 0
    for (code, kind), s in sorted(sums.items()):
        amount: Decimal = s["amount"]
        if amount == 0:
            continue
        # A lower earning is recovered as a deduction; a lower deduction is refunded as an earning.
        adj_kind = kind if amount > 0 else ("deduction" if kind == "earning" else "earning")
        common.add_adjustment(
            db,
            tenant_id=ctx.tenant_id,
            employee_id=a.employee_id,
            period_id=period.id,
            kind=adj_kind,
            source="arrears",
            source_id=a.id,
            source_key=f"arrears:{a.id}:{code}:{kind}",
            label=f"Arrears: {s['name']}",
            amount=abs(amount),
            reason=f"{a.number} ({a.reason_type.replace('_', ' ')}): {a.reason}",
            statutory_bases=s["bases"] if kind == "earning" and amount > 0 else [],
            taxable=bool(s["taxable"]) if kind == "earning" else False,
            created_by=ctx.user_id,
        )
        created += 1
    if not created:
        raise ConflictError("The months net to no difference: nothing to pay", code="no_difference")
    a.status, a.target_period_id, a.included_at = "included_in_payroll", period.id, _now()
    _move(db, ctx, a, "included", f"{period.name}")
    db.commit()
    return _detail(db, a)


def cancel(db: Session, ctx: AuthContext, arrear_id: uuid.UUID, data: ArrearAction) -> ArrearDetail:
    """Cancel before payroll applies it; once included, the pending adjustments are cancelled too."""
    common.need(ctx, P.ARREARS_MANAGE)
    a = _load(db, ctx, arrear_id, lock=True)
    if a.status == "included_in_payroll":
        common.cancel_source_adjustments(db, ctx.tenant_id, "arrears", a.id)
        a.status, a.reversed_at, a.reversal_reason = "reversed", _now(), data.comment
        _move(db, ctx, a, "reversed", data.comment)
    elif a.status in OPEN:
        a.status = "cancelled"
        _move(db, ctx, a, "cancelled", data.comment)
    else:
        raise ConflictError(
            "Paid arrears cannot be cancelled. Create a new arrear or a payroll correction for the difference.",
            code="arrear_state",
        )
    db.commit()
    return _detail(db, a)


# ── batches ───────────────────────────────────────────────────────────────────


def create_batch(db: Session, ctx: AuthContext, data: ArrearBatchCreate) -> BatchOut:
    """Queue arrears for many employees (e.g. a backdated attendance correction); the worker
    calculates them in chunks. Each is then validated and approved like a single arrear."""
    common.need(ctx, P.ARREARS_MANAGE)
    ids = list(dict.fromkeys(data.employee_ids))
    found = set(db.scalars(select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, Employee.id.in_(ids))))
    if len(found) != len(ids):
        raise ValidationFailedError("Some employees were not found")
    job = PayrollBatchJob(
        tenant_id=ctx.tenant_id,
        kind="arrears",
        params={**data.model_dump(mode="json", exclude={"employee_ids"}), "employee_ids": [str(i) for i in ids]},
        total=len(ids),
        created_by=ctx.user_id,
    )
    db.add(job)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="arrears.batch_queued",
        resource_type="payroll_batch_job",
        resource_id=job.id,
        metadata={"employees": len(ids)},
    )
    db.commit()
    return BatchOut.model_validate(job)


def get_batch(db: Session, ctx: AuthContext, batch_id: uuid.UUID) -> BatchOut:
    _can_read(ctx)
    job = db.scalar(
        select(PayrollBatchJob).where(PayrollBatchJob.tenant_id == ctx.tenant_id, PayrollBatchJob.id == batch_id)
    )
    if job is None:
        raise NotFoundError("Batch not found")
    return BatchOut.model_validate(job)


def process_batches(db: Session, *, chunk: int = 200, limit: int = 1) -> int:
    """Worker step: calculate the next ``chunk`` employees of up to ``limit`` queued batches.

    Progress is committed per employee, so a crash resumes where it stopped; an employee whose
    arrear already exists in the batch is skipped (idempotent)."""
    done = 0
    jobs = db.scalars(
        select(PayrollBatchJob)
        .where(PayrollBatchJob.status.in_(("queued", "running")))
        .order_by(PayrollBatchJob.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for job in jobs:
        if job.status == "queued":
            job.status, job.started_at = "running", _now()
            db.commit()
        params = dict(job.params)
        ids = [uuid.UUID(i) for i in params["employee_ids"]]
        existing = set(db.scalars(select(SalaryArrear.employee_id).where(SalaryArrear.batch_id == job.id)))
        failed = {uuid.UUID(e["employee_id"]) for e in job.errors or [] if e.get("employee_id")}
        todo = [i for i in ids if i not in existing and i not in failed][:chunk]
        try:
            ctx = common.acting_context(db, job.tenant_id, job.created_by, P.ARREARS_MANAGE)
        except PermissionDeniedError as e:
            job.status, job.finished_at = "failed", _now()
            job.errors = [*(job.errors or []), {"employee_id": None, "error": str(e)}]
            db.commit()
            continue
        data = ArrearBatchCreate(**{**params, "employee_ids": [str(i) for i in ids[:1]]})
        for emp_id in todo:
            try:
                emp = common.employee(db, job.tenant_id, emp_id)
                _new(db, ctx, emp, data, job.id)
                db.commit()
            except (ConflictError, ValidationFailedError, NotFoundError) as e:
                db.rollback()
                job = db.get(PayrollBatchJob, job.id) or job
                job.errors = [*(job.errors or []), {"employee_id": str(emp_id), "error": str(e)[:300]}]
                job.failed_count += 1
                db.commit()
            done += 1
        job = db.get(PayrollBatchJob, job.id) or job
        job.processed = len(set(db.scalars(select(SalaryArrear.employee_id).where(SalaryArrear.batch_id == job.id))))
        if job.processed + job.failed_count >= job.total:
            job.status, job.finished_at = "completed", _now()
            notification_service.notify(
                db,
                tenant_id=job.tenant_id,
                user_ids=[job.created_by],
                type="arrears.batch_completed",
                title=f"Arrears batch finished: {job.processed} calculated, {job.failed_count} failed",
                resource_type="payroll_batch_job",
                resource_id=job.id,
                link=f"/payroll/arrears?batch={job.id}",
            )
        db.commit()
    return done
