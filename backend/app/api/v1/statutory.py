"""Indian statutory payroll (Phase 2): compliance rule versions, employee statutory profiles,
statutory registers and filing-preparation exports, investment proofs and tax projections.

- ``/payroll/compliance``: effective-dated rule versions (PF, ESI, PT, LWF, income tax) with
  official sources and four-eyes approval. Nothing is calculated from a rule until it is approved.
- ``/payroll/statutory``: employee statutory profiles (identifiers masked; reveal is audited),
  the period dashboard and the PF / ESI / professional-tax / LWF / TDS registers and exports.
- ``/payroll/tax``: investment proofs (employee upload, reviewer verification) and projections.

Permissions are checked in the services; the routers add feature gates and coarse checks.
"""

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_any, require_feature
from app.billing.features import PAYROLL, TAX_MANAGEMENT
from app.core.errors import NotFoundError, PayloadTooLargeError, ValidationFailedError
from app.core.http import file_response
from app.core.permissions import Perm
from app.services import (
    report_exports,
    statutory_profile_service,
    statutory_reports_service,
    statutory_rules_service,
    statutory_validation_service,
    tax_service,
    workflow_service,
)
from app.statutory.rules import KINDS

P = Perm
FY = Annotated[str, Query(pattern=r"^20[0-9]{2}-[0-9]{2}$")]
read_feature = [Depends(require_feature(PAYROLL))]
write_feature = [Depends(require_feature(PAYROLL, write=True))]

compliance = APIRouter(
    prefix="/payroll/compliance",
    tags=["statutory compliance"],
    dependencies=[
        *read_feature,
        Depends(require_any(P.STATUTORY_READ, P.COMPLIANCE_MANAGE, P.COMPLIANCE_APPROVE, P.COMPLIANCE_VALIDATE)),
    ],
)
statutory = APIRouter(prefix="/payroll/statutory", tags=["statutory payroll"], dependencies=read_feature)
tax = APIRouter(
    prefix="/payroll/tax", tags=["income tax"], dependencies=[*read_feature, Depends(require_feature(TAX_MANAGEMENT))]
)


# --- Compliance rules -------------------------------------------------------------------------


class Source(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    url: str = Field(max_length=500, pattern=r"^https://")
    reference: str | None = Field(default=None, max_length=300)
    verified_on: date | None = None


class RuleWrite(BaseModel):
    kind: Literal["pf", "esi", "pt", "lwf", "income_tax", "gratuity"]
    jurisdiction: str = Field(min_length=2, max_length=5)
    name: str = Field(min_length=3, max_length=150)
    effective_from: date | None = None  # income tax: derived from financial_year
    effective_until: date | None = None
    financial_year: str | None = Field(default=None, pattern=r"^20[0-9]{2}-[0-9]{2}$")
    params: dict[str, Any]
    sources: list[Source] = Field(default_factory=list, max_length=20)
    unconfirmed: list[str] = Field(default_factory=list, max_length=50)


class RuleUpdate(BaseModel):
    jurisdiction: str | None = Field(default=None, min_length=2, max_length=5)
    name: str | None = Field(default=None, min_length=3, max_length=150)
    effective_from: date | None = None
    effective_until: date | None = None
    financial_year: str | None = Field(default=None, pattern=r"^20[0-9]{2}-[0-9]{2}$")
    params: dict[str, Any] | None = None
    sources: list[Source] | None = Field(default=None, max_length=20)
    unconfirmed: list[str] | None = Field(default=None, max_length=50)
    version: int | None = None


class RuleDecision(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=1000)


class RuleEnd(BaseModel):
    effective_until: date | None = None
    retire: bool = False


def _rule_data(body: BaseModel) -> dict[str, Any]:
    data = body.model_dump(exclude_unset=True, exclude={"version"}, mode="python")
    if "sources" in data and data["sources"] is not None:
        data["sources"] = [
            {**s, "verified_on": s["verified_on"].isoformat() if s.get("verified_on") else None}
            for s in data["sources"]
        ]
    return data


@compliance.get("/rules")
def list_rules(
    db: DB,
    ctx: Auth,
    kind: Annotated[str | None, Query(pattern="^(" + "|".join(KINDS) + ")$")] = None,
    status: str | None = None,
):
    return statutory_rules_service.list_rules(db, ctx, kind=kind, status=status)


@compliance.get("/templates")
def list_templates(ctx: Auth):
    return statutory_rules_service.list_templates(ctx)


@compliance.post("/templates/{key}/import", status_code=201, dependencies=write_feature)
def import_template(key: str, db: DB, ctx: Auth):
    return statutory_rules_service.import_template(db, ctx, key)


@compliance.get("/rules/{rule_id}")
def get_rule(rule_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_rules_service.get_rule(db, ctx, rule_id)


@compliance.post("/rules", status_code=201, dependencies=write_feature)
def create_rule(body: RuleWrite, db: DB, ctx: Auth):
    data = _rule_data(body)
    if body.kind != "income_tax" and body.effective_from is None:
        raise ValidationFailedError("Give the date the rule takes effect", details=[{"field": "effective_from"}])
    return statutory_rules_service.create_rule(db, ctx, data)


@compliance.patch("/rules/{rule_id}", dependencies=write_feature)
def update_rule(rule_id: uuid.UUID, body: RuleUpdate, db: DB, ctx: Auth):
    return statutory_rules_service.update_rule(db, ctx, rule_id, _rule_data(body), body.version)


@compliance.post("/rules/{rule_id}/submit", dependencies=write_feature)
def submit_rule(rule_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_rules_service.submit_rule(db, ctx, rule_id)


@compliance.post("/rules/{rule_id}/decision", dependencies=write_feature)
def decide_rule(rule_id: uuid.UUID, body: RuleDecision, db: DB, ctx: Auth):
    return statutory_rules_service.decide_rule(db, ctx, rule_id, body.approve, body.note)


@compliance.post("/rules/{rule_id}/end", dependencies=write_feature)
def end_rule(rule_id: uuid.UUID, body: RuleEnd, db: DB, ctx: Auth):
    return statutory_rules_service.end_rule(db, ctx, rule_id, body.effective_until, retire=body.retire)


# --- Statutory validation (Phase 18) ---------------------------------------------------------


class CaseWrite(BaseModel):
    kind: Literal["pf", "esi", "pt", "lwf", "gratuity"]
    jurisdiction: str = Field(min_length=2, max_length=2)
    name: str = Field(min_length=3, max_length=150)
    inputs: dict[str, Any]
    expected: dict[str, Any]
    source: str = Field(min_length=5, max_length=500)


class CaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=150)
    inputs: dict[str, Any] | None = None
    expected: dict[str, Any] | None = None
    source: str | None = Field(default=None, min_length=5, max_length=500)


class Evidence(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    url: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    reference: str | None = Field(default=None, max_length=300)


class ValidationWrite(BaseModel):
    outcome: Literal["validated", "rejected"]
    validation_run_id: uuid.UUID | None = None
    validator_name: str = Field(min_length=3, max_length=150)
    qualification: str = Field(min_length=2, max_length=200)
    organisation: str | None = Field(default=None, max_length=200)
    scope: str = Field(min_length=10, max_length=1000)
    evidence: list[Evidence] = Field(min_length=1, max_length=20)


class Revoke(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class Production(BaseModel):
    enable: bool
    note: str = Field(min_length=5, max_length=500)


@compliance.get("/validation")
def validation_status(db: DB, ctx: Auth):
    """Per approved rule version in force: validation state, last run and the expert's record."""
    return statutory_validation_service.status(db, ctx)


@compliance.get("/validation/export")
def validation_export(db: DB, ctx: Auth, format: Literal["csv", "xlsx", "pdf"] = "csv"):
    rows = statutory_validation_service.report_rows(db, ctx)
    columns = list(rows[0]) if rows else ["Kind", "Jurisdiction", "Rule", "State"]
    data, _ = report_exports.write(
        format, "Statutory rule validation", columns, ([r.get(c, "") for c in columns] for r in rows), 5000
    )
    return file_response(data, report_exports.CONTENT_TYPES[format], f"statutory-validation.{format}")


@compliance.get("/validation/cases")
def list_cases(
    db: DB,
    ctx: Auth,
    kind: Annotated[str | None, Query(pattern="^(pf|esi|pt|lwf|gratuity)$")] = None,
    jurisdiction: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
    status: Annotated[str | None, Query(pattern="^(active|retired)$")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return statutory_validation_service.list_cases(
        db, ctx, kind=kind, jurisdiction=jurisdiction, status=status, page=page, page_size=page_size
    )


@compliance.post("/validation/cases", status_code=201, dependencies=write_feature)
def create_case(body: CaseWrite, db: DB, ctx: Auth):
    return statutory_validation_service.create_case(db, ctx, body.model_dump())


@compliance.patch("/validation/cases/{case_id}", dependencies=write_feature)
def update_case(case_id: uuid.UUID, body: CaseUpdate, db: DB, ctx: Auth):
    return statutory_validation_service.update_case(db, ctx, case_id, body.model_dump(exclude_unset=True))


@compliance.post("/validation/cases/{case_id}/retire", dependencies=write_feature)
def retire_case(case_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_validation_service.retire_case(db, ctx, case_id)


@compliance.post("/rules/{rule_id}/validation-runs", status_code=201, dependencies=write_feature)
def run_cases(rule_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_validation_service.run_cases(db, ctx, rule_id)


@compliance.get("/rules/{rule_id}/validation-runs")
def list_runs(
    rule_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return statutory_validation_service.list_runs(db, ctx, rule_id, page, page_size)


@compliance.post("/rules/{rule_id}/validations", status_code=201, dependencies=write_feature)
def record_validation(rule_id: uuid.UUID, body: ValidationWrite, db: DB, ctx: Auth):
    return statutory_validation_service.record_validation(db, ctx, rule_id, body.model_dump(mode="json"))


@compliance.post("/validations/{validation_id}/revoke", dependencies=write_feature)
def revoke_validation(validation_id: uuid.UUID, body: Revoke, db: DB, ctx: Auth):
    return statutory_validation_service.revoke_validation(db, ctx, validation_id, body.reason)


@compliance.post("/validation/production", dependencies=write_feature)
def set_production(body: Production, db: DB, ctx: Auth):
    """Switch production use of calculated statutory figures on (needs every rule validated) or off.
    Never changes past payroll runs."""
    return statutory_validation_service.set_production(db, ctx, body.enable, body.note)


# --- Employee statutory profiles -----------------------------------------------------------


class ProfileWrite(BaseModel):
    pan: str | None = Field(default=None, max_length=20)
    uan: str | None = Field(default=None, max_length=20)
    esi_number: str | None = Field(default=None, max_length=25)
    pf_status: Literal["auto", "member", "excluded"] | None = None
    eps: Literal["auto", "yes", "no"] | None = None
    pf_on_actual_wages: bool | None = None
    vpf_percent: Annotated[Any, Field(default=None)] = None
    pf_joined_on: date | None = None
    previous_pf_member: bool | None = None
    previous_pf_exit_date: date | None = None
    esi_status: Literal["auto", "covered", "exempt"] | None = None
    esi_disability: bool | None = None
    work_state: str | None = Field(default=None, max_length=5)
    pt_exempt: bool | None = None
    pt_exempt_reason: str | None = Field(default=None, max_length=300)
    lwf_exempt: bool | None = None
    tax_regime: Literal["old", "new"] | None = None
    metro_city: bool | None = None
    version: int | None = None


class Reveal(BaseModel):
    identifier: Literal["pan", "uan", "esi_number"]
    reason: str = Field(min_length=5, max_length=300)


@statutory.get("/profiles")
def list_profiles(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    missing: Literal["pan", "uan", "profile"] | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return statutory_profile_service.list_profiles(db, ctx, q=q, missing=missing, page=page, page_size=page_size)


@statutory.get("/profiles/me")
def my_profile(db: DB, ctx: Auth):
    if ctx.employee_id is None:
        raise NotFoundError("No employee record")
    return statutory_profile_service.get_profile(db, ctx, ctx.employee_id)


@statutory.get("/profiles/{employee_id}")
def get_profile(employee_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_profile_service.get_profile(db, ctx, employee_id)


@statutory.put("/profiles/{employee_id}", dependencies=write_feature)
def save_profile(employee_id: uuid.UUID, body: ProfileWrite, db: DB, ctx: Auth):

    data = body.model_dump(exclude_unset=True, exclude={"version"})
    if "vpf_percent" in data:
        try:
            v = Decimal(str(data["vpf_percent"] if data["vpf_percent"] is not None else "0"))
        except InvalidOperation:
            raise ValidationFailedError("VPF percent must be a number") from None
        if not (Decimal("0") <= v <= Decimal("88")):
            raise ValidationFailedError("VPF percent must be between 0 and 88")
        data["vpf_percent"] = v
    for flag in ("pf_on_actual_wages", "previous_pf_member", "esi_disability", "pt_exempt", "lwf_exempt", "metro_city"):
        if flag in data and data[flag] is None:
            data[flag] = False
    for choice, default in (("pf_status", "auto"), ("eps", "auto"), ("esi_status", "auto")):
        if choice in data and data[choice] is None:
            data[choice] = default
    if data.get("work_state"):
        data["work_state"] = data["work_state"].upper()
    return statutory_profile_service.save_profile(db, ctx, employee_id, data, body.version)


@statutory.post("/profiles/{employee_id}/reveal")
def reveal(employee_id: uuid.UUID, body: Reveal, db: DB, ctx: Auth):
    return statutory_profile_service.reveal(db, ctx, employee_id, body.identifier, body.reason)


# --- Dashboard and registers ---------------------------------------------------------------

ReportName = Literal["pf", "esi", "professional-tax", "lwf", "tds"]


@statutory.get("/summary")
def summary(period_id: uuid.UUID, db: DB, ctx: Auth):
    return statutory_reports_service.summary(db, ctx, period_id)


@statutory.get("/{report}")
def register(
    report: ReportName,
    period_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return statutory_reports_service.register(db, ctx, period_id, report, page, page_size)


@statutory.get("/{report}/export")
def export(
    report: ReportName,
    period_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    format: Literal["csv", "xlsx", "pdf"] = "csv",
    full_identifiers: bool = False,
):
    """Filing-preparation data (not an official filing format). Full PAN/UAN/ESI numbers need
    ``payroll:statutory:manage`` and are audited."""
    data, name = statutory_reports_service.export(db, ctx, period_id, report, format, full_identifiers)
    return file_response(data, report_exports.CONTENT_TYPES[format], name)


@tax.get("/annual")
def annual(
    db: DB,
    ctx: Auth,
    financial_year: FY,
    quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    format: Literal["csv", "xlsx", "pdf"] | None = None,
    full_identifiers: bool = False,
):
    """Form 16 Part B / Form 24Q preparation data from approved payroll (not the official formats)."""
    out = statutory_reports_service.annual(db, ctx, financial_year, quarter, format, full_identifiers)
    if format is None:
        return out
    data, name = out
    return file_response(data, report_exports.CONTENT_TYPES[format], name)


# --- Investment proofs and projections -------------------------------------------------------


class ProofReview(BaseModel):
    approve: bool
    reason: str | None = Field(default=None, max_length=500)


@tax.post("/proofs", status_code=201, dependencies=write_feature)
async def upload_proof(
    db: DB,
    ctx: Auth,
    file: Annotated[UploadFile, File()],
    financial_year: Annotated[str, Form(pattern=r"^20[0-9]{2}-[0-9]{2}$")],
    item_id: Annotated[uuid.UUID, Form()],
    amount: Annotated[str, Form(max_length=20, pattern=r"^[0-9]{1,12}(\.[0-9]{1,2})?$")],
    note: Annotated[str | None, Form(max_length=300)] = None,
):
    """A PDF or image up to 5 MB, checked by content and virus-scanned before anyone can open it."""

    data = await file.read(tax_service.MAX_PROOF_BYTES + 1)
    if len(data) > tax_service.MAX_PROOF_BYTES:
        raise PayloadTooLargeError("The file must be at most 5 MB")
    return tax_service.upload_proof(
        db,
        ctx,
        financial_year=financial_year,
        item_id=item_id,
        amount=Decimal(amount),
        note=note,
        data=data,
        filename=file.filename,
    )


@tax.get("/proofs")
def list_proofs(
    db: DB,
    ctx: Auth,
    declaration_id: uuid.UUID | None = None,
    status: Literal["pending", "approved", "rejected"] | None = None,
    mine: bool = False,
):
    return tax_service.list_proofs(db, ctx, declaration_id=declaration_id, status=status, mine=mine)


@tax.get("/proofs/{proof_id}/file")
def proof_file(proof_id: uuid.UUID, db: DB, ctx: Auth):
    data, f = tax_service.proof_file(db, ctx, proof_id)
    return file_response(data, f.content_type, f.original_name or "proof")


@tax.post("/proofs/{proof_id}/review", dependencies=write_feature)
def review_proof(proof_id: uuid.UUID, body: ProofReview, db: DB, ctx: Auth):
    return tax_service.review_proof(db, ctx, proof_id, body.approve, body.reason)


@tax.get("/calculations/me")
def my_projection(db: DB, ctx: Auth, financial_year: FY):
    if ctx.employee_id is None:
        raise NotFoundError("No employee record")
    return tax_service.projection(
        db, ctx, ctx.employee_id, financial_year, workflow_service.company_today(db, ctx.tenant_id)
    )


@tax.get("/calculations/{employee_id}")
def projection(employee_id: uuid.UUID, db: DB, ctx: Auth, financial_year: FY):
    return tax_service.projection(
        db, ctx, employee_id, financial_year, workflow_service.company_today(db, ctx.tenant_id)
    )
