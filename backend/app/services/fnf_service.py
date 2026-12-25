"""Full & Final settlement (Phase 3).

A settlement belongs to one exit (offboarding record). Its statement lists every item with its
source, formula, policy and period. It does not run its own payroll: the final salary, PF, ESI,
PT, LWF and TDS are calculated by the payout period's payroll run (Phase 2, with the final-month
TDS rule), and the settlement's earnings and deductions reach that run as tagged adjustments.
Loans and advances are recovered by the run's recovery step ("recover in full", capped by the
protected net pay; any remainder stays outstanding and is reported).

Lifecycle: draft → calculated → hr_reviewed → finance_approved → approved → payment_processing
(payout run approved) → paid (payment recorded with a reference) → closed. The calculator, HR
reviewer, finance approver and final approver are different people (database checks). Rejection
returns it to draft with the reason; an approved settlement can be reopened until payroll
applies it. Nothing is deducted without a source: manual items need a reason, asset recoveries
only when the company policy allows them.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    EmployeeLoan,
    ExpenseClaim,
    FnfSettlement,
    FnfSettlementItem,
    GratuityCalculation,
    LeaveEncashment,
    LeaveType,
    OffboardingRecord,
    PayrollAdjustment,
    PayrollPeriod,
    PayrollRunItem,
    SalaryArrear,
    SettlementPolicy,
)
from app.schemas.common import Page
from app.schemas.settlement import (
    ItemExemption,
    ManualItem,
    SettlementAction,
    SettlementCalculate,
    SettlementCreate,
    SettlementDetail,
    SettlementItemOut,
    SettlementOut,
    SettlementReject,
)
from app.services import approval_service, audit_service, encashment_service, exit_service, notification_service
from app.services import settlement_common as common
from app.settlement import fnf

P = Perm
ZERO = Decimal("0")
SUBJECT = "fnf_settlement"
EDITABLE = ("draft", "calculated")
IN_REVIEW = ("calculated", "hr_reviewed", "finance_approved")
LIVE_ENCASHMENT = ("calculated", "approved", "scheduled")


def _now() -> datetime:
    return datetime.now(UTC)


# ── loading and output ────────────────────────────────────────────────────────


def _load(db: Session, ctx: AuthContext, sid: uuid.UUID, *, lock: bool = False) -> FnfSettlement:
    stmt = select(FnfSettlement).where(FnfSettlement.tenant_id == ctx.tenant_id, FnfSettlement.id == sid)
    s = db.scalar(stmt.with_for_update() if lock else stmt)
    if s is None:
        raise NotFoundError("Settlement not found")
    return s


def _check_version(s: FnfSettlement, version: int | None) -> None:
    if version is not None and version != s.version:
        raise ConflictError("Someone else changed this settlement. Reload.", code="stale")


def _out(db: Session, s: FnfSettlement, emp: Employee, rec: OffboardingRecord | None) -> dict[str, Any]:
    period = db.get(PayrollPeriod, s.payout_period_id) if s.payout_period_id else None
    today = common.company_today(db, s.tenant_id)
    return {
        "id": s.id,
        "number": s.number,
        "employee": common.employee_brief(emp),
        "offboarding_record_id": s.offboarding_record_id,
        "status": s.status,
        "last_working_day": s.last_working_day,
        "exit_reason": rec.reason_category if rec else None,
        "payout_period": {"id": period.id, "name": period.name, "start_date": period.start_date} if period else None,
        "total_earnings": s.total_earnings,
        "total_deductions": s.total_deductions,
        "net_before_statutory": s.net_before_statutory,
        "final_net_pay": s.final_net_pay,
        "payment_reference": s.payment_reference,
        "paid_at": s.paid_at,
        "messages": s.messages or [],
        "calculated_at": s.calculated_at,
        "approved_at": s.approved_at,
        "closed_at": s.closed_at,
        "days_since_last_day": (today - s.last_working_day).days,
        "version": s.version,
    }


def items_of(db: Session, sid: uuid.UUID) -> list[FnfSettlementItem]:
    return list(
        db.scalars(
            select(FnfSettlementItem)
            .where(FnfSettlementItem.settlement_id == sid)
            .order_by(FnfSettlementItem.position, FnfSettlementItem.code)
        )
    )


def _detail(db: Session, ctx: AuthContext, s: FnfSettlement) -> SettlementDetail:
    emp = db.get(Employee, s.employee_id)
    rec = db.get(OffboardingRecord, s.offboarding_record_id)
    assert emp is not None and rec is not None
    g = db.scalar(
        select(GratuityCalculation)
        .where(GratuityCalculation.settlement_id == s.id, GratuityCalculation.status != "superseded")
        .order_by(GratuityCalculation.created_at.desc())
        .limit(1)
    )
    item = db.get(PayrollRunItem, s.run_item_id) if s.run_item_id else None
    payroll_item = (
        {
            "id": item.id,
            "run_id": item.run_id,
            "gross": item.gross,
            "deductions": item.deductions,
            "net": item.net,
            "lines": item.lines,
            "statutory": item.statutory,
            "payment_status": item.payment_status,
        }
        if item
        else None
    )
    return SettlementDetail(
        **_out(db, s, emp, rec),
        items=[SettlementItemOut.model_validate(i) for i in items_of(db, s.id)],
        clearances=[
            {
                "id": c.id,
                "name": c.name,
                "status": c.status,
                "comments": c.comments,
                "recovery_amount": c.recovery_amount,
            }
            for c in exit_service.clearances_of(db, ctx.tenant_id, rec.id)
        ],
        gratuity=encashment_service.gratuity_out(g) if g else None,
        payroll_item=payroll_item,
        history=common.history(db, ctx.tenant_id, SUBJECT, s.id),
        exit=exit_service.exit_out(db, rec),
    )


def _can_read(db: Session, ctx: AuthContext, s: FnfSettlement) -> None:
    if ctx.has_any(P.SETTLEMENT_READ, P.SETTLEMENT_MANAGE, P.SETTLEMENT_REVIEW, P.SETTLEMENT_APPROVE):
        return
    if ctx.employee_id and ctx.employee_id == s.employee_id:
        return
    raise NotFoundError("Settlement not found")


def get(db: Session, ctx: AuthContext, sid: uuid.UUID) -> SettlementDetail:
    s = _load(db, ctx, sid)
    _can_read(db, ctx, s)
    return _detail(db, ctx, s)


def mine(db: Session, ctx: AuthContext) -> list[SettlementDetail]:
    """The employee's own settlements (ESS): visible once calculated."""
    if ctx.employee_id is None:
        return []
    rows = db.scalars(
        select(FnfSettlement)
        .where(
            FnfSettlement.tenant_id == ctx.tenant_id,
            FnfSettlement.employee_id == ctx.employee_id,
            FnfSettlement.status.notin_(("draft", "cancelled")),
        )
        .order_by(FnfSettlement.created_at.desc())
    ).all()
    return [_detail(db, ctx, s) for s in rows]


def list_settlements(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    overdue_days: int | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Page[SettlementOut]:
    common.need(ctx, P.SETTLEMENT_READ, P.SETTLEMENT_MANAGE, P.SETTLEMENT_REVIEW, P.SETTLEMENT_APPROVE)
    stmt = (
        select(FnfSettlement, Employee, OffboardingRecord)
        .join(Employee, Employee.id == FnfSettlement.employee_id)
        .join(OffboardingRecord, OffboardingRecord.id == FnfSettlement.offboarding_record_id)
        .where(FnfSettlement.tenant_id == ctx.tenant_id)
    )
    if status:
        stmt = stmt.where(FnfSettlement.status == status)
    if employee_id:
        stmt = stmt.where(FnfSettlement.employee_id == employee_id)
    if overdue_days is not None:
        today = common.company_today(db, ctx.tenant_id)
        stmt = stmt.where(
            FnfSettlement.status.notin_(("paid", "closed", "cancelled")),
            FnfSettlement.last_working_day <= today - timedelta(days=overdue_days),
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(FnfSettlement.last_working_day.desc(), FnfSettlement.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page[SettlementOut].build(
        [SettlementOut(**_out(db, s, e, r)) for s, e, r in rows], total=total, page=page, page_size=page_size
    )


def _event(
    db: Session, ctx: AuthContext, s: FnfSettlement, action: str, comment: str | None = None, **data: Any
) -> None:
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type=SUBJECT,
        subject_id=s.id,
        action=action,
        comment=comment,
        data={k: str(v) for k, v in data.items()} or None,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"settlement.{action}",
        resource_type=SUBJECT,
        resource_id=s.id,
        metadata={"status": s.status, **{k: str(v) for k, v in data.items()}},
    )


# ── creation and calculation ──────────────────────────────────────────────────


def create(db: Session, ctx: AuthContext, data: SettlementCreate) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_MANAGE)
    rec = exit_service.record(db, ctx.tenant_id, data.offboarding_record_id, lock=True)
    if getattr(rec.status, "value", rec.status) == "cancelled":
        raise ConflictError("This exit was cancelled", code="exit_cancelled")
    if approval_service.user_for_employee(db, ctx.tenant_id, rec.employee_id) == ctx.user_id:
        raise PermissionDeniedError("You cannot prepare your own settlement")
    if data.payout_period_id:
        common.open_period(db, ctx.tenant_id, data.payout_period_id)
    s = FnfSettlement(
        tenant_id=ctx.tenant_id,
        number=common.next_number(db, ctx.tenant_id, "fnf_settlement", "FNF"),
        employee_id=rec.employee_id,
        offboarding_record_id=rec.id,
        last_working_day=rec.exit_date,
        payout_period_id=data.payout_period_id,
        created_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(s)
            db.flush()
    except IntegrityError:
        raise ConflictError("This exit already has a settlement", code="duplicate") from None
    _event(db, ctx, s, "created")
    _calculate(db, ctx, s, rec)
    db.commit()
    return _detail(db, ctx, s)


def calculate(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementCalculate) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_MANAGE)
    s = _load(db, ctx, sid, lock=True)
    if s.status not in EDITABLE:
        raise ConflictError("Reject or reopen the settlement before recalculating it", code="settlement_state")
    if data.payout_period_id:
        common.open_period(db, ctx.tenant_id, data.payout_period_id)
        s.payout_period_id = data.payout_period_id
    rec = exit_service.record(db, ctx.tenant_id, s.offboarding_record_id)
    _calculate(db, ctx, s, rec)
    db.commit()
    return _detail(db, ctx, s)


def _item(s: FnfSettlement, ctx: AuthContext, pos: int, **kw: Any) -> FnfSettlementItem:
    return FnfSettlementItem(tenant_id=s.tenant_id, settlement_id=s.id, created_by=ctx.user_id, position=pos, **kw)


def _calculate(db: Session, ctx: AuthContext, s: FnfSettlement, rec: OffboardingRecord) -> None:
    """Rebuild the system items (manual items are kept) and the totals."""
    from app.services import loan_service  # noqa: PLC0415

    emp = common.employee(db, ctx.tenant_id, s.employee_id)
    s.last_working_day = rec.exit_date
    lwd = s.last_working_day
    policy = exit_service.policy_on(db, ctx.tenant_id, lwd)
    if policy is None:
        raise ConflictError(
            "No approved exit and settlement policy covers the last working day. Approve one first.", code="no_policy"
        )
    params = exit_service.params_of(policy)
    s.policy_id = policy.id
    for i in items_of(db, s.id):
        if not i.manual:
            db.delete(i)
    for e in db.scalars(
        select(LeaveEncashment).where(LeaveEncashment.settlement_id == s.id, LeaveEncashment.status == "calculated")
    ):
        e.status = "cancelled"
    db.flush()
    msgs: list[dict[str, Any]] = []
    pos = 0
    reason = rec.reason_category
    pname = f"Policy '{policy.name}' from {policy.effective_from.isoformat()}"

    # Final salary: paid by the payout run, never computed here.
    db.add(
        _item(
            s,
            ctx,
            pos,
            category="info",
            code="FINAL_SALARY",
            label="Salary up to the last working day",
            amount=ZERO,
            source_type="payroll",
            formula="Calculated by the payout period's payroll run, "
            "prorated to the last working day, with PF/ESI/PT/LWF/TDS (final-month TDS)",
            policy="Payroll settings and approved statutory rules",
            period=lwd.isoformat(),
        )
    )
    pos += 10

    # Notice.
    required = rec.notice_required_days
    if required is None:
        required = exit_service.required_notice_days(params, emp)
    contract = common.contract_on(db, ctx.tenant_id, emp.id, lwd)
    nwage = contract.wage(list(params.notice_wage_bases))
    n = fnf.notice(
        required_days=required,
        notice_date=rec.notice_date or rec.resignation_date,
        last_day=lwd,
        waived_days=rec.notice_waived_days or 0,
        wage=nwage,
        divisor_kind=params.notice_divisor_kind,
        divisor=params.notice_divisor,
    )
    details = {
        "required": n.required,
        "served": n.served,
        "waived": n.waived,
        "shortfall": n.shortfall,
        "rate": str(n.rate),
        "explanation": n.explanation,
    }
    if n.shortfall and reason in params.recover_notice_shortfall_for:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="deduction",
                code="NOTICE_RECOVERY",
                label="Notice period shortfall",
                amount=n.amount,
                source_type="notice",
                formula=f"{n.rate} × {n.shortfall} day(s)",
                policy=f"{pname}: recover shortfall on {reason}",
                details=details,
            )
        )
    elif n.shortfall and reason in params.pay_in_lieu_for:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="earning",
                code="NOTICE_PAY",
                label="Pay in lieu of notice",
                amount=n.amount,
                source_type="notice",
                formula=f"{n.rate} × {n.shortfall} day(s)",
                policy=f"{pname}: pay in lieu on {reason}",
                details=details,
            )
        )
        msgs.append(
            {
                "level": "info",
                "code": "notice_pay_tax",
                "message": "Pay in lieu of notice is treated as taxable salary with no PF/ESI wage tags",
            }
        )
    else:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="info",
                code="NOTICE",
                label="Notice period",
                amount=ZERO,
                source_type="notice",
                formula=f"Shortfall {n.shortfall} day(s): no recovery or pay by policy",
                policy=pname,
                details=details,
            )
        )
    if n.shortfall and nwage <= 0:
        msgs.append(
            {
                "level": "warning",
                "code": "no_notice_wage",
                "message": "No salary component carries the notice wage tags: notice amount is 0",
            }
        )
    pos += 10

    # Leave encashment on exit.
    names: dict[uuid.UUID, str] = dict(
        db.execute(select(LeaveType.id, LeaveType.name).where(LeaveType.tenant_id == ctx.tenant_id)).tuples().all()
    )
    for lp in encashment_service.exit_policies(db, ctx.tenant_id, lwd):
        live: LeaveEncashment | None = db.scalar(
            select(LeaveEncashment).where(
                LeaveEncashment.employee_id == emp.id,
                LeaveEncashment.leave_type_id == lp.leave_type_id,
                LeaveEncashment.mode == "exit",
                LeaveEncashment.status.in_(LIVE_ENCASHMENT),
            )
        )
        if live is not None and live.settlement_id != s.id:
            msgs.append(
                {
                    "level": "warning",
                    "code": "encashment_elsewhere",
                    "message": f"{names.get(lp.leave_type_id)}: already encashed on another settlement",
                }
            )
            continue
        try:
            enc = encashment_service.compute(db, ctx, emp, lp, mode="exit", as_of=lwd, settlement_id=s.id)
        except ConflictError as err:
            msgs.append(
                {"level": "warning", "code": "encashment_failed", "message": f"{names.get(lp.leave_type_id)}: {err}"}
            )
            continue
        if enc is None:
            continue
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="earning",
                code="LEAVE_ENC",
                label=f"Leave encashment: {names.get(lp.leave_type_id)} ({enc.encash_days} days)",
                amount=enc.gross,
                taxable_amount=enc.gross,
                source_type="leave_encashment",
                source_id=enc.id,
                formula=f"{enc.wage_basis} ÷ {enc.divisor} × {enc.encash_days}",
                policy=f"Encashment policy from {lp.effective_from.isoformat()}",
                period=lwd.isoformat(),
                details={"explanation": enc.explanation},
            )
        )
        pos += 1
    pos += 10

    # Gratuity.
    g = encashment_service.compute_gratuity(
        db, ctx, emp, last_day=lwd, exit_reason=reason, disablement=rec.disablement, settlement_id=s.id
    )
    if g.status == "unavailable":
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="info",
                code="GRATUITY",
                label="Gratuity",
                amount=ZERO,
                source_type="gratuity",
                source_id=g.id,
                formula="Not calculated",
                policy="No approved gratuity rule",
                details={"explanation": g.explanation},
            )
        )
        msgs.append(
            {
                "level": "warning",
                "code": "gratuity_unavailable",
                "message": "Gratuity is not calculated: no approved gratuity rule covers the last working day",
            }
        )
    elif g.final_amount > 0:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="earning",
                code="GRATUITY",
                label="Gratuity",
                amount=g.final_amount,
                taxable_amount=g.final_amount,
                source_type="gratuity",
                source_id=g.id,
                formula=g.formula,
                policy="Approved gratuity rule",
                details={"explanation": g.explanation},
            )
        )
        msgs.append(
            {
                "level": "warning",
                "code": "gratuity_tax_unverified",
                "message": "Gratuity is shown fully taxable. An approver may enter the exempt part with its "
                "legal basis.",
            }
        )
    else:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="info",
                code="GRATUITY",
                label="Gratuity (not eligible)",
                amount=ZERO,
                source_type="gratuity",
                source_id=g.id,
                formula=g.formula or "-",
                policy="Approved gratuity rule",
                details={"explanation": g.explanation},
            )
        )
    pos += 10

    # Arrears, reimbursements and loans are paid or recovered through their own paths: listed for the statement.
    for a in db.scalars(
        select(SalaryArrear).where(
            SalaryArrear.tenant_id == ctx.tenant_id,
            SalaryArrear.employee_id == emp.id,
            SalaryArrear.status.in_(("calculated", "validated", "pending_approval", "approved", "included_in_payroll")),
        )
    ):
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="info",
                code="ARREARS",
                label=f"Salary arrear {a.number} ({a.status})",
                amount=abs(a.net),
                source_type="arrears",
                source_id=a.id,
                formula="Paid through payroll when included in the payout period",
                policy="Arrears approval",
                details={"net": str(a.net)},
            )
        )
        if a.status != "included_in_payroll" or a.target_period_id != s.payout_period_id:
            msgs.append(
                {
                    "level": "warning",
                    "code": "arrears_pending",
                    "message": f"Arrear {a.number} is {a.status.replace('_', ' ')}: include it in the payout "
                    "period to settle it",
                }
            )
        pos += 1
    claims = db.scalars(
        select(ExpenseClaim).where(
            ExpenseClaim.tenant_id == ctx.tenant_id,
            ExpenseClaim.employee_id == emp.id,
            ExpenseClaim.status.in_(exit_service.OPEN_CLAIMS),
        )
    ).all()
    for claim in claims:
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="info",
                code="REIMBURSEMENT",
                label=f"Expense claim ({claim.status})",
                amount=claim.total_amount,
                source_type="expense_claim",
                source_id=claim.id,
                formula="Approved claims are reimbursed by the payroll run",
                policy="Expense policy",
            )
        )
        if claim.status in ("submitted", "under_review"):
            msgs.append(
                {
                    "level": "warning",
                    "code": "claim_pending",
                    "message": "An expense claim is still awaiting a decision",
                }
            )
        pos += 1
    for loan in loan_service.open_items(db, ctx.tenant_id, emp.id):
        if loan.status != "disbursed":
            msgs.append(
                {
                    "level": "warning",
                    "code": "loan_open",
                    "message": f"{loan.number} is {loan.status.replace('_', ' ')}: cancel or decide it",
                }
            )
            continue
        amount = loan_service.closure_amount(db, loan, lwd)
        db.add(
            _item(
                s,
                ctx,
                pos,
                category="deduction",
                code="LOAN" if loan.kind == "loan" else "ADVANCE",
                label=f"{'Loan' if loan.kind == 'loan' else 'Salary advance'} {loan.number}: balance",
                amount=amount,
                source_type="loan",
                source_id=loan.id,
                formula="Outstanding principal + interest due; recovered by the payout run within the protected "
                "net pay",
                policy="Loan terms",
                details={"via": "payroll_recovery"},
            )
        )
        pos += 1
    pos += 10

    # Clearance recoveries: only when the company policy allows them, and only as proposed.
    summary = exit_service.clearance_summary(db, ctx.tenant_id, rec.id)
    for c in exit_service.clearances_of(db, ctx.tenant_id, rec.id):
        if not c.recovery_amount:
            continue
        if params.asset_recovery_allowed:
            db.add(
                _item(
                    s,
                    ctx,
                    pos,
                    category="deduction",
                    code="ASSET_RECOVERY",
                    label=f"{c.name} recovery",
                    amount=c.recovery_amount,
                    source_type="clearance",
                    source_id=c.id,
                    formula=c.recovery_note or "Proposed by the department",
                    policy=f"{pname}: asset recovery allowed",
                )
            )
            pos += 1
        else:
            msgs.append(
                {
                    "level": "info",
                    "code": "recovery_not_allowed",
                    "message": f"{c.name} proposed a recovery of {c.recovery_amount}; the settlement policy does "
                    "not allow clearance recoveries, so it is not deducted",
                }
            )
    if params.require_clearance and (summary["pending"] or summary["rejected"] or not summary["total"]):
        msgs.append(
            {
                "level": "warning",
                "code": "clearance_pending",
                "message": "Clearance is not complete"
                + (f": {', '.join(summary['pending'])}" if summary["pending"] else ""),
            }
        )
    if s.payout_period_id is None:
        msgs.append({"level": "warning", "code": "no_payout_period", "message": "Choose the payout payroll period"})
    db.flush()
    _totals(db, s)
    s.messages = msgs
    s.status, s.calculated_by, s.calculated_at = "calculated", ctx.user_id, _now()
    s.hr_reviewed_by = s.hr_reviewed_at = s.finance_approved_by = s.finance_approved_at = None
    _event(db, ctx, s, "calculated", net=s.net_before_statutory)


def _totals(db: Session, s: FnfSettlement) -> None:
    items = items_of(db, s.id)
    s.total_earnings = sum((i.amount for i in items if i.category == "earning"), ZERO)
    s.total_deductions = sum((i.amount for i in items if i.category == "deduction"), ZERO)
    s.net_before_statutory = s.total_earnings - s.total_deductions


# ── manual items and exemptions ───────────────────────────────────────────────


def add_item(db: Session, ctx: AuthContext, sid: uuid.UUID, data: ManualItem) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_MANAGE)
    s = _load(db, ctx, sid, lock=True)
    if s.status not in EDITABLE:
        raise ConflictError("Reject or reopen the settlement before changing items", code="settlement_state")
    if data.kind == "asset_recovery":
        policy = db.get(SettlementPolicy, s.policy_id) if s.policy_id else None
        if policy is None or not exit_service.params_of(policy).asset_recovery_allowed:
            raise ConflictError("The settlement policy does not allow asset recoveries", code="not_allowed")
    db.add(
        _item(
            s,
            ctx,
            900 + len(items_of(db, s.id)),
            category=data.category,
            code=data.code,
            label=data.label,
            amount=data.amount,
            taxable_amount=None if data.taxable or data.category == "deduction" else ZERO,
            statutory_bases=list(data.statutory_bases) if data.category == "earning" else [],
            source_type=f"manual:{data.kind}",
            formula="Entered manually",
            policy="Manual item with reason",
            manual=True,
            reason=data.reason,
        )
    )
    db.flush()
    _totals(db, s)
    s.status = "calculated"
    _event(db, ctx, s, "item_added", data.reason, code=data.code, amount=data.amount)
    db.commit()
    return _detail(db, ctx, s)


def remove_item(db: Session, ctx: AuthContext, sid: uuid.UUID, item_id: uuid.UUID) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_MANAGE)
    s = _load(db, ctx, sid, lock=True)
    if s.status not in EDITABLE:
        raise ConflictError("Reject or reopen the settlement before changing items", code="settlement_state")
    item = db.scalar(
        select(FnfSettlementItem).where(FnfSettlementItem.settlement_id == s.id, FnfSettlementItem.id == item_id)
    )
    if item is None:
        raise NotFoundError("Item not found")
    if not item.manual:
        raise ConflictError("Calculated items change only by recalculating", code="system_item")
    db.delete(item)
    db.flush()
    _totals(db, s)
    _event(db, ctx, s, "item_removed", code=item.code, amount=item.amount)
    db.commit()
    return _detail(db, ctx, s)


def set_exemption(
    db: Session, ctx: AuthContext, sid: uuid.UUID, item_id: uuid.UUID, data: ItemExemption
) -> SettlementDetail:
    """An approver records the taxable part of gratuity or leave encashment, with the legal basis."""
    common.need(ctx, P.SETTLEMENT_APPROVE)
    s = _load(db, ctx, sid, lock=True)
    if s.status not in IN_REVIEW:
        raise ConflictError("Exemptions are set while the settlement is in review", code="settlement_state")
    if ctx.user_id == s.calculated_by:
        raise PermissionDeniedError("The person who calculated the settlement cannot set exemptions")
    item = db.scalar(
        select(FnfSettlementItem).where(FnfSettlementItem.settlement_id == s.id, FnfSettlementItem.id == item_id)
    )
    if item is None:
        raise NotFoundError("Item not found")
    if item.code not in ("GRATUITY", "LEAVE_ENC") or item.category != "earning":
        raise ValidationFailedError("Only gratuity and leave encashment can have an exempt part")
    if data.taxable_amount > item.amount:
        raise ValidationFailedError("The taxable part cannot exceed the amount")
    item.taxable_amount, item.exemption_reason = data.taxable_amount, data.reason
    exempt = item.amount - data.taxable_amount
    if item.source_type == "gratuity" and item.source_id:
        g = db.get(GratuityCalculation, item.source_id)
        if g is not None:
            g.exempt_amount = exempt
    if item.source_type == "leave_encashment" and item.source_id:
        e = db.get(LeaveEncashment, item.source_id)
        if e is not None:
            e.exempt_amount, e.exemption_reason = exempt, data.reason
    _event(db, ctx, s, "exemption_set", data.reason, code=item.code, taxable=data.taxable_amount)
    db.commit()
    return _detail(db, ctx, s)


# ── review and approval ───────────────────────────────────────────────────────


def _blocking(s: FnfSettlement) -> list[str]:
    return [m["message"] for m in s.messages or [] if m["code"] in ("clearance_pending", "no_payout_period")]


def hr_review(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementAction) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_REVIEW)
    s = _load(db, ctx, sid, lock=True)
    _check_version(s, data.version)
    if s.status != "calculated":
        raise ConflictError("Only a calculated settlement can be reviewed", code="settlement_state")
    if ctx.user_id == s.calculated_by:
        raise PermissionDeniedError("The person who calculated the settlement cannot review it")
    if blocking := _blocking(s):
        raise ConflictError("; ".join(blocking), code="not_ready")
    s.status, s.hr_reviewed_by, s.hr_reviewed_at = "hr_reviewed", ctx.user_id, _now()
    _event(db, ctx, s, "hr_reviewed", data.comment)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=common.permission_holders(db, ctx.tenant_id, P.SETTLEMENT_APPROVE),
        type="settlement.review_done",
        title=f"Settlement {s.number} is ready for finance approval",
        resource_type=SUBJECT,
        resource_id=s.id,
        link=f"/settlements/{s.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _detail(db, ctx, s)


def finance_approve(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementAction) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_APPROVE)
    s = _load(db, ctx, sid, lock=True)
    _check_version(s, data.version)
    if s.status != "hr_reviewed":
        raise ConflictError("HR must review the settlement first", code="settlement_state")
    if ctx.user_id in (s.calculated_by, s.hr_reviewed_by):
        raise PermissionDeniedError("Finance approval must be by someone who did not calculate or review it")
    s.status, s.finance_approved_by, s.finance_approved_at = "finance_approved", ctx.user_id, _now()
    _event(db, ctx, s, "finance_approved", data.comment)
    db.commit()
    return _detail(db, ctx, s)


def approve(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementAction) -> SettlementDetail:
    """Final approval: schedule the items in the payout period's payroll."""
    common.need(ctx, P.SETTLEMENT_APPROVE)
    s = _load(db, ctx, sid, lock=True)
    _check_version(s, data.version)
    if s.status != "finance_approved":
        raise ConflictError("Finance must approve the settlement first", code="settlement_state")
    if ctx.user_id in (s.calculated_by, s.hr_reviewed_by, s.finance_approved_by):
        raise PermissionDeniedError("Final approval must be by a fourth person")
    if s.payout_period_id is None:
        raise ConflictError("Choose the payout payroll period", code="no_payout_period")
    period = common.open_period(db, ctx.tenant_id, s.payout_period_id)
    for item in items_of(db, s.id):
        if item.category == "info" or item.amount <= 0:
            continue
        if item.source_type == "loan":
            loan = db.get(EmployeeLoan, item.source_id, with_for_update=True)
            if loan is not None and loan.status == "disbursed":
                loan.recover_in_full_period_id = period.id
            continue
        if item.source_type == "leave_encashment" and item.source_id:
            e = db.get(LeaveEncashment, item.source_id, with_for_update=True)
            if e is None or e.status != "calculated":
                raise ConflictError("A leave encashment changed. Recalculate the settlement.", code="inputs_changed")
            encashment_service.debit_ledger(db, ctx, e)
            adj = encashment_service.schedule(db, ctx, e, period.id)
            e.status, e.approved_by, e.approved_at = "scheduled", ctx.user_id, _now()
            e.period_id, e.adjustment_id = period.id, adj.id
            continue
        taxable = item.taxable_amount is None or item.taxable_amount > 0
        common.add_adjustment(
            db,
            tenant_id=ctx.tenant_id,
            employee_id=s.employee_id,
            period_id=period.id,
            kind=item.category,
            source="settlement",
            source_id=s.id,
            source_key=f"settlement:{s.id}:{item.id}"[:80],
            label=item.label,
            amount=item.amount,
            reason=f"{s.number}: {item.formula}",
            statutory_bases=list(item.statutory_bases),
            taxable=taxable if item.category == "earning" else False,
            created_by=ctx.user_id,
        )
        if item.source_type == "gratuity" and item.source_id:
            g = db.get(GratuityCalculation, item.source_id)
            if g is not None and g.status == "calculated":
                g.status, g.approved_by, g.approved_at = "approved", ctx.user_id, _now()
    s.status, s.approved_by, s.approved_at = "approved", ctx.user_id, _now()
    _event(db, ctx, s, "approved", data.comment, period=period.name)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, s.employee_id)],
        type="settlement.approved",
        title=f"Your final settlement {s.number} is approved",
        body=f"It will be paid with the {period.name} payroll.",
        resource_type=SUBJECT,
        resource_id=s.id,
        link="/my-settlement",
    )
    db.commit()
    return _detail(db, ctx, s)


def reject(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementReject) -> SettlementDetail:
    if not ctx.has_any(P.SETTLEMENT_REVIEW, P.SETTLEMENT_APPROVE):
        raise PermissionDeniedError("You cannot reject settlements")
    s = _load(db, ctx, sid, lock=True)
    if s.status not in IN_REVIEW:
        raise ConflictError("Only a settlement in review can be rejected", code="settlement_state")
    if ctx.user_id == s.calculated_by:
        raise PermissionDeniedError("The person who calculated the settlement cannot reject it")
    s.status = "draft"
    s.hr_reviewed_by = s.hr_reviewed_at = s.finance_approved_by = s.finance_approved_at = None
    _event(db, ctx, s, "rejected", data.reason)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[s.calculated_by],
        type="settlement.rejected",
        title=f"Settlement {s.number} was sent back",
        body=data.reason,
        resource_type=SUBJECT,
        resource_id=s.id,
        link=f"/settlements/{s.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _detail(db, ctx, s)


def _unschedule(db: Session, ctx: AuthContext, s: FnfSettlement, reason: str) -> None:
    applied = db.scalar(
        select(func.count()).where(
            PayrollAdjustment.tenant_id == ctx.tenant_id,
            PayrollAdjustment.source.in_(("settlement", "leave_encashment")),
            PayrollAdjustment.status == "applied",
            PayrollAdjustment.source_id.in_(
                [s.id, *db.scalars(select(LeaveEncashment.id).where(LeaveEncashment.settlement_id == s.id))]
            ),
        )
    )
    if applied:
        raise ConflictError("Payroll already applied this settlement. Record a correction instead.", code="applied")
    common.cancel_source_adjustments(db, ctx.tenant_id, "settlement", s.id)
    for e in db.scalars(
        select(LeaveEncashment).where(
            LeaveEncashment.settlement_id == s.id, LeaveEncashment.status.in_(("scheduled", "calculated"))
        )
    ):
        if e.status == "scheduled":
            common.cancel_source_adjustments(db, ctx.tenant_id, "leave_encashment", e.id)
            encashment_service.credit_back(db, ctx, e, reason)
        e.status, e.reversed_at, e.reversal_reason = "reversed", _now(), reason
    for loan in db.scalars(
        select(EmployeeLoan).where(
            EmployeeLoan.tenant_id == ctx.tenant_id,
            EmployeeLoan.employee_id == s.employee_id,
            EmployeeLoan.recover_in_full_period_id == s.payout_period_id,
        )
    ):
        loan.recover_in_full_period_id = None


def reopen(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementReject) -> SettlementDetail:
    """Take an approved settlement back to calculation (before payroll applies it)."""
    common.need(ctx, P.SETTLEMENT_APPROVE)
    s = _load(db, ctx, sid, lock=True)
    if s.status != "approved":
        raise ConflictError(
            "Only an approved settlement not yet in an approved payroll run can be reopened", code="settlement_state"
        )
    _unschedule(db, ctx, s, data.reason)
    s.status, s.reopen_count = "calculated", s.reopen_count + 1
    s.hr_reviewed_by = s.hr_reviewed_at = s.finance_approved_by = s.finance_approved_at = None
    s.approved_by = s.approved_at = None
    _event(db, ctx, s, "reopened", data.reason)
    db.commit()
    return _detail(db, ctx, s)


def cancel(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementReject) -> SettlementDetail:
    common.need(ctx, P.SETTLEMENT_MANAGE)
    s = _load(db, ctx, sid, lock=True)
    if s.status not in ("draft", *IN_REVIEW):
        raise ConflictError("Reopen an approved settlement before cancelling it", code="settlement_state")
    _unschedule(db, ctx, s, data.reason)
    for g in db.scalars(
        select(GratuityCalculation).where(
            GratuityCalculation.settlement_id == s.id, GratuityCalculation.status != "approved"
        )
    ):
        g.status = "superseded"
    s.status, s.cancelled_at, s.cancel_reason = "cancelled", _now(), data.reason
    _event(db, ctx, s, "cancelled", data.reason)
    db.commit()
    return _detail(db, ctx, s)


def close(db: Session, ctx: AuthContext, sid: uuid.UUID, data: SettlementAction) -> SettlementDetail:
    """Close a paid settlement. Later corrections are ordinary payroll adjustments with a reason."""
    common.need(ctx, P.SETTLEMENT_MANAGE)
    s = _load(db, ctx, sid, lock=True)
    if s.status != "paid":
        raise ConflictError("Only a paid settlement can be closed", code="settlement_state")
    s.status, s.closed_by, s.closed_at = "closed", ctx.user_id, _now()
    _event(db, ctx, s, "closed", data.comment)
    db.commit()
    return _detail(db, ctx, s)


# ── statement ─────────────────────────────────────────────────────────────────


def statement_pdf(db: Session, ctx: AuthContext, sid: uuid.UUID) -> tuple[bytes, str]:
    from fpdf import FPDF  # noqa: PLC0415
    from fpdf.fonts import FontFace  # noqa: PLC0415

    d = get(db, ctx, sid)

    def lat(v: object) -> str:
        return str(v).encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, lat(f"Full & Final settlement {d.number}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    for line in (
        f"Employee: {d.employee.name} ({d.employee.code})",
        f"Last working day: {d.last_working_day.isoformat()}   Exit reason: {d.exit_reason or '-'}",
        f"Status: {d.status.replace('_', ' ')}   Payout period: {(d.payout_period or {}).get('name', '-')}",
    ):
        pdf.cell(0, 5, lat(line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 8)
    with pdf.table(
        headings_style=FontFace(emphasis="BOLD", fill_color=(255, 241, 230)), line_height=4, col_widths=(14, 40, 16, 50)
    ) as table:
        table.row(["Type", "Item", "Amount", "Basis"])
        for i in d.items:
            table.row(
                [
                    lat(i.category),
                    lat(i.label),
                    lat(i.amount if i.category != "info" else "-"),
                    lat(f"{i.formula} | {i.policy}")[:200],
                ]
            )
    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(
        0,
        5,
        lat(
            f"Earnings {d.total_earnings}   Deductions {d.total_deductions}   "
            f"Net before statutory deductions {d.net_before_statutory}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    if d.payroll_item:
        pdf.cell(
            0,
            5,
            lat(f"Final net pay from payroll (after PF/ESI/PT/LWF/TDS and recoveries): {d.payroll_item['net']}"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.set_font("Helvetica", "", 7)
    pdf.ln(2)
    pdf.multi_cell(
        0,
        4,
        lat(
            "Statutory deductions and the final salary are calculated by the payout payroll run "
            "using approved rules. Gratuity and leave-encashment tax exemptions are shown only as "
            "entered by an approver. This statement is not a statutory form."
        ),
    )
    if d.messages:
        pdf.ln(1)
        for m in d.messages:
            pdf.multi_cell(0, 4, lat(f"[{m['level']}] {m['message']}"))
    _event(db, ctx, _load(db, ctx, sid), "statement_downloaded")
    db.commit()
    return bytes(pdf.output()), f"settlement-{d.number}.pdf"
