"""Investment proofs and tax projections (Phase 2).

Proofs: an employee uploads a PDF or image for an item of their declaration; the file goes through
the normal upload checks (type detection, virus scan, object storage) and is never served before
it is clean. A reviewer with ``tax:declarations:review`` approves or rejects each proof (with a
reason); nothing is approved because a file exists. The employee may upload again after a
rejection; every decision is kept in the proof's history and the audit log.

Projection: the estimated tax for the year under each regime, from approved payroll so far, the
current salary for the remaining months and the declaration (as declared, and as approved). It
needs the year's approved income-tax rule and says so when there is none.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    EmployeeStatutoryProfile,
    PayComponent,
    PayrollRun,
    SalaryComponentLine,
    SalaryConfiguration,
    StatutoryContribution,
    StatutoryRuleSet,
    StoredFile,
    TaxDeclaration,
    TaxDeclarationItem,
    TaxDeclarationLine,
    TaxProof,
)
from app.services import audit_service, file_service
from app.services.payroll_engine import ComponentLine, monthly_amounts
from app.services.statutory_payroll import LOCKED, _fy_months
from app.statutory import income_tax
from app.statutory.common import ZERO, age_on, to_paise
from app.statutory.rules import parse_params

MAX_PROOF_BYTES = 5 * 1024 * 1024
EDITABLE = ("draft", "submitted", "under_review", "rejected", "resubmission_required")


def _now() -> datetime:
    return datetime.now(UTC)


def _reviewer(ctx: AuthContext) -> bool:
    return ctx.has(Perm.TAX_REVIEW)


def _proof_out(p: TaxProof, f: StoredFile | None, label: str | None) -> dict[str, Any]:
    return {
        "id": p.id,
        "declaration_id": p.declaration_id,
        "employee_id": p.employee_id,
        "item_id": p.item_id,
        "item_label": label,
        "amount": p.amount,
        "note": p.note,
        "status": p.status,
        "rejection_reason": p.rejection_reason,
        "reviewed_at": p.reviewed_at,
        "history": p.history,
        "created_at": p.created_at,
        "file_name": f.original_name if f else None,
        "file_ready": bool(f and file_service.is_servable(f)),
        "scan_status": f.scan_status if f else None,
    }


def upload_proof(
    db: Session,
    ctx: AuthContext,
    *,
    financial_year: str,
    item_id: uuid.UUID,
    amount: Decimal,
    note: str | None,
    data: bytes,
    filename: str | None,
) -> dict[str, Any]:
    if not ctx.has(Perm.TAX_DECLARE_SELF) or ctx.employee_id is None:
        raise PermissionDeniedError("You cannot upload proofs")
    d = db.scalar(
        select(TaxDeclaration).where(
            TaxDeclaration.tenant_id == ctx.tenant_id,
            TaxDeclaration.employee_id == ctx.employee_id,
            TaxDeclaration.financial_year == financial_year,
        )
    )
    if d is None:
        raise NotFoundError("Save your declaration for this year first")
    if d.status not in EDITABLE:
        raise ConflictError("This declaration is approved; ask payroll to reopen it", code="declaration_locked")
    line = db.scalar(
        select(TaxDeclarationLine).where(
            TaxDeclarationLine.declaration_id == d.id, TaxDeclarationLine.item_id == item_id
        )
    )
    if line is None:
        raise ValidationFailedError("Declare this item before uploading its proof", details=[{"field": "item_id"}])
    if amount < 0:
        raise ValidationFailedError("The amount cannot be negative")
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="tax_proof",
        data=data,
        filename=filename,
        accept="pdf_or_image",
        max_bytes=MAX_PROOF_BYTES,
        uploaded_by=ctx.user_id,
    )
    p = TaxProof(
        tenant_id=ctx.tenant_id,
        declaration_id=d.id,
        employee_id=d.employee_id,
        item_id=item_id,
        file_id=f.id,
        amount=amount,
        note=(note or "").strip() or None,
        uploaded_by=ctx.user_id,
        history=[{"at": _now().isoformat(), "action": "uploaded", "amount": str(amount)}],
    )
    db.add(p)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="tax_proof.uploaded",
        resource_type="tax_proof",
        resource_id=p.id,
        metadata={"financial_year": financial_year, "item_id": str(item_id)},
    )
    db.commit()
    label = db.scalar(select(TaxDeclarationItem.label).where(TaxDeclarationItem.id == item_id))
    return _proof_out(p, f, label)


def list_proofs(
    db: Session,
    ctx: AuthContext,
    *,
    declaration_id: uuid.UUID | None = None,
    status: str | None = None,
    mine: bool = False,
) -> list[dict[str, Any]]:
    stmt = (
        select(TaxProof, StoredFile, TaxDeclarationItem.label)
        .join(StoredFile, StoredFile.id == TaxProof.file_id)
        .join(TaxDeclarationItem, TaxDeclarationItem.id == TaxProof.item_id)
        .where(TaxProof.tenant_id == ctx.tenant_id)
    )
    if mine or not _reviewer(ctx):
        if ctx.employee_id is None:
            return []
        stmt = stmt.where(TaxProof.employee_id == ctx.employee_id)
    if declaration_id:
        stmt = stmt.where(TaxProof.declaration_id == declaration_id)
    if status:
        stmt = stmt.where(TaxProof.status == status)
    rows = db.execute(stmt.order_by(TaxProof.created_at.desc()).limit(500)).all()
    return [_proof_out(p, f, label) for p, f, label in rows]


def proof_file(db: Session, ctx: AuthContext, proof_id: uuid.UUID) -> tuple[bytes, StoredFile]:
    p = db.scalar(select(TaxProof).where(TaxProof.id == proof_id, TaxProof.tenant_id == ctx.tenant_id))
    if p is None or not (_reviewer(ctx) or p.employee_id == ctx.employee_id):
        raise NotFoundError("Proof not found")
    got = file_service.read(db, ctx.tenant_id, p.file_id)
    if got is None:
        raise NotFoundError("File not found")
    data, f = got
    file_service.ensure_servable(f)
    if p.employee_id != ctx.employee_id:
        audit_service.record(db, ctx=ctx, action="tax_proof.viewed", resource_type="tax_proof", resource_id=p.id)
        db.commit()
    return data, f


def review_proof(
    db: Session, ctx: AuthContext, proof_id: uuid.UUID, approve: bool, reason: str | None
) -> dict[str, Any]:
    if not _reviewer(ctx):
        raise PermissionDeniedError("You cannot review proofs")
    p = db.scalar(
        select(TaxProof).where(TaxProof.id == proof_id, TaxProof.tenant_id == ctx.tenant_id).with_for_update()
    )
    if p is None:
        raise NotFoundError("Proof not found")
    if p.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot review your own proof", code="self_approval")
    if p.status != "pending":
        raise ConflictError("This proof was already reviewed; the employee can upload a new one", code="reviewed")
    f = db.get(StoredFile, p.file_id)
    if approve and not (f and file_service.is_servable(f)):
        raise ConflictError("The file has not passed the virus scan yet", code="file_not_clean")
    if not approve and not (reason and reason.strip()):
        raise ValidationFailedError("Give a reason for rejecting")
    p.status = "approved" if approve else "rejected"
    p.reviewed_by, p.reviewed_at = ctx.user_id, _now()
    p.rejection_reason = None if approve else reason.strip()[:500]  # type: ignore[union-attr]
    p.history = [
        *(p.history or []),
        {"at": _now().isoformat(), "action": p.status, "by": str(ctx.user_id), "reason": p.rejection_reason},
    ]
    audit_service.record(db, ctx=ctx, action=f"tax_proof.{p.status}", resource_type="tax_proof", resource_id=p.id)
    db.commit()
    label = db.scalar(select(TaxDeclarationItem.label).where(TaxDeclarationItem.id == p.item_id))
    return _proof_out(p, f, label)


# --- Projection ---------------------------------------------------------------------------------


def _salary_rates(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, day: date) -> dict[str, Decimal]:
    cfg = db.scalar(
        select(SalaryConfiguration)
        .where(
            SalaryConfiguration.tenant_id == tenant_id,
            SalaryConfiguration.employee_id == employee_id,
            SalaryConfiguration.effective_from <= day,
        )
        .order_by(SalaryConfiguration.effective_from.desc())
        .limit(1)
    )
    out: dict[str, Decimal] = {"taxable": ZERO, "basic_da": ZERO, "hra": ZERO}
    if cfg is None:
        return out
    rows = db.execute(
        select(SalaryComponentLine, PayComponent)
        .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
        .where(SalaryComponentLine.salary_configuration_id == cfg.id)
    ).all()
    lines = tuple(
        ComponentLine(
            c.code,
            c.name,
            c.kind,
            c.calculation,
            ln.amount,
            ln.percent,
            c.prorated,
            c.is_basic,
            c.is_statutory,
            c.display_order,
        )
        for ln, c in rows
    )
    monthly, _ = monthly_amounts(lines)
    meta = {c.code: c for _, c in rows}
    for code, amount in monthly.items():
        c = meta[code]
        if c.kind != "earning":
            continue
        if c.taxable:
            out["taxable"] += amount
        for b in ("basic_da", "hra"):
            if b in (c.statutory_bases or []):
                out[b] += amount
    return out


def projection(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, financial_year: str, today: date
) -> dict[str, Any]:
    if not (ctx.employee_id == employee_id or _reviewer(ctx) or ctx.has(Perm.STATUTORY_READ)):
        raise PermissionDeniedError("You cannot view this projection")
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    rule = db.scalar(
        select(StatutoryRuleSet).where(
            StatutoryRuleSet.tenant_id == ctx.tenant_id,
            StatutoryRuleSet.kind == "income_tax",
            StatutoryRuleSet.status == "approved",
            StatutoryRuleSet.financial_year == financial_year,
        )
    )
    if rule is None:
        return {
            "available": False,
            "financial_year": financial_year,
            "reason": f"No approved income-tax rule for {financial_year}. Estimates are not shown until the "
            "company's compliance approver approves the year's rule.",
        }
    params = parse_params("income_tax", rule.params)
    sc = StatutoryContribution
    ytd: dict[str, Decimal] = {}
    paid_months = 0
    for kind, amount, base, months in db.execute(
        select(sc.kind, func.sum(sc.employee_amount), func.sum(sc.wage_base), func.count(func.distinct(sc.period_id)))
        .join(PayrollRun, PayrollRun.id == sc.run_id)
        .where(
            sc.tenant_id == ctx.tenant_id,
            sc.employee_id == emp.id,
            sc.financial_year == financial_year,
            PayrollRun.status.in_(LOCKED),
        )
        .group_by(sc.kind)
    ).all():
        ytd[kind] = Decimal(amount or 0)
        if kind == "tds":
            ytd["taxable"] = Decimal(base or 0)
            paid_months = int(months)
    remaining = max(0, 12 - paid_months)
    fy_start = date(int(financial_year[:4]), 4, 1)
    rates = _salary_rates(db, ctx.tenant_id, emp.id, max(today, fy_start))
    profile = db.scalar(select(EmployeeStatutoryProfile).where(EmployeeStatutoryProfile.employee_id == emp.id))
    d = db.scalar(
        select(TaxDeclaration).where(
            TaxDeclaration.employee_id == emp.id, TaxDeclaration.financial_year == financial_year
        )
    )
    declared: dict[str, Decimal] = {}
    approved: dict[str, Decimal] = {}
    if d is not None:
        for section, amount, ok in db.execute(
            select(TaxDeclarationItem.section, TaxDeclarationLine.amount, TaxDeclarationLine.approved_amount)
            .join(TaxDeclarationItem, TaxDeclarationItem.id == TaxDeclarationLine.item_id)
            .where(TaxDeclarationLine.declaration_id == d.id, TaxDeclarationItem.section.is_not(None))
        ).all():
            declared[section] = declared.get(section, ZERO) + Decimal(amount)
            if ok is not None and d.status == "approved":
                approved[section] = approved.get(section, ZERO) + Decimal(ok)
    prev = (d.previous_employer or {}) if d else {}
    rent_rows = (d.rent or []) if d else []
    rent = sum(
        (Decimal(str(r["monthly_rent"])) * _fy_months(financial_year, r["from"], r["to"]) for r in rent_rows), ZERO
    )
    home_loan = Decimal(str((d.home_loan or {}).get("annual_interest") or 0)) if d else ZERO
    is_approved = bool(d and d.status == "approved")
    pt_annual = ytd.get("pt", ZERO) * 12 / paid_months if paid_months and ytd.get("pt") else ZERO
    salary = ytd.get("taxable", ZERO) + rates["taxable"] * remaining
    fy_end = date(int(financial_year[:4]) + 1, 3, 31)
    scenarios: dict[str, Any] = {}
    for label, sections, counted in (("as_declared", declared, True), ("as_approved", approved, is_approved)):
        per_regime = {}
        for regime in params.regimes:
            inp = income_tax.AnnualInputs(
                regime=regime,
                salary=salary,
                previous_employer_salary=Decimal(str(prev.get("salary") or 0)) if counted else ZERO,
                basic_da=rates["basic_da"] * 12,
                hra_received=rates["hra"] * 12,
                rent_paid=rent if counted else ZERO,
                metro=any(r.get("metro") for r in rent_rows) if rent_rows else bool(profile and profile.metro_city),
                professional_tax=pt_annual,
                home_loan_interest=home_loan if counted else ZERO,
                deductions=dict(sections),
                age=age_on(emp.date_of_birth, fy_end),
            )
            t = income_tax.annual_tax(params, inp)
            monthly = income_tax.monthly_tds(
                annual=t.total,
                deducted_so_far=ytd.get("tds", ZERO),
                previous_employer_tds=Decimal(str(prev.get("tds") or 0)) if counted else ZERO,
                months_remaining=max(remaining, 1),
            )
            per_regime[regime] = t.as_dict() | {"monthly_tds": str(monthly), "messages": t.messages}
        scenarios[label] = per_regime
    selected = (
        (d.regime if d and d.regime else None) or (profile.tax_regime if profile else None) or params.default_regime
    )
    return {
        "available": True,
        "financial_year": financial_year,
        "legal_framework": params.legal_framework,
        "rule_id": rule.id,
        "selected_regime": selected,
        "declaration_status": d.status if d else None,
        "paid_months": paid_months,
        "remaining_months": remaining,
        "taxable_paid": str(to_paise(ytd.get("taxable", ZERO))),
        "tds_deducted": str(to_paise(ytd.get("tds", ZERO))),
        "monthly_taxable_salary": str(to_paise(rates["taxable"])),
        "scenarios": scenarios,
        "note": "An estimate from approved payroll so far and the current salary. Payroll TDS uses only "
        "approved declaration amounts.",
    }
