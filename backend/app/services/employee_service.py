import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.exc import StaleDataError

from app.billing import usage
from app.billing.features import EMPLOYEE_DIRECTORY
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    ConflictError,
    EntitlementDeniedError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import reset_key
from app.integrations.files import detect_image
from app.integrations.storage import get_storage, new_key
from app.models import (
    AuditLog,
    Department,
    Designation,
    Employee,
    EmployeeOrgAssignment,
    InvitationStatus,
    Location,
    MembershipStatus,
    StoredFile,
    TeamMembership,
    TenantMembership,
    User,
    UserInvitation,
)
from app.repositories import employee_repository as repo
from app.schemas.common import Page
from app.schemas.employee import (
    ActivityEntry,
    EmployeeCreate,
    EmployeeFilters,
    EmployeeListItem,
    EmployeeOut,
    EmployeeRef,
    EmployeeSelfUpdate,
    EmployeeUpdate,
    NamedRef,
)
from app.services import audit_service, file_service
from app.services.auth_service import revoke_all_sessions

COMPENSATION_FIELDS = {"annual_ctc", "currency"}
REQUIRED_FIELDS = {
    "employee_code",
    "first_name",
    "last_name",
    "work_email",
    "date_of_joining",
    "employment_type",
    "status",
    "currency",
}
AUDITED_FIELDS = [
    "employee_code",
    "first_name",
    "middle_name",
    "last_name",
    "display_name",
    "work_email",
    "work_phone",
    "preferred_language",
    "personal_email",
    "phone",
    "address",
    "date_of_birth",
    "gender",
    "date_of_joining",
    "employment_type",
    "status",
    "department_id",
    "designation_id",
    "location_id",
    "manager_id",
    "annual_ctc",
    "currency",
]


ASSIGNMENT_FIELDS = {"department_id", "location_id", "manager_id"}


def record_assignment(db: Session, emp: Employee, *, changed_by: uuid.UUID | None, on: date | None = None) -> None:
    """Close the employee's open assignment and open one with the current department,
    location and manager. A change on the same day as the open row replaces it in place."""
    today = on or date.today()
    current = db.scalar(
        select(EmployeeOrgAssignment)
        .where(EmployeeOrgAssignment.employee_id == emp.id, EmployeeOrgAssignment.effective_to.is_(None))
        .with_for_update()
    )
    if current is not None and current.effective_from >= today:
        current.department_id, current.location_id = emp.department_id, emp.location_id
        current.manager_employee_id, current.changed_by = emp.manager_id, changed_by
        return
    if current is not None:
        current.effective_to = today
        db.flush()
    db.add(
        EmployeeOrgAssignment(
            tenant_id=emp.tenant_id,
            employee_id=emp.id,
            department_id=emp.department_id,
            location_id=emp.location_id,
            manager_employee_id=emp.manager_id,
            effective_from=today if current is not None else min(today, emp.date_of_joining),
            changed_by=changed_by,
        )
    )


def next_employee_code(db: Session, tenant_id: uuid.UUID, prefix: str = "EMP") -> str:
    """A generated employee code (EMP00001, ...) not used in this company. The per-tenant
    sequence is incremented atomically, so concurrent callers never get the same number."""
    while True:
        value = db.execute(
            text(
                "INSERT INTO tenant_sequences (tenant_id, name, value) VALUES (:t, 'employee_code', 1) "
                "ON CONFLICT (tenant_id, name) DO UPDATE SET value = tenant_sequences.value + 1 RETURNING value"
            ),
            {"t": tenant_id},
        ).scalar_one()
        code = f"{prefix}{value:05d}"
        if not repo.exists_with(db, tenant_id, exclude_id=None, employee_code=code):
            return code


def dashboard_cache_key(tenant_id: uuid.UUID) -> str:
    return f"dash:v2:tenant:{tenant_id}"


def _jsonable(value: Any) -> Any:
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


def _snapshot(emp: Employee) -> dict[str, Any]:
    return {f: _jsonable(getattr(emp, f)) for f in AUDITED_FIELDS}


def to_list_item(emp: Employee) -> EmployeeListItem:
    return EmployeeListItem(
        id=emp.id,
        employee_code=emp.employee_code,
        first_name=emp.first_name,
        last_name=emp.last_name,
        full_name=emp.full_name,
        work_email=emp.work_email,
        status=emp.status,
        employment_type=emp.employment_type,
        date_of_joining=emp.date_of_joining,
        department=NamedRef(id=emp.department.id, name=emp.department.name) if emp.department else None,
        designation=NamedRef(id=emp.designation.id, name=emp.designation.title) if emp.designation else None,
        location=NamedRef(id=emp.location.id, name=emp.location.name) if emp.location else None,
        manager=EmployeeRef.model_validate(emp.manager) if emp.manager else None,
    )


def to_detail(db: Session, ctx: AuthContext, emp: Employee) -> EmployeeOut:
    compensation_visible = ctx.has(Perm.EMPLOYEES_READ_COMPENSATION) or ctx.employee_id == emp.id
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.employee_id == emp.id
        )
    )
    login_role = membership.role_ref.name if membership else None
    return EmployeeOut(
        **to_list_item(emp).model_dump(),
        middle_name=emp.middle_name,
        display_name=emp.display_name,
        work_phone=emp.work_phone,
        preferred_language=emp.preferred_language,
        has_photo=emp.photo_file_id is not None,
        user_id=membership.user_id if membership and ctx.has(Perm.USERS_READ) else None,
        personal_email=emp.personal_email,
        phone=emp.phone,
        address=emp.address,
        date_of_birth=emp.date_of_birth,
        gender=emp.gender,
        annual_ctc=emp.annual_ctc if compensation_visible else None,
        currency=emp.currency if compensation_visible else None,
        compensation_visible=compensation_visible,
        login_role=login_role if ctx.has(Perm.USERS_READ) or ctx.employee_id == emp.id else None,
        login_status=membership.status if membership and ctx.has(Perm.USERS_READ) else None,
        archived_at=emp.archived_at,
        created_at=emp.created_at,
        updated_at=emp.updated_at,
        version=emp.version,
        can_edit=ctx.has(Perm.EMPLOYEES_UPDATE) and emp.archived_at is None,
    )


def list_employees(db: Session, ctx: AuthContext, filters: EmployeeFilters) -> Page[EmployeeListItem]:
    rows, total = repo.search(db, ctx, filters)
    return Page.build([to_list_item(e) for e in rows], total, filters.page, filters.page_size)


def get_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> EmployeeOut:
    emp = repo.get_visible(db, ctx, employee_id)
    if emp is None:
        # 404 rather than 403 so callers cannot probe for records outside their scope.
        raise NotFoundError("Employee not found")
    return to_detail(db, ctx, emp)


def _validate_references(
    db: Session,
    org_id: uuid.UUID,
    values: dict[str, Any],
    employee_id: uuid.UUID | None,
    changed: set[str] | None = None,
) -> None:
    """Check referenced records belong to this company. Inactive departments and locations
    cannot receive *new* assignments (``changed`` = fields being set; None = all)."""
    errors = []
    for field, model in (("department_id", Department), ("designation_id", Designation), ("location_id", Location)):
        ref = values.get(field)
        if ref is None:
            continue
        row = db.execute(select(model).where(model.id == ref, model.tenant_id == org_id)).scalar_one_or_none()
        if row is None:
            errors.append({"field": field, "message": "Not found in this organisation"})
        elif getattr(row, "status", "active") != "active" and (changed is None or field in changed):
            errors.append({"field": field, "message": "Inactive; choose an active one"})

    manager_id = values.get("manager_id")
    if manager_id is not None:
        manager = db.scalar(select(Employee).where(Employee.id == manager_id, Employee.tenant_id == org_id))
        if manager is None or manager.archived_at is not None:
            errors.append({"field": "manager_id", "message": "Manager not found in this organisation"})
        elif employee_id and (
            manager_id == employee_id or repo.manager_chain_contains(db, org_id, manager_id, employee_id)
        ):
            errors.append({"field": "manager_id", "message": "This would create a reporting cycle"})

    dob, doj = values.get("date_of_birth"), values.get("date_of_joining")
    if dob and doj and (doj.year - dob.year) < 14:
        errors.append({"field": "date_of_birth", "message": "Employee must be at least 14 on the joining date"})

    if errors:
        raise ValidationFailedError("Invalid employee data", details=errors)


def _check_unique(db: Session, org_id: uuid.UUID, values: dict[str, Any], exclude_id: uuid.UUID | None = None) -> None:
    errors = []
    if "employee_code" in values and repo.exists_with(
        db, org_id, exclude_id=exclude_id, employee_code=values["employee_code"]
    ):
        errors.append({"field": "employee_code", "message": "Employee code already in use"})
    if "work_email" in values and repo.exists_with(db, org_id, exclude_id=exclude_id, work_email=values["work_email"]):
        errors.append({"field": "work_email", "message": "Work email already in use"})
    if errors:
        raise ConflictError("Employee already exists", details=errors)


def _commit(db: Session) -> None:
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise ConflictError(
            "This record was changed by someone else. Reload and try again.", code="stale_version"
        ) from None
    except IntegrityError:
        db.rollback()
        raise ConflictError("Employee code or work email already in use") from None


def _emit_created(db: Session, emp: Employee, actor_user_id: uuid.UUID | None) -> None:
    """Workflow events for a new employee (written only if a workflow listens)."""
    from app.services import workflow_service  # noqa: PLC0415 - import cycle

    payload = workflow_service.employee_payload(emp)
    workflow_service.publish_event(
        db,
        tenant_id=emp.tenant_id,
        event_type="employee.created",
        subject_type="employee",
        subject_id=emp.id,
        employee_id=emp.id,
        payload=payload,
        actor_user_id=actor_user_id,
    )
    if emp.department_id:
        workflow_service.publish_event(
            db,
            tenant_id=emp.tenant_id,
            event_type="employee.department_changed",
            subject_type="employee",
            subject_id=emp.id,
            employee_id=emp.id,
            payload=payload,
            actor_user_id=actor_user_id,
        )


def create_employee(db: Session, ctx: AuthContext, data: EmployeeCreate) -> EmployeeOut:
    values = data.model_dump()
    values["work_email"] = values["work_email"].lower()
    if values.get("personal_email"):
        values["personal_email"] = values["personal_email"].lower()
    if values.get("annual_ctc") is not None and not ctx.has(Perm.EMPLOYEES_UPDATE_COMPENSATION):
        raise PermissionDeniedError("You are not allowed to set compensation")

    _validate_references(db, ctx.tenant_id, values, employee_id=None)
    _check_unique(db, ctx.tenant_id, values)
    # Concurrency-safe plan limit: reserved in this transaction, released if it rolls back.
    usage.reserve_employee_slot(db, ctx.tenant_id)

    emp = Employee(tenant_id=ctx.tenant_id, created_by=ctx.user_id, updated_by=ctx.user_id, **values)
    db.add(emp)
    db.flush()
    record_assignment(db, emp, changed_by=ctx.user_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="employee.created",
        resource_type="employee",
        resource_id=emp.id,
        metadata=audit_service.diff({}, _snapshot(emp)),
    )
    _emit_created(db, emp, ctx.user_id)
    _commit(db)
    reset_key(dashboard_cache_key(ctx.tenant_id))
    return get_employee(db, ctx, emp.id)


def _apply_update(db: Session, ctx: AuthContext, emp: Employee, values: dict[str, Any], version: int) -> EmployeeOut:
    if emp.version != version:
        raise ConflictError("This record was changed by someone else. Reload and try again.", code="stale_version")
    if emp.archived_at is not None:
        raise ConflictError("Archived employees cannot be edited")

    nulls = [{"field": f, "message": "May not be empty"} for f in REQUIRED_FIELDS if f in values and values[f] is None]
    if nulls:
        raise ValidationFailedError("Invalid employee data", details=nulls)
    for field in ("work_email", "personal_email"):
        if values.get(field):
            values[field] = values[field].lower()

    merged = {f: getattr(emp, f) for f in ("date_of_birth", "date_of_joining")} | values
    changed = {k for k, v in values.items() if getattr(emp, k, None) != v}
    _validate_references(db, ctx.tenant_id, merged, employee_id=emp.id, changed=changed)
    _check_unique(db, ctx.tenant_id, values, exclude_id=emp.id)

    before = _snapshot(emp)
    for key, value in values.items():
        setattr(emp, key, value)
    changes = audit_service.diff(before, _snapshot(emp))
    if changes:
        emp.updated_by = ctx.user_id
        db.flush()
        if ASSIGNMENT_FIELDS & changes.keys():
            record_assignment(db, emp, changed_by=ctx.user_id)
        audit_service.record(
            db, ctx=ctx, action="employee.updated", resource_type="employee", resource_id=emp.id, metadata=changes
        )
        if "department_id" in changes and emp.department_id:
            from app.services import workflow_service  # noqa: PLC0415 - import cycle

            workflow_service.publish_event(
                db,
                tenant_id=emp.tenant_id,
                event_type="employee.department_changed",
                subject_type="employee",
                subject_id=emp.id,
                employee_id=emp.id,
                payload=workflow_service.employee_payload(emp)
                | {"previous_department_id": before.get("department_id")},
                actor_user_id=ctx.user_id,
            )
            from app.services import project_service  # noqa: PLC0415 - import cycle

            project_service.on_employee_moved(
                db, emp.tenant_id, emp.id, before.get("department_id"), f"{emp.id}:{emp.version}"
            )
        _commit(db)
        reset_key(dashboard_cache_key(ctx.tenant_id))
    return get_employee(db, ctx, emp.id)


def update_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID, data: EmployeeUpdate) -> EmployeeOut:
    values = data.model_dump(exclude_unset=True, exclude={"version"})
    if COMPENSATION_FIELDS & values.keys() and not ctx.has(Perm.EMPLOYEES_UPDATE_COMPENSATION):
        raise PermissionDeniedError("You are not allowed to change compensation")
    emp = repo.get_in_org(db, ctx.tenant_id, employee_id, for_update=True)
    if emp is None:
        raise NotFoundError("Employee not found")
    return _apply_update(db, ctx, emp, values, data.version)


def update_self(db: Session, ctx: AuthContext, data: EmployeeSelfUpdate) -> EmployeeOut:
    if ctx.employee_id is None:
        raise NotFoundError("Your account is not linked to an employee record")
    emp = repo.get_in_org(db, ctx.tenant_id, ctx.employee_id, for_update=True)
    if emp is None:
        raise NotFoundError("Employee not found")
    values = data.model_dump(exclude_unset=True, exclude={"version"})
    return _apply_update(db, ctx, emp, values, data.version)


def archive_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> None:
    emp = repo.get_in_org(db, ctx.tenant_id, employee_id, for_update=True)
    if emp is None or emp.archived_at is not None:
        raise NotFoundError("Employee not found")
    if emp.id == ctx.employee_id:
        raise ValidationFailedError("You cannot archive your own record")
    reports = repo.count_active_direct_reports(db, ctx.tenant_id, emp.id)
    if reports:
        raise ConflictError(f"Reassign this employee's {reports} direct report(s) before archiving", code="has_reports")

    emp.archived_at = datetime.now(UTC)
    usage.release_employee_slot(db, ctx.tenant_id)
    # An archived employee must lose access to this company immediately.
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.employee_id == emp.id
        )
    )
    if membership and membership.status != MembershipStatus.DEACTIVATED:
        membership.status = MembershipStatus.DEACTIVATED
        membership.deactivated_at = datetime.now(UTC)
        revoke_all_sessions(db, membership.user_id, tenant_id=ctx.tenant_id)
        db.execute(
            update(UserInvitation)
            .where(UserInvitation.membership_id == membership.id, UserInvitation.status == InvitationStatus.PENDING)
            .values(status=InvitationStatus.REVOKED, revoked_at=datetime.now(UTC))
        )
    # History is kept: open team memberships and the open assignment are ended, not deleted.
    db.execute(
        update(TeamMembership)
        .where(TeamMembership.employee_id == emp.id, TeamMembership.ended_at.is_(None))
        .values(ended_at=datetime.now(UTC))
    )
    db.execute(
        update(EmployeeOrgAssignment)
        .where(EmployeeOrgAssignment.employee_id == emp.id, EmployeeOrgAssignment.effective_to.is_(None))
        .values(effective_to=date.today())
    )
    audit_service.record(db, ctx=ctx, action="employee.archived", resource_type="employee", resource_id=emp.id)
    _commit(db)
    reset_key(dashboard_cache_key(ctx.tenant_id))


def create_basic_employee(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    values: dict[str, Any],
    audit_metadata: dict[str, Any] | None = None,
) -> Employee:
    """Create an employee from the minimal fields used by invitations and imports.

    Validates references (same company, active department/location), uniqueness and the
    plan's employee limit, opens the assignment history and records an audit entry, all
    in the caller's transaction. ``values`` holds Employee column values; the employee
    code is generated when missing.
    """
    from app.billing import entitlements
    from app.services.company_service import load_settings

    # Same rule as the employee API: creating records needs the directory feature in a
    # writable subscription state.
    decision = entitlements.check_entitlement(db, tenant_id, EMPLOYEE_DIRECTORY, write=True)
    if not decision.allowed:
        raise EntitlementDeniedError(decision.message or "Not available on your plan", details=decision.as_details())
    values = dict(values)
    values["work_email"] = values["work_email"].lower()
    values.setdefault("date_of_joining", date.today())
    values.setdefault("employment_type", "full_time")
    values.setdefault("status", "active")
    if not values.get("employee_code"):
        values["employee_code"] = next_employee_code(db, tenant_id, load_settings(db, tenant_id).employee_code_prefix)
    _validate_references(db, tenant_id, values, employee_id=None)
    _check_unique(db, tenant_id, values)
    usage.reserve_employee_slot(db, tenant_id)
    emp = Employee(tenant_id=tenant_id, created_by=actor_user_id, updated_by=actor_user_id, **values)
    db.add(emp)
    db.flush()
    record_assignment(db, emp, changed_by=actor_user_id)
    audit_service.record(
        db,
        action="employee.created",
        resource_type="employee",
        resource_id=emp.id,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        metadata=audit_service.diff({}, _snapshot(emp)) | (audit_metadata or {}),
    )
    _emit_created(db, emp, actor_user_id)
    reset_key(dashboard_cache_key(tenant_id))
    return emp


# --- Photo ------------------------------------------------------------------------------

PHOTO_PURPOSE = "employee_photo"


def _photo_target(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    """HR (``employees:update``) may change anyone's photo; employees their own (``employees:update:self``)."""
    is_self = ctx.employee_id == employee_id
    if not (ctx.has(Perm.EMPLOYEES_UPDATE) or (is_self and ctx.has(Perm.EMPLOYEES_UPDATE_SELF))):
        raise PermissionDeniedError("You cannot change this employee's photo")
    emp = repo.get_in_org(db, ctx.tenant_id, employee_id, for_update=True)
    if emp is None or emp.archived_at is not None:
        raise NotFoundError("Employee not found")
    return emp


def upload_photo(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, data: bytes, filename: str | None
) -> EmployeeOut:
    limit = get_settings().photo_max_bytes
    if len(data) > limit:
        raise PayloadTooLargeError(f"The photo must be at most {limit // (1024 * 1024)} MB")
    file_type = detect_image(data) if data else None
    if file_type is None:
        raise ValidationFailedError("The photo must be a PNG, JPEG or WebP image", code="unsupported_file_type")
    emp = _photo_target(db, ctx, employee_id)
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=PHOTO_PURPOSE, actor=ctx.user_id)
    key = new_key(ctx.tenant_id, PHOTO_PURPOSE, file_type.extension)
    storage = get_storage()
    storage.put(key, data, file_type.content_type)
    try:
        stored = StoredFile(
            tenant_id=ctx.tenant_id,
            purpose=PHOTO_PURPOSE,
            storage_key=key,
            content_type=file_type.content_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            original_name=(filename or "")[:255] or None,
            uploaded_by=ctx.user_id,
            **scan,
        )
        db.add(stored)
        db.flush()
        emp.photo_file_id = stored.id
        emp.updated_by = ctx.user_id
        audit_service.record(db, ctx=ctx, action="employee.photo_updated", resource_type="employee", resource_id=emp.id)
        _commit(db)
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    return get_employee(db, ctx, emp.id)


def remove_photo(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> EmployeeOut:
    emp = _photo_target(db, ctx, employee_id)
    if emp.photo_file_id is not None:
        emp.photo_file_id = None
        emp.updated_by = ctx.user_id
        audit_service.record(db, ctx=ctx, action="employee.photo_removed", resource_type="employee", resource_id=emp.id)
        _commit(db)
    return get_employee(db, ctx, emp.id)


def read_photo(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> tuple[bytes, str]:
    """The photo of an employee the caller may see (same visibility as the profile)."""
    emp = repo.get_visible(db, ctx, employee_id)
    if emp is None or emp.photo_file_id is None:
        raise NotFoundError("No photo")
    stored = db.scalar(
        select(StoredFile).where(StoredFile.id == emp.photo_file_id, StoredFile.tenant_id == ctx.tenant_id)
    )
    # A photo that has not passed its scan is simply not shown (initials instead).
    data = get_storage().get(stored.storage_key) if stored and file_service.is_servable(stored) else None
    if stored is None or data is None:
        raise NotFoundError("No photo")
    return data, stored.content_type


# --- Activity ---------------------------------------------------------------------------

# Audit events about other records that concern an employee carry metadata.employee_id.
RELATED_RESOURCES = ("employee_document", "onboarding", "offboarding")


def activity(db: Session, ctx: AuthContext, employee_id: uuid.UUID, *, limit: int = 50) -> list[ActivityEntry]:
    if not (ctx.has_any(Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_UPDATE) or ctx.employee_id == employee_id):
        raise PermissionDeniedError("You cannot view this employee's activity")
    if repo.get_visible(db, ctx, employee_id) is None:
        raise NotFoundError("Employee not found")
    actor = User.__table__.alias("actor")
    rows = db.execute(
        select(AuditLog.action, actor.c.full_name, AuditLog.created_at, AuditLog.meta)
        .outerjoin(actor, actor.c.id == AuditLog.actor_user_id)
        .where(
            AuditLog.tenant_id == ctx.tenant_id,
            or_(
                and_(AuditLog.resource_type == "employee", AuditLog.resource_id == str(employee_id)),
                and_(
                    AuditLog.resource_type.in_(RELATED_RESOURCES),
                    AuditLog.meta["employee_id"].astext == str(employee_id),
                ),
            ),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
    ).all()
    return [
        ActivityEntry(
            action=action,
            actor=name,
            created_at=at,
            fields=sorted(k for k, v in (meta or {}).items() if isinstance(v, dict) and k in AUDITED_FIELDS),
        )
        for action, name, at, meta in rows
    ]


# --- Export -----------------------------------------------------------------------------

EXPORT_COLUMNS = [
    "Employee code",
    "First name",
    "Last name",
    "Display name",
    "Work e-mail",
    "Work phone",
    "Department",
    "Designation",
    "Location",
    "Manager",
    "Employment type",
    "Status",
    "Date of joining",
]


def export_rows(db: Session, ctx: AuthContext, filters: EmployeeFilters) -> Iterator[list[Any]]:
    """Rows of the caller's visible directory with the current filters, streamed in batches.
    Directory fields only: no salary, personal contact details, birth dates or documents."""
    manager = aliased(Employee)
    stmt = (
        select(
            Employee.employee_code,
            Employee.first_name,
            Employee.last_name,
            Employee.display_name,
            Employee.work_email,
            Employee.work_phone,
            Department.name,
            Designation.title,
            Location.name,
            func.concat(manager.first_name, " ", manager.last_name),
            Employee.employment_type,
            Employee.status,
            Employee.date_of_joining,
        )
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .outerjoin(Location, Location.id == Employee.location_id)
        .outerjoin(manager, manager.id == Employee.manager_id)
        .where(*repo.filter_conditions(ctx, filters))
        .order_by(*repo.order_by(filters))
        .execution_options(yield_per=1000)
    )
    for row in db.execute(stmt):
        yield [
            *row[:10],
            getattr(row[10], "value", row[10]),
            getattr(row[11], "value", row[11]),
            row[12].isoformat() if row[12] else "",
        ]


def record_export(db: Session, ctx: AuthContext, filters: EmployeeFilters) -> int:
    count = db.scalar(select(func.count()).select_from(Employee).where(*repo.filter_conditions(ctx, filters))) or 0
    audit_service.record(
        db,
        ctx=ctx,
        action="employee.exported",
        resource_type="employee",
        metadata={"rows": count, "filters": filters.model_dump(mode="json", exclude={"page", "page_size"})},
    )
    db.commit()
    return count
