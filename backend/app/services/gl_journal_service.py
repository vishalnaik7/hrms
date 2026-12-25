"""General-ledger journal export for payroll (Phase 19).

Builds a double-entry journal from an approved payroll run using account mappings configured by
the company, and exports it as CSV for import into the accounting system (no accounting system is
connected).

* Earnings are debited to expense accounts; deductions credited to liability accounts; net pay
  credited to salaries payable; employer contributions debited to an expense account and credited
  to a liability account.
* Every payroll line must map to an account: a mapping for the specific component code wins,
  otherwise the line type's default. Unmapped lines refuse the export (nothing is guessed).
* Lines can be split by department or cost centre (per mapping).
* Debits must equal credits exactly, per employee and in total, or the export is refused.
* One active journal per run; exporting again requires voiding the earlier one with a reason.
* Payroll data is read only.
"""

import csv
import hashlib
import io
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.csv_safe import safe_cell
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CostCenter,
    Department,
    Employee,
    GlAccountMapping,
    GlJournal,
    GlJournalLine,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    User,
)
from app.models.finance_security import GL_LINE_TYPES, GL_SPLITS
from app.models.payroll import RunStatus
from app.services import audit_service

ZERO = Decimal("0")
CENT = Decimal("0.01")
EXPORTABLE = (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING, RunStatus.PAID)
LINE_TYPE_LABELS = {
    "earning": "Earnings (debit, expense)",
    "deduction": "Deductions (credit, liability)",
    "employer_expense": "Employer contributions (debit, expense)",
    "employer_liability": "Employer contributions (credit, liability)",
    "net_pay": "Net pay (credit, salaries payable)",
}
CSV_HEADER = [
    "journal",
    "posting_date",
    "period",
    "account_code",
    "account_name",
    "department",
    "cost_center",
    "debit",
    "credit",
    "currency",
    "narration",
]


def _now() -> datetime:
    return datetime.now(UTC)


def _can_view(ctx: AuthContext) -> None:
    if not ctx.has_any(Perm.PAYROLL_PROCESS, Perm.PAYROLL_APPROVE, Perm.PAYROLL_CONFIGURE):
        raise PermissionDeniedError("You cannot view GL journals")


# --- mappings ----------------------------------------------------------------------------------


def _mapping_out(m: GlAccountMapping) -> dict[str, Any]:
    return {
        "id": m.id,
        "line_type": m.line_type,
        "component_code": m.component_code,
        "account_code": m.account_code,
        "account_name": m.account_name,
        "split_by": m.split_by,
        "updated_at": m.updated_at,
    }


def list_mappings(db: Session, ctx: AuthContext) -> dict[str, Any]:
    _can_view(ctx)
    rows = db.scalars(
        select(GlAccountMapping)
        .where(GlAccountMapping.tenant_id == ctx.tenant_id)
        .order_by(GlAccountMapping.line_type, GlAccountMapping.component_code.nulls_first())
    )
    return {"line_types": LINE_TYPE_LABELS, "mappings": [_mapping_out(m) for m in rows]}


def save_mapping(
    db: Session, ctx: AuthContext, data: dict[str, Any], mapping_id: uuid.UUID | None = None
) -> dict[str, Any]:
    if not ctx.has(Perm.PAYROLL_CONFIGURE):
        raise PermissionDeniedError("You cannot configure GL mappings")
    if data.get("line_type") not in GL_LINE_TYPES:
        raise ValidationFailedError("Unknown line type", details=[{"field": "line_type"}])
    if data.get("split_by", "none") not in GL_SPLITS:
        raise ValidationFailedError("Unknown split", details=[{"field": "split_by"}])
    code = (data.get("component_code") or "").strip().upper() or None
    if data["line_type"] == "net_pay" and code:
        raise ValidationFailedError("Net pay has no component code", details=[{"field": "component_code"}])
    if mapping_id:
        m = db.get(GlAccountMapping, mapping_id)
        if m is None or m.tenant_id != ctx.tenant_id:
            raise NotFoundError("Mapping not found")
    else:
        m = GlAccountMapping(tenant_id=ctx.tenant_id)
        db.add(m)
    m.line_type, m.component_code = data["line_type"], code
    m.account_code, m.account_name = data["account_code"].strip(), data["account_name"].strip()
    m.split_by, m.updated_by = data.get("split_by") or "none", ctx.user_id
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("This line is already mapped", code="duplicate_mapping") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="gl.mapping_saved",
        resource_type="gl_account_mapping",
        resource_id=m.id,
        metadata={
            "line_type": m.line_type,
            "component_code": m.component_code,
            "account_code": m.account_code,
            "split_by": m.split_by,
        },
    )
    db.commit()
    return _mapping_out(m)


def delete_mapping(db: Session, ctx: AuthContext, mapping_id: uuid.UUID) -> None:
    if not ctx.has(Perm.PAYROLL_CONFIGURE):
        raise PermissionDeniedError("You cannot configure GL mappings")
    m = db.get(GlAccountMapping, mapping_id)
    if m is None or m.tenant_id != ctx.tenant_id:
        raise NotFoundError("Mapping not found")
    audit_service.record(
        db,
        ctx=ctx,
        action="gl.mapping_deleted",
        resource_type="gl_account_mapping",
        resource_id=m.id,
        metadata={"line_type": m.line_type, "component_code": m.component_code, "account_code": m.account_code},
    )
    db.delete(m)
    db.commit()


# --- building the journal ----------------------------------------------------------------------


def _run(db: Session, ctx: AuthContext, run_id: uuid.UUID, *, lock: bool = False) -> PayrollRun:
    q = select(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.tenant_id == ctx.tenant_id)
    run = db.scalar(q.with_for_update() if lock else q)
    if run is None:
        raise NotFoundError("Payroll run not found")
    return run


def _build(db: Session, ctx: AuthContext, run: PayrollRun) -> dict[str, Any]:
    """The journal for ``run`` (not saved): lines, totals, unmapped and unbalanced items."""
    mappings = list(db.scalars(select(GlAccountMapping).where(GlAccountMapping.tenant_id == ctx.tenant_id)))
    by_code = {(m.line_type, m.component_code): m for m in mappings if m.component_code}
    default = {m.line_type: m for m in mappings if m.component_code is None}

    def mapping(line_type: str, code: str | None) -> GlAccountMapping | None:
        return by_code.get((line_type, (code or "").upper())) or default.get(line_type)

    period = db.get_one(PayrollPeriod, run.period_id)
    rows = db.execute(
        select(PayrollRunItem, Employee.employee_code, Department.name, CostCenter.code, CostCenter.name)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(CostCenter, CostCenter.id == Department.cost_center_id)
        .where(PayrollRunItem.run_id == run.id)
    ).all()
    totals: dict[tuple, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    meta: dict[tuple, dict[str, Any]] = {}
    unmapped: dict[tuple[str, str | None], Decimal] = defaultdict(lambda: ZERO)
    unbalanced: list[str] = []
    skipped = 0

    def post(
        line_type: str, code: str | None, name: str, amount: Decimal, debit: bool, dept: str | None, cc: str | None
    ) -> None:
        if amount == 0:
            return
        if amount < 0:
            amount, debit = -amount, not debit
        m = mapping(line_type, code)
        if m is None:
            unmapped[(line_type, code)] += amount
            return
        d = (dept or "Unassigned") if m.split_by == "department" else None
        c = (cc or "Unassigned") if m.split_by == "cost_center" else None
        key = (m.account_code, line_type, code if m.component_code else None, d, c)
        totals[key][0 if debit else 1] += amount
        meta[key] = {
            "account_name": m.account_name,
            "label": name if m.component_code else LINE_TYPE_LABELS[line_type].split(" (")[0],
        }

    for item, emp_code, dept, cc_code, cc_name in rows:
        if item.status == "error":
            skipped += 1
            continue
        cc = f"{cc_code} {cc_name}" if cc_code else None
        earn = ded = ZERO
        for ln in item.lines or []:
            amount = Decimal(str(ln["amount"]))
            if ln.get("kind") == "earning":
                earn += amount
                post("earning", ln.get("code"), ln.get("name") or ln.get("code"), amount, True, dept, cc)
            elif ln.get("kind") == "deduction":
                ded += amount
                post("deduction", ln.get("code"), ln.get("name") or ln.get("code"), amount, False, dept, cc)
        if (earn - ded).quantize(CENT) != Decimal(item.net).quantize(CENT):
            unbalanced.append(emp_code)
        post("net_pay", None, "Net pay", Decimal(item.net), False, dept, cc)
        for ec in item.employer_contributions or []:
            amount = Decimal(str(ec["amount"]))
            post("employer_expense", ec.get("code"), ec.get("name") or ec.get("code"), amount, True, dept, cc)
            post("employer_liability", ec.get("code"), ec.get("name") or ec.get("code"), amount, False, dept, cc)

    lines = []
    for key, (dr, cr) in sorted(totals.items(), key=lambda kv: (kv[0][0], kv[0][3] or "", kv[0][4] or "")):
        account, line_type, code, d, c = key
        # Net each account/split to one side, so a journal line is either a debit or a credit.
        net = dr - cr
        if net == 0:
            continue
        lines.append(
            {
                "account_code": account,
                "account_name": meta[key]["account_name"],
                "line_type": line_type,
                "component_code": code,
                "department": d,
                "cost_center": c,
                "debit": net if net > 0 else ZERO,
                "credit": -net if net < 0 else ZERO,
                "narration": f"Payroll {period.name} {meta[key]['label']}"[:200],
            }
        )
    total_dr = sum((ln["debit"] for ln in lines), ZERO)
    total_cr = sum((ln["credit"] for ln in lines), ZERO)
    return {
        "run_id": run.id,
        "period": period.name,
        "accounting_period": period.end_date.strftime("%Y-%m"),
        "posting_date": period.end_date,
        "currency": run.currency,
        "run_status": run.status,
        "lines": lines,
        "total_debit": total_dr,
        "total_credit": total_cr,
        "balanced": total_dr == total_cr and not unmapped and not unbalanced,
        "unmapped": [
            {"line_type": t, "component_code": c, "amount": a}
            for (t, c), a in sorted(unmapped.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))
        ],
        "unbalanced_employees": unbalanced,
        "skipped_error_items": skipped,
    }


def preview(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> dict[str, Any]:
    _can_view(ctx)
    run = _run(db, ctx, run_id)
    if run.status not in EXPORTABLE:
        raise ConflictError("Only an approved payroll run can be journalised", code="run_not_approved")
    return _build(db, ctx, run)


def _journal_out(db: Session, j: GlJournal, *, lines: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": j.id,
        "number": j.number,
        "run_id": j.run_id,
        "accounting_period": j.accounting_period,
        "posting_date": j.posting_date,
        "currency": j.currency,
        "total_debit": j.total_debit,
        "total_credit": j.total_credit,
        "line_count": j.line_count,
        "status": j.status,
        "sha256": j.sha256,
        "created_by": db.scalar(select(User.full_name).where(User.id == j.created_by)) if j.created_by else None,
        "created_at": j.created_at,
        "voided_at": j.voided_at,
        "void_reason": j.void_reason,
    }
    if lines:
        out["lines"] = [
            {
                "position": ln.position,
                "account_code": ln.account_code,
                "account_name": ln.account_name,
                "line_type": ln.line_type,
                "component_code": ln.component_code,
                "department": ln.department,
                "cost_center": ln.cost_center,
                "debit": ln.debit,
                "credit": ln.credit,
                "narration": ln.narration,
            }
            for ln in db.scalars(
                select(GlJournalLine).where(GlJournalLine.journal_id == j.id).order_by(GlJournalLine.position)
            )
        ]
    return out


def _csv(j: GlJournal, lines: list[GlJournalLine]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for ln in lines:
        writer.writerow(
            [
                safe_cell(v)
                for v in (
                    j.number,
                    j.posting_date.isoformat(),
                    j.accounting_period,
                    ln.account_code,
                    ln.account_name,
                    ln.department or "",
                    ln.cost_center or "",
                    f"{ln.debit:.2f}",
                    f"{ln.credit:.2f}",
                    j.currency,
                    ln.narration,
                )
            ]
        )
    return buffer.getvalue()


def export(db: Session, ctx: AuthContext, run_id: uuid.UUID, posting_date: date | None = None) -> dict[str, Any]:
    if not ctx.has(Perm.PAYROLL_PROCESS):
        raise PermissionDeniedError("You cannot export GL journals")
    run = _run(db, ctx, run_id, lock=True)
    if run.status not in EXPORTABLE:
        raise ConflictError("Only an approved payroll run can be journalised", code="run_not_approved")
    if db.scalar(select(GlJournal.id).where(GlJournal.run_id == run.id, GlJournal.status == "exported")):
        raise ConflictError("This run already has a journal; void it first to export again", code="duplicate_journal")
    built = _build(db, ctx, run)
    if built["unmapped"]:
        names = ", ".join(f"{u['line_type']}:{u['component_code'] or '*'}" for u in built["unmapped"][:5])
        raise ConflictError(f"Some payroll lines have no GL account: {names}", code="unmapped_lines")
    if built["unbalanced_employees"] or built["total_debit"] != built["total_credit"] or not built["lines"]:
        raise ConflictError("The journal does not balance; nothing was exported", code="unbalanced")
    count = db.scalar(select(func.count()).select_from(GlJournal).where(GlJournal.tenant_id == ctx.tenant_id)) or 0
    mapping_snapshot = [
        {k: str(v) if isinstance(v, (uuid.UUID, datetime)) else v for k, v in _mapping_out(m).items()}
        for m in db.scalars(select(GlAccountMapping).where(GlAccountMapping.tenant_id == ctx.tenant_id))
    ]
    j = GlJournal(
        tenant_id=ctx.tenant_id,
        number=f"GLJ-{count + 1:05d}",
        run_id=run.id,
        accounting_period=built["accounting_period"] if posting_date is None else posting_date.strftime("%Y-%m"),
        posting_date=posting_date or built["posting_date"],
        currency=run.currency,
        total_debit=built["total_debit"],
        total_credit=built["total_credit"],
        line_count=len(built["lines"]),
        mapping_snapshot=mapping_snapshot,
        sha256="",
        created_by=ctx.user_id,
    )
    db.add(j)
    db.flush()
    rows = []
    for pos, ln in enumerate(built["lines"], start=1):
        row = GlJournalLine(tenant_id=ctx.tenant_id, journal_id=j.id, position=pos, **ln)
        db.add(row)
        rows.append(row)
    j.sha256 = hashlib.sha256(_csv(j, rows).encode("utf-8")).hexdigest()
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "This run already has a journal; void it first to export again", code="duplicate_journal"
        ) from None
    audit_service.record(
        db,
        ctx=ctx,
        action="gl.journal_exported",
        resource_type="gl_journal",
        resource_id=j.id,
        metadata={
            "number": j.number,
            "run_id": str(run.id),
            "debit": str(j.total_debit),
            "credit": str(j.total_credit),
            "sha256": j.sha256,
        },
    )
    db.commit()
    return _journal_out(db, j, lines=True)


def list_journals(db: Session, ctx: AuthContext, run_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    _can_view(ctx)
    q = select(GlJournal).where(GlJournal.tenant_id == ctx.tenant_id)
    if run_id:
        q = q.where(GlJournal.run_id == run_id)
    return [_journal_out(db, j) for j in db.scalars(q.order_by(GlJournal.created_at.desc()).limit(200))]


def _journal(db: Session, ctx: AuthContext, journal_id: uuid.UUID, *, lock: bool = False) -> GlJournal:
    q = select(GlJournal).where(GlJournal.id == journal_id, GlJournal.tenant_id == ctx.tenant_id)
    j = db.scalar(q.with_for_update() if lock else q)
    if j is None:
        raise NotFoundError("Journal not found")
    return j


def get(db: Session, ctx: AuthContext, journal_id: uuid.UUID) -> dict[str, Any]:
    _can_view(ctx)
    return _journal_out(db, _journal(db, ctx, journal_id), lines=True)


def download(db: Session, ctx: AuthContext, journal_id: uuid.UUID) -> tuple[bytes, str]:
    _can_view(ctx)
    j = _journal(db, ctx, journal_id)
    rows = list(
        db.scalars(select(GlJournalLine).where(GlJournalLine.journal_id == j.id).order_by(GlJournalLine.position))
    )
    text = _csv(j, rows)
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != j.sha256:
        raise ConflictError("The journal failed its integrity check", code="integrity")
    audit_service.record(
        db,
        ctx=ctx,
        action="gl.journal_downloaded",
        resource_type="gl_journal",
        resource_id=j.id,
        metadata={"number": j.number},
    )
    db.commit()
    return text.encode("utf-8"), f"{j.number}.csv"


def void(db: Session, ctx: AuthContext, journal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not ctx.has(Perm.PAYROLL_PROCESS):
        raise PermissionDeniedError("You cannot void GL journals")
    if len((reason or "").strip()) < 5:
        raise ValidationFailedError("Give a reason", details=[{"field": "reason"}])
    j = _journal(db, ctx, journal_id, lock=True)
    if j.status != "exported":
        raise ConflictError("This journal is already void", code="already_void")
    j.status, j.voided_by, j.voided_at, j.void_reason = "voided", ctx.user_id, _now(), reason.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="gl.journal_voided",
        resource_type="gl_journal",
        resource_id=j.id,
        metadata={"number": j.number, "reason": j.void_reason},
    )
    db.commit()
    return _journal_out(db, j)
