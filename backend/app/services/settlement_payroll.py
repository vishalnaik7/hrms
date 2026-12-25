"""Phase 3 inside the existing payroll run (no second payroll engine).

Calculation (``process_run``), per chunk of employees:
1. ``load_chunk`` reads the disbursed loans/advances with installments due by the period (or the
   whole balance when a Full & Final settlement asked for it) and the exit dates.
2. After the engine and the Phase 2 statutory step, ``apply`` adds one deduction line per loan,
   limited so that net pay stays at or above the loan type's protected minimum; the shortfall
   policy (partial / defer / manual review) decides what happens when it does not fit. Unrecovered
   amounts stay due and are recovered by a later payroll: nothing is discarded.

Nothing is written to the loan ledger at calculation time. ``on_run_approved`` records each
recovery in the same transaction that approves and locks the run, once per (loan, run) — a
retried, recalculated or re-approved run can never deduct twice. ``on_payment`` moves arrears,
settlements and encashments paid through the run to *paid* (or a settlement to *payment failed*).

Employees who left before the period are included when something is due to or from them in it
(a settlement, arrears or encashment adjustment, or a full loan recovery).
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError
from app.models import (
    EmployeeLoan,
    FnfSettlement,
    LeaveEncashment,
    LoanInstallment,
    LoanTransaction,
    OffboardingRecord,
    PayrollAdjustment,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    SalaryArrear,
)
from app.services import approval_service, audit_service, notification_service
from app.services.payroll_engine import PayResult
from app.settlement import loans as engine

ZERO = Decimal("0")
ACTIVE_INSTALLMENT = ("due", "partially_recovered", "deferred")
LOANS_FINGERPRINT = """
    SELECT count(*), coalesce(sum(hashtextextended(i.id::text || i.status || i.recovered_principal::text
        || i.recovered_interest::text || i.due_month::text || l.status || l.version::text
        || coalesce(l.recover_in_full_period_id::text, ''), 0)::numeric), 0)
    FROM employee_loan_installments i JOIN employee_loans l ON l.id = i.loan_id
    WHERE i.tenant_id = :t AND l.status IN ('disbursed', 'closed')"""


@dataclass
class LoanDue:
    loan_id: uuid.UUID
    number: str
    kind: str
    label: str
    dues: list[engine.Due]
    min_net_percent: Decimal
    policy: str
    full: bool

    @property
    def total(self) -> Decimal:
        return sum((d.total for d in self.dues), ZERO)


@dataclass
class Chunk:
    loans: dict[uuid.UUID, list[LoanDue]] = field(default_factory=dict)
    exit_dates: dict[uuid.UUID, date] = field(default_factory=dict)


def extra_employee_ids(db: Session, tenant_id: uuid.UUID, period: PayrollPeriod) -> set[uuid.UUID]:
    """Employees outside the normal population who must be in this period's run."""
    pending = select(PayrollAdjustment.employee_id).where(
        PayrollAdjustment.tenant_id == tenant_id,
        PayrollAdjustment.period_id == period.id,
        PayrollAdjustment.status == "pending",
    )
    full = select(EmployeeLoan.employee_id).where(
        EmployeeLoan.tenant_id == tenant_id,
        EmployeeLoan.recover_in_full_period_id == period.id,
        EmployeeLoan.status == "disbursed",
    )
    return set(db.scalars(pending)) | set(db.scalars(full))


def load_chunk(db: Session, tenant_id: uuid.UUID, period: PayrollPeriod, emp_ids: list[uuid.UUID]) -> Chunk:
    out = Chunk()
    month = engine.month_start(period.start_date)
    loans = db.scalars(
        select(EmployeeLoan).where(
            EmployeeLoan.tenant_id == tenant_id,
            EmployeeLoan.employee_id.in_(emp_ids),
            EmployeeLoan.status == "disbursed",
        )
    ).all()
    if loans:
        insts: dict[uuid.UUID, list[LoanInstallment]] = defaultdict(list)
        for i in db.scalars(
            select(LoanInstallment)
            .where(LoanInstallment.loan_id.in_([x.id for x in loans]), LoanInstallment.status.in_(ACTIVE_INSTALLMENT))
            .order_by(LoanInstallment.due_month, LoanInstallment.seq)
        ):
            insts[i.loan_id].append(i)
        for loan in sorted(loans, key=lambda x: (x.kind != "advance", x.number)):
            full = loan.recover_in_full_period_id == period.id
            dues = []
            for i in insts.get(loan.id, []):
                if i.due_month <= month:
                    dues.append(
                        engine.Due(
                            str(i.id),
                            i.due_month,
                            i.interest - i.recovered_interest,
                            i.principal - i.recovered_principal,
                        )
                    )
                elif full:  # future interest is not charged on a final recovery
                    dues.append(engine.Due(str(i.id), i.due_month, ZERO, i.principal - i.recovered_principal))
            dues = [d for d in dues if d.total > 0]
            if not dues:
                continue
            terms = loan.terms or {}
            out.loans.setdefault(loan.employee_id, []).append(
                LoanDue(
                    loan.id,
                    loan.number,
                    loan.kind,
                    f"{'Salary advance' if loan.kind == 'advance' else 'Loan'} recovery {loan.number}",
                    dues,
                    Decimal(terms.get("min_net_pay_percent") or "0"),
                    terms.get("shortfall_policy") or "defer",
                    full,
                )
            )
    for emp_id, exit_date in db.execute(
        select(OffboardingRecord.employee_id, OffboardingRecord.exit_date).where(
            OffboardingRecord.tenant_id == tenant_id,
            OffboardingRecord.employee_id.in_(emp_ids),
            OffboardingRecord.status != "cancelled",
            OffboardingRecord.exit_date <= period.end_date,
        )
    ):
        out.exit_dates[emp_id] = max(exit_date, out.exit_dates.get(emp_id, exit_date))
    return out


def final_month(chunk: Chunk, emp_id: uuid.UUID, period: PayrollPeriod) -> bool:
    """Whether employment ends in or before this period (TDS is then settled in full)."""
    exit_date = chunk.exit_dates.get(emp_id)
    return exit_date is not None and exit_date <= period.end_date


def apply(chunk: Chunk, emp_id: uuid.UUID, result: PayResult, month: date) -> list[dict[str, Any]]:
    """Add loan/advance recovery lines to ``result``. Returns the snapshot of what was due."""
    snapshot: list[dict[str, Any]] = []
    for due in chunk.loans.get(emp_id, []):
        floor = (result.gross * due.min_net_percent / 100).quantize(Decimal("0.01"))
        available = result.net - floor
        rec = engine.recovery(due.total, due.dues, available, due.policy, full_balance=due.full)
        snapshot.append(
            {
                "loan_id": str(due.loan_id),
                "due": str(due.total),
                "full": due.full,
                "available": str(max(available, ZERO)),
                "recovered": str(rec.amount),
            }
        )
        if rec.amount > 0:
            result.lines.append(
                {
                    "code": ("ADV-" if due.kind == "advance" else "LOAN-") + due.number.split("-")[-1],
                    "name": due.label,
                    "kind": "deduction",
                    "amount": str(rec.amount),
                    "basis": (
                        "Outstanding balance (final settlement)"
                        if due.full
                        else f"Installment(s) due up to {month.strftime('%b %Y')}"
                    ),
                    "loan_id": str(due.loan_id),
                    "allocation": rec.allocation,
                }
            )
            result.deductions += rec.amount
            result.net -= rec.amount
        if rec.shortfall > 0:
            if due.full:
                level, code = "warning", "loan_balance_after_settlement"
                text = (
                    f"{due.label}: {rec.shortfall} cannot be recovered from this final pay and stays outstanding; "
                    "arrange a direct repayment"
                )
            elif rec.outcome == "review":
                level, code = "warning", "loan_recovery_review"
                text = (
                    f"{due.label}: net pay cannot cover {due.total} while keeping the protected minimum; "
                    "the policy asks for finance review (nothing deducted)"
                )
            else:
                level, code = "info", "loan_recovery_deferred" if rec.outcome == "deferred" else "loan_recovery_partial"
                text = (
                    f"{due.label}: {rec.shortfall} of {due.total} is carried to the next payroll "
                    f"({'deferred' if rec.outcome == 'deferred' else 'partly recovered'} by policy)"
                )
            result.messages.append({"level": level, "code": code, "message": text})
    if snapshot:
        levels = {m["level"] for m in result.messages}
        result.status = "error" if "error" in levels else ("warning" if "warning" in levels else "ok")
        if result.net < 0 and not any(m["code"] == "negative_net" for m in result.messages):
            result.messages.append({"level": "error", "code": "negative_net", "message": "Deductions exceed earnings"})
            result.status = "error"
    return snapshot


# --- Approval and payment hooks ---------------------------------------------------------


def on_run_approved(db: Session, ctx: AuthContext, run: PayrollRun, period: PayrollPeriod, items: Any) -> None:
    from app.services import loan_service  # noqa: PLC0415

    notify: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    for item in items:
        for line in item.lines:
            if not line.get("loan_id"):
                continue
            loan = db.get(EmployeeLoan, uuid.UUID(line["loan_id"]), with_for_update=True)
            if loan is None or loan.status != "disbursed":
                raise ConflictError(
                    "A loan recovered by this run changed after calculation. Recalculate the run.",
                    code="inputs_changed",
                )
            allocation = line.get("allocation") or []
            principal, interest = engine.split(allocation)
            full = loan.recover_in_full_period_id == period.id
            txn = LoanTransaction(
                tenant_id=run.tenant_id,
                loan_id=loan.id,
                employee_id=loan.employee_id,
                kind="settlement_recovery" if full else "payroll_recovery",
                amount=Decimal(line["amount"]),
                principal=principal,
                interest=interest,
                effective_date=period.end_date,
                run_id=run.id,
                run_item_id=item.id,
                reference=f"Payroll {period.name}",
                allocation=allocation,
                idempotency_key=f"run:{run.id}:{loan.id}",
                created_by=ctx.user_id,
            )
            try:
                with db.begin_nested():
                    db.add(txn)
                    db.flush()
            except IntegrityError:
                continue  # already recorded for this run
            loan_service.apply_allocation(db, allocation)
            loan_service.recompute(db, loan)
            if loan.principal_outstanding == 0 and loan.interest_outstanding == 0:
                loan_service._close_if_repaid(db, loan, "settlement" if full else "repaid")  # noqa: SLF001
            elif full:
                loan.recover_in_full_period_id = None  # the remainder needs a direct repayment
            approval_service.record(
                db,
                ctx,
                tenant_id=run.tenant_id,
                subject_type="employee_loan",
                subject_id=loan.id,
                action=txn.kind,
                data={"amount": line["amount"], "run_id": str(run.id), "period": period.name},
            )
            notify[loan.employee_id] += Decimal(line["amount"])
    for emp_id, amount in notify.items():
        notification_service.notify(
            db,
            tenant_id=run.tenant_id,
            user_ids=[approval_service.user_for_employee(db, run.tenant_id, emp_id)],
            type="loan.recovered",
            title=f"Loan/advance recovery of {amount} in {period.name}",
            resource_type="payroll_run",
            resource_id=run.id,
            link="/my-loans",
            dedupe_key=f"loanrec:{run.id}:{emp_id}",
        )
    by_emp = {i.employee_id: i for i in items}
    for s in db.scalars(
        select(FnfSettlement).where(
            FnfSettlement.tenant_id == run.tenant_id,
            FnfSettlement.payout_period_id == period.id,
            FnfSettlement.status == "approved",
        )
    ):
        item = by_emp.get(s.employee_id)
        if item is None:
            continue
        s.status, s.run_id, s.run_item_id, s.final_net_pay = "payment_processing", run.id, item.id, item.net
        approval_service.record(
            db,
            ctx,
            tenant_id=run.tenant_id,
            subject_type="fnf_settlement",
            subject_id=s.id,
            action="included_in_payroll",
            data={"run_id": str(run.id), "net": str(item.net)},
        )
        audit_service.record(
            db,
            ctx=ctx,
            action="settlement.payroll_approved",
            resource_type="fnf_settlement",
            resource_id=s.id,
            metadata={"run_id": str(run.id)},
        )


def on_payment(db: Session, ctx: AuthContext, run: PayrollRun, items: Any, status: str, reference: str | None) -> None:
    item_ids = {i.id for i in items}
    emp_ids = {i.employee_id for i in items}
    for s in db.scalars(
        select(FnfSettlement).where(FnfSettlement.tenant_id == run.tenant_id, FnfSettlement.run_item_id.in_(item_ids))
    ):
        if status == "paid":
            s.status, s.payment_reference, s.paid_at = "paid", reference, _now()
        elif status == "failed":
            s.status = "payment_failed"
        approval_service.record(
            db,
            ctx,
            tenant_id=run.tenant_id,
            subject_type="fnf_settlement",
            subject_id=s.id,
            action=f"payment_{status}",
            data={"reference": reference},
        )
        notification_service.notify(
            db,
            tenant_id=run.tenant_id,
            user_ids=[approval_service.user_for_employee(db, run.tenant_id, s.employee_id)],
            type=f"settlement.payment_{status}",
            title=f"Final settlement {s.number}: payment {status}",
            resource_type="fnf_settlement",
            resource_id=s.id,
            link="/my-settlement",
            exclude_user=ctx.user_id,
        )
    if status != "paid":
        return
    applied = db.scalars(
        select(PayrollAdjustment).where(
            PayrollAdjustment.tenant_id == run.tenant_id,
            PayrollAdjustment.applied_run_id == run.id,
            PayrollAdjustment.employee_id.in_(emp_ids),
            or_(PayrollAdjustment.source == "arrears", PayrollAdjustment.source == "leave_encashment"),
        )
    ).all()
    now = _now()
    for adj in applied:
        if adj.source == "arrears" and adj.source_id:
            a = db.get(SalaryArrear, adj.source_id)
            if a is not None and a.status == "included_in_payroll":
                a.status, a.paid_at = "paid", now
                approval_service.record(
                    db,
                    ctx,
                    tenant_id=run.tenant_id,
                    subject_type="salary_arrear",
                    subject_id=a.id,
                    action="paid",
                    data={"run_id": str(run.id)},
                )
        elif adj.source == "leave_encashment" and adj.source_id:
            e = db.get(LeaveEncashment, adj.source_id)
            if e is not None and e.status == "scheduled":
                e.status = "paid"
                approval_service.record(
                    db,
                    ctx,
                    tenant_id=run.tenant_id,
                    subject_type="leave_encashment",
                    subject_id=e.id,
                    action="paid",
                    data={"run_id": str(run.id)},
                )


def _now() -> Any:
    from datetime import UTC, datetime  # noqa: PLC0415

    return datetime.now(UTC)


def items_of(db: Session, run_id: uuid.UUID, item_ids: list[uuid.UUID] | None) -> list[PayrollRunItem]:
    stmt = select(PayrollRunItem).where(PayrollRunItem.run_id == run_id)
    if item_ids is not None:
        stmt = stmt.where(PayrollRunItem.id.in_(item_ids))
    return list(db.scalars(stmt))
