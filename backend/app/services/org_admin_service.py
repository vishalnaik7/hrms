"""Phase 17 organisation administration: cost centres and dated organisation changes.

Organisation changes (transfers) move one employee's department, location and/or manager.
They take effect on a date that is today or later. Changes dated today are applied at once.
Later ones are applied by the worker on that date, with every check run again, because the
organisation may have changed in the meantime. A change that is no longer valid is marked
``failed`` with the reason, never forced through.

A batch (bulk update) is all-or-nothing when it is submitted. Every item is validated:
* the employee and the referenced records belong to the company;
* no employee appears twice;
* no employee already has a change scheduled for that date;
* the reporting lines after the whole batch contain no cycle, which a one-by-one check
  could miss (A → B and B → A in the same batch).

Applying a change uses the same rules and history as an employee edit:
* the reference checks in ``employee_service``;
* the effective-dated ``employee_org_assignments`` row;
* the ``employee.department_changed`` workflow event;
* an audit entry with the before and after values.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.core.redis import reset_key
from app.models import CostCenter, Department, Employee, OrgChangeRequest, Tenant, User
from app.schemas.common import Page
from app.schemas.governance import (
    CostCenterOut,
    CostCenterUpdate,
    CostCenterWrite,
    OrgChangeBatch,
    OrgChangeBatchOut,
    OrgChangeOut,
)
from app.services import audit_service, employee_service
from app.services.checklist_service import company_today

_UUID_FIELDS = ("department_id", "location_id", "manager_id")


def _require(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You are not allowed to do this")


# ---------------------------------------------------------------- cost centres


def _cost_center_out(db: Session, cc: CostCenter) -> CostCenterOut:
    depts = db.execute(
        select(Department.id, Department.name, Department.code)
        .where(Department.tenant_id == cc.tenant_id, Department.cost_center_id == cc.id)
        .order_by(Department.name)
    ).all()
    return CostCenterOut(
        id=cc.id,
        code=cc.code,
        name=cc.name,
        description=cc.description,
        status=cc.status,
        departments=[{"id": d.id, "name": d.name, "code": d.code} for d in depts],
        created_at=cc.created_at,
    )


def list_cost_centers(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[CostCenterOut]:
    _require(ctx, Perm.ORG_READ)
    q = select(CostCenter).where(CostCenter.tenant_id == ctx.tenant_id)
    if not include_inactive:
        q = q.where(CostCenter.status == "active")
    return [_cost_center_out(db, cc) for cc in db.scalars(q.order_by(CostCenter.code))]


def _get_cost_center(db: Session, ctx: AuthContext, cc_id: uuid.UUID) -> CostCenter:
    cc = db.scalar(select(CostCenter).where(CostCenter.id == cc_id, CostCenter.tenant_id == ctx.tenant_id))
    if cc is None:
        raise NotFoundError("Cost centre not found")
    return cc


def create_cost_center(db: Session, ctx: AuthContext, data: CostCenterWrite) -> CostCenterOut:
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    code = data.code.upper()
    if db.scalar(select(CostCenter.id).where(CostCenter.tenant_id == ctx.tenant_id, CostCenter.code == code)):
        raise ConflictError("A cost centre with this code already exists", code="duplicate_code")
    cc = CostCenter(tenant_id=ctx.tenant_id, code=code, name=data.name.strip(), description=data.description)
    db.add(cc)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="cost_center.created",
        resource_type="cost_center",
        resource_id=cc.id,
        metadata={"code": code, "name": cc.name},
    )
    db.commit()
    return _cost_center_out(db, cc)


def update_cost_center(db: Session, ctx: AuthContext, cc_id: uuid.UUID, data: CostCenterUpdate) -> CostCenterOut:
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    cc = _get_cost_center(db, ctx, cc_id)
    before = {"name": cc.name, "description": cc.description, "status": cc.status}
    for key, value in data.model_dump(exclude_unset=True).items():
        if value is not None or key == "description":
            setattr(cc, key, value)
    changes = audit_service.diff(before, {"name": cc.name, "description": cc.description, "status": cc.status})
    if changes:
        audit_service.record(
            db, ctx=ctx, action="cost_center.updated", resource_type="cost_center", resource_id=cc.id, metadata=changes
        )
        db.commit()
    return _cost_center_out(db, cc)


def set_department_cost_center(
    db: Session, ctx: AuthContext, department_id: uuid.UUID, cost_center_id: uuid.UUID | None
) -> CostCenterOut | None:
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    dept = db.scalar(
        select(Department)
        .where(Department.id == department_id, Department.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if dept is None:
        raise NotFoundError("Department not found")
    cc = None
    if cost_center_id is not None:
        cc = _get_cost_center(db, ctx, cost_center_id)
        if cc.status != "active":
            raise ValidationFailedError(
                "Inactive cost centre", details=[{"field": "cost_center_id", "message": "Choose an active one"}]
            )
    previous = dept.cost_center_id
    if previous != cost_center_id:
        dept.cost_center_id = cost_center_id
        audit_service.record(
            db,
            ctx=ctx,
            action="department.cost_center_changed",
            resource_type="department",
            resource_id=dept.id,
            metadata={
                "from": str(previous) if previous else None,
                "to": str(cost_center_id) if cost_center_id else None,
            },
        )
        db.commit()
    return _cost_center_out(db, cc) if cc else None


# ---------------------------------------------------------------- organisation changes


def _would_cycle(managers: dict[uuid.UUID, uuid.UUID | None], start: uuid.UUID) -> bool:
    """Walk up from ``start``; True if the chain returns to it."""
    seen = {start}
    current = managers.get(start)
    while current is not None:
        if current in seen:
            return True
        seen.add(current)
        current = managers.get(current)
    return False


def _validate_batch(db: Session, ctx: AuthContext, batch: OrgChangeBatch, today: date) -> dict[uuid.UUID, Employee]:
    errors: list[dict[str, Any]] = []
    ids = [item.employee_id for item in batch.items]
    employees = {
        e.id: e
        for e in db.scalars(select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id.in_(set(ids))))
    }
    seen: set[uuid.UUID] = set()
    for i, item in enumerate(batch.items):
        where = f"items.{i}"
        emp = employees.get(item.employee_id)
        if emp is None or emp.archived_at is not None:
            errors.append({"field": f"{where}.employee_id", "message": "Employee not found"})
            continue
        if item.employee_id in seen:
            errors.append({"field": f"{where}.employee_id", "message": "This employee appears twice in the batch"})
        seen.add(item.employee_id)
        if item.effective_date < today:
            errors.append(
                {
                    "field": f"{where}.effective_date",
                    "message": "Backdated changes are not supported; correct the record on the employee page",
                }
            )
        changes = item.changes()
        try:
            employee_service._validate_references(
                db,
                ctx.tenant_id,
                {k: (uuid.UUID(v) if v else None) for k, v in changes.items()},
                employee_id=emp.id,
                changed=set(changes),
            )
        except ValidationFailedError as exc:
            for d in exc.details or []:
                errors.append({"field": f"{where}.{d.get('field')}", "message": d.get("message")})
    clash = db.execute(
        select(OrgChangeRequest.employee_id, OrgChangeRequest.effective_date).where(
            OrgChangeRequest.tenant_id == ctx.tenant_id,
            OrgChangeRequest.status == "scheduled",
            OrgChangeRequest.employee_id.in_(set(ids)),
        )
    ).all()
    taken = {(e, d) for e, d in clash}
    for i, item in enumerate(batch.items):
        if (item.employee_id, item.effective_date) in taken:
            errors.append(
                {"field": f"items.{i}.effective_date", "message": "A change is already scheduled for this date"}
            )
    # Reporting lines after the whole batch (all dates together: the strictest reading).
    if any("manager_id" in item.model_fields_set for item in batch.items):
        managers: dict[uuid.UUID, uuid.UUID | None] = dict(
            db.execute(
                select(Employee.id, Employee.manager_id).where(
                    Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None)
                )
            )
            .tuples()
            .all()
        )
        for item in batch.items:
            if "manager_id" in item.model_fields_set:
                managers[item.employee_id] = item.manager_id
        for i, item in enumerate(batch.items):
            if "manager_id" in item.model_fields_set and _would_cycle(managers, item.employee_id):
                errors.append({"field": f"items.{i}.manager_id", "message": "This would create a reporting cycle"})
    if errors:
        raise ValidationFailedError("Invalid organisation changes", details=errors)
    return employees


def _apply(db: Session, req: OrgChangeRequest, emp: Employee, actor_user_id: uuid.UUID | None, on: date) -> None:
    """Apply one change to a locked employee row. Raises ValidationFailedError if it is no longer valid."""
    values = {k: (uuid.UUID(v) if v else None) for k, v in req.changes.items()}
    # Walks the live reporting chain, which already includes changes applied before this one.
    employee_service._validate_references(db, req.tenant_id, values, employee_id=emp.id, changed=set(values))
    previous = {k: (str(getattr(emp, k)) if getattr(emp, k) is not None else None) for k in values}
    for key, value in values.items():
        setattr(emp, key, value)
    emp.updated_by = actor_user_id
    db.flush()
    employee_service.record_assignment(db, emp, changed_by=actor_user_id, on=on)
    req.previous = previous
    req.status = "applied"
    req.applied_at = datetime.now(UTC)
    audit_service.record(
        db,
        tenant_id=req.tenant_id,
        actor_user_id=actor_user_id,
        action="org.change_applied",
        resource_type="employee",
        resource_id=emp.id,
        metadata={
            "change_id": str(req.id),
            "effective_date": req.effective_date.isoformat(),
            "from": previous,
            "to": req.changes,
        },
    )
    if "department_id" in values and previous.get("department_id") != req.changes.get("department_id"):
        from app.services import project_service, workflow_service  # noqa: PLC0415 - import cycle

        workflow_service.publish_event(
            db,
            tenant_id=emp.tenant_id,
            event_type="employee.department_changed",
            subject_type="employee",
            subject_id=emp.id,
            employee_id=emp.id,
            payload=workflow_service.employee_payload(emp) | {"previous_department_id": previous.get("department_id")},
            actor_user_id=actor_user_id,
        )
        project_service.on_employee_moved(
            db,
            emp.tenant_id,
            emp.id,
            previous.get("department_id"),
            f"{emp.id}:{emp.version}",
        )


def submit(db: Session, ctx: AuthContext, batch: OrgChangeBatch) -> OrgChangeBatchOut:
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    today = company_today(db, ctx.tenant_id)
    employees = _validate_batch(db, ctx, batch, today)
    batch_id = uuid.uuid4()
    created: list[OrgChangeRequest] = []
    for item in batch.items:
        req = OrgChangeRequest(
            tenant_id=ctx.tenant_id,
            employee_id=item.employee_id,
            batch_id=batch_id,
            changes=item.changes(),
            effective_date=item.effective_date,
            reason=batch.reason.strip(),
            created_by=ctx.user_id,
        )
        db.add(req)
        created.append(req)
    db.flush()
    applied = 0
    # Lock in a stable order so two batches touching the same people cannot deadlock.
    for req in sorted(created, key=lambda r: str(r.employee_id)):
        if req.effective_date <= today:
            emp = db.scalar(
                select(Employee)
                .where(Employee.id == req.employee_id, Employee.tenant_id == ctx.tenant_id)
                .with_for_update()
            )
            if emp is None or req.employee_id not in employees:
                raise NotFoundError("Employee not found")
            _apply(db, req, emp, ctx.user_id, today)
            applied += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="org.changes_submitted",
        resource_type="org_change_batch",
        resource_id=batch_id,
        metadata={"items": len(created), "applied": applied, "scheduled": len(created) - applied},
    )
    db.commit()
    if applied:
        reset_key(employee_service.dashboard_cache_key(ctx.tenant_id))
    items = _outs(db, ctx.tenant_id, [r.id for r in created])
    return OrgChangeBatchOut(batch_id=batch_id, applied=applied, scheduled=len(created) - applied, items=items)


def _outs(db: Session, tenant_id: uuid.UUID, ids: list[uuid.UUID]) -> list[OrgChangeOut]:
    rows = db.execute(
        select(OrgChangeRequest, Employee.first_name, Employee.last_name, Employee.employee_code, User.email)
        .join(Employee, Employee.id == OrgChangeRequest.employee_id)
        .outerjoin(User, User.id == OrgChangeRequest.created_by)
        .where(OrgChangeRequest.tenant_id == tenant_id, OrgChangeRequest.id.in_(ids))
    ).all()
    order = {i: n for n, i in enumerate(ids)}
    return sorted((_out(*r) for r in rows), key=lambda o: order[o.id])


def _out(r: OrgChangeRequest, first: str, last: str | None, code: str, email: str | None) -> OrgChangeOut:
    return OrgChangeOut(
        id=r.id,
        batch_id=r.batch_id,
        employee_id=r.employee_id,
        employee_name=f"{first} {last or ''}".strip(),
        employee_code=code,
        changes=r.changes,
        previous=r.previous,
        effective_date=r.effective_date,
        reason=r.reason,
        status=r.status,
        failure_reason=r.failure_reason,
        created_by_email=email,
        created_at=r.created_at,
        applied_at=r.applied_at,
        cancelled_at=r.cancelled_at,
    )


def list_changes(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 50,
) -> Page[OrgChangeOut]:
    """Company-wide history of organisation changes, newest effective date first."""
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    conditions = [OrgChangeRequest.tenant_id == ctx.tenant_id]
    if status:
        conditions.append(OrgChangeRequest.status == status)
    if employee_id:
        conditions.append(OrgChangeRequest.employee_id == employee_id)
    if date_from:
        conditions.append(OrgChangeRequest.effective_date >= date_from)
    if date_to:
        conditions.append(OrgChangeRequest.effective_date <= date_to)
    total = db.scalar(select(func.count()).select_from(OrgChangeRequest).where(*conditions)) or 0
    rows = db.execute(
        select(OrgChangeRequest, Employee.first_name, Employee.last_name, Employee.employee_code, User.email)
        .join(Employee, Employee.id == OrgChangeRequest.employee_id)
        .outerjoin(User, User.id == OrgChangeRequest.created_by)
        .where(*conditions)
        .order_by(OrgChangeRequest.effective_date.desc(), OrgChangeRequest.created_at.desc(), OrgChangeRequest.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return Page.build([_out(*r) for r in rows], total, page, page_size)


def cancel(db: Session, ctx: AuthContext, change_id: uuid.UUID) -> OrgChangeOut:
    _require(ctx, Perm.ORG_CHANGES_MANAGE)
    req = db.scalar(
        select(OrgChangeRequest)
        .where(OrgChangeRequest.id == change_id, OrgChangeRequest.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if req is None:
        raise NotFoundError("Change not found")
    if req.status != "scheduled":
        raise ConflictError("Only scheduled changes can be cancelled", code="not_scheduled")
    req.status, req.cancelled_by, req.cancelled_at = "cancelled", ctx.user_id, datetime.now(UTC)
    audit_service.record(
        db,
        ctx=ctx,
        action="org.change_cancelled",
        resource_type="employee",
        resource_id=req.employee_id,
        metadata={"change_id": str(req.id), "effective_date": req.effective_date.isoformat()},
    )
    db.commit()
    return _outs(db, ctx.tenant_id, [req.id])[0]


def apply_due(db: Session, *, limit: int = 500) -> dict[str, int]:
    """Worker (system scope): apply scheduled changes whose date has come, per company-local day."""
    result = {"applied": 0, "failed": 0}
    # Candidate prefilter only: the DB date is UTC and a company's local date can run ahead
    # of it. The per-tenant company_today check below is authoritative, so a wider window is safe.
    tenants = db.scalars(
        select(OrgChangeRequest.tenant_id)
        .where(OrgChangeRequest.status == "scheduled", OrgChangeRequest.effective_date <= func.current_date() + 2)
        .distinct()
    ).all()
    for tenant_id in tenants:
        if db.scalar(select(Tenant.status).where(Tenant.id == tenant_id)) != "active":
            continue
        today = company_today(db, tenant_id)
        due = db.scalars(
            select(OrgChangeRequest)
            .where(
                OrgChangeRequest.tenant_id == tenant_id,
                OrgChangeRequest.status == "scheduled",
                OrgChangeRequest.effective_date <= today,
            )
            .order_by(OrgChangeRequest.effective_date, OrgChangeRequest.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        for req in due:
            savepoint = db.begin_nested()
            try:
                emp = db.scalar(select(Employee).where(Employee.id == req.employee_id).with_for_update())
                if emp is None or emp.archived_at is not None:
                    raise ValidationFailedError("The employee is no longer active")
                _apply(db, req, emp, req.created_by, today)
                savepoint.commit()
                result["applied"] += 1
            except ValidationFailedError as exc:
                savepoint.rollback()
                messages = "; ".join(str(d.get("message")) for d in (exc.details or [])) or exc.message
                req.status, req.failure_reason = "failed", messages[:500]
                audit_service.record(
                    db,
                    tenant_id=tenant_id,
                    action="org.change_failed",
                    resource_type="employee",
                    resource_id=req.employee_id,
                    metadata={"change_id": str(req.id), "reason": req.failure_reason},
                )
                result["failed"] += 1
        db.commit()
        if due:
            reset_key(employee_service.dashboard_cache_key(tenant_id))
    return result
