"""Statutory rule versions: draft → awaiting approval → approved (or rejected) → retired.

- Parameters are validated against the kind's schema on every save, submit and approval.
- Approval needs ``payroll:compliance:approve`` and a person who neither created nor submitted the
  version (also a database check). Approved versions of the same kind and jurisdiction may not
  overlap in time; to replace one, retire it or set its end date before approving the new one.
- An approved version is never edited: a change is a new version. Only ``effective_until`` of an
  approved version can be set (to end it), and only if no locked payroll used it after that date.
- Every action is audited. Calculations use **approved** versions only (``approved_versions``).
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import StatutoryRuleSet
from app.services import approval_service, audit_service
from app.statutory import templates
from app.statutory.rules import KINDS, NATIONAL, STATE_KINDS, STATES, RuleParamsError, dump_params, parse_params


def _now() -> datetime:
    return datetime.now(UTC)


def _need(ctx: AuthContext, *perms: Perm) -> None:
    if not any(ctx.has(p) for p in perms):
        raise PermissionDeniedError("You cannot manage statutory rules")


def _out(r: StatutoryRuleSet) -> dict[str, Any]:
    return {
        "id": r.id,
        "kind": r.kind,
        "jurisdiction": r.jurisdiction,
        "jurisdiction_name": STATES.get(r.jurisdiction, "India") if r.jurisdiction != NATIONAL else "India",
        "name": r.name,
        "effective_from": r.effective_from,
        "effective_until": r.effective_until,
        "financial_year": r.financial_year,
        "params": r.params,
        "sources": r.sources,
        "unconfirmed": r.unconfirmed,
        "template_key": r.template_key,
        "status": r.status,
        "created_by": r.created_by,
        "submitted_by": r.submitted_by,
        "submitted_at": r.submitted_at,
        "approved_by": r.approved_by,
        "approved_at": r.approved_at,
        "decision_note": r.decision_note,
        "retired_at": r.retired_at,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
        "version": r.version,
    }


def _get(db: Session, ctx: AuthContext, rule_id: uuid.UUID, *, lock: bool = False) -> StatutoryRuleSet:
    stmt = select(StatutoryRuleSet).where(StatutoryRuleSet.id == rule_id, StatutoryRuleSet.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    r = db.scalar(stmt)
    if r is None:
        raise NotFoundError("Rule version not found")
    return r


def _validate(data: dict[str, Any]) -> dict[str, Any]:
    kind, jurisdiction = data["kind"], data["jurisdiction"].upper()
    if kind not in KINDS:
        raise ValidationFailedError("Unknown kind", details=[{"field": "kind", "message": "Unknown"}])
    if kind in STATE_KINDS and jurisdiction not in STATES:
        raise ValidationFailedError(
            "Professional tax and LWF rules belong to a state", details=[{"field": "jurisdiction", "message": "State"}]
        )
    if kind not in STATE_KINDS and jurisdiction != NATIONAL:
        raise ValidationFailedError(
            "This rule is national: jurisdiction must be IN", details=[{"field": "jurisdiction", "message": "IN"}]
        )
    if kind == "income_tax":
        fy = data.get("financial_year")
        if not fy or len(fy) != 7 or fy[4] != "-" or not (fy[:4] + fy[5:]).isdigit():
            raise ValidationFailedError(
                "Income-tax rules need a financial year such as 2026-27",
                details=[{"field": "financial_year", "message": "e.g. 2026-27"}],
            )
        start = int(fy[:4])
        if fy[5:] != str(start + 1)[-2:]:
            raise ValidationFailedError("Financial year must be consecutive years, e.g. 2026-27")
        # The rule covers exactly its financial year.
        data["effective_from"], data["effective_until"] = date(start, 4, 1), date(start + 1, 3, 31)
    else:
        data["financial_year"] = None
    if data.get("effective_until") and data["effective_until"] < data["effective_from"]:
        raise ValidationFailedError("The end date is before the start date")
    try:
        data["params"] = dump_params(parse_params(kind, data["params"]))
    except RuleParamsError as exc:
        raise ValidationFailedError(
            "The rule parameters are not valid",
            details=[{"field": "params." + ".".join(e["loc"]), "message": e["msg"]} for e in exc.errors],
        ) from None
    for n, s in enumerate(data.get("sources") or []):
        if not str(s.get("url", "")).startswith("https://"):
            raise ValidationFailedError(
                "Each source needs an https URL", details=[{"field": f"sources.{n}.url", "message": "https://"}]
            )
    data["jurisdiction"] = jurisdiction
    return data


def list_rules(
    db: Session, ctx: AuthContext, *, kind: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    _need(ctx, Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE)
    stmt = select(StatutoryRuleSet).where(StatutoryRuleSet.tenant_id == ctx.tenant_id)
    if kind:
        stmt = stmt.where(StatutoryRuleSet.kind == kind)
    if status:
        stmt = stmt.where(StatutoryRuleSet.status == status)
    rows = db.scalars(
        stmt.order_by(StatutoryRuleSet.kind, StatutoryRuleSet.jurisdiction, StatutoryRuleSet.effective_from.desc())
    )
    return [_out(r) for r in rows]


def get_rule(db: Session, ctx: AuthContext, rule_id: uuid.UUID) -> dict[str, Any]:
    _need(ctx, Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE)
    return _out(_get(db, ctx, rule_id))


def list_templates(ctx: AuthContext) -> list[dict[str, Any]]:
    _need(ctx, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE)
    return [
        {k: t[k] for k in ("key", "kind", "jurisdiction", "name", "effective_from", "effective_until", "params")}
        | {"sources": t["sources"], "unconfirmed": t["unconfirmed"]}
        for t in templates.TEMPLATES
    ]


def create_rule(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE)
    data = _validate(dict(data))
    r = StatutoryRuleSet(
        tenant_id=ctx.tenant_id,
        kind=data["kind"],
        jurisdiction=data["jurisdiction"],
        name=data["name"],
        effective_from=data["effective_from"],
        effective_until=data.get("effective_until"),
        financial_year=data.get("financial_year"),
        params=data["params"],
        sources=data.get("sources") or [],
        unconfirmed=data.get("unconfirmed") or [],
        template_key=data.get("template_key"),
        status="draft",
        created_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.rule_created",
        resource_type="statutory_rule_set",
        resource_id=r.id,
        metadata={"kind": r.kind, "jurisdiction": r.jurisdiction, "template": r.template_key},
    )
    db.commit()
    return _out(r)


def import_template(db: Session, ctx: AuthContext, key: str) -> dict[str, Any]:
    t = templates.by_key(key)
    if t is None:
        raise NotFoundError("Template not found")
    data = {k: t[k] for k in ("kind", "jurisdiction", "name", "effective_from", "effective_until", "params")}
    return create_rule(
        db, ctx, data | {"sources": t["sources"], "unconfirmed": t["unconfirmed"], "template_key": t["key"]}
    )


def update_rule(
    db: Session, ctx: AuthContext, rule_id: uuid.UUID, data: dict[str, Any], version: int | None
) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE)
    r = _get(db, ctx, rule_id, lock=True)
    if version is not None and version != r.version:
        raise ConflictError("This rule was changed by someone else. Reload.", code="stale_version")
    if r.status not in ("draft", "rejected"):
        raise ConflictError("Only a draft or rejected rule can be edited; create a new version", code="rule_locked")
    merged = _validate(
        {
            "kind": r.kind,
            "jurisdiction": data.get("jurisdiction", r.jurisdiction),
            "name": data.get("name", r.name),
            "effective_from": data.get("effective_from", r.effective_from),
            "effective_until": data.get("effective_until", r.effective_until)
            if "effective_until" in data
            else r.effective_until,
            "financial_year": data.get("financial_year", r.financial_year),
            "params": data.get("params", r.params),
            "sources": data.get("sources", r.sources),
            "unconfirmed": data.get("unconfirmed", r.unconfirmed),
        }
    )
    for k in ("jurisdiction", "name", "effective_from", "effective_until", "financial_year", "params"):
        setattr(r, k, merged[k])
    r.sources, r.unconfirmed = merged.get("sources") or [], merged.get("unconfirmed") or []
    r.status, r.decision_note = "draft", None
    audit_service.record(
        db, ctx=ctx, action="statutory.rule_updated", resource_type="statutory_rule_set", resource_id=r.id
    )
    db.commit()
    return _out(r)


def submit_rule(db: Session, ctx: AuthContext, rule_id: uuid.UUID) -> dict[str, Any]:
    _need(ctx, Perm.COMPLIANCE_MANAGE)
    r = _get(db, ctx, rule_id, lock=True)
    if r.status not in ("draft", "rejected"):
        raise ConflictError("Only a draft can be submitted", code="not_draft")
    _validate(_out(r) | {"params": r.params})
    if not r.sources:
        raise ValidationFailedError("Add at least one source (URL and description) before submitting")
    r.status, r.submitted_by, r.submitted_at = "awaiting_approval", ctx.user_id, _now()
    audit_service.record(
        db, ctx=ctx, action="statutory.rule_submitted", resource_type="statutory_rule_set", resource_id=r.id
    )
    db.commit()
    return _out(r)


def _overlapping(db: Session, r: StatutoryRuleSet) -> StatutoryRuleSet | None:
    end = r.effective_until or date.max
    return db.scalar(
        select(StatutoryRuleSet).where(
            StatutoryRuleSet.tenant_id == r.tenant_id,
            StatutoryRuleSet.kind == r.kind,
            StatutoryRuleSet.jurisdiction == r.jurisdiction,
            StatutoryRuleSet.status == "approved",
            StatutoryRuleSet.id != r.id,
            StatutoryRuleSet.effective_from <= end,
            or_(StatutoryRuleSet.effective_until.is_(None), StatutoryRuleSet.effective_until >= r.effective_from),
        )
    )


def decide_rule(db: Session, ctx: AuthContext, rule_id: uuid.UUID, approve: bool, note: str | None) -> dict[str, Any]:
    if not ctx.has(Perm.COMPLIANCE_APPROVE):
        raise PermissionDeniedError("Approving statutory rules needs the compliance approval permission")
    r = _get(db, ctx, rule_id, lock=True)
    approval_service.lock(db, ctx.tenant_id, uuid.uuid5(uuid.NAMESPACE_URL, f"{r.kind}:{r.jurisdiction}"), "rules")
    if r.status != "awaiting_approval":
        raise ConflictError("This rule is not waiting for approval", code="not_submitted")
    if ctx.user_id in {r.created_by, r.submitted_by}:
        raise PermissionDeniedError(
            "A rule must be approved by someone other than the person who drafted or submitted it",
            code="self_approval",
        )
    if not approve and not (note and note.strip()):
        raise ValidationFailedError("Give a reason for rejecting")
    if approve:
        _validate(_out(r) | {"params": r.params})
        clash = _overlapping(db, r)
        if clash is not None:
            raise ConflictError(
                f'Overlaps the approved version "{clash.name}" from {clash.effective_from}. End or retire it first.',
                code="rule_overlap",
                details={"rule_id": str(clash.id)},
            )
        r.status, r.approved_by, r.approved_at = "approved", ctx.user_id, _now()
    else:
        r.status = "rejected"
    r.decision_note = note.strip() if note else None
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.rule_approved" if approve else "statutory.rule_rejected",
        resource_type="statutory_rule_set",
        resource_id=r.id,
        metadata={"kind": r.kind, "jurisdiction": r.jurisdiction, "from": str(r.effective_from)},
    )
    db.commit()
    return _out(r)


def end_rule(
    db: Session, ctx: AuthContext, rule_id: uuid.UUID, effective_until: date | None, *, retire: bool
) -> dict[str, Any]:
    """End an approved version on a date (so a successor can follow) or retire it entirely."""
    if not ctx.has(Perm.COMPLIANCE_APPROVE):
        raise PermissionDeniedError("Ending statutory rules needs the compliance approval permission")
    r = _get(db, ctx, rule_id, lock=True)
    if r.status != "approved":
        raise ConflictError("Only an approved rule can be ended or retired", code="not_approved")
    from app.services.statutory_payroll import used_after  # noqa: PLC0415 (avoid an import cycle)

    if retire:
        cut = r.effective_from - timedelta(days=1)  # retiring withdraws it entirely
    elif effective_until is None or effective_until < r.effective_from:
        raise ValidationFailedError("Give an end date on or after the start date")
    else:
        cut = effective_until
    if used_after(db, r, cut):
        raise ConflictError(
            "Approved payroll already used this rule after that date; correct it with adjustments instead",
            code="rule_in_use",
        )
    if retire:
        r.status, r.retired_at = "retired", _now()
    else:
        r.effective_until = effective_until
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.rule_retired" if retire else "statutory.rule_ended",
        resource_type="statutory_rule_set",
        resource_id=r.id,
        metadata={"until": str(effective_until) if effective_until else None},
    )
    db.commit()
    return _out(r)


def approved_versions(db: Session, tenant_id: uuid.UUID, kind: str, start: date, end: date) -> list[StatutoryRuleSet]:
    """Approved versions of one kind (all jurisdictions) overlapping [start, end], oldest first."""
    return list(
        db.scalars(
            select(StatutoryRuleSet)
            .where(
                StatutoryRuleSet.tenant_id == tenant_id,
                StatutoryRuleSet.kind == kind,
                StatutoryRuleSet.status == "approved",
                StatutoryRuleSet.effective_from <= end,
                or_(StatutoryRuleSet.effective_until.is_(None), StatutoryRuleSet.effective_until >= start),
            )
            .order_by(StatutoryRuleSet.effective_from)
        )
    )
