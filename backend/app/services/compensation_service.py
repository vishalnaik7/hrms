"""Compensation revision cycles (Phase 18).

- **Cycles** (``compensation:manage``): name, effective date, eligibility (departments,
  designations, employment types, minimum service), an optional budget guide. Status
  draft → open → closed → applied, or cancelled before anything is applied.
- **Proposals** (``compensation:manage``): one per eligible employee per cycle, a percentage or a
  new fixed monthly amount, computed against the employee's salary configuration in force on the
  cycle's effective date. Draft → submitted → approved / rejected; withdrawn by the proposer.
- **Approval** (``compensation:approve``): never by the person who proposed it nor by the employee
  it is about (also a database check). Nothing changes pay until a proposal is approved.
- **Apply** (``compensation:manage``): every approved proposal becomes a **new** effective-dated
  salary configuration (fixed earnings scaled to the new amount, percentage and deduction lines
  carried over); salary history and approved payroll are never edited, and a date inside an
  approved payroll period is refused. The letter content is frozen then; letters are rendered
  from it only.
- Amounts never go to the audit log or notifications; events record who did what and when.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fpdf import FPDF
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CompanyProfile,
    CompensationCycle,
    CompensationEvent,
    CompensationProposal,
    Department,
    Designation,
    Employee,
    PayComponent,
    SalaryComponentLine,
    SalaryConfiguration,
)
from app.services import approval_service, audit_service, notification_service
from app.services.leave_year_service import add_months
from app.services.payslip_pdf import BRAND, INK, MUTED, _t
from app.services.schedule_service import local_today

CENT = Decimal("0.01")


def _m(value: Decimal | None) -> str | None:
    """Money as a string (JSON floats would lose precision)."""
    return None if value is None else str(value)


OPEN_FOR_PROPOSALS = ("draft", "open")


def _now() -> datetime:
    return datetime.now(UTC)


def _can_manage(ctx: AuthContext) -> bool:
    return ctx.has(Perm.COMPENSATION_MANAGE)


def _need_read(ctx: AuthContext) -> None:
    if not (ctx.has(Perm.COMPENSATION_MANAGE) or ctx.has(Perm.COMPENSATION_APPROVE)):
        raise PermissionDeniedError("You cannot view compensation cycles")


def _need_manage(ctx: AuthContext) -> None:
    if not _can_manage(ctx):
        raise PermissionDeniedError("Managing compensation cycles needs the compensation manage permission")


def _event(
    db: Session,
    ctx: AuthContext,
    cycle_id: uuid.UUID,
    action: str,
    proposal: CompensationProposal | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    comment: str | None = None,
) -> None:
    db.add(
        CompensationEvent(
            tenant_id=ctx.tenant_id,
            cycle_id=cycle_id,
            proposal_id=proposal.id if proposal else None,
            action=action,
            from_status=from_status,
            to_status=to_status,
            actor_user_id=ctx.user_id,
            comment=comment,
        )
    )


# --- Salary in force ------------------------------------------------------------------------------


def _config_on(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, day: date) -> SalaryConfiguration | None:
    return db.scalar(
        select(SalaryConfiguration)
        .where(
            SalaryConfiguration.tenant_id == tenant_id,
            SalaryConfiguration.employee_id == employee_id,
            SalaryConfiguration.effective_from <= day,
        )
        .order_by(SalaryConfiguration.effective_from.desc())
        .limit(1)
    )


def _lines(db: Session, cfg: SalaryConfiguration) -> list[tuple[SalaryComponentLine, PayComponent]]:
    return list(
        db.execute(
            select(SalaryComponentLine, PayComponent)
            .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
            .where(SalaryComponentLine.salary_configuration_id == cfg.id)
            .order_by(PayComponent.display_order, PayComponent.code)
        )
        .tuples()
        .all()
    )


def _employee(db: Session, employee_id: uuid.UUID) -> Employee:
    emp = db.get(Employee, employee_id)
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


def _fixed_earnings(rows: list[tuple[SalaryComponentLine, PayComponent]]) -> Decimal:
    return sum(
        (ln.amount or Decimal(0) for ln, c in rows if c.kind == "earning" and c.calculation == "fixed"), Decimal(0)
    )


# --- Cycles -----------------------------------------------------------------------------------------


def _cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, *, lock: bool = False) -> CompensationCycle:
    stmt = select(CompensationCycle).where(
        CompensationCycle.id == cycle_id, CompensationCycle.tenant_id == ctx.tenant_id
    )
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Compensation cycle not found")
    return c


def _cycle_out(db: Session, c: CompensationCycle) -> dict[str, Any]:
    counts: dict[str, int] = dict(
        db.execute(
            select(CompensationProposal.status, func.count())
            .where(CompensationProposal.cycle_id == c.id)
            .group_by(CompensationProposal.status)
        )
        .tuples()
        .all()
    )
    return {
        "id": c.id,
        "name": c.name,
        "effective_date": c.effective_date,
        "status": c.status,
        "department_ids": c.department_ids,
        "designation_ids": c.designation_ids,
        "employment_types": c.employment_types,
        "min_service_months": c.min_service_months,
        "budget_percent": _m(c.budget_percent),
        "currency": c.currency,
        "note": c.note,
        "created_by": c.created_by,
        "applied_by": c.applied_by,
        "applied_at": c.applied_at,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "version": c.version,
        "proposal_counts": {k: int(v) for k, v in counts.items()},
    }


def _check_filters(db: Session, ctx: AuthContext, data: dict[str, Any]) -> None:
    for field, model in (("department_ids", Department), ("designation_ids", Designation)):
        ids = data.get(field) or []
        if ids:
            found = db.scalar(
                select(func.count()).where(
                    model.tenant_id == ctx.tenant_id, model.id.in_([uuid.UUID(str(i)) for i in ids])
                )
            )
            if found != len(set(ids)):
                raise ValidationFailedError("Unknown department or designation", details=[{"field": field}])


def list_cycles(
    db: Session, ctx: AuthContext, *, status: str | None = None, page: int = 1, page_size: int = 20
) -> dict[str, Any]:
    _need_read(ctx)
    stmt = select(CompensationCycle).where(CompensationCycle.tenant_id == ctx.tenant_id)
    if status:
        stmt = stmt.where(CompensationCycle.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(CompensationCycle.effective_date.desc(), CompensationCycle.name)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {"items": [_cycle_out(db, c) for c in rows], "total": total, "page": page, "page_size": page_size}


def get_cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID) -> dict[str, Any]:
    _need_read(ctx)
    return _cycle_out(db, _cycle(db, ctx, cycle_id))


def create_cycle(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need_manage(ctx)
    _check_filters(db, ctx, data)
    if db.scalar(
        select(CompensationCycle.id).where(
            CompensationCycle.tenant_id == ctx.tenant_id, func.lower(CompensationCycle.name) == data["name"].lower()
        )
    ):
        raise ConflictError("A cycle with this name already exists", code="cycle_exists")
    from app.services.payroll_service import settings_for  # noqa: PLC0415

    c = CompensationCycle(
        tenant_id=ctx.tenant_id,
        name=data["name"].strip(),
        effective_date=data["effective_date"],
        department_ids=[str(i) for i in data.get("department_ids") or []],
        designation_ids=[str(i) for i in data.get("designation_ids") or []],
        employment_types=data.get("employment_types") or [],
        min_service_months=data.get("min_service_months"),
        budget_percent=data.get("budget_percent"),
        currency=settings_for(db, ctx.tenant_id).currency,
        note=data.get("note"),
        created_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    _event(db, ctx, c.id, "created", to_status="draft")
    audit_service.record(
        db, ctx=ctx, action="compensation.cycle_created", resource_type="compensation_cycle", resource_id=c.id
    )
    db.commit()
    return _cycle_out(db, c)


def update_cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _need_manage(ctx)
    c = _cycle(db, ctx, cycle_id, lock=True)
    version = data.pop("version", None)
    if version is not None and version != c.version:
        raise ConflictError("The cycle was changed by someone else; reload it", code="stale_version")
    if c.status != "draft":
        raise ConflictError("Only a draft cycle can be edited", code="cycle_not_draft")
    _check_filters(db, ctx, data)
    for key in ("name", "effective_date", "min_service_months", "budget_percent", "note", "employment_types"):
        if key in data:
            setattr(c, key, data[key])
    for key in ("department_ids", "designation_ids"):
        if key in data:
            setattr(c, key, [str(i) for i in data[key] or []])
    audit_service.record(
        db,
        ctx=ctx,
        action="compensation.cycle_updated",
        resource_type="compensation_cycle",
        resource_id=c.id,
        metadata={"fields": sorted(data)},
    )
    db.commit()
    return _cycle_out(db, c)


TRANSITIONS = {"open": ("draft",), "closed": ("open",), "cancelled": ("draft", "open", "closed")}


def transition_cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, to: str) -> dict[str, Any]:
    _need_manage(ctx)
    c = _cycle(db, ctx, cycle_id, lock=True)
    if c.status not in TRANSITIONS.get(to, ()):
        raise ConflictError(f"A {c.status} cycle cannot be moved to {to}", code="invalid_transition")
    if to == "cancelled":
        db.query(CompensationProposal).filter(
            CompensationProposal.cycle_id == c.id, CompensationProposal.status.in_(("draft", "submitted", "approved"))
        ).update({"status": "withdrawn"}, synchronize_session=False)
    before, c.status = c.status, to
    _event(db, ctx, c.id, f"cycle_{to}", from_status=before, to_status=to)
    audit_service.record(
        db,
        ctx=ctx,
        action=f"compensation.cycle_{to}",
        resource_type="compensation_cycle",
        resource_id=c.id,
    )
    db.commit()
    return _cycle_out(db, c)


def _eligible_query(db: Session, c: CompensationCycle):
    stmt = select(Employee).where(
        Employee.tenant_id == c.tenant_id,
        Employee.archived_at.is_(None),
        Employee.status != "exited",
        Employee.date_of_joining <= c.effective_date,
    )
    if c.department_ids:
        stmt = stmt.where(Employee.department_id.in_([uuid.UUID(i) for i in c.department_ids]))
    if c.designation_ids:
        stmt = stmt.where(Employee.designation_id.in_([uuid.UUID(i) for i in c.designation_ids]))
    if c.employment_types:
        stmt = stmt.where(Employee.employment_type.in_(c.employment_types))
    if c.min_service_months:
        stmt = stmt.where(Employee.date_of_joining <= add_months(c.effective_date, -c.min_service_months))
    return stmt


def eligible(
    db: Session, ctx: AuthContext, cycle_id: uuid.UUID, *, q: str | None = None, page: int = 1, page_size: int = 50
) -> dict[str, Any]:
    _need_manage(ctx)
    c = _cycle(db, ctx, cycle_id)
    stmt = _eligible_query(db, c)
    if q:
        stmt = stmt.where(Employee.search_text.contains(q.lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Employee.first_name, Employee.last_name).offset((page - 1) * page_size).limit(page_size)
    )
    proposed = set(db.scalars(select(CompensationProposal.employee_id).where(CompensationProposal.cycle_id == c.id)))
    items = []
    for e in rows:
        cfg = _config_on(db, ctx.tenant_id, e.id, c.effective_date)
        items.append(
            {
                "employee_id": e.id,
                "name": e.full_name,
                "employee_code": e.employee_code,
                "current_monthly": _m(_fixed_earnings(_lines(db, cfg))) if cfg else None,
                "has_salary": cfg is not None,
                "has_proposal": e.id in proposed,
            }
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def budget(db: Session, ctx: AuthContext, cycle_id: uuid.UUID) -> dict[str, Any]:
    _need_read(ctx)
    c = _cycle(db, ctx, cycle_id)
    base = Decimal(0)
    for e in db.scalars(_eligible_query(db, c)):
        cfg = _config_on(db, ctx.tenant_id, e.id, c.effective_date)
        if cfg:
            base += _fixed_earnings(_lines(db, cfg))
    rows = db.execute(
        select(
            CompensationProposal.status, CompensationProposal.current_monthly, CompensationProposal.proposed_monthly
        ).where(CompensationProposal.cycle_id == c.id)
    ).all()
    increase = {"proposed": Decimal(0), "approved": Decimal(0)}
    for status, cur, new in rows:
        if status in ("submitted", "approved", "applied", "draft"):
            increase["proposed"] += new - cur
        if status in ("approved", "applied"):
            increase["approved"] += new - cur
    limit = (base * c.budget_percent / 100).quantize(CENT) if c.budget_percent is not None else None
    return {
        "currency": c.currency,
        "eligible_monthly_total": _m(base),
        "budget_percent": _m(c.budget_percent),
        "budget_monthly": _m(limit),
        "proposed_increase_monthly": _m(increase["proposed"]),
        "approved_increase_monthly": _m(increase["approved"]),
        "over_budget": limit is not None and increase["proposed"] > limit,
    }


# --- Proposals -------------------------------------------------------------------------------------


def _proposal(db: Session, ctx: AuthContext, proposal_id: uuid.UUID, *, lock: bool = False) -> CompensationProposal:
    stmt = select(CompensationProposal).where(
        CompensationProposal.id == proposal_id, CompensationProposal.tenant_id == ctx.tenant_id
    )
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None:
        raise NotFoundError("Proposal not found")
    return p


def _proposal_out(db: Session, p: CompensationProposal) -> dict[str, Any]:
    emp = db.get(Employee, p.employee_id)
    change = p.proposed_monthly - p.current_monthly
    return {
        "id": p.id,
        "cycle_id": p.cycle_id,
        "employee": {"id": emp.id, "name": emp.full_name, "employee_code": emp.employee_code} if emp else None,
        "current_monthly": _m(p.current_monthly),
        "current_annual_ctc": _m(p.current_annual_ctc),
        "change_type": p.change_type,
        "change_value": _m(p.change_value),
        "proposed_monthly": _m(p.proposed_monthly),
        "proposed_annual_ctc": _m(p.proposed_annual_ctc),
        "increase_monthly": _m(change),
        "increase_percent": _m((change * 100 / p.current_monthly).quantize(CENT)) if p.current_monthly else None,
        "currency": p.currency,
        "justification": p.justification,
        "status": p.status,
        "proposed_by": p.proposed_by,
        "submitted_at": p.submitted_at,
        "decided_by": p.decided_by,
        "decided_at": p.decided_at,
        "decision_comment": p.decision_comment,
        "applied_salary_configuration_id": p.applied_salary_configuration_id,
        "applied_at": p.applied_at,
        "has_letter": p.letter_content is not None,
        "created_at": p.created_at,
        "version": p.version,
    }


def _compute(current: Decimal, change_type: str, value: Decimal) -> Decimal:
    if change_type == "percent":
        if value < -50 or value > 200:
            raise ValidationFailedError(
                "A percentage change must be between -50 and 200", details=[{"field": "change_value"}]
            )
        return (current * (100 + value) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    if value <= 0:
        raise ValidationFailedError("Give the new monthly fixed pay", details=[{"field": "change_value"}])
    return value.quantize(CENT)


def list_proposals(
    db: Session,
    ctx: AuthContext,
    cycle_id: uuid.UUID,
    *,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    _need_read(ctx)
    c = _cycle(db, ctx, cycle_id)
    stmt = select(CompensationProposal).where(
        CompensationProposal.tenant_id == ctx.tenant_id, CompensationProposal.cycle_id == c.id
    )
    if status:
        stmt = stmt.where(CompensationProposal.status == status)
    if not _can_manage(ctx):  # approvers see what reached them
        stmt = stmt.where(CompensationProposal.status.in_(("submitted", "approved", "rejected", "applied")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.join(Employee, Employee.id == CompensationProposal.employee_id)
        .order_by(Employee.first_name, Employee.last_name)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {"items": [_proposal_out(db, p) for p in rows], "total": total, "page": page, "page_size": page_size}


def create_proposal(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _need_manage(ctx)
    c = _cycle(db, ctx, cycle_id, lock=True)
    if c.status not in OPEN_FOR_PROPOSALS:
        raise ConflictError("Proposals can be added while the cycle is draft or open", code="cycle_not_open")
    emp_id = data["employee_id"]
    approval_service.employee_or_404(db, ctx.tenant_id, emp_id)
    if db.scalar(_eligible_query(db, c).where(Employee.id == emp_id)) is None:
        raise ValidationFailedError("The employee is not eligible for this cycle", details=[{"field": "employee_id"}])
    if emp_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot propose a revision of your own pay", code="own_compensation")
    if db.scalar(
        select(CompensationProposal.id).where(
            CompensationProposal.cycle_id == c.id, CompensationProposal.employee_id == emp_id
        )
    ):
        raise ConflictError("This employee already has a proposal in the cycle", code="proposal_exists")
    cfg = _config_on(db, ctx.tenant_id, emp_id, c.effective_date)
    if cfg is None:
        raise ValidationFailedError(
            "The employee has no salary configuration in force on the effective date",
            details=[{"field": "employee_id", "message": "no salary"}],
        )
    current = _fixed_earnings(_lines(db, cfg))
    if current <= 0:
        raise ValidationFailedError("The employee's salary has no fixed earnings to revise")
    proposed = _compute(current, data["change_type"], data["change_value"])
    emp = _employee(db, emp_id)
    p = CompensationProposal(
        tenant_id=ctx.tenant_id,
        cycle_id=c.id,
        employee_id=emp_id,
        current_monthly=current,
        current_annual_ctc=emp.annual_ctc,
        change_type=data["change_type"],
        change_value=data["change_value"],
        proposed_monthly=proposed,
        proposed_annual_ctc=(emp.annual_ctc * proposed / current).quantize(CENT) if emp.annual_ctc else None,
        currency=cfg.currency,
        justification=data.get("justification"),
        proposed_by=ctx.user_id,
    )
    db.add(p)
    db.flush()
    _event(db, ctx, c.id, "proposal_created", p, to_status="draft")
    audit_service.record(
        db,
        ctx=ctx,
        action="compensation.proposal_created",
        resource_type="compensation_proposal",
        resource_id=p.id,
        metadata={"cycle_id": str(c.id), "employee_id": str(emp_id)},
    )
    db.commit()
    return _proposal_out(db, p)


def update_proposal(db: Session, ctx: AuthContext, proposal_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _need_manage(ctx)
    p = _proposal(db, ctx, proposal_id, lock=True)
    if data.get("version") is not None and data["version"] != p.version:
        raise ConflictError("The proposal was changed by someone else; reload it", code="stale_version")
    if p.status not in ("draft", "rejected"):
        raise ConflictError("Only a draft or rejected proposal can be changed", code="not_editable")
    c = _cycle(db, ctx, p.cycle_id)
    if c.status not in OPEN_FOR_PROPOSALS:
        raise ConflictError("The cycle is no longer open", code="cycle_not_open")
    if "change_type" in data or "change_value" in data:
        p.change_type = data.get("change_type") or p.change_type
        p.change_value = data["change_value"] if data.get("change_value") is not None else p.change_value
        p.proposed_monthly = _compute(p.current_monthly, p.change_type, p.change_value)
        p.proposed_annual_ctc = (
            (p.current_annual_ctc * p.proposed_monthly / p.current_monthly).quantize(CENT)
            if p.current_annual_ctc
            else None
        )
    if "justification" in data:
        p.justification = data["justification"]
    before, p.status = p.status, "draft"
    _event(db, ctx, c.id, "proposal_updated", p, from_status=before, to_status="draft")
    audit_service.record(
        db, ctx=ctx, action="compensation.proposal_updated", resource_type="compensation_proposal", resource_id=p.id
    )
    db.commit()
    return _proposal_out(db, p)


def submit_proposal(db: Session, ctx: AuthContext, proposal_id: uuid.UUID) -> dict[str, Any]:
    _need_manage(ctx)
    p = _proposal(db, ctx, proposal_id, lock=True)
    c = _cycle(db, ctx, p.cycle_id)
    if c.status != "open":
        raise ConflictError("Open the cycle before submitting proposals", code="cycle_not_open")
    if p.status != "draft":
        raise ConflictError("Only a draft proposal can be submitted", code="not_draft")
    if not (p.justification or "").strip():
        raise ValidationFailedError("Add a justification before submitting", details=[{"field": "justification"}])
    p.status, p.submitted_at = "submitted", _now()
    _event(db, ctx, c.id, "proposal_submitted", p, from_status="draft", to_status="submitted")
    audit_service.record(
        db, ctx=ctx, action="compensation.proposal_submitted", resource_type="compensation_proposal", resource_id=p.id
    )
    db.commit()
    return _proposal_out(db, p)


def withdraw_proposal(db: Session, ctx: AuthContext, proposal_id: uuid.UUID) -> dict[str, Any]:
    _need_manage(ctx)
    p = _proposal(db, ctx, proposal_id, lock=True)
    if p.status not in ("draft", "submitted", "rejected"):
        raise ConflictError("This proposal can no longer be withdrawn", code="not_withdrawable")
    before, p.status = p.status, "withdrawn"
    _event(db, ctx, p.cycle_id, "proposal_withdrawn", p, from_status=before, to_status="withdrawn")
    audit_service.record(
        db, ctx=ctx, action="compensation.proposal_withdrawn", resource_type="compensation_proposal", resource_id=p.id
    )
    db.commit()
    return _proposal_out(db, p)


def decide_proposal(
    db: Session, ctx: AuthContext, proposal_id: uuid.UUID, approve: bool, comment: str | None
) -> dict[str, Any]:
    if not ctx.has(Perm.COMPENSATION_APPROVE):
        raise PermissionDeniedError("Approving salary revisions needs the compensation approval permission")
    p = _proposal(db, ctx, proposal_id, lock=True)
    if p.status != "submitted":
        raise ConflictError("This proposal is not waiting for a decision", code="not_submitted")
    if ctx.user_id == p.proposed_by:
        raise PermissionDeniedError(
            "A revision must be approved by someone other than its proposer", code="self_approval"
        )
    if ctx.employee_id is not None and ctx.employee_id == p.employee_id:
        raise PermissionDeniedError("You cannot decide a revision of your own pay", code="own_compensation")
    if not approve and not (comment and comment.strip()):
        raise ValidationFailedError("Give a reason for rejecting", details=[{"field": "comment"}])
    c = _cycle(db, ctx, p.cycle_id)
    if c.status not in ("open", "closed"):
        raise ConflictError("The cycle is not accepting decisions", code="cycle_not_open")
    to = "approved" if approve else "rejected"
    p.status, p.decided_by, p.decided_at = to, ctx.user_id, _now()
    p.decision_comment = comment.strip() if comment else None
    _event(db, ctx, c.id, f"proposal_{to}", p, from_status="submitted", to_status=to, comment=p.decision_comment)
    audit_service.record(
        db, ctx=ctx, action=f"compensation.proposal_{to}", resource_type="compensation_proposal", resource_id=p.id
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[p.proposed_by],
        type="compensation.decided",
        title=f"Salary revision {to}",
        body=f"A proposal in {c.name} was {to}.",
        resource_type="compensation_proposal",
        resource_id=p.id,
        link=f"/compensation/cycles/{c.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _proposal_out(db, p)


# --- Apply -----------------------------------------------------------------------------------------


def _scaled_lines(
    rows: list[tuple[SalaryComponentLine, PayComponent]], current: Decimal, proposed: Decimal
) -> list[tuple[PayComponent, Decimal | None, Decimal | None]]:
    """Fixed earnings scaled to the proposed total (rounding remainder on the basic, else the
    largest line); other lines carried over unchanged."""
    fixed = [(ln, c) for ln, c in rows if c.kind == "earning" and c.calculation == "fixed"]
    out: dict[uuid.UUID, tuple[PayComponent, Decimal | None, Decimal | None]] = {}
    for ln, c in rows:
        out[c.id] = (c, ln.amount, ln.percent)
    total = Decimal(0)
    for ln, c in fixed:
        new = ((ln.amount or Decimal(0)) * proposed / current).quantize(CENT, rounding=ROUND_HALF_UP)
        out[c.id] = (c, new, None)
        total += new
    if fixed and total != proposed:
        anchor = next((c for _, c in fixed if c.is_basic), None) or max(fixed, key=lambda x: x[0].amount or 0)[1]
        comp, amount, _ = out[anchor.id]
        out[anchor.id] = (comp, (amount or Decimal(0)) + proposed - total, None)
    return list(out.values())


def _letter_content(db: Session, ctx: AuthContext, c: CompensationCycle, p: CompensationProposal) -> dict[str, Any]:
    emp = _employee(db, p.employee_id)
    profile = db.scalar(select(CompanyProfile).where(CompanyProfile.tenant_id == ctx.tenant_id))
    desig = (
        db.scalar(select(Designation.title).where(Designation.id == emp.designation_id)) if emp.designation_id else None
    )
    return {
        "company": {
            "name": profile.display_name if profile else "",
            "legal_name": profile.legal_name if profile else None,
        },
        "employee": {"name": emp.full_name, "code": emp.employee_code, "designation": desig},
        "cycle": c.name,
        "effective_date": c.effective_date.isoformat(),
        "currency": p.currency,
        "previous_monthly": str(p.current_monthly),
        "revised_monthly": str(p.proposed_monthly),
        "previous_annual_ctc": str(p.current_annual_ctc) if p.current_annual_ctc is not None else None,
        "revised_annual_ctc": str(p.proposed_annual_ctc) if p.proposed_annual_ctc is not None else None,
        "issued_on": local_today(db, ctx.tenant_id).isoformat(),
    }


def apply_cycle(db: Session, ctx: AuthContext, cycle_id: uuid.UUID) -> dict[str, Any]:
    _need_manage(ctx)
    c = _cycle(db, ctx, cycle_id, lock=True)
    approval_service.lock(db, ctx.tenant_id, c.id, "compensation_apply")
    if c.status not in ("open", "closed"):
        raise ConflictError("Only an open or closed cycle can be applied", code="invalid_transition")
    pending = db.scalar(
        select(func.count()).where(CompensationProposal.cycle_id == c.id, CompensationProposal.status == "submitted")
    )
    if pending:
        raise ConflictError(f"{pending} proposal(s) still wait for a decision", code="pending_decisions")
    from app.services.payroll_service import _locked_period_covering  # noqa: PLC0415

    locked = _locked_period_covering(db, ctx.tenant_id, c.effective_date)
    if locked is not None:
        raise ConflictError(
            f"Payroll for {locked.name} is approved; the effective date must be after {locked.end_date}. "
            "Use payroll arrears for earlier differences.",
            code="period_locked",
        )
    approved = list(
        db.scalars(
            select(CompensationProposal)
            .where(CompensationProposal.cycle_id == c.id, CompensationProposal.status == "approved")
            .with_for_update()
        )
    )
    applied = 0
    for p in approved:
        cfg = _config_on(db, ctx.tenant_id, p.employee_id, c.effective_date)
        if cfg is None:
            raise ConflictError("An employee's salary configuration was removed; review the proposal", code="no_salary")
        rows = _lines(db, cfg)
        if _fixed_earnings(rows) != p.current_monthly:
            raise ConflictError(
                "An employee's salary changed after the proposal was made; withdraw and propose again",
                code="salary_changed",
                details={"proposal_id": str(p.id)},
            )
        if cfg.effective_from == c.effective_date:
            raise ConflictError(
                "A salary configuration already starts on the effective date for an employee",
                code="salary_exists",
                details={"proposal_id": str(p.id)},
            )
        new = SalaryConfiguration(
            tenant_id=ctx.tenant_id,
            employee_id=p.employee_id,
            effective_from=c.effective_date,
            currency=cfg.currency,
            note=f"Revision: {c.name}"[:500],
            created_by=ctx.user_id,
        )
        db.add(new)
        db.flush()
        for comp, amount, percent in _scaled_lines(rows, p.current_monthly, p.proposed_monthly):
            db.add(
                SalaryComponentLine(
                    tenant_id=ctx.tenant_id,
                    salary_configuration_id=new.id,
                    component_id=comp.id,
                    amount=amount,
                    percent=percent,
                )
            )
        emp = _employee(db, p.employee_id)
        if p.proposed_annual_ctc is not None:
            emp.annual_ctc = p.proposed_annual_ctc
        p.status, p.applied_at, p.applied_salary_configuration_id = "applied", _now(), new.id
        p.letter_content = _letter_content(db, ctx, c, p)
        _event(db, ctx, c.id, "proposal_applied", p, from_status="approved", to_status="applied")
        user = approval_service.user_for_employee(db, ctx.tenant_id, p.employee_id)
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[user],
            type="compensation.letter",
            title="Your salary revision letter is available",
            resource_type="compensation_proposal",
            resource_id=p.id,
            link="/compensation/my-letters",
            dedupe_key=f"compensation-letter:{p.id}",
        )
        applied += 1
    db.query(CompensationProposal).filter(
        CompensationProposal.cycle_id == c.id, CompensationProposal.status.in_(("draft", "rejected"))
    ).update({"status": "withdrawn"}, synchronize_session=False)
    before = c.status
    c.status, c.applied_by, c.applied_at = "applied", ctx.user_id, _now()
    _event(db, ctx, c.id, "cycle_applied", from_status=before, to_status="applied")
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="compensation.cycle_applied",
        resource_type="compensation_cycle",
        resource_id=c.id,
        metadata={"applied": applied, "effective_date": c.effective_date.isoformat()},
    )
    db.commit()
    return _cycle_out(db, c)


def events(db: Session, ctx: AuthContext, cycle_id: uuid.UUID, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    _need_read(ctx)
    c = _cycle(db, ctx, cycle_id)
    stmt = select(CompensationEvent).where(
        CompensationEvent.tenant_id == ctx.tenant_id, CompensationEvent.cycle_id == c.id
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(CompensationEvent.id.desc()).offset((page - 1) * page_size).limit(page_size))
    return {
        "items": [
            {
                "id": e.id,
                "proposal_id": e.proposal_id,
                "action": e.action,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "actor_user_id": e.actor_user_id,
                "comment": e.comment,
                "created_at": e.created_at,
            }
            for e in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


# --- Letters ---------------------------------------------------------------------------------------


def my_letters(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    if ctx.employee_id is None:
        return []
    rows = db.scalars(
        select(CompensationProposal)
        .where(
            CompensationProposal.tenant_id == ctx.tenant_id,
            CompensationProposal.employee_id == ctx.employee_id,
            CompensationProposal.status == "applied",
        )
        .order_by(CompensationProposal.applied_at.desc())
    )
    return [
        {
            "proposal_id": p.id,
            "cycle": (p.letter_content or {}).get("cycle"),
            "effective_date": (p.letter_content or {}).get("effective_date"),
            "issued_on": (p.letter_content or {}).get("issued_on"),
        }
        for p in rows
    ]


def letter_pdf(db: Session, ctx: AuthContext, proposal_id: uuid.UUID) -> tuple[bytes, str]:
    p = _proposal(db, ctx, proposal_id)
    own = ctx.employee_id is not None and p.employee_id == ctx.employee_id
    if not own and not (ctx.has(Perm.COMPENSATION_MANAGE) or ctx.has(Perm.COMPENSATION_APPROVE)):
        raise NotFoundError("Proposal not found")
    if p.letter_content is None:
        raise ConflictError("The letter is issued when the revision is applied", code="not_applied")
    if not own:
        audit_service.record(
            db,
            ctx=ctx,
            action="compensation.letter_viewed",
            resource_type="compensation_proposal",
            resource_id=p.id,
        )
        db.commit()
    return render_letter(p.letter_content), f"salary-revision-{p.letter_content['effective_date']}.pdf"


def render_letter(content: dict[str, Any]) -> bytes:
    company = content.get("company", {})
    emp = content.get("employee", {})
    cur = content.get("currency", "")
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_title(_t("Salary revision letter"))
    pdf.set_creator("ConnectHiveCRM")
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(*BRAND)
    pdf.cell(0, 9, _t(company.get("legal_name") or company.get("name")), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*MUTED)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _t(f"Date: {content.get('issued_on', '')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 7, _t("Salary revision"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(
        0,
        6,
        _t(
            f"Dear {emp.get('name', '')} ({emp.get('code', '')}),\n\n"
            f"Following the {content.get('cycle', '')} review, your fixed monthly pay is revised "
            f"with effect from {content.get('effective_date', '')}."
        ),
    )
    pdf.ln(3)
    pdf.set_fill_color(255, 241, 229)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(110, 7, "", fill=True)
    pdf.cell(40, 7, "Previous", fill=True, align="R")
    pdf.cell(0, 7, "Revised", fill=True, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    rows = [("Fixed monthly pay", content.get("previous_monthly"), content.get("revised_monthly"))]
    if content.get("revised_annual_ctc"):
        rows.append(("Annual CTC", content.get("previous_annual_ctc"), content.get("revised_annual_ctc")))
    for label, old, new in rows:
        pdf.cell(110, 7, _t(label))
        pdf.cell(40, 7, _t(f"{cur} {old}"), align="R")
        pdf.cell(0, 7, _t(f"{cur} {new}"), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(
        0,
        5,
        _t(
            "Component-wise pay follows your salary structure. All other terms of employment are "
            "unchanged. This letter was generated from the approved revision record."
        ),
    )
    if emp.get("designation"):
        pdf.ln(2)
        pdf.cell(0, 5, _t(f"Designation: {emp['designation']}"), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
