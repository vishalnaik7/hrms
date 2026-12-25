"""Statutory payroll validation (Phase 18).

The product ships **no** statutory rates, slabs or legal rules: rule versions are entered with
their sources and approved under four eyes (``statutory_rules_service``). This module adds the
evidence that a version computes what an authoritative source says it should, and a separate,
named compliance expert's sign-off, before calculated statutory figures may be used as
production payroll figures.

- **Validation cases**: worked examples a person enters from an authoritative source (inputs for
  one engine and the expected figures, with the source quoted). The product never supplies the
  expected values.
- **Validation runs**: the active cases of a rule's kind and jurisdiction executed through the real
  engines (``app.statutory.*`` / ``app.settlement.fnf.gratuity``) with that rule version's
  parameters. Results are stored as they came out.
- **Expert validation**: a record by a holder of ``payroll:compliance:validate`` who neither drafted,
  submitted nor approved the rule, naming the expert, their qualification, the scope and evidence.
  For kinds with an engine, ``validated`` needs a passing run on the same parameters. A
  validation can be revoked. It records a person's statement; the product does not certify
  legal compliance.
- **Production enablement**: ``payroll_settings.statutory_production_enabled`` can be switched on
  only by a validator, and only while every current approved rule version has a validation.
  Calculated runs are labelled ``validated`` or ``unvalidated`` when they are calculated; locked
  history is never recalculated or relabelled by anything here.
"""

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    StatutoryRuleSet,
    StatutoryRuleValidation,
    StatutoryValidationCase,
    StatutoryValidationRun,
)
from app.models.statutory import VALIDATION_KINDS
from app.services import approval_service, audit_service
from app.statutory import esi, lwf, pf, pt
from app.statutory.rules import NATIONAL, STATE_KINDS, STATES, RuleParamsError, parse_params

DISCLAIMER = (
    "Validation records named people's statements and the results of worked examples they entered "
    "from the sources they cite. It is not a certification of legal compliance by this product."
)


def _now() -> datetime:
    return datetime.now(UTC)


def _need(ctx: AuthContext, *perms: Perm) -> None:
    if not any(ctx.has(p) for p in perms):
        raise PermissionDeniedError("You do not have permission for statutory validation")


# --- Engine inputs per kind ---------------------------------------------------------------------


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


Money = Field(ge=0, max_digits=14, decimal_places=2)


class PFProfileIn(_In):
    status: Literal["auto", "member", "excluded"] = "auto"
    eps: Literal["auto", "yes", "no"] = "auto"
    on_actual_wages: bool = False
    vpf_percent: Decimal = Field(default=Decimal(0), ge=0, le=100)
    date_of_birth: date | None = None


class PFInputs(_In):
    period_start: date
    period_end: date
    contractual_wage: Decimal = Money
    earned_wage: Decimal = Money
    profile: PFProfileIn = Field(default_factory=PFProfileIn)


class ESIProfileIn(_In):
    status: Literal["auto", "covered", "exempt"] = "auto"
    disability: bool = False


class ESIInputs(_In):
    period_start: date
    coverage_wage_rate: Decimal = Money
    wages: Decimal = Money
    overtime: Decimal = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)
    payable_days: Decimal = Field(ge=0, le=31)
    profile: ESIProfileIn = Field(default_factory=ESIProfileIn)


class PTInputs(_In):
    wages: Decimal = Money
    month: int = Field(ge=1, le=12)
    gender: Literal["male", "female", "other"] | None = None
    year_to_date: Decimal = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)


class LWFInputs(_In):
    wages: Decimal = Money
    month: int = Field(ge=1, le=12)


class GratuityInputs(_In):
    start: date
    end: date
    exit_reason: Literal["death", "disablement", "retirement", "termination", "resignation"] | None = None
    disablement: bool = False
    fixed_term: bool = False
    monthly_wage: Decimal = Money


INPUTS: dict[str, type[_In]] = {
    "pf": PFInputs,
    "esi": ESIInputs,
    "pt": PTInputs,
    "lwf": LWFInputs,
    "gratuity": GratuityInputs,
}
# Outputs a case may state an expected value for (bool or money).
OUTPUTS: dict[str, dict[str, str]] = {
    "pf": {
        "member": "bool",
        "epf_wages": "money",
        "eps_wages": "money",
        "edli_wages": "money",
        "employee": "money",
        "vpf": "money",
        "employer_epf": "money",
        "employer_eps": "money",
        "edli": "money",
        "admin": "money",
    },
    "esi": {"covered": "bool", "wages": "money", "employee": "money", "employer": "money"},
    "pt": {"amount": "money"},
    "lwf": {"applies": "bool", "employee": "money", "employer": "money"},
    "gratuity": {"eligible": "bool", "eligible_years": "money", "calculated": "money", "amount": "money"},
}


def _parse_inputs(kind: str, inputs: dict[str, Any]) -> _In:
    try:
        model = INPUTS[kind].model_validate(inputs)
    except ValidationError as exc:
        raise ValidationFailedError(
            "The case inputs are not valid for this kind",
            details=[
                {"field": "inputs." + ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()
            ],
        ) from None
    if isinstance(model, PFInputs) and model.period_end < model.period_start:
        raise ValidationFailedError("period_end is before period_start", details=[{"field": "inputs.period_end"}])
    if isinstance(model, GratuityInputs) and model.end < model.start:
        raise ValidationFailedError("The service end is before its start", details=[{"field": "inputs.end"}])
    return model


def _clean_expected(kind: str, expected: dict[str, Any]) -> dict[str, Any]:
    allowed = OUTPUTS[kind]
    if not expected:
        raise ValidationFailedError("State at least one expected figure", details=[{"field": "expected"}])
    out: dict[str, Any] = {}
    for key, value in expected.items():
        if key not in allowed:
            raise ValidationFailedError(
                f"Unknown output '{key}' for {kind}",
                details=[{"field": f"expected.{key}", "message": "Allowed: " + ", ".join(allowed)}],
            )
        if allowed[key] == "bool":
            if not isinstance(value, bool):
                raise ValidationFailedError(f"'{key}' must be true or false", details=[{"field": f"expected.{key}"}])
            out[key] = value
        else:
            try:
                d = Decimal(str(value))
            except InvalidOperation:
                d = Decimal("NaN")
            if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.01")):
                raise ValidationFailedError(
                    f"'{key}' must be an amount with at most two decimals", details=[{"field": f"expected.{key}"}]
                )
            out[key] = str(d.quantize(Decimal("0.01")))
    return out


def _execute(kind: str, params: Any, inputs: _In, rule_id: str) -> dict[str, Any]:
    """Run one engine and return its comparable outputs."""
    if isinstance(inputs, PFInputs):
        p = inputs.profile
        r = pf.calculate(
            period_start=inputs.period_start,
            period_end=inputs.period_end,
            contractual_wage=inputs.contractual_wage,
            earned_wage=inputs.earned_wage,
            slices=[pf.RuleSlice(inputs.period_start, inputs.period_end, params, rule_id)],
            profile=pf.PFProfile(p.status, p.eps, p.on_actual_wages, p.vpf_percent, p.date_of_birth),
        )
        values: dict[str, Any] = {k: getattr(r, k) for k in OUTPUTS["pf"]}
    elif isinstance(inputs, ESIInputs):
        r2 = esi.calculate(
            params=params,
            period_start=inputs.period_start,
            coverage_wage_rate=inputs.coverage_wage_rate,
            wages=inputs.wages,
            overtime=inputs.overtime,
            payable_days=inputs.payable_days,
            profile=esi.ESIProfile(inputs.profile.status, inputs.profile.disability),
        )
        values = {k: getattr(r2, k) for k in OUTPUTS["esi"]}
    elif isinstance(inputs, PTInputs):
        r3 = pt.calculate(
            params=params,
            wages=inputs.wages,
            month=inputs.month,
            gender=inputs.gender,
            year_to_date=inputs.year_to_date,
        )
        values = {"amount": r3.amount}
    elif isinstance(inputs, LWFInputs):
        r4 = lwf.calculate(params=params, wages=inputs.wages, month=inputs.month)
        values = {k: getattr(r4, k) for k in OUTPUTS["lwf"]}
    else:
        from app.settlement.fnf import gratuity  # noqa: PLC0415 (settlement imports payroll services)

        assert isinstance(inputs, GratuityInputs)
        r5 = gratuity(
            params,
            start=inputs.start,
            end=inputs.end,
            exit_reason=inputs.exit_reason,
            disablement=inputs.disablement,
            fixed_term=inputs.fixed_term,
            monthly_wage=inputs.monthly_wage,
        )
        values = {k: getattr(r5, k) for k in OUTPUTS["gratuity"]}
    return {k: (v if isinstance(v, bool) else str(Decimal(v).quantize(Decimal("0.01")))) for k, v in values.items()}


def params_hash(r: StatutoryRuleSet) -> str:
    """Identifies what a validation covered: the rule's kind, jurisdiction, start and parameters."""
    raw = json.dumps(
        {"kind": r.kind, "jurisdiction": r.jurisdiction, "from": str(r.effective_from), "params": r.params},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


# --- Cases ------------------------------------------------------------------------------------------


def _case_out(c: StatutoryValidationCase) -> dict[str, Any]:
    return {
        "id": c.id,
        "kind": c.kind,
        "jurisdiction": c.jurisdiction,
        "name": c.name,
        "inputs": c.inputs,
        "expected": c.expected,
        "source": c.source,
        "status": c.status,
        "created_by": c.created_by,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


def _jurisdiction(kind: str, jurisdiction: str) -> str:
    j = jurisdiction.upper()
    if kind in STATE_KINDS and j not in STATES:
        raise ValidationFailedError(
            "Professional tax and LWF cases belong to a state", details=[{"field": "jurisdiction"}]
        )
    if kind not in STATE_KINDS and j != NATIONAL:
        raise ValidationFailedError(
            "This kind is national: jurisdiction must be IN", details=[{"field": "jurisdiction"}]
        )
    return j


def _case(db: Session, ctx: AuthContext, case_id: uuid.UUID, *, lock: bool = False) -> StatutoryValidationCase:
    stmt = select(StatutoryValidationCase).where(
        StatutoryValidationCase.id == case_id, StatutoryValidationCase.tenant_id == ctx.tenant_id
    )
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Validation case not found")
    return c


def list_cases(
    db: Session,
    ctx: AuthContext,
    *,
    kind: str | None = None,
    jurisdiction: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    _need(ctx, Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE)
    stmt = select(StatutoryValidationCase).where(StatutoryValidationCase.tenant_id == ctx.tenant_id)
    if kind:
        stmt = stmt.where(StatutoryValidationCase.kind == kind)
    if jurisdiction:
        stmt = stmt.where(StatutoryValidationCase.jurisdiction == jurisdiction.upper())
    if status:
        stmt = stmt.where(StatutoryValidationCase.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(StatutoryValidationCase.kind, StatutoryValidationCase.name)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {"items": [_case_out(c) for c in rows], "total": total, "page": page, "page_size": page_size}


def create_case(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_VALIDATE)
    kind = data["kind"]
    if kind not in VALIDATION_KINDS:
        raise ValidationFailedError("Unknown kind", details=[{"field": "kind"}])
    inputs = _parse_inputs(kind, data["inputs"])
    c = StatutoryValidationCase(
        tenant_id=ctx.tenant_id,
        kind=kind,
        jurisdiction=_jurisdiction(kind, data["jurisdiction"]),
        name=data["name"].strip(),
        inputs=inputs.model_dump(mode="json"),
        expected=_clean_expected(kind, data["expected"]),
        source=data["source"].strip(),
        created_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.validation_case_created",
        resource_type="statutory_validation_case",
        resource_id=c.id,
        metadata={"kind": c.kind, "jurisdiction": c.jurisdiction},
    )
    db.commit()
    return _case_out(c)


def update_case(db: Session, ctx: AuthContext, case_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_VALIDATE)
    c = _case(db, ctx, case_id, lock=True)
    if c.status != "active":
        raise ConflictError("A retired case cannot be edited", code="case_retired")
    if data.get("name") is not None:
        c.name = data["name"].strip()
    if data.get("source") is not None:
        c.source = data["source"].strip()
    if data.get("inputs") is not None:
        c.inputs = _parse_inputs(c.kind, data["inputs"]).model_dump(mode="json")
    if data.get("expected") is not None:
        c.expected = _clean_expected(c.kind, data["expected"])
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.validation_case_updated",
        resource_type="statutory_validation_case",
        resource_id=c.id,
        metadata={"fields": sorted(k for k, v in data.items() if v is not None)},
    )
    db.commit()
    return _case_out(c)


def retire_case(db: Session, ctx: AuthContext, case_id: uuid.UUID) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_VALIDATE)
    c = _case(db, ctx, case_id, lock=True)
    if c.status == "retired":
        raise ConflictError("The case is already retired", code="case_retired")
    c.status = "retired"
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.validation_case_retired",
        resource_type="statutory_validation_case",
        resource_id=c.id,
    )
    db.commit()
    return _case_out(c)


# --- Runs -------------------------------------------------------------------------------------------


def _rule(db: Session, ctx: AuthContext, rule_id: uuid.UUID) -> StatutoryRuleSet:
    r = db.scalar(
        select(StatutoryRuleSet).where(StatutoryRuleSet.id == rule_id, StatutoryRuleSet.tenant_id == ctx.tenant_id)
    )
    if r is None:
        raise NotFoundError("Rule version not found")
    return r


def _run_out(run: StatutoryValidationRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "rule_set_id": run.rule_set_id,
        "params_hash": run.params_hash,
        "total": run.total,
        "passed": run.passed,
        "failed": run.failed,
        "results": run.results,
        "run_by": run.run_by,
        "created_at": run.created_at,
    }


def run_cases(db: Session, ctx: AuthContext, rule_id: uuid.UUID) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE)
    r = _rule(db, ctx, rule_id)
    if r.kind not in VALIDATION_KINDS:
        raise ValidationFailedError(
            "Worked-example runs are available for PF, ESI, professional tax, LWF and gratuity rules",
            details=[{"field": "rule_id", "message": r.kind}],
        )
    if r.status == "retired":
        raise ConflictError("The rule version is retired", code="rule_retired")
    cases = list(
        db.scalars(
            select(StatutoryValidationCase)
            .where(
                StatutoryValidationCase.tenant_id == ctx.tenant_id,
                StatutoryValidationCase.kind == r.kind,
                StatutoryValidationCase.jurisdiction == r.jurisdiction,
                StatutoryValidationCase.status == "active",
            )
            .order_by(StatutoryValidationCase.name)
        )
    )
    if not cases:
        raise ValidationFailedError(
            "Add at least one validation case from an authoritative source for this kind and jurisdiction",
            details=[{"field": "cases", "message": "none"}],
        )
    try:
        params = parse_params(r.kind, r.params)
    except RuleParamsError:
        raise ValidationFailedError("The rule's parameters are not valid") from None
    results: list[dict[str, Any]] = []
    for c in cases:
        row: dict[str, Any] = {"case_id": str(c.id), "name": c.name, "expected": c.expected}
        try:
            actual = _execute(r.kind, params, INPUTS[r.kind].model_validate(c.inputs), str(r.id))
            diffs = {k: {"expected": v, "actual": actual.get(k)} for k, v in c.expected.items() if actual.get(k) != v}
            row |= {"actual": {k: actual[k] for k in c.expected}, "differences": diffs, "passed": not diffs}
        except Exception as exc:  # noqa: BLE001 — a failing engine is a failed case, recorded
            row |= {"actual": None, "differences": {}, "passed": False, "error": type(exc).__name__}
        results.append(row)
    passed = sum(1 for x in results if x["passed"])
    run = StatutoryValidationRun(
        tenant_id=ctx.tenant_id,
        rule_set_id=r.id,
        params_hash=params_hash(r),
        total=len(results),
        passed=passed,
        failed=len(results) - passed,
        results=results,
        run_by=ctx.user_id,
    )
    db.add(run)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.validation_run",
        resource_type="statutory_rule_set",
        resource_id=r.id,
        metadata={"run_id": str(run.id), "total": run.total, "passed": run.passed, "failed": run.failed},
    )
    db.commit()
    db.refresh(run)
    return _run_out(run)


def list_runs(db: Session, ctx: AuthContext, rule_id: uuid.UUID, page: int = 1, page_size: int = 20) -> dict[str, Any]:
    _need(ctx, Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE)
    r = _rule(db, ctx, rule_id)
    stmt = select(StatutoryValidationRun).where(
        StatutoryValidationRun.tenant_id == ctx.tenant_id, StatutoryValidationRun.rule_set_id == r.id
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(StatutoryValidationRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return {"items": [_run_out(x) for x in rows], "total": total, "page": page, "page_size": page_size}


# --- Expert validation ----------------------------------------------------------------------------


def _validation_out(v: StatutoryRuleValidation) -> dict[str, Any]:
    return {
        "id": v.id,
        "rule_set_id": v.rule_set_id,
        "validation_run_id": v.validation_run_id,
        "params_hash": v.params_hash,
        "outcome": v.outcome,
        "validator_user_id": v.validator_user_id,
        "validator_name": v.validator_name,
        "qualification": v.qualification,
        "organisation": v.organisation,
        "scope": v.scope,
        "evidence": v.evidence,
        "created_at": v.created_at,
        "revoked_at": v.revoked_at,
        "revoked_by": v.revoked_by,
        "revoke_reason": v.revoke_reason,
    }


def record_validation(db: Session, ctx: AuthContext, rule_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.COMPLIANCE_VALIDATE):
        raise PermissionDeniedError("Recording an expert validation needs the compliance validation permission")
    r = _rule(db, ctx, rule_id)
    approval_service.lock(db, ctx.tenant_id, r.id, "rule_validation")
    if r.status != "approved":
        raise ConflictError("Only an approved rule version can be validated", code="not_approved")
    if ctx.user_id in {r.created_by, r.submitted_by, r.approved_by}:
        raise PermissionDeniedError(
            "The expert validation must come from someone who did not draft, submit or approve the rule",
            code="self_validation",
        )
    outcome = data["outcome"]
    current = params_hash(r)
    run_id = data.get("validation_run_id")
    run = None
    if run_id is not None:
        run = db.scalar(
            select(StatutoryValidationRun).where(
                StatutoryValidationRun.id == run_id,
                StatutoryValidationRun.tenant_id == ctx.tenant_id,
                StatutoryValidationRun.rule_set_id == r.id,
            )
        )
        if run is None:
            raise NotFoundError("Validation run not found for this rule")
    passing = run is not None and run.params_hash == current and run.total > 0 and not run.failed
    if outcome == "validated" and r.kind in VALIDATION_KINDS and not passing:
        raise ConflictError(
            "A validation needs a run of worked examples on this rule version with every case passing",
            code="validation_run_required",
        )
    if outcome == "rejected" and not (data.get("scope") or "").strip():
        raise ValidationFailedError("Describe what was found", details=[{"field": "scope"}])
    v = StatutoryRuleValidation(
        tenant_id=ctx.tenant_id,
        rule_set_id=r.id,
        validation_run_id=run.id if run else None,
        params_hash=current,
        outcome=outcome,
        validator_user_id=ctx.user_id,
        validator_name=data["validator_name"].strip(),
        qualification=data["qualification"].strip(),
        organisation=(data.get("organisation") or "").strip() or None,
        scope=data["scope"].strip(),
        evidence=data.get("evidence") or [],
    )
    db.add(v)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.rule_validated" if outcome == "validated" else "statutory.rule_validation_rejected",
        resource_type="statutory_rule_set",
        resource_id=r.id,
        metadata={"validation_id": str(v.id), "run_id": str(run.id) if run else None},
    )
    db.commit()
    db.refresh(v)
    return _validation_out(v)


def revoke_validation(db: Session, ctx: AuthContext, validation_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not ctx.has(Perm.COMPLIANCE_VALIDATE):
        raise PermissionDeniedError("Revoking a validation needs the compliance validation permission")
    v = db.scalar(
        select(StatutoryRuleValidation)
        .where(StatutoryRuleValidation.id == validation_id, StatutoryRuleValidation.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if v is None:
        raise NotFoundError("Validation not found")
    if v.revoked_at is not None:
        raise ConflictError("The validation is already revoked", code="already_revoked")
    v.revoked_at, v.revoked_by, v.revoke_reason = _now(), ctx.user_id, reason.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.rule_validation_revoked",
        resource_type="statutory_rule_set",
        resource_id=v.rule_set_id,
        metadata={"validation_id": str(v.id)},
    )
    db.commit()
    return _validation_out(v)


def _current_validation(db: Session, r: StatutoryRuleSet) -> StatutoryRuleValidation | None:
    """The latest unrevoked decision on the rule's present parameters."""
    return db.scalar(
        select(StatutoryRuleValidation)
        .where(
            StatutoryRuleValidation.tenant_id == r.tenant_id,
            StatutoryRuleValidation.rule_set_id == r.id,
            StatutoryRuleValidation.revoked_at.is_(None),
            StatutoryRuleValidation.params_hash == params_hash(r),
        )
        .order_by(StatutoryRuleValidation.created_at.desc())
        .limit(1)
    )


def _state(db: Session, r: StatutoryRuleSet) -> str:
    v = _current_validation(db, r)
    if v is None:
        return "not_validated"
    return v.outcome  # validated | rejected


def _current_rules(db: Session, tenant_id: uuid.UUID, start: date, end: date) -> list[StatutoryRuleSet]:
    return list(
        db.scalars(
            select(StatutoryRuleSet)
            .where(
                StatutoryRuleSet.tenant_id == tenant_id,
                StatutoryRuleSet.status == "approved",
                StatutoryRuleSet.effective_from <= end,
                or_(StatutoryRuleSet.effective_until.is_(None), StatutoryRuleSet.effective_until >= start),
            )
            .order_by(StatutoryRuleSet.kind, StatutoryRuleSet.jurisdiction, StatutoryRuleSet.effective_from)
        )
    )


def label_for_period(db: Session, tenant_id: uuid.UUID, start: date, end: date) -> str:
    """``validated`` only when production use is enabled and every approved rule version in force in
    the period has a current expert validation; otherwise ``unvalidated``."""
    from app.services.payroll_service import settings_for  # noqa: PLC0415 (payroll imports this module)

    if not settings_for(db, tenant_id).statutory_production_enabled:
        return "unvalidated"
    rules = _current_rules(db, tenant_id, start, end)
    if not rules:
        return "unvalidated"
    return "validated" if all(_state(db, r) == "validated" for r in rules) else "unvalidated"


def status(db: Session, ctx: AuthContext, today: date | None = None) -> dict[str, Any]:
    _need(ctx, Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE)
    from app.services.payroll_service import settings_for  # noqa: PLC0415

    today = today or datetime.now(UTC).date()
    rules = _current_rules(db, ctx.tenant_id, today, date.max)
    items = []
    for r in rules:
        v = _current_validation(db, r)
        last = db.scalar(
            select(StatutoryValidationRun)
            .where(StatutoryValidationRun.tenant_id == ctx.tenant_id, StatutoryValidationRun.rule_set_id == r.id)
            .order_by(StatutoryValidationRun.created_at.desc())
            .limit(1)
        )
        cases = db.scalar(
            select(func.count()).where(
                StatutoryValidationCase.tenant_id == ctx.tenant_id,
                StatutoryValidationCase.kind == r.kind,
                StatutoryValidationCase.jurisdiction == r.jurisdiction,
                StatutoryValidationCase.status == "active",
            )
        )
        items.append(
            {
                "rule_id": r.id,
                "kind": r.kind,
                "jurisdiction": r.jurisdiction,
                "name": r.name,
                "effective_from": r.effective_from,
                "effective_until": r.effective_until,
                "unconfirmed": r.unconfirmed,
                "engine_cases": cases if r.kind in VALIDATION_KINDS else None,
                "state": v.outcome if v else "not_validated",
                "validation": _validation_out(v) if v else None,
                "last_run": _run_out(last) if last else None,
            }
        )
    s = settings_for(db, ctx.tenant_id)
    ready = bool(items) and all(i["state"] == "validated" for i in items)
    return {
        "disclaimer": DISCLAIMER,
        "statutory_mode": s.statutory_mode,
        "production_enabled": bool(s.statutory_production_enabled),
        "production_enabled_by": s.statutory_production_enabled_by,
        "production_enabled_at": s.statutory_production_enabled_at,
        "production_note": s.statutory_production_note,
        "ready_for_production": ready,
        "rules": items,
        "validated": sum(1 for i in items if i["state"] == "validated"),
        "total": len(items),
    }


def set_production(db: Session, ctx: AuthContext, enable: bool, note: str) -> dict[str, Any]:
    if not ctx.has(Perm.COMPLIANCE_VALIDATE):
        raise PermissionDeniedError(
            "Enabling production statutory calculation needs the compliance validation permission"
        )
    from app.services.payroll_service import settings_for  # noqa: PLC0415

    s = settings_for(db, ctx.tenant_id)
    if s.id is None:
        raise ConflictError("Save the payroll settings first", code="no_settings")
    approval_service.lock(db, ctx.tenant_id, s.id, "statutory_production")
    if enable:
        if s.statutory_production_enabled:
            raise ConflictError("Production statutory calculation is already enabled", code="already_enabled")
        current = status(db, ctx)
        if not current["ready_for_production"]:
            missing = [
                f"{i['kind']} {i['jurisdiction']} ({i['state']})" for i in current["rules"] if i["state"] != "validated"
            ]
            raise ConflictError(
                "Every approved rule version in force needs a current expert validation first"
                + (": " + ", ".join(missing) if missing else ": there are no approved rule versions"),
                code="validation_incomplete",
            )
        s.statutory_production_enabled, s.statutory_production_enabled_by = True, ctx.user_id
        s.statutory_production_enabled_at, s.statutory_production_note = _now(), note.strip()
    else:
        if not s.statutory_production_enabled:
            raise ConflictError("Production statutory calculation is not enabled", code="not_enabled")
        s.statutory_production_enabled = False
        s.statutory_production_enabled_by = s.statutory_production_enabled_at = None
        s.statutory_production_note = note.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.production_enabled" if enable else "statutory.production_disabled",
        resource_type="payroll_settings",
        resource_id=s.id,
        metadata={"note": note.strip()[:200]},
    )
    db.commit()
    return status(db, ctx)


def report_rows(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    data = status(db, ctx)
    return [
        {
            "Kind": i["kind"],
            "Jurisdiction": i["jurisdiction"],
            "Rule": i["name"],
            "From": str(i["effective_from"]),
            "Until": str(i["effective_until"] or ""),
            "State": i["state"],
            "Last run": (f"{i['last_run']['passed']}/{i['last_run']['total']} passed" if i["last_run"] else ""),
            "Validator": i["validation"]["validator_name"] if i["validation"] else "",
            "Qualification": i["validation"]["qualification"] if i["validation"] else "",
            "Unconfirmed items": "; ".join(i["unconfirmed"] or []),
        }
        for i in data["rules"]
    ]
