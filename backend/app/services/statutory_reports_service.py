"""Statutory dashboard, registers and filing-preparation exports (Phase 2).

Everything here is read from ``statutory_contributions`` (one row per employee, kind and run item),
written by the payroll run, so reports never recalculate and always match the payslips.

The exports are **preparation data** in CSV, Excel or PDF: the columns an ECR, ESI return, PT/LWF
return, Form 24Q or Form 16 needs. They are not the official upload formats; the official file
structures (EPFO ECR text file, TRACES FVU file for 24Q, ESIC MC upload) have not been validated
against the authorities' current schemas, and nothing is filed with any portal from here.

Identifiers (PAN, UAN, ESI number) are masked unless the caller holds
``payroll:statutory:manage`` and asks for them; every export with full identifiers is audited.
Rows are streamed from the database (``yield_per``), never loaded all at once.
"""

import itertools
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, and_, cast, func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    EmployeeStatutoryProfile,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    StatutoryContribution,
    StatutoryRuleSet,
    TaxDeclaration,
    TaxProof,
)
from app.models.payroll import RunStatus
from app.services import audit_service, report_exports, statutory_profile_service
from app.services.statutory_payroll import LOCKED
from app.statutory.common import ZERO, to_paise
from app.statutory.income_tax import financial_year as fy_of
from app.statutory.rules import STATES, parse_params

PREPARATION_NOTE = (
    "Preparation data, not an official filing format. Check it against the official schema and the "
    "source records before filing."
)
REPORT_KINDS = ("pf", "esi", "professional-tax", "lwf", "tds")
ANNUAL_KINDS = ("form16", "24q")
OPEN_STATUSES = (RunStatus.NEEDS_REVIEW, RunStatus.PENDING_APPROVAL, *LOCKED)
MAX_ROWS = 100_000
EMP_NAME = func.coalesce(Employee.display_name, Employee.first_name + " " + Employee.last_name)


def _need_read(ctx: AuthContext) -> None:
    if not ctx.has(Perm.STATUTORY_READ):
        raise PermissionDeniedError("You cannot view statutory reports")


def _period(db: Session, ctx: AuthContext, period_id: uuid.UUID) -> PayrollPeriod:
    p = db.scalar(select(PayrollPeriod).where(PayrollPeriod.id == period_id, PayrollPeriod.tenant_id == ctx.tenant_id))
    if p is None:
        raise NotFoundError("Pay period not found")
    return p


def current_run(db: Session, tenant_id: uuid.UUID, period_id: uuid.UUID) -> PayrollRun | None:
    """The period's run that statutory figures come from: the locked run if there is one, else the
    latest calculated run (shown as a draft)."""
    runs = db.scalars(
        select(PayrollRun)
        .where(
            PayrollRun.tenant_id == tenant_id, PayrollRun.period_id == period_id, PayrollRun.status.in_(OPEN_STATUSES)
        )
        .order_by(PayrollRun.created_at.desc())
    ).all()
    for r in runs:
        if r.status in LOCKED:
            return r
    return runs[0] if runs else None


def _money(v: Decimal | None) -> str:
    return str(to_paise(Decimal(v or 0)))


def summary(db: Session, ctx: AuthContext, period_id: uuid.UUID) -> dict[str, Any]:
    _need_read(ctx)
    period = _period(db, ctx, period_id)
    run = current_run(db, ctx.tenant_id, period.id)
    fy = fy_of(period.start_date.year, period.start_date.month)
    sc = StatutoryContribution
    totals: dict[str, dict[str, Any]] = {}
    if run is not None:
        for kind, juris, n, base, ee, er in db.execute(
            select(
                sc.kind,
                sc.jurisdiction,
                func.count(),
                func.sum(sc.wage_base),
                func.sum(sc.employee_amount),
                func.sum(sc.employer_amount),
            )
            .where(sc.tenant_id == ctx.tenant_id, sc.run_id == run.id)
            .group_by(sc.kind, sc.jurisdiction)
        ).all():
            t = totals.setdefault(
                kind, {"employees": 0, "wages": ZERO, "employee": ZERO, "employer": ZERO, "by_state": {}}
            )
            t["employees"] += n
            t["wages"] += Decimal(base or 0)
            t["employee"] += Decimal(ee or 0)
            t["employer"] += Decimal(er or 0)
            if kind in ("pt", "lwf"):
                t["by_state"][juris] = {
                    "name": STATES.get(juris, juris),
                    "employees": n,
                    "employee": _money(ee),
                    "employer": _money(er),
                }
    pf_admin = _pf_admin(db, ctx, run, period) if run is not None else None
    out_totals = {
        k: {**v, "wages": _money(v["wages"]), "employee": _money(v["employee"]), "employer": _money(v["employer"])}
        for k, v in totals.items()
    }
    return {
        "period": {"id": period.id, "name": period.name, "start_date": period.start_date, "end_date": period.end_date},
        "financial_year": fy,
        "run": None
        if run is None
        else {"id": run.id, "status": run.status, "statutory_mode": run.statutory_mode, "locked": run.status in LOCKED},
        "totals": out_totals,
        "pf_admin": pf_admin,
        "issues": issues(db, ctx, period, run, fy),
        "note": PREPARATION_NOTE,
    }


def _pf_admin(db: Session, ctx: AuthContext, run: PayrollRun, period: PayrollPeriod) -> dict[str, Any] | None:
    """Administrative charges are per establishment and month, with a minimum (rule data)."""
    sc = StatutoryContribution
    total = db.scalar(
        select(func.sum(cast(sc.details["admin"].astext, Numeric))).where(
            sc.tenant_id == ctx.tenant_id, sc.run_id == run.id, sc.kind == "pf"
        )
    )
    members = (
        db.scalar(select(func.count()).where(sc.tenant_id == ctx.tenant_id, sc.run_id == run.id, sc.kind == "pf")) or 0
    )
    rule = db.scalar(
        select(StatutoryRuleSet)
        .where(
            StatutoryRuleSet.tenant_id == ctx.tenant_id,
            StatutoryRuleSet.kind == "pf",
            StatutoryRuleSet.status == "approved",
            StatutoryRuleSet.effective_from <= period.end_date,
            (StatutoryRuleSet.effective_until.is_(None)) | (StatutoryRuleSet.effective_until >= period.end_date),
        )
        .order_by(StatutoryRuleSet.effective_from.desc())
        .limit(1)
    )
    if rule is None:
        return None
    params = parse_params("pf", rule.params)
    computed = Decimal(total or 0)
    minimum = params.admin_minimum if members else params.admin_minimum_no_members
    return {
        "computed": _money(computed),
        "minimum": _money(minimum),
        "payable": _money(max(computed, minimum)),
        "members": members,
        "rule_id": rule.id,
    }


def issues(
    db: Session, ctx: AuthContext, period: PayrollPeriod, run: PayrollRun | None, fy: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    t = ctx.tenant_id
    R = StatutoryRuleSet
    pending = db.scalar(select(func.count()).where(R.tenant_id == t, R.status == "awaiting_approval")) or 0
    if pending:
        out.append(
            {
                "level": "warning",
                "code": "rules_awaiting_approval",
                "count": pending,
                "message": f"{pending} statutory rule version(s) awaiting approval",
            }
        )
    if not db.scalar(
        select(R.id)
        .where(R.tenant_id == t, R.kind == "income_tax", R.status == "approved", R.financial_year == fy)
        .limit(1)
    ):
        out.append(
            {
                "level": "error",
                "code": "tax_rule_missing",
                "message": f"No approved income-tax rule for {fy}: TDS cannot be calculated",
            }
        )
    for kind, label in (("pf", "PF"), ("esi", "ESI")):
        if not db.scalar(
            select(R.id)
            .where(
                R.tenant_id == t,
                R.kind == kind,
                R.status == "approved",
                R.effective_from <= period.end_date,
                (R.effective_until.is_(None)) | (R.effective_until >= period.start_date),
            )
            .limit(1)
        ):
            out.append(
                {
                    "level": "error",
                    "code": f"{kind}_rule_missing",
                    "message": f"No approved {label} rule covers this period",
                }
            )
    if run is not None:
        sc, P = StatutoryContribution, EmployeeStatutoryProfile
        for kind, col, code, label in (
            ("pf", P.uan_last4, "uan_missing", "UAN"),
            ("tds", P.pan_last4, "pan_missing", "PAN"),
            ("esi", P.esi_last4, "esi_number_missing", "ESI number"),
        ):
            n = (
                db.scalar(
                    select(func.count())
                    .select_from(sc)
                    .outerjoin(P, and_(P.employee_id == sc.employee_id, P.tenant_id == t))
                    .where(sc.tenant_id == t, sc.run_id == run.id, sc.kind == kind, col.is_(None))
                )
                or 0
            )
            if n:
                out.append(
                    {
                        "level": "warning",
                        "code": code,
                        "count": n,
                        "message": f"{n} employee(s) in this run have no {label} recorded",
                    }
                )
        errors = (
            db.scalar(select(func.count()).where(PayrollRunItem.run_id == run.id, PayrollRunItem.status == "error"))
            or 0
        )
        if errors:
            out.append(
                {
                    "level": "error",
                    "code": "run_errors",
                    "count": errors,
                    "message": f"{errors} employee(s) could not be calculated",
                }
            )
        if run.status not in LOCKED:
            out.append(
                {
                    "level": "info",
                    "code": "run_not_locked",
                    "message": "Figures are from a run that is not approved yet",
                }
            )
    else:
        out.append({"level": "info", "code": "no_run", "message": "No calculated payroll run for this period"})
    D = TaxDeclaration
    waiting = (
        db.scalar(
            select(func.count()).where(
                D.tenant_id == t, D.financial_year == fy, D.status.in_(("submitted", "under_review"))
            )
        )
        or 0
    )
    if waiting:
        out.append(
            {
                "level": "info",
                "code": "declarations_pending",
                "count": waiting,
                "message": f"{waiting} tax declaration(s) waiting for review",
            }
        )
    proofs = (
        db.scalar(
            select(func.count())
            .select_from(TaxProof)
            .join(D, D.id == TaxProof.declaration_id)
            .where(TaxProof.tenant_id == t, TaxProof.status == "pending", D.financial_year == fy)
        )
        or 0
    )
    if proofs:
        out.append(
            {
                "level": "info",
                "code": "proofs_pending",
                "count": proofs,
                "message": f"{proofs} investment proof(s) waiting for verification",
            }
        )
    return out


# --- Registers / exports -----------------------------------------------------------------------

_KIND = {"pf": "pf", "esi": "esi", "professional-tax": "pt", "lwf": "lwf", "tds": "tds"}

COLUMNS: dict[str, list[str]] = {
    "pf": [
        "Employee code",
        "Name",
        "UAN",
        "Gross wages",
        "EPF wages",
        "EPS wages",
        "EDLI wages",
        "EE share (12%)",
        "VPF",
        "EPS contribution",
        "ER EPF share",
        "EDLI",
        "Admin",
        "NCP days",
    ],
    "esi": [
        "Employee code",
        "Name",
        "ESI number",
        "Contribution period",
        "Payable days",
        "ESI wages",
        "EE share",
        "ER share",
    ],
    "pt": ["Employee code", "Name", "State", "PT wages", "Slab", "PT deducted"],
    "lwf": ["Employee code", "Name", "State", "LWF wages", "EE share", "ER share"],
    "tds": [
        "Employee code",
        "Name",
        "PAN",
        "Regime",
        "Taxable this month",
        "Projected annual salary",
        "Annual tax",
        "TDS deducted",
    ],
}


def _rows(db: Session, ctx: AuthContext, run: PayrollRun, kind: str, ids: dict | None) -> Iterator[list[Any]]:
    sc, P = StatutoryContribution, EmployeeStatutoryProfile
    stmt = (
        select(
            sc,
            Employee.employee_code,
            EMP_NAME,
            PayrollRunItem.gross,
            PayrollRunItem.payable_days,
            PayrollRunItem.unpaid_days,
            P.pan_last4,
            P.uan_last4,
            P.esi_last4,
        )
        .join(Employee, Employee.id == sc.employee_id)
        .join(PayrollRunItem, PayrollRunItem.id == sc.run_item_id)
        .outerjoin(P, and_(P.employee_id == sc.employee_id, P.tenant_id == ctx.tenant_id))
        .where(sc.tenant_id == ctx.tenant_id, sc.run_id == run.id, sc.kind == kind)
        .order_by(sc.jurisdiction, Employee.employee_code)
        .execution_options(yield_per=1000)
    )
    for c, code, name, gross, payable, unpaid, pan4, uan4, esi4 in db.execute(stmt):
        full = (ids or {}).get(c.employee_id, {})
        d = c.details or {}
        if kind == "pf":
            yield [
                code,
                name,
                full.get("uan") or statutory_profile_service.mask(uan4),
                _money(gross),
                d.get("epf_wages"),
                d.get("eps_wages"),
                d.get("edli_wages"),
                d.get("employee"),
                d.get("vpf"),
                d.get("employer_eps"),
                d.get("employer_epf"),
                d.get("edli"),
                d.get("admin"),
                str(unpaid),
            ]
        elif kind == "esi":
            yield [
                code,
                name,
                full.get("esi_number") or statutory_profile_service.mask(esi4),
                d.get("contribution_period"),
                str(payable),
                _money(c.wage_base),
                _money(c.employee_amount),
                _money(c.employer_amount),
            ]
        elif kind == "pt":
            yield [code, name, c.jurisdiction, _money(c.wage_base), d.get("slab"), _money(c.employee_amount)]
        elif kind == "lwf":
            yield [
                code,
                name,
                c.jurisdiction,
                _money(c.wage_base),
                _money(c.employee_amount),
                _money(c.employer_amount),
            ]
        else:
            yield [
                code,
                name,
                full.get("pan") or statutory_profile_service.mask(pan4),
                d.get("regime"),
                d.get("taxable_month"),
                d.get("projected_salary"),
                (d.get("annual") or {}).get("total"),
                _money(c.employee_amount),
            ]


def _full_ids(db: Session, ctx: AuthContext, employee_ids: list[uuid.UUID], full: bool) -> dict | None:
    if not full:
        return None
    if not ctx.has(Perm.STATUTORY_MANAGE):
        raise PermissionDeniedError("Full identifiers need payroll:statutory:manage")
    return statutory_profile_service.decrypted_identifiers(db, ctx.tenant_id, employee_ids)


def register(
    db: Session, ctx: AuthContext, period_id: uuid.UUID, report: str, page: int, page_size: int
) -> dict[str, Any]:
    """On-screen register (masked identifiers, paged)."""
    _need_read(ctx)
    if report not in _KIND:
        raise ValidationFailedError("Unknown report")
    kind = _KIND[report]
    period = _period(db, ctx, period_id)
    run = current_run(db, ctx.tenant_id, period.id)
    if run is None:
        return {
            "columns": COLUMNS[kind],
            "rows": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "run": None,
            "note": PREPARATION_NOTE,
        }
    sc = StatutoryContribution
    total = (
        db.scalar(select(func.count()).where(sc.tenant_id == ctx.tenant_id, sc.run_id == run.id, sc.kind == kind)) or 0
    )
    rows: list[list[Any]] = []
    skip = (page - 1) * page_size
    for i, row in enumerate(_rows(db, ctx, run, kind, None)):
        if i < skip:
            continue
        if len(rows) >= page_size:
            break
        rows.append(row)
    return {
        "columns": COLUMNS[kind],
        "rows": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "run": {"id": run.id, "status": run.status, "locked": run.status in LOCKED},
        "note": PREPARATION_NOTE,
    }


def export(
    db: Session, ctx: AuthContext, period_id: uuid.UUID, report: str, fmt: str, full_identifiers: bool
) -> tuple[bytes, str]:
    _need_read(ctx)
    if report not in _KIND or fmt not in report_exports.FORMATS:
        raise ValidationFailedError("Unknown report or format")
    kind = _KIND[report]
    period = _period(db, ctx, period_id)
    run = current_run(db, ctx.tenant_id, period.id)
    if run is None:
        raise NotFoundError("No calculated payroll run for this period")
    ids = None
    if full_identifiers:
        emp_ids = list(
            db.scalars(
                select(StatutoryContribution.employee_id).where(
                    StatutoryContribution.run_id == run.id, StatutoryContribution.kind == kind
                )
            )
        )
        ids = _full_ids(db, ctx, emp_ids, True)
    draft = "" if run.status in LOCKED else " (DRAFT – run not approved)"
    title = f"{report.upper()} preparation data – {period.name}{draft}. {PREPARATION_NOTE}"
    rows = itertools.chain(_rows(db, ctx, run, kind, ids), [_note_row(len(COLUMNS[kind]), draft)])
    data, n = report_exports.write(fmt, title, COLUMNS[kind], rows, MAX_ROWS)
    n -= 1  # the note row
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.report_exported",
        resource_type="payroll_run",
        resource_id=run.id,
        metadata={"report": report, "format": fmt, "rows": n, "full_identifiers": bool(full_identifiers)},
    )
    db.commit()
    return data, f"{report}-{period.name}.{fmt}".replace(" ", "_")


ANNUAL_COLUMNS = [
    "Employee code",
    "Name",
    "PAN",
    "Months paid",
    "Taxable salary (this employer)",
    "TDS deducted",
    "Regime (latest)",
    "Annual tax (latest projection)",
]


def annual(
    db: Session, ctx: AuthContext, financial_year: str, quarter: int | None, fmt: str | None, full_identifiers: bool
) -> Any:
    """Per-employee TDS totals for a financial year (Form 16 Part B / Form 24Q annexure preparation),
    or for one quarter (Q1 = Apr–Jun) for 24Q. Only approved (locked) runs count."""
    _need_read(ctx)
    if quarter is not None and quarter not in (1, 2, 3, 4):
        raise ValidationFailedError("Quarter must be 1–4")
    sc, P = StatutoryContribution, EmployeeStatutoryProfile
    start_year = int(financial_year[:4])
    months = None
    if quarter:
        months = [((m - 1) % 12) + 1 for m in range(4 + (quarter - 1) * 3, 7 + (quarter - 1) * 3)]
    stmt = (
        select(
            sc.employee_id,
            Employee.employee_code,
            EMP_NAME,
            P.pan_last4,
            func.count(func.distinct(sc.period_id)),
            func.sum(sc.wage_base),
            func.sum(sc.employee_amount),
        )
        .join(PayrollRun, PayrollRun.id == sc.run_id)
        .join(PayrollPeriod, PayrollPeriod.id == sc.period_id)
        .join(Employee, Employee.id == sc.employee_id)
        .outerjoin(P, and_(P.employee_id == sc.employee_id, P.tenant_id == ctx.tenant_id))
        .where(
            sc.tenant_id == ctx.tenant_id,
            sc.kind == "tds",
            sc.financial_year == financial_year,
            PayrollRun.status.in_(LOCKED),
        )
        .group_by(
            sc.employee_id,
            Employee.employee_code,
            Employee.display_name,
            Employee.first_name,
            Employee.last_name,
            P.pan_last4,
        )
        .order_by(Employee.employee_code)
    )
    if months:
        stmt = stmt.where(func.extract("month", PayrollPeriod.start_date).in_(months))
    rows = db.execute(stmt).all()
    latest = {
        emp: details
        for emp, details in db.execute(
            select(sc.employee_id, sc.details)
            .join(PayrollRun, PayrollRun.id == sc.run_id)
            .join(PayrollPeriod, PayrollPeriod.id == sc.period_id)
            .where(
                sc.tenant_id == ctx.tenant_id,
                sc.kind == "tds",
                sc.financial_year == financial_year,
                PayrollRun.status.in_(LOCKED),
            )
            .order_by(sc.employee_id, PayrollPeriod.start_date.desc())
            .distinct(sc.employee_id)
        )
    }
    ids = _full_ids(db, ctx, [r[0] for r in rows], full_identifiers)
    out_rows = [
        [
            code,
            name,
            ((ids or {}).get(emp, {}).get("pan")) or statutory_profile_service.mask(pan4),
            n,
            _money(base),
            _money(tds),
            (latest.get(emp) or {}).get("regime"),
            ((latest.get(emp) or {}).get("annual") or {}).get("total"),
        ]
        for emp, code, name, pan4, n, base, tds in rows
    ]
    label = f"FY {financial_year}" + (f" Q{quarter}" if quarter else "")
    if fmt is None:
        return {
            "financial_year": financial_year,
            "quarter": quarter,
            "columns": ANNUAL_COLUMNS,
            "rows": out_rows,
            "note": PREPARATION_NOTE,
            "start_year": start_year,
        }
    if fmt not in report_exports.FORMATS:
        raise ValidationFailedError("Unknown format")
    data, n = report_exports.write(
        fmt,
        f"TDS {label} – Form 16 / 24Q preparation data. {PREPARATION_NOTE}",
        ANNUAL_COLUMNS,
        [*out_rows, _note_row(len(ANNUAL_COLUMNS), "")],
        MAX_ROWS,
    )
    n -= 1  # the note row
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.report_exported",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={
            "report": "tds_annual",
            "financial_year": financial_year,
            "quarter": quarter,
            "format": fmt,
            "rows": n,
            "full_identifiers": bool(full_identifiers),
        },
    )
    db.commit()
    return data, f"tds-{financial_year}{f'-Q{quarter}' if quarter else ''}.{fmt}"


def _note_row(width: int, draft: str) -> list[Any]:
    """Last row of every export, so the label survives in CSV (which has no title)."""
    return [f"NOTE: {PREPARATION_NOTE}{draft}", *([""] * (width - 1))]
