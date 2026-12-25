"""Phase 3 reports: loan and advance registers, recoveries, arrears, settlements, gratuity and
leave encashment. Each returns (columns, rows) of plain strings for the screen or an export."""

from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.permissions import Perm
from app.models import (
    Employee,
    EmployeeLoan,
    FnfSettlement,
    GratuityCalculation,
    LeaveEncashment,
    LeaveType,
    LoanTransaction,
    LoanType,
    SalaryArrear,
)
from app.services import settlement_common as common

P = Perm
ReportName = Literal[
    "loans",
    "advances",
    "outstanding",
    "recoveries",
    "arrears",
    "pending_settlements",
    "paid_settlements",
    "gratuity",
    "encashments",
]
TITLES: dict[str, str] = {
    "loans": "Loan register",
    "advances": "Salary advance register",
    "outstanding": "Outstanding loan and advance balances",
    "recoveries": "Loan and advance recoveries",
    "arrears": "Salary arrears",
    "pending_settlements": "Pending Full & Final settlements",
    "paid_settlements": "Paid Full & Final settlements",
    "gratuity": "Gratuity calculations",
    "encashments": "Leave encashments",
}
NEEDS: dict[str, tuple[Perm, ...]] = {
    "loans": (P.LOANS_READ_ALL,),
    "advances": (P.ADVANCES_READ_ALL,),
    "outstanding": (P.LOANS_READ_ALL, P.ADVANCES_READ_ALL),
    "recoveries": (P.LOANS_READ_ALL, P.ADVANCES_READ_ALL),
    "arrears": (P.ARREARS_MANAGE, P.ARREARS_APPROVE),
    "pending_settlements": (P.SETTLEMENT_READ,),
    "paid_settlements": (P.SETTLEMENT_READ,),
    "gratuity": (P.SETTLEMENT_READ,),
    "encashments": (P.SETTLEMENT_READ, P.LEAVE_ENCASH_MANAGE, P.LEAVE_ENCASH_APPROVE),
}


def _s(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _kinds(ctx: AuthContext) -> list[str]:
    return [k for k, p in (("loan", P.LOANS_READ_ALL), ("advance", P.ADVANCES_READ_ALL)) if ctx.has(p)]


def rows(db: Session, ctx: AuthContext, report: str, *, overdue_days: int = 30) -> tuple[list[str], list[list[str]]]:
    common.need(ctx, *NEEDS[report])
    t = ctx.tenant_id
    if report in ("loans", "advances", "outstanding"):
        kinds = ["loan"] if report == "loans" else ["advance"] if report == "advances" else _kinds(ctx)
        q1 = (
            select(EmployeeLoan, Employee, LoanType)
            .join(Employee, Employee.id == EmployeeLoan.employee_id)
            .join(LoanType, LoanType.id == EmployeeLoan.loan_type_id)
            .where(EmployeeLoan.tenant_id == t, EmployeeLoan.kind.in_(kinds))
        )
        if report == "outstanding":
            q1 = q1.where(EmployeeLoan.status == "disbursed")
        cols = [
            "Number",
            "Kind",
            "Employee code",
            "Employee",
            "Type",
            "Status",
            "Requested",
            "Approved",
            "Disbursed",
            "Disbursed on",
            "Installments",
            "Rate %",
            "Principal outstanding",
            "Interest outstanding",
        ]
        out = [
            [
                ln.number,
                ln.kind,
                e.employee_code,
                e.full_name,
                ty.name,
                ln.status,
                _s(ln.requested_amount),
                _s(ln.approved_amount),
                _s(ln.disbursed_amount),
                _s(ln.disbursed_on),
                _s(ln.installments),
                _s(ln.annual_interest_rate),
                _s(ln.principal_outstanding),
                _s(ln.interest_outstanding),
            ]
            for ln, e, ty in db.execute(q1.order_by(EmployeeLoan.created_at.desc())).all()
        ]
        return cols, out
    if report == "recoveries":
        q2 = (
            select(LoanTransaction, EmployeeLoan, Employee)
            .join(EmployeeLoan, EmployeeLoan.id == LoanTransaction.loan_id)
            .join(Employee, Employee.id == LoanTransaction.employee_id)
            .where(
                LoanTransaction.tenant_id == t,
                EmployeeLoan.kind.in_(_kinds(ctx)),
                LoanTransaction.kind.in_(
                    ("payroll_recovery", "manual_repayment", "early_closure", "settlement_recovery", "reversal")
                ),
            )
        )
        cols = [
            "Date",
            "Number",
            "Kind",
            "Employee code",
            "Employee",
            "Transaction",
            "Amount",
            "Principal",
            "Interest",
            "Reference",
        ]
        out = [
            [
                _s(x.effective_date),
                ln.number,
                ln.kind,
                e.employee_code,
                e.full_name,
                x.kind,
                _s(x.amount),
                _s(x.principal),
                _s(x.interest),
                x.reference or "",
            ]
            for x, ln, e in db.execute(q2.order_by(LoanTransaction.effective_date.desc())).all()
        ]
        return cols, out
    if report == "arrears":
        q3 = (
            select(SalaryArrear, Employee)
            .join(Employee, Employee.id == SalaryArrear.employee_id)
            .where(SalaryArrear.tenant_id == t)
        )
        cols = [
            "Number",
            "Employee code",
            "Employee",
            "Reason",
            "From",
            "Until",
            "Status",
            "Earnings",
            "Deductions",
            "Net",
            "Approved at",
        ]
        out = [
            [
                a.number,
                e.employee_code,
                e.full_name,
                a.reason_type,
                _s(a.effective_from),
                _s(a.effective_until),
                a.status,
                _s(a.total_earnings),
                _s(a.total_deductions),
                _s(a.net),
                _s(a.approved_at),
            ]
            for a, e in db.execute(q3.order_by(SalaryArrear.created_at.desc())).all()
        ]
        return cols, out
    if report in ("pending_settlements", "paid_settlements"):
        today = common.company_today(db, t)
        q4 = (
            select(FnfSettlement, Employee)
            .join(Employee, Employee.id == FnfSettlement.employee_id)
            .where(FnfSettlement.tenant_id == t)
        )
        if report == "pending_settlements":
            q4 = q4.where(FnfSettlement.status.notin_(("paid", "closed", "cancelled")))
        else:
            q4 = q4.where(FnfSettlement.status.in_(("paid", "closed")))
        cols = [
            "Number",
            "Employee code",
            "Employee",
            "Last working day",
            "Days since",
            "Overdue",
            "Status",
            "Earnings",
            "Deductions",
            "Net before statutory",
            "Final net pay",
            "Payment reference",
            "Paid at",
        ]
        out = []
        for s, e in db.execute(q4.order_by(FnfSettlement.last_working_day)).all():
            days = (today - s.last_working_day).days
            overdue = report == "pending_settlements" and s.last_working_day <= today - timedelta(days=overdue_days)
            out.append(
                [
                    s.number,
                    e.employee_code,
                    e.full_name,
                    _s(s.last_working_day),
                    str(days),
                    "yes" if overdue else "",
                    s.status,
                    _s(s.total_earnings),
                    _s(s.total_deductions),
                    _s(s.net_before_statutory),
                    _s(s.final_net_pay),
                    s.payment_reference or "",
                    _s(s.paid_at),
                ]
            )
        return cols, out
    if report == "gratuity":
        q5 = (
            select(GratuityCalculation, Employee)
            .join(Employee, Employee.id == GratuityCalculation.employee_id)
            .where(GratuityCalculation.tenant_id == t, GratuityCalculation.status != "superseded")
        )
        cols = [
            "Employee code",
            "Employee",
            "Status",
            "Service from",
            "Service to",
            "Years",
            "Eligible",
            "Wage",
            "Formula",
            "Calculated",
            "Ceiling",
            "Final",
            "Exempt (entered)",
        ]
        out = [
            [
                e.employee_code,
                e.full_name,
                g.status,
                _s(g.service_start),
                _s(g.service_end),
                str(g.service_years),
                "yes" if g.eligible else "no",
                _s(g.wage_base),
                g.formula,
                _s(g.calculated_amount),
                _s(g.ceiling),
                _s(g.final_amount),
                _s(g.exempt_amount),
            ]
            for g, e in db.execute(q5.order_by(GratuityCalculation.created_at.desc())).all()
        ]
        return cols, out
    q6 = (
        select(LeaveEncashment, Employee, LeaveType)
        .join(Employee, Employee.id == LeaveEncashment.employee_id)
        .join(LeaveType, LeaveType.id == LeaveEncashment.leave_type_id)
        .where(LeaveEncashment.tenant_id == t)
    )
    cols = [
        "Employee code",
        "Employee",
        "Leave type",
        "Mode",
        "As of",
        "Balance",
        "Encashed days",
        "Per day",
        "Gross",
        "Exempt (entered)",
        "Status",
    ]
    out = [
        [
            e.employee_code,
            e.full_name,
            lt.name,
            x.mode,
            _s(x.as_of),
            _s(x.balance_days),
            _s(x.encash_days),
            _s(x.per_day_rate),
            _s(x.gross),
            _s(x.exempt_amount),
            x.status,
        ]
        for x, e, lt in db.execute(q6.order_by(LeaveEncashment.created_at.desc())).all()
    ]
    return cols, out
