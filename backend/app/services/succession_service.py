"""Succession planning (Phase 19, module 8).

HR defines critical roles and nominates possible successors with a readiness and a reason; another
authorised person approves or rejects each nomination (never their own). The plan is confidential
and advisory: approving a successor records a plan, it never promotes, transfers or changes anyone.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import CriticalRole, Department, Designation, Employee, SuccessionNomination, User
from app.services import approval_service, audit_service

READINESS_ORDER = {"ready_now": 0, "one_to_two_years": 1, "three_plus_years": 2}


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext, *perms: Perm) -> None:
    if not ctx.has_any(*(perms or (Perm.SUCCESSION_MANAGE, Perm.SUCCESSION_APPROVE))):
        raise PermissionDeniedError("You cannot see succession plans")


def _name(e: Employee | None) -> str | None:
    return e.full_name if e else None


def _role(db: Session, ctx: AuthContext, role_id: uuid.UUID) -> CriticalRole:
    r = db.scalar(select(CriticalRole).where(CriticalRole.id == role_id, CriticalRole.tenant_id == ctx.tenant_id))
    if r is None:
        raise NotFoundError("Role not found")
    return r


def _check_refs(db: Session, ctx: AuthContext, data: dict[str, Any]) -> None:
    for model, key, label in (
        (Designation, "designation_id", "Designation"),
        (Department, "department_id", "Department"),
        (Employee, "incumbent_employee_id", "Employee"),
    ):
        if (
            data.get(key)
            and db.scalar(select(model.id).where(model.id == data[key], model.tenant_id == ctx.tenant_id)) is None
        ):
            raise NotFoundError(f"{label} not found")


def _bench(db: Session, role_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    out: dict[uuid.UUID, dict[str, int]] = {rid: {} for rid in role_ids}
    if not role_ids:
        return out
    for rid, readiness, status, n in db.execute(
        select(SuccessionNomination.role_id, SuccessionNomination.readiness, SuccessionNomination.status, func.count())
        .where(SuccessionNomination.role_id.in_(role_ids), SuccessionNomination.status.in_(("nominated", "approved")))
        .group_by(SuccessionNomination.role_id, SuccessionNomination.readiness, SuccessionNomination.status)
    ).tuples():
        key = readiness if status == "approved" else "pending"
        out[rid][key] = out[rid].get(key, 0) + n
    return out


def _role_out(r: CriticalRole, names: dict[str, str | None], bench: dict[str, int]) -> dict[str, Any]:
    ready_now = bench.get("ready_now", 0)
    return {
        "id": r.id,
        "title": r.title,
        "designation_id": r.designation_id,
        "designation": names.get("designation"),
        "department_id": r.department_id,
        "department": names.get("department"),
        "incumbent_employee_id": r.incumbent_employee_id,
        "incumbent": names.get("incumbent"),
        "criticality": r.criticality,
        "vacancy_risk": r.vacancy_risk,
        "notes": r.notes,
        "status": r.status,
        "bench": {
            "ready_now": ready_now,
            "one_to_two_years": bench.get("one_to_two_years", 0),
            "three_plus_years": bench.get("three_plus_years", 0),
            "pending": bench.get("pending", 0),
        },
        # A role whose loss would hurt and that nobody approved is ready to take on now.
        "at_risk": r.status == "active" and ready_now == 0 and (r.criticality == "high" or r.vacancy_risk == "high"),
        "updated_at": r.updated_at,
    }


def list_roles(db: Session, ctx: AuthContext, *, status: str | None = "active") -> dict[str, Any]:
    _require(ctx)
    conds: list[Any] = [CriticalRole.tenant_id == ctx.tenant_id]
    if status:
        conds.append(CriticalRole.status == status)
    rows = db.execute(
        select(CriticalRole, Designation.title, Department.name, Employee)
        .outerjoin(Designation, Designation.id == CriticalRole.designation_id)
        .outerjoin(Department, Department.id == CriticalRole.department_id)
        .outerjoin(Employee, Employee.id == CriticalRole.incumbent_employee_id)
        .where(*conds)
        .order_by(CriticalRole.title)
    ).all()
    bench = _bench(db, [r.id for r, *_ in rows])
    items = [
        _role_out(r, {"designation": des, "department": dept, "incumbent": _name(inc)}, bench[r.id])
        for r, des, dept, inc in rows
    ]
    return {
        "items": items,
        "summary": {
            "roles": len(items),
            "at_risk": sum(1 for i in items if i["at_risk"]),
            "with_ready_now": sum(1 for i in items if i["bench"]["ready_now"] > 0),
            "pending_nominations": sum(i["bench"]["pending"] for i in items),
        },
    }


def save_role(db: Session, ctx: AuthContext, role_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.SUCCESSION_MANAGE)
    _check_refs(db, ctx, data)
    title = data["title"].strip()
    if db.scalar(
        select(CriticalRole.id).where(
            CriticalRole.tenant_id == ctx.tenant_id, CriticalRole.title == title, CriticalRole.id != role_id
        )
    ):
        raise ConflictError("A critical role with this title already exists", code="duplicate_title")
    if role_id is None:
        r = CriticalRole(tenant_id=ctx.tenant_id, created_by=ctx.user_id, title=title)
        db.add(r)
        action = "succession.role_created"
    else:
        r = _role(db, ctx, role_id)
        action = "succession.role_updated"
    r.title = title
    for f in ("designation_id", "department_id", "incumbent_employee_id", "criticality", "vacancy_risk", "notes"):
        if f in data:
            setattr(r, f, data[f])
    if data.get("status"):
        r.status = data["status"]
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action=action,
        resource_type="critical_role",
        resource_id=r.id,
        metadata={"criticality": r.criticality, "vacancy_risk": r.vacancy_risk, "status": r.status},
    )
    db.commit()
    return get_role(db, ctx, r.id)


def get_role(db: Session, ctx: AuthContext, role_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    r = _role(db, ctx, role_id)
    names = {
        "designation": db.scalar(select(Designation.title).where(Designation.id == r.designation_id))
        if r.designation_id
        else None,
        "department": db.scalar(select(Department.name).where(Department.id == r.department_id))
        if r.department_id
        else None,
        "incumbent": _name(db.get(Employee, r.incumbent_employee_id)) if r.incumbent_employee_id else None,
    }
    rows = db.execute(
        select(SuccessionNomination, Employee, Designation.title)
        .join(Employee, Employee.id == SuccessionNomination.employee_id)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .where(SuccessionNomination.role_id == r.id)
        .order_by(SuccessionNomination.created_at)
    ).all()
    users = dict(
        db.execute(
            select(User.id, User.full_name).where(
                User.id.in_({u for n, _, _ in rows for u in (n.nominated_by, n.decided_by) if u})
            )
        )
        .tuples()
        .all()
    )
    nominations = sorted(
        (
            {
                "id": n.id,
                "employee_id": e.id,
                "employee_name": e.full_name,
                "employee_code": e.employee_code,
                "current_designation": des,
                "readiness": n.readiness,
                "rationale": n.rationale,
                "development_plan": n.development_plan,
                "status": n.status,
                "nominated_by": users.get(n.nominated_by) if n.nominated_by else None,
                "decided_by": users.get(n.decided_by) if n.decided_by else None,
                "decided_at": n.decided_at,
                "decision_comment": n.decision_comment,
                "created_at": n.created_at,
                "can_decide": n.status == "nominated"
                and ctx.has(Perm.SUCCESSION_APPROVE)
                and n.nominated_by != ctx.user_id
                and e.id != ctx.employee_id,
            }
            for n, e, des in rows
        ),
        key=lambda x: ({"approved": 0, "nominated": 1}.get(x["status"], 2), READINESS_ORDER.get(x["readiness"], 9)),
    )
    bench = _bench(db, [r.id])[r.id]
    return {**_role_out(r, names, bench), "nominations": nominations}


def nominate(db: Session, ctx: AuthContext, role_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, Perm.SUCCESSION_MANAGE)
    r = _role(db, ctx, role_id)
    if r.status != "active":
        raise ConflictError("This role is archived", code="role_archived")
    emp = approval_service.employee_or_404(db, ctx.tenant_id, data["employee_id"])
    if emp.status == "exited" or emp.archived_at is not None:
        raise ConflictError("Only current employees can be nominated", code="not_employed")
    if emp.id == r.incumbent_employee_id:
        raise ValidationFailedError("The current holder cannot be their own successor", code="incumbent")
    try:
        with db.begin_nested():
            n = SuccessionNomination(
                tenant_id=ctx.tenant_id,
                role_id=r.id,
                employee_id=emp.id,
                readiness=data["readiness"],
                rationale=data["rationale"].strip(),
                development_plan=(data.get("development_plan") or "").strip() or None,
                nominated_by=ctx.user_id,
            )
            db.add(n)
            db.flush()
    except IntegrityError:
        raise ConflictError("This person is already nominated for this role", code="duplicate_nomination") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="succession.nominated",
        resource_type="critical_role",
        resource_id=r.id,
        metadata={"nomination_id": str(n.id), "employee_id": str(emp.id), "readiness": n.readiness},
    )
    db.commit()
    return get_role(db, ctx, r.id)


def _nomination(db: Session, ctx: AuthContext, nomination_id: uuid.UUID) -> SuccessionNomination:
    n = db.scalar(
        select(SuccessionNomination)
        .where(SuccessionNomination.id == nomination_id, SuccessionNomination.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if n is None:
        raise NotFoundError("Nomination not found")
    return n


def decide(
    db: Session, ctx: AuthContext, nomination_id: uuid.UUID, approve: bool, comment: str | None
) -> dict[str, Any]:
    _require(ctx, Perm.SUCCESSION_APPROVE)
    n = _nomination(db, ctx, nomination_id)
    if n.status != "nominated":
        raise ConflictError("This nomination has already been decided", code="already_decided")
    if n.nominated_by == ctx.user_id:
        raise PermissionDeniedError("You cannot approve your own nomination", code="self_approval")
    if n.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot decide on a nomination of yourself", code="self_approval")
    if not approve and not (comment or "").strip():
        raise ValidationFailedError("Give a reason for rejecting", code="comment_required")
    n.status = "approved" if approve else "rejected"
    n.decided_by, n.decided_at, n.decision_comment = ctx.user_id, _now(), (comment or "").strip() or None
    audit_service.record(
        db,
        ctx=ctx,
        action=f"succession.{n.status}",
        resource_type="critical_role",
        resource_id=n.role_id,
        metadata={"nomination_id": str(n.id), "employee_id": str(n.employee_id)},
    )
    db.commit()
    return get_role(db, ctx, n.role_id)


def withdraw(db: Session, ctx: AuthContext, nomination_id: uuid.UUID, reason: str) -> dict[str, Any]:
    _require(ctx, Perm.SUCCESSION_MANAGE)
    n = _nomination(db, ctx, nomination_id)
    if n.status not in ("nominated", "approved"):
        raise ConflictError("This nomination is already closed", code="already_closed")
    n.status, n.decision_comment = "withdrawn", reason.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="succession.withdrawn",
        resource_type="critical_role",
        resource_id=n.role_id,
        metadata={"nomination_id": str(n.id)},
    )
    db.commit()
    return get_role(db, ctx, n.role_id)


def update_nomination(db: Session, ctx: AuthContext, nomination_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Change readiness or the development plan. Changing an approved nomination's readiness sends
    it back for approval: an approval covers what was approved, nothing else."""
    _require(ctx, Perm.SUCCESSION_MANAGE)
    n = _nomination(db, ctx, nomination_id)
    if n.status not in ("nominated", "approved"):
        raise ConflictError("This nomination is closed", code="already_closed")
    if data.get("readiness") and data["readiness"] != n.readiness:
        n.readiness = data["readiness"]
        if n.status == "approved":
            n.status, n.decided_by, n.decided_at = "nominated", None, None
            n.nominated_by = ctx.user_id
    if "development_plan" in data:
        n.development_plan = (data["development_plan"] or "").strip() or None
    audit_service.record(
        db,
        ctx=ctx,
        action="succession.nomination_updated",
        resource_type="critical_role",
        resource_id=n.role_id,
        metadata={"nomination_id": str(n.id), "readiness": n.readiness, "status": n.status},
    )
    db.commit()
    return get_role(db, ctx, n.role_id)
