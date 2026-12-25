"""Gratuity and leave encashment (Phase 3).

Gratuity is calculated only from an approved ``gratuity`` statutory rule version (four-eyes, with
its sources and unconfirmed points). Without one the calculation is recorded as
``unavailable`` with the reason: no built-in rate is ever used. Income-tax exemption of gratuity
or leave encashment is not computed: an approver may enter an exempt amount with the reason and
legal basis; otherwise the whole amount is treated as taxable and flagged.

Leave encashment follows an approved company policy for the leave type (who may encash, how many
days, the salary basis and divisor). An encashment debits the leave ledger exactly once (an
``encashment`` transaction keyed by the encashment) and is paid through payroll as a tagged
adjustment. Exit encashments are part of the Full & Final settlement and are approved with it.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    GratuityCalculation,
    LeaveBalanceTransaction,
    LeaveEncashment,
    LeaveEncashmentPolicy,
    LeaveType,
    OffboardingRecord,
)
from app.models.employee import EmploymentType
from app.schemas.settlement import (
    EncashmentApprove,
    EncashmentPolicyWrite,
    EncashmentRequest,
    GratuityApprove,
    GratuityRequest,
    PolicyDecision,
)
from app.services import audit_service, leave_service, notification_service
from app.services import settlement_common as common
from app.settlement import fnf
from app.statutory.rules import GratuityParams

P = Perm
ZERO = Decimal("0")


def _now() -> datetime:
    return datetime.now(UTC)


# ── gratuity ──────────────────────────────────────────────────────────────────


def gratuity_out(g: GratuityCalculation) -> dict[str, Any]:
    return {
        "id": g.id,
        "employee_id": g.employee_id,
        "settlement_id": g.settlement_id,
        "rule_set_id": g.rule_set_id,
        "status": g.status,
        "service_start": g.service_start,
        "service_end": g.service_end,
        "service": {"years": g.service_years, "months": g.service_months, "days": g.service_days},
        "eligible_years": g.eligible_years,
        "eligible": g.eligible,
        "wage_base": g.wage_base,
        "formula": g.formula,
        "calculated_amount": g.calculated_amount,
        "ceiling": g.ceiling,
        "final_amount": g.final_amount,
        "exempt_amount": g.exempt_amount,
        "taxable_amount": g.final_amount - (g.exempt_amount or ZERO),
        "explanation": g.explanation,
        "calculated_by": g.calculated_by,
        "approved_by": g.approved_by,
        "approved_at": g.approved_at,
        "created_at": g.created_at,
    }


def compute_gratuity(
    db: Session,
    ctx: AuthContext,
    emp: Employee,
    *,
    last_day: date,
    exit_reason: str | None,
    disablement: bool,
    settlement_id: uuid.UUID | None = None,
) -> GratuityCalculation:
    """Record a gratuity calculation (superseding earlier unapproved ones for the same settlement)."""
    from app.services.statutory_rules_service import approved_versions  # noqa: PLC0415

    prev = select(GratuityCalculation).where(
        GratuityCalculation.tenant_id == ctx.tenant_id,
        GratuityCalculation.employee_id == emp.id,
        GratuityCalculation.status.in_(("calculated", "unavailable")),
    )
    if settlement_id:
        prev = prev.where(GratuityCalculation.settlement_id == settlement_id)
    for old in db.scalars(prev):
        old.status = "superseded"
    rules = [r for r in approved_versions(db, ctx.tenant_id, "gratuity", last_day, last_day) if r.jurisdiction == "IN"]
    g = GratuityCalculation(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        settlement_id=settlement_id,
        service_start=emp.date_of_joining,
        service_end=last_day,
        calculated_by=ctx.user_id,
    )
    if not rules:
        y, m, d = fnf.service_period(emp.date_of_joining, last_day)
        g.status, g.service_years, g.service_months, g.service_days = "unavailable", y, m, d
        g.explanation = [
            "No approved gratuity rule covers the last working day. Import the gratuity template, have it verified "
            "against the current law and approved by a second person (Statutory rules), then recalculate.",
        ]
    else:
        rule = rules[-1]
        params = GratuityParams.model_validate(rule.params)
        contract = common.contract_on(db, ctx.tenant_id, emp.id, last_day)
        wage = contract.wage(list(params.wage_bases))
        r = fnf.gratuity(
            params,
            start=emp.date_of_joining,
            end=last_day,
            exit_reason=exit_reason,
            disablement=disablement,
            fixed_term=emp.employment_type == EmploymentType.CONTRACT,
            monthly_wage=wage,
        )
        g.status, g.rule_set_id = "calculated", rule.id
        g.service_years, g.service_months, g.service_days = r.years, r.months, r.days
        g.eligible_years, g.eligible, g.wage_base = int(r.eligible_years), r.eligible, r.wage
        g.formula, g.calculated_amount, g.ceiling, g.final_amount = r.formula, r.calculated, r.ceiling, r.amount
        notes = [f"Rule: {rule.name} (effective {rule.effective_from.isoformat()})", *r.explanation]
        if wage <= 0:
            notes.append(f"No salary component carries the wage tags {', '.join(params.wage_bases)}: wage is 0")
        if rule.unconfirmed:
            notes.append(f"The approved rule lists {len(rule.unconfirmed)} unconfirmed point(s): review them")
        notes.append(
            "Income-tax exemption is not calculated; the whole amount is taxable unless an approver "
            "records an exempt amount with its legal basis."
        )
        g.explanation = notes
    db.add(g)
    db.flush()
    return g


def calculate_gratuity(db: Session, ctx: AuthContext, data: GratuityRequest) -> dict[str, Any]:
    """A stand-alone estimate (e.g. before an exit is recorded)."""
    common.need(ctx, P.SETTLEMENT_MANAGE)
    emp = common.employee(db, ctx.tenant_id, data.employee_id)
    rec = db.scalar(
        select(OffboardingRecord)
        .where(OffboardingRecord.tenant_id == ctx.tenant_id, OffboardingRecord.employee_id == emp.id)
        .order_by(OffboardingRecord.created_at.desc())
        .limit(1)
    )
    last = data.last_working_day or (rec.exit_date if rec else None) or common.company_today(db, ctx.tenant_id)
    g = compute_gratuity(
        db,
        ctx,
        emp,
        last_day=last,
        exit_reason=data.exit_reason or (rec.reason_category if rec else None),
        disablement=bool(rec and rec.disablement),
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="gratuity.calculated",
        resource_type="gratuity_calculation",
        resource_id=g.id,
        metadata={"employee_id": str(emp.id), "status": g.status},
    )
    db.commit()
    return gratuity_out(g)


def list_gratuity(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> list[dict[str, Any]]:
    common.need(ctx, P.SETTLEMENT_READ, P.SETTLEMENT_MANAGE)
    rows = db.scalars(
        select(GratuityCalculation)
        .where(GratuityCalculation.tenant_id == ctx.tenant_id, GratuityCalculation.employee_id == employee_id)
        .order_by(GratuityCalculation.created_at.desc())
        .limit(50)
    )
    return [gratuity_out(g) for g in rows]


def approve_gratuity(db: Session, ctx: AuthContext, calc_id: uuid.UUID, data: GratuityApprove) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_APPROVE)
    g = db.scalar(
        select(GratuityCalculation)
        .where(GratuityCalculation.tenant_id == ctx.tenant_id, GratuityCalculation.id == calc_id)
        .with_for_update()
    )
    if g is None:
        raise NotFoundError("Gratuity calculation not found")
    if g.status != "calculated":
        raise ConflictError("Only a current calculation from an approved rule can be approved", code="gratuity_state")
    if g.calculated_by == ctx.user_id:
        raise PermissionDeniedError("The person who calculated gratuity cannot approve it")
    if data.exempt_amount is not None and data.exempt_amount > g.final_amount:
        raise ValidationFailedError("The exempt amount cannot exceed the gratuity")
    g.status, g.approved_by, g.approved_at = "approved", ctx.user_id, _now()
    g.exempt_amount = data.exempt_amount
    if data.exempt_amount:
        g.explanation = [
            *g.explanation,
            f"Exempt amount {data.exempt_amount} entered by the approver: {data.exemption_reason}",
        ]
    audit_service.record(
        db,
        ctx=ctx,
        action="gratuity.approved",
        resource_type="gratuity_calculation",
        resource_id=g.id,
        metadata={"exempt": str(data.exempt_amount or 0)},
    )
    db.commit()
    return gratuity_out(g)


# ── encashment policies ───────────────────────────────────────────────────────


def _epolicy_out(p: LeaveEncashmentPolicy) -> dict[str, Any]:
    return {
        "id": p.id,
        "leave_type_id": p.leave_type_id,
        "effective_from": p.effective_from,
        "on_exit": p.on_exit,
        "annual": p.annual,
        "max_days_exit": p.max_days_exit,
        "max_days_annual": p.max_days_annual,
        "min_balance_after_annual": p.min_balance_after_annual,
        "wage_bases": p.wage_bases,
        "divisor_kind": p.divisor_kind,
        "divisor": p.divisor,
        "notes": p.notes,
        "status": p.status,
        "created_by": p.created_by,
        "approved_by": p.approved_by,
        "approved_at": p.approved_at,
        "decision_note": p.decision_note,
        "version": p.version,
    }


def list_policies(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE, P.LEAVE_ENCASH_APPROVE, P.SETTLEMENT_READ)
    rows = db.scalars(
        select(LeaveEncashmentPolicy)
        .where(LeaveEncashmentPolicy.tenant_id == ctx.tenant_id)
        .order_by(LeaveEncashmentPolicy.effective_from.desc())
    )
    return [_epolicy_out(p) for p in rows]


def _epolicy(db: Session, ctx: AuthContext, policy_id: uuid.UUID) -> LeaveEncashmentPolicy:
    p = db.scalar(
        select(LeaveEncashmentPolicy)
        .where(LeaveEncashmentPolicy.tenant_id == ctx.tenant_id, LeaveEncashmentPolicy.id == policy_id)
        .with_for_update()
    )
    if p is None:
        raise NotFoundError("Encashment policy not found")
    return p


def _leave_type(db: Session, tenant_id: uuid.UUID, type_id: uuid.UUID) -> LeaveType:
    t = db.scalar(select(LeaveType).where(LeaveType.tenant_id == tenant_id, LeaveType.id == type_id))
    if t is None:
        raise NotFoundError("Leave type not found")
    return t


def create_policy(db: Session, ctx: AuthContext, data: EncashmentPolicyWrite) -> dict[str, Any]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE)
    _leave_type(db, ctx.tenant_id, data.leave_type_id)
    p = LeaveEncashmentPolicy(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data.model_dump())
    db.add(p)
    db.flush()
    audit_service.record(
        db, ctx=ctx, action="leave_encashment_policy.created", resource_type="leave_encashment_policy", resource_id=p.id
    )
    db.commit()
    return _epolicy_out(p)


def submit_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID) -> dict[str, Any]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE)
    p = _epolicy(db, ctx, policy_id)
    if p.status not in ("draft", "rejected"):
        raise ConflictError("Only a draft can be submitted", code="policy_state")
    p.status = "awaiting_approval"
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=common.permission_holders(db, ctx.tenant_id, P.LEAVE_ENCASH_APPROVE),
        type="leave_encashment_policy.submitted",
        title="A leave encashment policy needs approval",
        resource_type="leave_encashment_policy",
        resource_id=p.id,
        link="/leave/encashment",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _epolicy_out(p)


def decide_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID, data: PolicyDecision) -> dict[str, Any]:
    common.need(ctx, P.LEAVE_ENCASH_APPROVE)
    p = _epolicy(db, ctx, policy_id)
    if p.status != "awaiting_approval":
        raise ConflictError("This policy is not awaiting approval", code="policy_state")
    if p.created_by == ctx.user_id:
        raise PermissionDeniedError("The author of a policy cannot approve it")
    if data.approve:
        for old in db.scalars(
            select(LeaveEncashmentPolicy).where(
                LeaveEncashmentPolicy.tenant_id == ctx.tenant_id,
                LeaveEncashmentPolicy.leave_type_id == p.leave_type_id,
                LeaveEncashmentPolicy.status == "approved",
                LeaveEncashmentPolicy.effective_from == p.effective_from,
            )
        ):
            old.status = "retired"
        p.status, p.approved_by, p.approved_at = "approved", ctx.user_id, _now()
    else:
        if not data.note:
            raise ValidationFailedError("Give a reason for the rejection")
        p.status = "rejected"
    p.decision_note = data.note
    audit_service.record(
        db,
        ctx=ctx,
        action=f"leave_encashment_policy.{p.status}",
        resource_type="leave_encashment_policy",
        resource_id=p.id,
    )
    db.commit()
    return _epolicy_out(p)


def policy_on(db: Session, tenant_id: uuid.UUID, leave_type_id: uuid.UUID, day: date) -> LeaveEncashmentPolicy | None:
    return db.scalar(
        select(LeaveEncashmentPolicy)
        .where(
            LeaveEncashmentPolicy.tenant_id == tenant_id,
            LeaveEncashmentPolicy.leave_type_id == leave_type_id,
            LeaveEncashmentPolicy.status == "approved",
            LeaveEncashmentPolicy.effective_from <= day,
        )
        .order_by(LeaveEncashmentPolicy.effective_from.desc())
        .limit(1)
    )


def exit_policies(db: Session, tenant_id: uuid.UUID, day: date) -> list[LeaveEncashmentPolicy]:
    """The approved policy in force on ``day`` for each leave type that allows encashment on exit."""
    out: dict[uuid.UUID, LeaveEncashmentPolicy] = {}
    for p in db.scalars(
        select(LeaveEncashmentPolicy)
        .where(
            LeaveEncashmentPolicy.tenant_id == tenant_id,
            LeaveEncashmentPolicy.status == "approved",
            LeaveEncashmentPolicy.effective_from <= day,
        )
        .order_by(LeaveEncashmentPolicy.effective_from)
    ):
        out[p.leave_type_id] = p
    return [p for p in out.values() if p.on_exit]


# ── encashments ───────────────────────────────────────────────────────────────


def encashment_out(e: LeaveEncashment) -> dict[str, Any]:
    return {
        "id": e.id,
        "employee_id": e.employee_id,
        "leave_type_id": e.leave_type_id,
        "policy_id": e.policy_id,
        "mode": e.mode,
        "year": e.year,
        "as_of": e.as_of,
        "balance_days": e.balance_days,
        "encash_days": e.encash_days,
        "wage_basis": e.wage_basis,
        "divisor": e.divisor,
        "per_day_rate": e.per_day_rate,
        "gross": e.gross,
        "exempt_amount": e.exempt_amount,
        "exemption_reason": e.exemption_reason,
        "explanation": e.explanation,
        "status": e.status,
        "settlement_id": e.settlement_id,
        "period_id": e.period_id,
        "adjustment_id": e.adjustment_id,
        "calculated_by": e.calculated_by,
        "approved_by": e.approved_by,
        "approved_at": e.approved_at,
        "version": e.version,
    }


def compute(
    db: Session,
    ctx: AuthContext,
    emp: Employee,
    policy: LeaveEncashmentPolicy,
    *,
    mode: str,
    as_of: date,
    days: Decimal | None = None,
    settlement_id: uuid.UUID | None = None,
) -> LeaveEncashment | None:
    """Calculate an encashment from the ledger balance on ``as_of`` (None if nothing to encash)."""
    balance = leave_service.balance(db, emp.id, policy.leave_type_id, as_of=as_of)
    pending = leave_service.pending_days(db, emp.id, policy.leave_type_id)
    keep = policy.min_balance_after_annual if mode == "annual" else ZERO
    limit = policy.max_days_exit if mode == "exit" else policy.max_days_annual
    if days is not None:
        limit = min(days, limit) if limit is not None else days
    contract = common.contract_on(db, ctx.tenant_id, emp.id, as_of)
    wage = contract.wage(list(policy.wage_bases))
    if wage <= 0:
        raise ConflictError(
            f"No salary component on {as_of.isoformat()} carries the encashment wage tags "
            f"({', '.join(policy.wage_bases)})",
            code="no_wage_basis",
        )
    r = fnf.encashment(
        balance=balance,
        max_days=limit,
        keep_days=keep,
        wage=wage,
        divisor_kind=policy.divisor_kind,
        divisor=policy.divisor,
        on=as_of,
    )
    if r.days <= 0:
        return None
    notes = [
        f"Policy effective {policy.effective_from.isoformat()} ({'exit' if mode == 'exit' else 'annual'})",
        *r.explanation,
    ]
    if pending:
        notes.append(f"{pending} day(s) of this leave are requested and pending: decide them before approving")
    notes.append(
        "Income-tax exemption is not calculated: the whole amount is taxable unless an approver records an "
        "exempt amount with its legal basis."
    )
    e = LeaveEncashment(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        leave_type_id=policy.leave_type_id,
        policy_id=policy.id,
        mode=mode,
        year=as_of.year if mode == "annual" else None,
        as_of=as_of,
        balance_days=balance,
        encash_days=r.days,
        wage_basis=wage,
        divisor=r.divisor,
        per_day_rate=r.rate,
        gross=r.gross,
        explanation=notes,
        settlement_id=settlement_id,
        calculated_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(e)
            db.flush()
    except IntegrityError:
        raise ConflictError(
            "This leave balance already has a live encashment" + (" this year" if mode == "annual" else ""),
            code="already_encashed",
        ) from None
    return e


def request(db: Session, ctx: AuthContext, data: EncashmentRequest) -> dict[str, Any]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE)
    emp = common.employee(db, ctx.tenant_id, data.employee_id)
    _leave_type(db, ctx.tenant_id, data.leave_type_id)
    as_of = data.as_of or common.company_today(db, ctx.tenant_id)
    if data.mode == "exit":
        raise ValidationFailedError("Exit encashment is calculated with the Full & Final settlement")
    policy = policy_on(db, ctx.tenant_id, data.leave_type_id, as_of)
    if policy is None or not policy.annual:
        raise ConflictError("No approved policy allows annual encashment of this leave type", code="no_policy")
    e = compute(db, ctx, emp, policy, mode="annual", as_of=as_of, days=data.days)
    if e is None:
        raise ConflictError("Nothing to encash: the balance is at or below the minimum to keep", code="nothing")
    audit_service.record(
        db,
        ctx=ctx,
        action="leave_encashment.calculated",
        resource_type="leave_encashment",
        resource_id=e.id,
        metadata={"employee_id": str(emp.id), "days": str(e.encash_days)},
    )
    db.commit()
    return encashment_out(e)


def _encashment(db: Session, ctx: AuthContext, enc_id: uuid.UUID) -> LeaveEncashment:
    e = db.scalar(
        select(LeaveEncashment)
        .where(LeaveEncashment.tenant_id == ctx.tenant_id, LeaveEncashment.id == enc_id)
        .with_for_update()
    )
    if e is None:
        raise NotFoundError("Encashment not found")
    return e


def ledger_key(e: LeaveEncashment, reversal: bool = False) -> str:
    return ("encr-" + e.id.hex[:15]) if reversal else ("enc-" + e.id.hex[:16])


def debit_ledger(db: Session, ctx: AuthContext, e: LeaveEncashment) -> None:
    """Debit the encashed days once (idempotent through the ledger's period-key index)."""
    exists = db.scalar(
        select(LeaveBalanceTransaction.id).where(
            LeaveBalanceTransaction.employee_id == e.employee_id,
            LeaveBalanceTransaction.leave_type_id == e.leave_type_id,
            LeaveBalanceTransaction.kind == "encashment",
            LeaveBalanceTransaction.period_key == ledger_key(e),
        )
    )
    if exists:
        return
    balance = leave_service.balance(db, e.employee_id, e.leave_type_id, as_of=e.as_of)
    if balance < e.encash_days:
        raise ConflictError(
            f"The leave balance is now {balance} day(s), less than the {e.encash_days} to encash. Recalculate.",
            code="balance_changed",
        )
    db.add(
        LeaveBalanceTransaction(
            tenant_id=e.tenant_id,
            employee_id=e.employee_id,
            leave_type_id=e.leave_type_id,
            kind="encashment",
            days=-e.encash_days,
            effective_date=e.as_of,
            period_key=ledger_key(e),
            note=f"Leave encashment ({e.mode})",
            created_by=ctx.user_id,
        )
    )
    db.flush()


def credit_back(db: Session, ctx: AuthContext, e: LeaveEncashment, reason: str) -> None:
    """Restore the debited days when an encashment is reversed before payment."""
    debited = db.scalar(
        select(LeaveBalanceTransaction.id).where(
            LeaveBalanceTransaction.employee_id == e.employee_id,
            LeaveBalanceTransaction.leave_type_id == e.leave_type_id,
            LeaveBalanceTransaction.kind == "encashment",
            LeaveBalanceTransaction.period_key == ledger_key(e),
        )
    )
    if not debited:
        return
    db.add(
        LeaveBalanceTransaction(
            tenant_id=e.tenant_id,
            employee_id=e.employee_id,
            leave_type_id=e.leave_type_id,
            kind="encashment",
            days=e.encash_days,
            effective_date=e.as_of,
            period_key=ledger_key(e, reversal=True),
            note=f"Encashment reversed: {reason}"[:500],
            created_by=ctx.user_id,
        )
    )
    db.flush()


def approve(db: Session, ctx: AuthContext, enc_id: uuid.UUID, data: EncashmentApprove) -> dict[str, Any]:
    """Approve an annual encashment and schedule it in an open payroll period."""
    common.need(ctx, P.LEAVE_ENCASH_APPROVE)
    e = _encashment(db, ctx, enc_id)
    if e.mode != "annual":
        raise ConflictError("Exit encashments are approved with the Full & Final settlement", code="exit_encashment")
    if e.status != "calculated":
        raise ConflictError("This encashment is not awaiting approval", code="encashment_state")
    if e.calculated_by == ctx.user_id:
        raise PermissionDeniedError("The person who calculated the encashment cannot approve it")
    if data.period_id is None:
        raise ValidationFailedError("Choose the payroll period that pays the encashment")
    if data.exempt_amount is not None and data.exempt_amount > e.gross:
        raise ValidationFailedError("The exempt amount cannot exceed the encashment")
    period = common.open_period(db, ctx.tenant_id, data.period_id)
    debit_ledger(db, ctx, e)
    e.exempt_amount, e.exemption_reason = data.exempt_amount, data.exemption_reason
    adj = schedule(db, ctx, e, period.id)
    e.status, e.approved_by, e.approved_at, e.period_id, e.adjustment_id = (
        "scheduled",
        ctx.user_id,
        _now(),
        period.id,
        adj.id,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="leave_encashment.approved",
        resource_type="leave_encashment",
        resource_id=e.id,
        metadata={"period": period.name, "gross": str(e.gross)},
    )
    db.commit()
    return encashment_out(e)


def schedule(db: Session, ctx: AuthContext, e: LeaveEncashment, period_id: uuid.UUID):  # noqa: ANN201
    """The payroll adjustment that pays the encashment. Taxable unless an exemption was entered;
    no PF/ESI wage tags (whether encashment is wages for them is a compliance question)."""
    exempt = e.exempt_amount or ZERO
    return common.add_adjustment(
        db,
        tenant_id=e.tenant_id,
        employee_id=e.employee_id,
        period_id=period_id,
        kind="earning",
        source="leave_encashment",
        source_id=e.id,
        source_key=f"leave_encashment:{e.id}",
        label=f"Leave encashment ({e.encash_days} days)",
        amount=e.gross,
        reason=f"{e.mode} encashment as of {e.as_of.isoformat()}" + (f"; exempt {exempt}" if exempt else ""),
        statutory_bases=[],
        taxable=exempt < e.gross,
        created_by=ctx.user_id,
    )


def reverse(db: Session, ctx: AuthContext, enc_id: uuid.UUID, reason: str) -> dict[str, Any]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE)
    e = _encashment(db, ctx, enc_id)
    if e.mode == "exit":
        raise ConflictError("Reopen the Full & Final settlement to change an exit encashment", code="exit_encashment")
    if e.status == "calculated":
        e.status = "cancelled"
    elif e.status == "scheduled":
        common.cancel_source_adjustments(db, ctx.tenant_id, "leave_encashment", e.id)
        credit_back(db, ctx, e, reason)
        e.status = "reversed"
    else:
        raise ConflictError("A paid encashment cannot be reversed here", code="encashment_state")
    e.reversed_at, e.reversal_reason = _now(), reason
    audit_service.record(
        db,
        ctx=ctx,
        action=f"leave_encashment.{e.status}",
        resource_type="leave_encashment",
        resource_id=e.id,
        metadata={"reason": reason},
    )
    db.commit()
    return encashment_out(e)


def list_encashments(
    db: Session, ctx: AuthContext, *, employee_id: uuid.UUID | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    common.need(ctx, P.LEAVE_ENCASH_MANAGE, P.LEAVE_ENCASH_APPROVE, P.SETTLEMENT_READ)
    stmt = select(LeaveEncashment).where(LeaveEncashment.tenant_id == ctx.tenant_id)
    if employee_id:
        stmt = stmt.where(LeaveEncashment.employee_id == employee_id)
    if status:
        stmt = stmt.where(LeaveEncashment.status == status)
    return [encashment_out(e) for e in db.scalars(stmt.order_by(LeaveEncashment.created_at.desc()).limit(500))]
