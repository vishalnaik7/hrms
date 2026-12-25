"""Asset tracking (Phase 7, feature ``strength.asset_tracking``).

Rules:
- An asset is with at most one employee at a time. Assignment locks the asset row and a
  partial unique index (one open assignment per asset) backs this up under concurrency.
- Assignments are closed (returned, transferred, lost, retired), never deleted; every
  movement also adds a row to the insert-only ``asset_events`` history and the audit log.
- Assigned assets cannot be retired or sent to maintenance until returned; marking an
  assigned asset lost closes its assignment as lost.
- Returning an asset completes the matching "return asset" offboarding task, if any.
- No device-management action (remote lock or wipe, access revocation) is performed.
"""

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetEvent,
    Employee,
    EmployeeStatus,
    Location,
    OffboardingRecord,
    OffboardingTask,
    TaskStatus,
    User,
)
from app.repositories.employee_repository import escape_like
from app.schemas.assets import (
    AssetCategoryOut,
    AssetCategoryWrite,
    AssetDetail,
    AssetEventOut,
    AssetOut,
    AssetSummary,
    AssetTasksResult,
    AssetUpdate,
    AssetWrite,
    AssignIn,
    AssignmentOut,
    MyAssetOut,
    ReturnIn,
    StatusChange,
    TransferIn,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.services import approval_service, audit_service, notification_service, workflow_service
from app.services.checklist_service import OPEN, company_today

DEFAULT_CATEGORIES = (
    ("Laptop", "laptop"),
    ("Desktop", "desktop"),
    ("Mobile phone", "mobile_phone"),
    ("Monitor", "monitor"),
    ("Accessories", "accessories"),
    ("Security device", "security_device"),
    ("Other", "other"),
)


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You do not have permission to perform this action")


# --- Categories -------------------------------------------------------------------------


def ensure_default_categories(db: Session, tenant_id: uuid.UUID) -> None:
    if db.scalar(select(AssetCategory.id).where(AssetCategory.tenant_id == tenant_id).limit(1)):
        return
    db.execute(
        pg_insert(AssetCategory)
        .values([{"id": uuid.uuid4(), "tenant_id": tenant_id, "name": n, "code": c} for n, c in DEFAULT_CATEGORIES])
        .on_conflict_do_nothing()
    )
    db.flush()


def list_categories(db: Session, ctx: AuthContext) -> list[AssetCategoryOut]:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot view assets")
    ensure_default_categories(db, ctx.tenant_id)
    db.commit()
    counts = dict(
        db.execute(
            select(Asset.category_id, func.count()).where(Asset.tenant_id == ctx.tenant_id).group_by(Asset.category_id)
        )
        .tuples()
        .all()
    )
    rows = db.scalars(
        select(AssetCategory).where(AssetCategory.tenant_id == ctx.tenant_id).order_by(AssetCategory.name)
    )
    return [
        AssetCategoryOut(id=c.id, name=c.name, code=c.code, status=c.status, asset_count=counts.get(c.id, 0))
        for c in rows
    ]


def _code(db: Session, tenant_id: uuid.UUID, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] or "category"
    code, n = base, 1
    while db.scalar(select(AssetCategory.id).where(AssetCategory.tenant_id == tenant_id, AssetCategory.code == code)):
        n += 1
        code = f"{base}_{n}"
    return code


def create_category(db: Session, ctx: AuthContext, data: AssetCategoryWrite) -> AssetCategoryOut:
    _require(ctx, Perm.ASSETS_MANAGE)
    ensure_default_categories(db, ctx.tenant_id)
    c = AssetCategory(
        tenant_id=ctx.tenant_id, name=data.name.strip(), code=_code(db, ctx.tenant_id, data.name), status=data.status
    )
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise ConflictError("A category with this name already exists", code="duplicate_name") from None
    audit_service.record(db, ctx=ctx, action="asset_category.created", resource_type="asset_category", resource_id=c.id)
    db.commit()
    return AssetCategoryOut(id=c.id, name=c.name, code=c.code, status=c.status)


def update_category(
    db: Session, ctx: AuthContext, category_id: uuid.UUID, data: AssetCategoryWrite
) -> AssetCategoryOut:
    _require(ctx, Perm.ASSETS_MANAGE)
    c = db.scalar(
        select(AssetCategory).where(AssetCategory.id == category_id, AssetCategory.tenant_id == ctx.tenant_id)
    )
    if c is None:
        raise NotFoundError("Category not found")
    c.name, c.status = data.name.strip(), data.status
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("A category with this name already exists", code="duplicate_name") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="asset_category.updated",
        resource_type="asset_category",
        resource_id=c.id,
        metadata={"name": c.name, "status": c.status},
    )
    db.commit()
    return AssetCategoryOut(id=c.id, name=c.name, code=c.code, status=c.status)


# --- Output -----------------------------------------------------------------------------


def _event(
    db: Session,
    ctx: AuthContext,
    asset: Asset,
    event: str,
    *,
    employee_id: uuid.UUID | None = None,
    assignment_id: uuid.UUID | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        AssetEvent(
            tenant_id=ctx.tenant_id,
            asset_id=asset.id,
            event=event,
            employee_id=employee_id,
            assignment_id=assignment_id,
            actor_user_id=ctx.user_id,
            details=details,
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"asset.{event}",
        resource_type="asset",
        resource_id=asset.id,
        metadata={
            "asset_tag": asset.asset_tag,
            **({"employee_id": str(employee_id)} if employee_id else {}),
            **(details or {}),
        },
    )


def _ref(e: Employee) -> EmployeeRef:
    return EmployeeRef(id=e.id, employee_code=e.employee_code, full_name=e.full_name)


def _base_query(ctx: AuthContext):
    holder = Employee.__table__.alias("holder")
    return (
        select(Asset, AssetCategory.name, Location.name, AssetAssignment, holder.c.id, holder.c.employee_code)
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .outerjoin(Location, Location.id == Asset.location_id)
        .outerjoin(AssetAssignment, (AssetAssignment.asset_id == Asset.id) & AssetAssignment.returned_at.is_(None))
        .outerjoin(holder, holder.c.id == AssetAssignment.employee_id)
        .where(Asset.tenant_id == ctx.tenant_id)
    ), holder


def _out_rows(db: Session, rows: list[Any]) -> list[AssetOut]:
    holder_ids = {r[4] for r in rows if r[4]}
    holders = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(holder_ids)))} if holder_ids else {}
    out = []
    for asset, category, location, assignment, holder_id, _code in rows:
        h = holders.get(holder_id) if holder_id else None
        out.append(
            AssetOut(
                id=asset.id,
                asset_tag=asset.asset_tag,
                category_id=asset.category_id,
                category=category,
                make=asset.make,
                model=asset.model,
                serial_number=asset.serial_number,
                status=asset.status,
                condition=asset.condition,
                location_id=asset.location_id,
                location=location,
                purchase_date=asset.purchase_date,
                notes=asset.notes,
                version=asset.version,
                holder=_ref(h) if h else None,
                assigned_at=assignment.assigned_at if assignment else None,
                expected_return_date=assignment.expected_return_date if assignment else None,
                created_at=asset.created_at,
                updated_at=asset.updated_at,
            )
        )
    return out


def list_assets(
    db: Session,
    ctx: AuthContext,
    *,
    q: str | None,
    status: str | None,
    category_id: uuid.UUID | None,
    employee_id: uuid.UUID | None,
    location_id: uuid.UUID | None,
    overdue_only: bool,
    page: int,
    page_size: int,
) -> Page[AssetOut]:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot view assets")
    stmt, holder = _base_query(ctx)
    if q and (term := q.strip().lower()):
        like = f"%{escape_like(term)}%"
        stmt = stmt.where(
            or_(
                func.lower(Asset.asset_tag).like(like, escape="\\"),
                func.lower(Asset.serial_number).like(like, escape="\\"),
                func.lower(Asset.model).like(like, escape="\\"),
                func.lower(Asset.make).like(like, escape="\\"),
            )
        )
    if status:
        stmt = stmt.where(Asset.status == status)
    if category_id:
        stmt = stmt.where(Asset.category_id == category_id)
    if location_id:
        stmt = stmt.where(Asset.location_id == location_id)
    if employee_id:
        stmt = stmt.where(AssetAssignment.employee_id == employee_id)
    if overdue_only:
        stmt = stmt.where(AssetAssignment.expected_return_date < company_today(db, ctx.tenant_id))
    total = db.scalar(select(func.count()).select_from(stmt.with_only_columns(Asset.id).subquery())) or 0
    rows = db.execute(stmt.order_by(Asset.asset_tag).offset((page - 1) * page_size).limit(page_size)).all()
    return Page.build(_out_rows(db, [tuple(r) for r in rows]), total, page, page_size)


def _load(db: Session, ctx: AuthContext, asset_id: uuid.UUID, *, lock: bool = False) -> Asset:
    stmt = select(Asset).where(Asset.id == asset_id, Asset.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    a = db.scalar(stmt)
    if a is None:
        raise NotFoundError("Asset not found")
    return a


def _assignment_out(db: Session, rows: list[AssetAssignment], today: Any) -> list[AssignmentOut]:
    emp_ids = {r.employee_id for r in rows}
    emps = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))} if emp_ids else {}
    user_ids = {u for r in rows for u in (r.assigned_by, r.received_by) if u}
    names = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))).tuples().all())
        if user_ids
        else {}
    )
    return [
        AssignmentOut(
            id=r.id,
            employee=_ref(emps[r.employee_id]),
            assigned_at=r.assigned_at,
            assigned_by=names.get(r.assigned_by) if r.assigned_by else None,
            expected_return_date=r.expected_return_date,
            condition_at_assignment=r.condition_at_assignment,
            assignment_notes=r.assignment_notes,
            returned_at=r.returned_at,
            received_by=names.get(r.received_by) if r.received_by else None,
            condition_at_return=r.condition_at_return,
            return_notes=r.return_notes,
            end_reason=r.end_reason,
            overdue=r.returned_at is None and r.expected_return_date is not None and r.expected_return_date < today,
        )
        for r in rows
    ]


def get_asset(db: Session, ctx: AuthContext, asset_id: uuid.UUID) -> AssetDetail:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot view assets")
    stmt, _ = _base_query(ctx)
    row = db.execute(stmt.where(Asset.id == asset_id)).first()
    if row is None:
        raise NotFoundError("Asset not found")
    out = _out_rows(db, [tuple(row)])[0]
    assignments = list(
        db.scalars(
            select(AssetAssignment)
            .where(AssetAssignment.asset_id == asset_id)
            .order_by(AssetAssignment.assigned_at.desc())
        )
    )
    return AssetDetail(
        **out.model_dump(), assignments=_assignment_out(db, assignments, company_today(db, ctx.tenant_id))
    )


def history(db: Session, ctx: AuthContext, asset_id: uuid.UUID) -> list[AssetEventOut]:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot view assets")
    _load(db, ctx, asset_id)
    rows = db.execute(
        select(AssetEvent, Employee, User.full_name)
        .outerjoin(Employee, Employee.id == AssetEvent.employee_id)
        .outerjoin(User, User.id == AssetEvent.actor_user_id)
        .where(AssetEvent.asset_id == asset_id, AssetEvent.tenant_id == ctx.tenant_id)
        .order_by(AssetEvent.id.desc())
    ).all()
    return [
        AssetEventOut(
            id=ev.id,
            event=ev.event,
            employee=emp.full_name if emp else None,
            actor=actor,
            details=ev.details,
            occurred_at=ev.occurred_at,
        )
        for ev, emp, actor in rows
    ]


# --- Changes ----------------------------------------------------------------------------


def _validate(db: Session, ctx: AuthContext, data: AssetWrite) -> None:
    cat = db.scalar(
        select(AssetCategory).where(AssetCategory.id == data.category_id, AssetCategory.tenant_id == ctx.tenant_id)
    )
    if cat is None:
        raise ValidationFailedError("Invalid asset", details=[{"field": "category_id", "message": "Unknown category"}])
    if data.location_id and not db.scalar(
        select(Location.id).where(Location.id == data.location_id, Location.tenant_id == ctx.tenant_id)
    ):
        raise ValidationFailedError("Invalid asset", details=[{"field": "location_id", "message": "Unknown location"}])


_DUPLICATE = ConflictError("Another asset already has this tag or serial number", code="duplicate_asset")


def create_asset(db: Session, ctx: AuthContext, data: AssetWrite) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    ensure_default_categories(db, ctx.tenant_id)
    _validate(db, ctx, data)
    a = Asset(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data.model_dump())
    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError:
        raise _DUPLICATE from None
    _event(db, ctx, a, "created", details={"condition": a.condition})
    db.commit()
    return get_asset(db, ctx, a.id)


def update_asset(db: Session, ctx: AuthContext, asset_id: uuid.UUID, data: AssetUpdate) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    a = _load(db, ctx, asset_id, lock=True)
    if a.version != data.version:
        raise ConflictError("The asset was changed by someone else. Reload and try again.", code="stale_version")
    _validate(db, ctx, data)
    fields = data.model_dump(exclude={"version"})
    before = {k: getattr(a, k) for k in fields}
    for k, v in fields.items():
        setattr(a, k, v)
    a.version += 1
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise _DUPLICATE from None
    changed = sorted(k for k in fields if before[k] != fields[k])
    if changed:
        _event(db, ctx, a, "updated", details={"fields": changed})
    db.commit()
    return get_asset(db, ctx, a.id)


def _open_assignment(db: Session, asset_id: uuid.UUID) -> AssetAssignment | None:
    return db.scalar(
        select(AssetAssignment)
        .where(AssetAssignment.asset_id == asset_id, AssetAssignment.returned_at.is_(None))
        .with_for_update()
    )


def _assignable_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None or emp.archived_at is not None:
        raise NotFoundError("Employee not found")
    if emp.status == EmployeeStatus.EXITED:
        raise ConflictError("Assets cannot be assigned to an employee who has left", code="employee_exited")
    return emp


def _new_assignment(db: Session, ctx: AuthContext, a: Asset, emp: Employee, data: AssignIn) -> AssetAssignment:
    if data.expected_return_date and data.expected_return_date < company_today(db, ctx.tenant_id):
        raise ValidationFailedError(
            "The expected return date is in the past",
            details=[{"field": "expected_return_date", "message": "In the past"}],
        )
    assignment = AssetAssignment(
        tenant_id=ctx.tenant_id,
        asset_id=a.id,
        employee_id=emp.id,
        assigned_by=ctx.user_id,
        assigned_at=_now(),
        expected_return_date=data.expected_return_date,
        condition_at_assignment=data.condition or a.condition,
        assignment_notes=data.notes,
    )
    try:
        with db.begin_nested():
            db.add(assignment)
            db.flush()
    except IntegrityError:  # a concurrent request assigned it first
        raise ConflictError("This asset is already assigned", code="already_assigned") from None
    a.status = "assigned"
    a.condition = assignment.condition_at_assignment
    a.version += 1
    workflow_service.emit(
        db,
        tenant_id=ctx.tenant_id,
        event_type="asset.assigned",
        subject_type="asset_assignment",
        subject_id=assignment.id,
        employee_id=emp.id,
        extra={"category_id": a.category_id},
        actor_user_id=ctx.user_id,
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, emp.id)],
        type="asset.assigned",
        title="A company asset was assigned to you",
        resource_type="asset",
        resource_id=a.id,
        link="/my-assets",
        exclude_user=ctx.user_id,
    )
    return assignment


def assign(db: Session, ctx: AuthContext, asset_id: uuid.UUID, data: AssignIn) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    a = _load(db, ctx, asset_id, lock=True)
    if a.status != "available" or _open_assignment(db, a.id) is not None:
        raise ConflictError(f"The asset is {a.status.replace('_', ' ')}, not available", code="not_available")
    emp = _assignable_employee(db, ctx, data.employee_id)
    assignment = _new_assignment(db, ctx, a, emp, data)
    _event(db, ctx, a, "assigned", employee_id=emp.id, assignment_id=assignment.id)
    db.commit()
    return get_asset(db, ctx, a.id)


def _close(
    db: Session, ctx: AuthContext, assignment: AssetAssignment, reason: str, condition: str | None, notes: str | None
) -> None:
    assignment.returned_at = _now()
    assignment.received_by = ctx.user_id
    assignment.condition_at_return = condition
    assignment.return_notes = notes
    assignment.end_reason = reason
    # A matching offboarding task ("return asset") is completed by the return itself.
    db.execute(
        update(OffboardingTask)
        .where(
            OffboardingTask.tenant_id == ctx.tenant_id,
            OffboardingTask.source_key == f"asset:{assignment.id}",
            OffboardingTask.status == TaskStatus.PENDING,
        )
        .values(status=TaskStatus.COMPLETED, completed_at=_now(), completed_by=ctx.user_id)
    )


def return_asset(db: Session, ctx: AuthContext, asset_id: uuid.UUID, data: ReturnIn) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    a = _load(db, ctx, asset_id, lock=True)
    assignment = _open_assignment(db, a.id)
    if assignment is None:
        raise ConflictError("The asset is not assigned", code="not_assigned")
    _close(db, ctx, assignment, "returned", data.condition, data.notes)
    a.status = data.next_status
    a.condition = data.condition
    a.version += 1
    _event(
        db,
        ctx,
        a,
        "returned",
        employee_id=assignment.employee_id,
        assignment_id=assignment.id,
        details={"condition": data.condition, "next_status": data.next_status},
    )
    db.commit()
    return get_asset(db, ctx, a.id)


def transfer(db: Session, ctx: AuthContext, asset_id: uuid.UUID, data: TransferIn) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    a = _load(db, ctx, asset_id, lock=True)
    current = _open_assignment(db, a.id)
    if current is None:
        raise ConflictError("The asset is not assigned; assign it instead", code="not_assigned")
    if current.employee_id == data.employee_id:
        raise ConflictError("The asset is already with this employee", code="same_employee")
    emp = _assignable_employee(db, ctx, data.employee_id)
    _close(db, ctx, current, "transferred", data.return_condition or a.condition, data.notes)
    db.flush()
    a.status = "available"
    assignment = _new_assignment(db, ctx, a, emp, data)
    _event(
        db,
        ctx,
        a,
        "transferred",
        employee_id=emp.id,
        assignment_id=assignment.id,
        details={"from_employee_id": str(current.employee_id)},
    )
    db.commit()
    return get_asset(db, ctx, a.id)


def change_status(db: Session, ctx: AuthContext, asset_id: uuid.UUID, data: StatusChange) -> AssetDetail:
    _require(ctx, Perm.ASSETS_MANAGE)
    a = _load(db, ctx, asset_id, lock=True)
    if a.version != data.version:
        raise ConflictError("The asset was changed by someone else. Reload and try again.", code="stale_version")
    if a.status == data.status:
        return get_asset(db, ctx, a.id)
    if a.status == "retired":
        raise ConflictError("Retired assets cannot change status", code="retired")
    current = _open_assignment(db, a.id)
    details: dict[str, Any] = {"from": a.status, "to": data.status, **({"note": data.note} if data.note else {})}
    if current is not None:
        if data.status != "lost":
            raise ConflictError("Return the asset before changing its status", code="assigned")
        _close(db, ctx, current, "lost", None, data.note)
        details["employee_id"] = str(current.employee_id)
    a.status = data.status
    a.version += 1
    _event(db, ctx, a, "status_changed", assignment_id=current.id if current else None, details=details)
    db.commit()
    return get_asset(db, ctx, a.id)


# --- Employee views, offboarding, summary, export ---------------------------------------


def employee_assets(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, *, include_returned: bool
) -> list[MyAssetOut]:
    own = ctx.employee_id == employee_id
    if not (ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE) or (own and ctx.has(Perm.ASSETS_READ_SELF))):
        raise PermissionDeniedError("You cannot view these assets")
    conditions = [AssetAssignment.tenant_id == ctx.tenant_id, AssetAssignment.employee_id == employee_id]
    if not include_returned:
        conditions.append(AssetAssignment.returned_at.is_(None))
    rows = db.execute(
        select(AssetAssignment, Asset, AssetCategory.name)
        .join(Asset, Asset.id == AssetAssignment.asset_id)
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .where(*conditions)
        .order_by(AssetAssignment.assigned_at.desc())
    ).all()
    return [
        MyAssetOut(
            asset_tag=a.asset_tag,
            category=cat,
            make=a.make,
            model=a.model,
            serial_number=a.serial_number,
            assigned_at=s.assigned_at,
            expected_return_date=s.expected_return_date,
            returned_at=s.returned_at,
            condition_at_assignment=s.condition_at_assignment,
        )
        for s, a, cat in rows
    ]


def add_offboarding_tasks(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> AssetTasksResult:
    """One "return asset" task per asset the leaver still holds (idempotent)."""
    if not ctx.has(Perm.OFFBOARDING_MANAGE):
        raise PermissionDeniedError("You cannot manage offboarding")
    rec = db.scalar(
        select(OffboardingRecord)
        .where(OffboardingRecord.id == record_id, OffboardingRecord.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if rec is None:
        raise NotFoundError("Offboarding record not found")
    if rec.status not in OPEN:
        raise ConflictError("The offboarding is closed", code="not_open")
    rows = db.execute(
        select(AssetAssignment, Asset, AssetCategory.name)
        .join(Asset, Asset.id == AssetAssignment.asset_id)
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .where(
            AssetAssignment.tenant_id == ctx.tenant_id,
            AssetAssignment.employee_id == rec.employee_id,
            AssetAssignment.returned_at.is_(None),
        )
    ).all()
    position = (
        db.scalar(select(func.max(OffboardingTask.position)).where(OffboardingTask.record_id == rec.id)) or 0
    ) + 1
    values = [
        {
            "id": uuid.uuid4(),
            "tenant_id": ctx.tenant_id,
            "record_id": rec.id,
            "title": f"Return {cat.lower()} {a.asset_tag}"[:200],
            "description": " ".join(x for x in (a.make, a.model, a.serial_number and f"S/N {a.serial_number}") if x)
            or None,
            "assignee_user_id": ctx.user_id,
            "due_date": rec.exit_date,
            "position": position + i,
            "employee_visible": True,
            "category": "it",
            "source_key": f"asset:{s.id}",
        }
        for i, (s, a, cat) in enumerate(rows)
    ]
    created = 0
    if values:
        created = len(
            db.execute(
                pg_insert(OffboardingTask)
                .values(values)
                .on_conflict_do_nothing(
                    index_elements=["record_id", "source_key"], index_where=OffboardingTask.source_key.is_not(None)
                )
                .returning(OffboardingTask.id)
            ).all()
        )
    if created:
        audit_service.record(
            db,
            ctx=ctx,
            action="offboarding.asset_tasks_added",
            resource_type="offboarding",
            resource_id=rec.id,
            metadata={"tasks": created},
        )
    db.commit()
    return AssetTasksResult(created=created, open_assignments=len(rows))


def summary(db: Session, ctx: AuthContext) -> AssetSummary:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot view assets")
    by_status = dict(
        db.execute(select(Asset.status, func.count()).where(Asset.tenant_id == ctx.tenant_id).group_by(Asset.status))
        .tuples()
        .all()
    )
    by_category = db.execute(
        select(AssetCategory.name, Asset.status, func.count())
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .where(Asset.tenant_id == ctx.tenant_id)
        .group_by(AssetCategory.name, Asset.status)
        .order_by(AssetCategory.name)
    ).all()
    cats: dict[str, dict[str, int]] = {}
    for name, status, n in by_category:
        cats.setdefault(name, {})[status] = n
    open_ = (AssetAssignment.tenant_id == ctx.tenant_id) & AssetAssignment.returned_at.is_(None)
    overdue = db.scalar(
        select(func.count())
        .select_from(AssetAssignment)
        .where(open_, AssetAssignment.expected_return_date < company_today(db, ctx.tenant_id))
    )
    holders = db.scalar(select(func.count(func.distinct(AssetAssignment.employee_id))).where(open_))
    return AssetSummary(
        by_status={s: by_status.get(s, 0) for s in ("available", "assigned", "in_maintenance", "lost", "retired")},
        by_category=[{"category": k, **v, "total": sum(v.values())} for k, v in cats.items()],
        overdue_returns=overdue or 0,
        assigned_employees=holders or 0,
    )


def export_rows(db: Session, ctx: AuthContext) -> Iterator[list[Any]]:
    if not ctx.has_any(Perm.ASSETS_READ, Perm.ASSETS_MANAGE):
        raise PermissionDeniedError("You cannot export assets")
    stmt, holder = _base_query(ctx)
    return _export(db, stmt.add_columns(holder.c.first_name, holder.c.last_name).order_by(Asset.asset_tag))


def _export(db: Session, stmt: Any) -> Iterator[list[Any]]:
    yield [
        "Asset tag",
        "Category",
        "Make",
        "Model",
        "Serial number",
        "Status",
        "Condition",
        "Location",
        "Holder code",
        "Holder",
        "Assigned at",
        "Expected return",
    ]
    for asset, category, location, assignment, _hid, code, first, last in db.execute(
        stmt.execution_options(yield_per=1000)
    ):
        yield [
            asset.asset_tag,
            category,
            asset.make or "",
            asset.model or "",
            asset.serial_number or "",
            asset.status,
            asset.condition,
            location or "",
            code or "",
            f"{first} {last}" if first else "",
            assignment.assigned_at.isoformat() if assignment else "",
            assignment.expected_return_date.isoformat() if assignment and assignment.expected_return_date else "",
        ]
