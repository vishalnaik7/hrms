"""Exits, settlement policy and no-dues clearance (Phase 3).

The exit is the existing offboarding record (``offboarding_records``) with notice details added:
no second exit object. The company's settlement policy (notice periods, notice-pay basis,
clearance departments, whether asset recoveries are allowed) is an effective-dated version
approved by someone other than its author; it is company policy, not law.

Clearances are generated from the policy's departments for one exit and decided by holders of
the department's roles or by the employee's manager. Automatic checks show unreturned assets,
open loans/advances and unsettled expense claims; they inform the decision and never deduct
anything by themselves.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    AssetAssignment,
    Employee,
    ExitClearance,
    ExpenseClaim,
    FnfSettlement,
    OffboardingRecord,
    SettlementPolicy,
)
from app.schemas.settlement import (
    ClearanceDecision,
    ExitDetails,
    PolicyDecision,
    SettlementPolicyParams,
    SettlementPolicyWrite,
)
from app.services import approval_service, audit_service, notification_service
from app.services import settlement_common as common

P = Perm
LOCKED_SETTLEMENT = ("approved", "payment_processing", "paid", "closed")
OPEN_CLAIMS = ("submitted", "under_review", "approved", "reimbursement_processing")


def _now() -> datetime:
    return datetime.now(UTC)


# ── settlement policy ─────────────────────────────────────────────────────────


def _policy_out(p: SettlementPolicy) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "effective_from": p.effective_from,
        "params": p.params,
        "status": p.status,
        "created_by": p.created_by,
        "approved_by": p.approved_by,
        "approved_at": p.approved_at,
        "decision_note": p.decision_note,
        "created_at": p.created_at,
        "version": p.version,
    }


def list_policies(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    common.need(ctx, P.SETTLEMENT_READ, P.SETTLEMENT_POLICY_MANAGE, P.SETTLEMENT_POLICY_APPROVE)
    rows = db.scalars(
        select(SettlementPolicy)
        .where(SettlementPolicy.tenant_id == ctx.tenant_id)
        .order_by(SettlementPolicy.effective_from.desc(), SettlementPolicy.created_at.desc())
    )
    return [_policy_out(p) for p in rows]


def _policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID, *, lock: bool = False) -> SettlementPolicy:
    stmt = select(SettlementPolicy).where(SettlementPolicy.tenant_id == ctx.tenant_id, SettlementPolicy.id == policy_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None:
        raise NotFoundError("Settlement policy not found")
    return p


def create_policy(db: Session, ctx: AuthContext, data: SettlementPolicyWrite) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_POLICY_MANAGE)
    p = SettlementPolicy(
        tenant_id=ctx.tenant_id,
        name=data.name,
        effective_from=data.effective_from,
        params=data.params.model_dump(mode="json"),
        created_by=ctx.user_id,
    )
    db.add(p)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="settlement_policy.created",
        resource_type="settlement_policy",
        resource_id=p.id,
        metadata={"effective_from": data.effective_from.isoformat()},
    )
    db.commit()
    return _policy_out(p)


def update_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID, data: SettlementPolicyWrite) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_POLICY_MANAGE)
    p = _policy(db, ctx, policy_id, lock=True)
    if p.status not in ("draft", "rejected"):
        raise ConflictError(
            "Only a draft or rejected policy can be changed. Create a new version.", code="policy_state"
        )
    p.name, p.effective_from, p.params = data.name, data.effective_from, data.params.model_dump(mode="json")
    p.status, p.created_by, p.approved_by, p.decision_note = "draft", ctx.user_id, None, None
    audit_service.record(
        db, ctx=ctx, action="settlement_policy.updated", resource_type="settlement_policy", resource_id=p.id
    )
    db.commit()
    return _policy_out(p)


def submit_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_POLICY_MANAGE)
    p = _policy(db, ctx, policy_id, lock=True)
    if p.status != "draft":
        raise ConflictError("Only a draft can be submitted", code="policy_state")
    p.status, p.submitted_by = "awaiting_approval", ctx.user_id
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=common.permission_holders(db, ctx.tenant_id, P.SETTLEMENT_POLICY_APPROVE),
        type="settlement_policy.submitted",
        title=f"Settlement policy '{p.name}' needs approval",
        resource_type="settlement_policy",
        resource_id=p.id,
        link="/settlements/policies",
        exclude_user=ctx.user_id,
    )
    audit_service.record(
        db, ctx=ctx, action="settlement_policy.submitted", resource_type="settlement_policy", resource_id=p.id
    )
    db.commit()
    return _policy_out(p)


def decide_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID, data: PolicyDecision) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_POLICY_APPROVE)
    p = _policy(db, ctx, policy_id, lock=True)
    if p.status != "awaiting_approval":
        raise ConflictError("This policy is not awaiting approval", code="policy_state")
    if ctx.user_id in (p.created_by, p.submitted_by):
        raise PermissionDeniedError("The author of a policy cannot approve it")
    if data.approve:
        clash = db.scalar(
            select(SettlementPolicy).where(
                SettlementPolicy.tenant_id == ctx.tenant_id,
                SettlementPolicy.status == "approved",
                SettlementPolicy.effective_from == p.effective_from,
            )
        )
        if clash is not None:
            clash.status = "retired"
            db.flush()
        p.status, p.approved_by, p.approved_at = "approved", ctx.user_id, _now()
    else:
        if not data.note:
            raise ValidationFailedError("Give a reason for the rejection")
        p.status = "rejected"
    p.decision_note = data.note
    audit_service.record(
        db,
        ctx=ctx,
        action=f"settlement_policy.{p.status}",
        resource_type="settlement_policy",
        resource_id=p.id,
        metadata={"note": data.note},
    )
    db.commit()
    return _policy_out(p)


def policy_on(db: Session, tenant_id: uuid.UUID, day: date) -> SettlementPolicy | None:
    return db.scalar(
        select(SettlementPolicy)
        .where(
            SettlementPolicy.tenant_id == tenant_id,
            SettlementPolicy.status == "approved",
            SettlementPolicy.effective_from <= day,
        )
        .order_by(SettlementPolicy.effective_from.desc())
        .limit(1)
    )


def params_of(p: SettlementPolicy) -> SettlementPolicyParams:
    return SettlementPolicyParams.model_validate(p.params)


def required_notice_days(params: SettlementPolicyParams, emp: Employee) -> int:
    """The first notice rule matching the employee's employment type and probation, else the default."""
    etype = getattr(emp.employment_type, "value", emp.employment_type)
    on_probation = getattr(emp.status, "value", emp.status) == "probation"
    for r in params.notice_rules:
        if r.employment_types and etype not in r.employment_types:
            continue
        if r.on_probation is not None and r.on_probation != on_probation:
            continue
        return r.required_days
    return params.default_notice_days


# ── exit details ──────────────────────────────────────────────────────────────


def record(db: Session, tenant_id: uuid.UUID, record_id: uuid.UUID, *, lock: bool = False) -> OffboardingRecord:
    stmt = select(OffboardingRecord).where(OffboardingRecord.tenant_id == tenant_id, OffboardingRecord.id == record_id)
    rec = db.scalar(stmt.with_for_update() if lock else stmt)
    if rec is None:
        raise NotFoundError("Exit not found")
    return rec


def exit_out(db: Session, rec: OffboardingRecord) -> dict[str, Any]:
    emp = db.get(Employee, rec.employee_id)
    assert emp is not None
    policy = policy_on(db, rec.tenant_id, rec.exit_date)
    default_days = required_notice_days(params_of(policy), emp) if policy else None
    return {
        "id": rec.id,
        "employee": common.employee_brief(emp),
        "status": getattr(rec.status, "value", rec.status),
        "last_working_day": rec.exit_date,
        "reason_category": rec.reason_category,
        "resignation_date": rec.resignation_date,
        "notice_date": rec.notice_date,
        "requested_last_day": rec.requested_last_day,
        "notice_required_days": rec.notice_required_days,
        "policy_notice_days": default_days,
        "notice_waived_days": rec.notice_waived_days,
        "notice_waiver_reason": rec.notice_waiver_reason,
        "disablement": rec.disablement,
        "exit_comments": rec.exit_comments,
        "finalized_at": rec.finalized_at,
        "policy": {"id": policy.id, "name": policy.name} if policy else None,
    }


def get_exit(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> dict[str, Any]:
    common.need(ctx, P.SETTLEMENT_READ, P.OFFBOARDING_MANAGE)
    return exit_out(db, record(db, ctx.tenant_id, record_id))


def update_exit(db: Session, ctx: AuthContext, record_id: uuid.UUID, data: ExitDetails) -> dict[str, Any]:
    """Record resignation, notice and the approved last working day on the offboarding record."""
    common.need(ctx, P.SETTLEMENT_MANAGE, P.OFFBOARDING_MANAGE)
    rec = record(db, ctx.tenant_id, record_id, lock=True)
    if getattr(rec.status, "value", rec.status) == "cancelled":
        raise ConflictError("This exit was cancelled", code="exit_cancelled")
    settled = db.scalar(
        select(FnfSettlement.number).where(
            FnfSettlement.offboarding_record_id == rec.id, FnfSettlement.status.in_(LOCKED_SETTLEMENT)
        )
    )
    if settled:
        raise ConflictError(f"Settlement {settled} is approved. Reopen it before changing the exit.", code="settled")
    changes = data.model_dump(exclude_unset=True)
    before = {k: str(getattr(rec, "exit_date" if k == "last_working_day" else k, None)) for k in changes}
    if "last_working_day" in changes and data.last_working_day:
        rec.exit_date = data.last_working_day
    for k in (
        "resignation_date",
        "notice_date",
        "requested_last_day",
        "reason_category",
        "notice_required_days",
        "disablement",
        "exit_comments",
    ):
        if k in changes:
            setattr(rec, k, changes[k])
    if "notice_waived_days" in changes:
        days = data.notice_waived_days or 0
        if days and not (data.notice_waiver_reason or rec.notice_waiver_reason):
            raise ValidationFailedError("Give the reason for waiving notice")
        rec.notice_waived_days = days
        rec.notice_waiver_reason = (data.notice_waiver_reason or rec.notice_waiver_reason) if days else None
        rec.notice_waiver_approved_by = ctx.user_id if days else None
    if rec.notice_date and rec.exit_date < rec.notice_date:
        raise ValidationFailedError("The last working day is before the notice date")
    audit_service.record(
        db,
        ctx=ctx,
        action="offboarding.exit_details",
        resource_type="offboarding",
        resource_id=rec.id,
        metadata={"changed": sorted(changes), "before": {k: v for k, v in before.items() if k != "exit_comments"}},
    )
    db.commit()
    return exit_out(db, rec)


# ── clearances ────────────────────────────────────────────────────────────────


def auto_checks(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, checks: list[str]) -> list[dict[str, Any]]:
    """Facts a department sees before deciding; never a deduction."""
    from app.services import loan_service  # noqa: PLC0415

    out: list[dict[str, Any]] = []
    if "assets" in checks:
        n = db.scalar(
            select(func.count()).where(
                AssetAssignment.tenant_id == tenant_id,
                AssetAssignment.employee_id == employee_id,
                AssetAssignment.returned_at.is_(None),
            )
        )
        out.append({"check": "assets", "ok": not n, "message": f"{n or 0} asset(s) not returned"})
    if "loans" in checks:
        loans = loan_service.open_items(db, tenant_id, employee_id)
        text = ", ".join(f"{x.number} ({x.status}, outstanding {x.principal_outstanding})" for x in loans)
        out.append({"check": "loans", "ok": not loans, "message": text or "No open loans or advances"})
    if "expenses" in checks:
        n = db.scalar(
            select(func.count()).where(
                ExpenseClaim.tenant_id == tenant_id,
                ExpenseClaim.employee_id == employee_id,
                ExpenseClaim.status.in_(OPEN_CLAIMS),
            )
        )
        out.append({"check": "expenses", "ok": not n, "message": f"{n or 0} expense claim(s) not yet settled"})
    return out


def _clearance_out(db: Session, c: ExitClearance, ctx: AuthContext | None = None) -> dict[str, Any]:
    checks: list[str] = next((d.get("checks", []) for d in (c.history or []) if d.get("event") == "created"), [])
    return {
        "id": c.id,
        "record_id": c.record_id,
        "employee_id": c.employee_id,
        "department_key": c.department_key,
        "name": c.name,
        "status": c.status,
        "checklist": c.checklist,
        "recovery_amount": c.recovery_amount,
        "recovery_note": c.recovery_note,
        "comments": c.comments,
        "decided_by": c.decided_by,
        "decided_at": c.decided_at,
        "auto_checks": auto_checks(db, c.tenant_id, c.employee_id, checks),
        "can_decide": _can_decide(db, ctx, c) if ctx else False,
        "history": c.history,
    }


def clearances_of(db: Session, tenant_id: uuid.UUID, record_id: uuid.UUID) -> list[ExitClearance]:
    return list(
        db.scalars(
            select(ExitClearance)
            .where(ExitClearance.tenant_id == tenant_id, ExitClearance.record_id == record_id)
            .order_by(ExitClearance.position)
        )
    )


def generate_clearances(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> list[dict[str, Any]]:
    """Create the policy's clearance departments for this exit (existing ones are kept)."""
    common.need(ctx, P.SETTLEMENT_MANAGE, P.OFFBOARDING_MANAGE)
    rec = record(db, ctx.tenant_id, record_id, lock=True)
    policy = policy_on(db, ctx.tenant_id, rec.exit_date)
    if policy is None:
        raise ConflictError("No approved settlement policy covers this exit date", code="no_policy")
    params = params_of(policy)
    have = {c.department_key for c in clearances_of(db, ctx.tenant_id, rec.id)}
    notify: list[uuid.UUID | None] = []
    for i, d in enumerate(params.clearance_departments):
        if d.key in have:
            continue
        db.add(
            ExitClearance(
                tenant_id=ctx.tenant_id,
                record_id=rec.id,
                employee_id=rec.employee_id,
                department_key=d.key,
                name=d.name,
                approver_role_ids=d.role_ids,
                manager_clears=d.manager_clears,
                checklist=[{"key": f"i{j}", "label": t, "done": False} for j, t in enumerate(d.items)],
                position=i,
                history=[
                    {
                        "event": "created",
                        "at": _now().isoformat(),
                        "by": str(ctx.user_id),
                        "checks": list(d.checks),
                        "policy_id": str(policy.id),
                    }
                ],
            )
        )
        if d.manager_clears:
            notify.append(approval_service.manager_user(db, ctx.tenant_id, rec.employee_id))
        if d.role_ids:
            from app.models import TenantMembership  # noqa: PLC0415

            notify.extend(
                db.scalars(
                    select(TenantMembership.user_id).where(
                        TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.role_id.in_(d.role_ids)
                    )
                )
            )
    db.flush()
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=notify,
        type="exit.clearance_pending",
        title="An exit clearance is waiting for your department",
        resource_type="offboarding",
        resource_id=rec.id,
        link="/clearances",
        dedupe_key=f"clearance:{rec.id}",
        exclude_user=ctx.user_id,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="offboarding.clearances_generated",
        resource_type="offboarding",
        resource_id=rec.id,
        metadata={"policy_id": str(policy.id)},
    )
    db.commit()
    return [_clearance_out(db, c, ctx) for c in clearances_of(db, ctx.tenant_id, rec.id)]


def _can_decide(db: Session, ctx: AuthContext, c: ExitClearance) -> bool:
    if not ctx.has(P.EXIT_CLEARANCE):
        return False
    if approval_service.user_for_employee(db, ctx.tenant_id, c.employee_id) == ctx.user_id:
        return False  # nobody clears their own exit
    if c.approver_role_ids:
        from app.models import TenantMembership  # noqa: PLC0415

        role_id = db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))
        if role_id in c.approver_role_ids:
            return True
    return bool(c.manager_clears and approval_service.manager_user(db, ctx.tenant_id, c.employee_id) == ctx.user_id)


def list_clearances(
    db: Session, ctx: AuthContext, *, record_id: uuid.UUID | None = None, mine: bool = False, status: str | None = None
) -> list[dict[str, Any]]:
    if not ctx.has_any(P.SETTLEMENT_READ, P.EXIT_CLEARANCE, P.OFFBOARDING_MANAGE):
        raise PermissionDeniedError("You cannot view exit clearances")
    stmt = select(ExitClearance).where(ExitClearance.tenant_id == ctx.tenant_id)
    if record_id:
        stmt = stmt.where(ExitClearance.record_id == record_id)
    if status:
        stmt = stmt.where(ExitClearance.status == status)
    rows = db.scalars(stmt.order_by(ExitClearance.created_at.desc(), ExitClearance.position).limit(500)).all()
    if mine or not ctx.has_any(P.SETTLEMENT_READ, P.OFFBOARDING_MANAGE):
        rows = [c for c in rows if _can_decide(db, ctx, c)]
    names = {
        e.id: (e.full_name, e.employee_code)
        for e in db.scalars(select(Employee).where(Employee.id.in_({c.employee_id for c in rows})))
    }
    return [
        {
            **_clearance_out(db, c, ctx),
            "employee_name": names.get(c.employee_id, ("", ""))[0],
            "employee_code": names.get(c.employee_id, ("", ""))[1],
        }
        for c in rows
    ]


def decide_clearance(db: Session, ctx: AuthContext, clearance_id: uuid.UUID, data: ClearanceDecision) -> dict[str, Any]:
    c = db.scalar(
        select(ExitClearance)
        .where(ExitClearance.tenant_id == ctx.tenant_id, ExitClearance.id == clearance_id)
        .with_for_update()
    )
    if c is None:
        raise NotFoundError("Clearance not found")
    if not _can_decide(db, ctx, c):
        raise PermissionDeniedError("Your role does not clear this department for this employee")
    settled = db.scalar(
        select(FnfSettlement.number).where(
            FnfSettlement.offboarding_record_id == c.record_id,
            FnfSettlement.status.in_(("finance_approved", *LOCKED_SETTLEMENT)),
        )
    )
    if settled:
        raise ConflictError(f"Settlement {settled} is already approved by finance", code="settled")
    if data.checklist:
        c.checklist = [{**i, "done": bool(data.checklist.get(i["key"], i["done"]))} for i in c.checklist]
    if data.action == "reopen":
        if c.status == "pending":
            raise ConflictError("This clearance is already pending", code="clearance_state")
        c.status = "pending"
    else:
        if c.status != "pending":
            raise ConflictError("Reopen the clearance before deciding again", code="clearance_state")
        if data.action == "clear" and not all(i["done"] for i in c.checklist):
            raise ConflictError(
                "Tick every checklist item before clearing, or waive it with a reason", code="checklist"
            )
        c.status = {"clear": "cleared", "reject": "rejected", "waive": "waived"}[data.action]
    c.comments = data.comments
    if data.recovery_amount is not None:
        c.recovery_amount, c.recovery_note = data.recovery_amount or None, data.recovery_note
    c.decided_by, c.decided_at = ctx.user_id, _now()
    c.history = [
        *(c.history or []),
        {
            "event": data.action,
            "at": _now().isoformat(),
            "by": str(ctx.user_id),
            "comments": data.comments,
            "recovery": str(data.recovery_amount) if data.recovery_amount else None,
        },
    ]
    audit_service.record(
        db,
        ctx=ctx,
        action=f"exit_clearance.{data.action}",
        resource_type="exit_clearance",
        resource_id=c.id,
        metadata={"department": c.department_key},
    )
    db.commit()
    return _clearance_out(db, c, ctx)


def clearance_summary(db: Session, tenant_id: uuid.UUID, record_id: uuid.UUID) -> dict[str, Any]:
    rows = clearances_of(db, tenant_id, record_id)
    return {
        "total": len(rows),
        "done": sum(c.status in ("cleared", "waived") for c in rows),
        "rejected": sum(c.status == "rejected" for c in rows),
        "pending": [c.name for c in rows if c.status == "pending"],
    }
