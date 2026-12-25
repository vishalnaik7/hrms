"""Bulk user import from CSV: upload -> validate -> preview -> confirm -> background processing.

- The tenant always comes from the request host; the file has no tenant column and any
  unknown column (including one named like a tenant or company id) is ignored and listed.
- Parsing is defensive: size and row caps, UTF-8 only, NUL bytes, duplicate or missing
  headers, over-long cells and malformed quoting are rejected with clear messages.
- Each row is validated against this company's roles (and the uploader's delegation
  rights), departments, locations, designations and existing users/employees, and against
  duplicates inside the file. Nothing is created before confirmation.
- Processing runs in the worker, in batches, one savepoint per row: a failing row is
  recorded with its error and the rest continue. Managers that are other rows of the same
  file are linked in a second pass. Plan limits are enforced per row by the same services
  the UI uses, so an import cannot exceed them.
- The error report escapes cells that a spreadsheet would treat as formulas.
"""

import csv
import hashlib
import io
import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any, cast

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import CursorResult, func, insert, select, text, update
from sqlalchemy.orm import Session

from app.billing import entitlements as ent
from app.billing import usage
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.csv_safe import safe_cell
from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm, can_delegate
from app.core.redis import incr_window, read_window
from app.integrations.email import EmailMessage, deliver
from app.integrations.storage import get_storage, new_key
from app.models import (
    Department,
    Designation,
    Employee,
    ImportRowStatus,
    ImportStatus,
    Location,
    MembershipStatus,
    Role,
    StoredFile,
    TenantMembership,
    User,
    UserImport,
    UserImportRow,
)
from app.models.employee import EmploymentType
from app.repositories import employee_repository as repo
from app.schemas.auth import normalize_email
from app.schemas.common import Page
from app.schemas.imports import ImportConfirm, ImportOut, ImportRowOut
from app.services import audit_service, employee_service, file_service, invitation_service

log = logging.getLogger(__name__)

COLUMNS = [
    "email",
    "first_name",
    "last_name",
    "role",
    "employee_code",
    "department_code",
    "location_code",
    "designation",
    "manager_email",
    "date_of_joining",
    "employment_type",
]
REQUIRED = {"email", "first_name", "last_name"}
MAX_CELL = 255
IMPORT_PURPOSE = "user_import"
_email = TypeAdapter(EmailStr)


def template_csv() -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    writer.writerow(
        [
            "priya.sharma@example.com",
            "Priya",
            "Sharma",
            "Employee",
            "",
            "ENG",
            "MUM",
            "Associate",
            "",
            "2026-11-01",
            "full_time",
        ]
    )
    return out.getvalue()


# --- Parsing ----------------------------------------------------------------------------


def _parse(data: bytes) -> tuple[list[dict[str, str]], list[str]]:
    settings = get_settings()
    if not data.strip():
        raise ValidationFailedError("The file is empty")
    if b"\x00" in data:
        raise ValidationFailedError("The file contains binary data; upload a CSV file")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationFailedError("The file must be UTF-8 encoded CSV (save as 'CSV UTF-8')") from None
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    try:
        header = next(reader)
    except (StopIteration, csv.Error):
        raise ValidationFailedError("The file has no header row") from None
    names = [h.strip().lower().replace(" ", "_") for h in header]
    if len(set(names)) != len(names):
        raise ValidationFailedError("The header has duplicate column names")
    if missing := REQUIRED - set(names):
        raise ValidationFailedError(
            f"Missing required column(s): {', '.join(sorted(missing))}. Download the template for the expected format."
        )
    ignored = [h for h in names if h not in COLUMNS]
    rows: list[dict[str, str]] = []
    try:
        for raw in reader:
            if not any(cell.strip() for cell in raw):
                continue
            if len(rows) >= settings.import_max_rows:
                raise ValidationFailedError(f"The file has more than {settings.import_max_rows} rows; split it")
            row = {name: (raw[i].strip() if i < len(raw) else "") for i, name in enumerate(names) if name in COLUMNS}
            if len(raw) > len(names):
                row["__extra__"] = "1"
            rows.append(row)
    except csv.Error as exc:
        raise ValidationFailedError(f"The CSV is malformed near line {reader.line_num}: {exc}") from None
    if not rows:
        raise ValidationFailedError("The file has a header but no data rows")
    return rows, ignored


class _Lookups:
    def __init__(self, db: Session, ctx: AuthContext):
        t = ctx.tenant_id
        self.roles: dict[str, Role] = {}
        for role in db.scalars(
            select(Role).where(
                Role.scope == "tenant", Role.status == "active", (Role.tenant_id.is_(None)) | (Role.tenant_id == t)
            )
        ):
            self.roles[role.name.lower()] = role
            self.roles[role.code.lower()] = role
        self.departments = {
            c.lower(): (i, s)
            for i, c, s in db.execute(
                select(Department.id, Department.code, Department.status).where(Department.tenant_id == t)
            )
        }
        self.locations = {
            c.lower(): (i, s)
            for i, c, s in db.execute(
                select(Location.id, Location.code, Location.status).where(Location.tenant_id == t)
            )
        }
        self.designations = {
            title.lower(): i
            for i, title in db.execute(select(Designation.id, Designation.title).where(Designation.tenant_id == t))
        }


def _validate_rows(db: Session, ctx: AuthContext, rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    lk = _Lookups(db, ctx)
    default_role = lk.roles.get("employee")
    emails = [normalize_email(r.get("email", "")) for r in rows]
    file_emails: dict[str, int] = {}
    all_file_emails = set(emails)
    # Existing state, fetched in bulk (never one query per row).
    existing_users = {
        email: (status, uid)
        for email, status, uid in db.execute(
            select(User.normalized_email, TenantMembership.status, User.id)
            .join(TenantMembership, TenantMembership.user_id == User.id)
            .where(TenantMembership.tenant_id == ctx.tenant_id, User.normalized_email.in_(emails))
        )
    }
    employees_by_email = {
        e.work_email.lower(): e
        for e in db.scalars(
            select(Employee).where(Employee.tenant_id == ctx.tenant_id, func.lower(Employee.work_email).in_(emails))
        )
    }
    linked_employee_ids = set(
        db.scalars(
            select(TenantMembership.employee_id).where(
                TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.employee_id.is_not(None)
            )
        )
    )
    manager_emails = {r.get("manager_email", "").lower() for r in rows if r.get("manager_email")}
    managers = {
        e.work_email.lower(): e.id
        for e in db.scalars(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                func.lower(Employee.work_email).in_(manager_emails),
                Employee.archived_at.is_(None),
            )
        )
    }
    codes = [r["employee_code"] for r in rows if r.get("employee_code")]
    taken_codes = {
        c.lower(): eid
        for c, eid in db.execute(
            select(Employee.employee_code, Employee.id).where(
                Employee.tenant_id == ctx.tenant_id, Employee.employee_code.in_(codes)
            )
        )
    }
    file_codes: set[str] = set()

    out = []
    for index, (row, email) in enumerate(zip(rows, emails, strict=True), start=1):
        errors: list[dict[str, str]] = []

        def err(field: str, message: str, errors: list[dict[str, str]] = errors) -> None:
            errors.append({"field": field, "message": message})

        if row.pop("__extra__", None):
            err("row", "Has more cells than the header")
        for name, value in row.items():
            if len(value) > MAX_CELL:
                err(name, f"Longer than {MAX_CELL} characters")
        data: dict[str, Any] = {"raw": dict(row), "email": email}
        try:
            _email.validate_python(row.get("email", ""))
        except ValidationError:
            err("email", "Not a valid e-mail address")
        if email in file_emails:
            err("email", f"Duplicate of row {file_emails[email]}")
        elif email:
            file_emails[email] = index
        for name in ("first_name", "last_name"):
            value = row.get(name, "")
            if not value:
                err(name, "Required")
            elif len(value) > 100:
                err(name, "Longer than 100 characters")
            data[name] = value

        role_name = row.get("role", "").lower()
        role = lk.roles.get(role_name) if role_name else default_role
        if role is None:
            err("role", "Unknown or inactive role")
        elif not can_delegate(ctx.permissions, role.permission_codes):
            err("role", f"You cannot grant the {role.name} role")
        else:
            data["role_id"], data["role_name"] = role.id, role.name

        if email in existing_users:
            status, _ = existing_users[email]
            if status == MembershipStatus.DEACTIVATED:
                err("email", "Belongs to a deactivated user; reactivate them instead")
            else:
                err(
                    "email",
                    "Already a user of this company" if status == MembershipStatus.ACTIVE else "Already invited",
                )

        existing = employees_by_email.get(email)
        if existing is not None:
            if existing.archived_at is not None:
                err("email", "Belongs to an archived employee")
            elif existing.id in linked_employee_ids:
                err("email", "This employee already has a user account")
            else:
                data["existing_employee_id"] = str(existing.id)
                data["existing_employee_code"] = existing.employee_code
        else:
            code = row.get("employee_code", "")
            if code:
                if not all(ch.isalnum() or ch in "_-" for ch in code) or len(code) > 30:
                    err("employee_code", "Letters, digits, '-' and '_' only, at most 30")
                elif code.lower() in taken_codes or code.lower() in file_codes:
                    err("employee_code", "Already in use")
                file_codes.add(code.lower())
                data["employee_code"] = code
            for field, table, label in (
                ("department_code", lk.departments, "department"),
                ("location_code", lk.locations, "location"),
            ):
                value = row.get(field, "").lower()
                if not value:
                    continue
                found = table.get(value)
                if found is None:
                    err(field, f"Unknown {label} code")
                elif found[1] != "active":
                    err(field, f"The {label} is inactive")
                else:
                    data[field.replace("_code", "_id")] = str(found[0])
            title = row.get("designation", "").lower()
            if title:
                if title in lk.designations:
                    data["designation_id"] = str(lk.designations[title])
                else:
                    err("designation", "Unknown designation")
            doj = row.get("date_of_joining", "")
            if doj:
                try:
                    data["date_of_joining"] = date.fromisoformat(doj).isoformat()
                except ValueError:
                    err("date_of_joining", "Use the format YYYY-MM-DD")
            etype = row.get("employment_type", "").lower()
            if etype:
                if etype in {e.value for e in EmploymentType}:
                    data["employment_type"] = etype
                else:
                    err("employment_type", "One of full_time, part_time, contract, intern")

        manager = row.get("manager_email", "").lower()
        if manager:
            if manager == email:
                err("manager_email", "An employee cannot manage themself")
            elif manager in managers:
                data["manager_id"] = str(managers[manager])
            elif manager in all_file_emails:
                data["manager_email"] = manager  # resolved after that row is created
            else:
                err("manager_email", "No employee or row in this file has this e-mail")
        out.append({"data": data, "errors": errors})
    return out


# --- Upload / preview -------------------------------------------------------------------


def _check_rate(tenant_id: uuid.UUID) -> None:
    limit = get_settings().imports_per_tenant_per_hour
    key = f"rl:import:tenant:{tenant_id}"
    count, retry_after = read_window(key)
    if count >= limit:
        raise RateLimitedError("Too many imports in the last hour. Try again later.", retry_after=retry_after)
    incr_window(key, 3600)


def upload(db: Session, ctx: AuthContext, data: bytes, filename: str | None) -> ImportOut:
    settings = get_settings()
    if len(data) > settings.import_max_bytes:
        raise PayloadTooLargeError(f"The file must be at most {settings.import_max_bytes // (1024 * 1024)} MB")
    _check_rate(ctx.tenant_id)
    # Scanned before any parsing. An import cannot wait for a later scan, so a scanner outage
    # refuses the upload instead (fail closed).
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=IMPORT_PURPOSE, actor=ctx.user_id)
    if scan["scan_status"] == "pending_scan":
        raise ConflictError(
            "The file could not be scanned right now. Try again in a few minutes.", code="scanner_unavailable"
        )
    rows, ignored = _parse(data)
    validated = _validate_rows(db, ctx, rows)

    key = new_key(ctx.tenant_id, IMPORT_PURPOSE, "csv")
    storage = get_storage()
    storage.put(key, data)
    try:
        stored = StoredFile(
            tenant_id=ctx.tenant_id,
            purpose=IMPORT_PURPOSE,
            storage_key=key,
            content_type="text/csv",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            original_name=(filename or "")[:255] or None,
            uploaded_by=ctx.user_id,
            **scan,
        )
        db.add(stored)
        db.flush()
        invalid = sum(1 for v in validated if v["errors"])
        imp = UserImport(
            tenant_id=ctx.tenant_id,
            status=ImportStatus.VALIDATED,
            file_id=stored.id,
            original_name=stored.original_name,
            total_rows=len(validated),
            valid_rows=len(validated) - invalid,
            invalid_rows=invalid,
            ignored_columns=ignored,
            created_by=ctx.user_id,
        )
        db.add(imp)
        db.flush()
        db.execute(
            insert(UserImportRow),
            [
                {
                    "id": uuid.uuid4(),
                    "import_id": imp.id,
                    "tenant_id": ctx.tenant_id,
                    "row_number": i,
                    "data": v["data"],
                    "status": ImportRowStatus.INVALID if v["errors"] else ImportRowStatus.PENDING,
                    "errors": v["errors"],
                }
                for i, v in enumerate(validated, start=1)
            ],
        )
        audit_service.record(
            db,
            ctx=ctx,
            action="import.uploaded",
            resource_type="user_import",
            resource_id=imp.id,
            metadata={"rows": len(validated), "invalid": invalid, "file": stored.original_name},
        )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    return get_import(db, ctx, imp.id)


def _get(db: Session, tenant_id: uuid.UUID, import_id: uuid.UUID, *, lock: bool = False) -> UserImport:
    stmt = select(UserImport).where(UserImport.id == import_id, UserImport.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    imp = db.scalar(stmt)
    if imp is None:
        raise NotFoundError("Import not found")
    return imp


def _out(db: Session, imp: UserImport) -> ImportOut:
    new_employees = (
        db.scalar(
            select(func.count())
            .select_from(UserImportRow)
            .where(
                UserImportRow.import_id == imp.id,
                UserImportRow.status == ImportRowStatus.PENDING,
                UserImportRow.data["existing_employee_id"].astext.is_(None),
            )
        )
        or 0
    )
    limits = ent.load(db, imp.tenant_id).limits
    lines = {line.key: line.used for line in usage.report(db, imp.tenant_id)}
    emp_limit, user_limit = limits.get("employees"), limits.get("users")
    creator = db.scalar(select(User.full_name).where(User.id == imp.created_by)) if imp.created_by else None
    return ImportOut(
        id=imp.id,
        status=imp.status,
        original_name=imp.original_name,
        send_invitations=imp.send_invitations,
        total_rows=imp.total_rows,
        valid_rows=imp.valid_rows,
        invalid_rows=imp.invalid_rows,
        processed_rows=imp.processed_rows,
        succeeded_rows=imp.succeeded_rows,
        failed_rows=imp.failed_rows,
        new_employees=new_employees,
        employee_slots_left=None if emp_limit is None else max(0, emp_limit - lines.get("employees", 0)),
        user_seats_left=None if user_limit is None else max(0, user_limit - lines.get("users", 0)),
        ignored_columns=imp.ignored_columns,
        last_error=imp.last_error,
        created_by=creator,
        created_at=imp.created_at,
        confirmed_at=imp.confirmed_at,
        started_at=imp.started_at,
        finished_at=imp.finished_at,
    )


def get_import(db: Session, ctx: AuthContext, import_id: uuid.UUID) -> ImportOut:
    return _out(db, _get(db, ctx.tenant_id, import_id))


def list_imports(db: Session, ctx: AuthContext, *, page: int, page_size: int) -> Page[ImportOut]:
    conditions = [UserImport.tenant_id == ctx.tenant_id]
    total = db.scalar(select(func.count()).select_from(UserImport).where(*conditions)) or 0
    imports = db.scalars(
        select(UserImport)
        .where(*conditions)
        .order_by(UserImport.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page.build([_out(db, i) for i in imports], total, page, page_size)


def _row_out(row: UserImportRow) -> ImportRowOut:
    d = row.data
    raw = d.get("raw", {})
    if d.get("existing_employee_id"):
        action = f"Link employee {d.get('existing_employee_code')} and invite"
    else:
        action = "Create employee and invite"
    return ImportRowOut(
        row_number=row.row_number,
        status=row.status,
        email=raw.get("email"),
        full_name=" ".join(x for x in (raw.get("first_name"), raw.get("last_name")) if x) or None,
        role=d.get("role_name") or raw.get("role") or None,
        department=raw.get("department_code") or None,
        location=raw.get("location_code") or None,
        manager_email=raw.get("manager_email") or None,
        action=action if row.status != ImportRowStatus.INVALID else None,
        errors=row.errors,
    )


def list_rows(
    db: Session, ctx: AuthContext, import_id: uuid.UUID, *, status: str | None, page: int, page_size: int
) -> Page[ImportRowOut]:
    imp = _get(db, ctx.tenant_id, import_id)
    conditions = [UserImportRow.import_id == imp.id]
    if status == "errors":
        conditions.append(UserImportRow.status.in_([ImportRowStatus.INVALID, ImportRowStatus.FAILED]))
    elif status:
        conditions.append(UserImportRow.status == status)
    total = db.scalar(select(func.count()).select_from(UserImportRow).where(*conditions)) or 0
    rows = db.scalars(
        select(UserImportRow)
        .where(*conditions)
        .order_by(UserImportRow.row_number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page.build([_row_out(r) for r in rows], total, page, page_size)


def error_report(db: Session, ctx: AuthContext, import_id: uuid.UUID) -> str:
    imp = _get(db, ctx.tenant_id, import_id)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["row", *COLUMNS, "errors"])
    rows = db.scalars(
        select(UserImportRow)
        .where(
            UserImportRow.import_id == imp.id,
            UserImportRow.status.in_([ImportRowStatus.INVALID, ImportRowStatus.FAILED]),
        )
        .order_by(UserImportRow.row_number)
    )
    for row in rows:
        raw = row.data.get("raw", {})
        messages = "; ".join(f"{e['field']}: {e['message']}" for e in row.errors)
        writer.writerow([row.row_number, *(safe_cell(raw.get(c, "")) for c in COLUMNS), safe_cell(messages)])
    return out.getvalue()


# --- Confirm / cancel / retry -----------------------------------------------------------


def confirm(db: Session, ctx: AuthContext, import_id: uuid.UUID, data: ImportConfirm) -> ImportOut:
    imp = _get(db, ctx.tenant_id, import_id, lock=True)
    if imp.status != ImportStatus.VALIDATED:
        raise ConflictError(f"This import is {imp.status} and cannot be confirmed")
    if imp.valid_rows == 0:
        raise ConflictError("There are no valid rows to import")
    if _out(db, imp).new_employees and not ctx.has(Perm.EMPLOYEES_CREATE):
        raise PermissionDeniedError("This import creates employee records, which you are not allowed to do")
    imp.status = ImportStatus.QUEUED
    imp.send_invitations = data.send_invitations
    imp.confirmed_by = ctx.user_id
    imp.confirmed_at = datetime.now(UTC)
    audit_service.record(
        db,
        ctx=ctx,
        action="import.confirmed",
        resource_type="user_import",
        resource_id=imp.id,
        metadata={"valid_rows": imp.valid_rows, "send_invitations": data.send_invitations},
    )
    db.commit()
    return get_import(db, ctx, imp.id)


def cancel(db: Session, ctx: AuthContext, import_id: uuid.UUID) -> ImportOut:
    imp = _get(db, ctx.tenant_id, import_id, lock=True)
    if imp.status not in (ImportStatus.VALIDATED, ImportStatus.QUEUED):
        raise ConflictError(f"This import is {imp.status} and cannot be cancelled")
    imp.status = ImportStatus.CANCELLED
    imp.finished_at = datetime.now(UTC)
    audit_service.record(db, ctx=ctx, action="import.cancelled", resource_type="user_import", resource_id=imp.id)
    db.commit()
    return get_import(db, ctx, imp.id)


def retry(db: Session, ctx: AuthContext, import_id: uuid.UUID) -> ImportOut:
    """Queue again the rows that failed during processing (validation errors need a new file)."""
    imp = _get(db, ctx.tenant_id, import_id, lock=True)
    if imp.status not in (ImportStatus.FAILED, ImportStatus.COMPLETED):
        raise ConflictError(f"This import is {imp.status} and cannot be retried")
    reset = cast(
        CursorResult[Any],
        db.execute(
            update(UserImportRow)
            .where(UserImportRow.import_id == imp.id, UserImportRow.status == ImportRowStatus.FAILED)
            .values(status=ImportRowStatus.PENDING, errors=[])
        ),
    ).rowcount
    pending = db.scalar(
        select(func.count())
        .select_from(UserImportRow)
        .where(UserImportRow.import_id == imp.id, UserImportRow.status == ImportRowStatus.PENDING)
    )
    if not pending:
        raise ConflictError("There are no failed rows to retry")
    imp.status = ImportStatus.QUEUED
    imp.failed_rows = max(0, imp.failed_rows - reset)
    imp.processed_rows = max(0, imp.processed_rows - reset)
    imp.confirmed_by = ctx.user_id
    imp.last_error = None
    imp.finished_at = None
    audit_service.record(
        db, ctx=ctx, action="import.retried", resource_type="user_import", resource_id=imp.id, metadata={"rows": reset}
    )
    db.commit()
    return get_import(db, ctx, imp.id)


# --- Processing (worker) ----------------------------------------------------------------


def _confirmer_context(db: Session, imp: UserImport) -> AuthContext:
    """The confirming user's *current* rights: if they lost access or permissions since
    confirming, the import stops instead of acting on stale authority."""
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == imp.tenant_id, TenantMembership.user_id == imp.confirmed_by
        )
    )
    user = db.get(User, imp.confirmed_by) if imp.confirmed_by else None
    if membership is None or user is None or not membership.is_active or not user.is_active:
        raise PermissionDeniedError("The user who confirmed this import no longer has access")
    perms = frozenset(membership.role_ref.permission_codes)
    if Perm.USERS_INVITE not in perms:
        raise PermissionDeniedError("The user who confirmed this import can no longer invite users")
    return AuthContext(
        user_id=user.id,
        email=user.email,
        role=membership.role,
        permissions=perms,
        ip_address=None,
        request_id=None,
        tenant_id=imp.tenant_id,
        membership_id=membership.id,
        employee_id=membership.employee_id,
    )


def _process_row(db: Session, ctx: AuthContext, imp: UserImport, row: UserImportRow) -> list[EmailMessage]:
    d = row.data
    role = db.get(Role, d["role_id"])
    if role is None or role.status != "active" or (role.tenant_id not in (None, ctx.tenant_id)):
        raise ValidationFailedError("The role is no longer available")
    if not can_delegate(ctx.permissions, role.permission_codes):
        raise PermissionDeniedError(f"You cannot grant the {role.name} role")
    if d.get("existing_employee_id"):
        employee = db.scalar(
            select(Employee).where(
                Employee.id == uuid.UUID(d["existing_employee_id"]), Employee.tenant_id == ctx.tenant_id
            )
        )
        if employee is None or employee.archived_at is not None:
            raise ValidationFailedError("The employee no longer exists")
    else:
        if Perm.EMPLOYEES_CREATE not in ctx.permissions:
            raise PermissionDeniedError("Not allowed to create employee records")
        values: dict[str, Any] = {
            "first_name": d["first_name"],
            "last_name": d["last_name"],
            "work_email": d["email"],
        }
        for key in ("employee_code", "employment_type"):
            if d.get(key):
                values[key] = d[key]
        for key in ("department_id", "location_id", "designation_id", "manager_id"):
            if d.get(key):
                values[key] = uuid.UUID(d[key])
        if d.get("date_of_joining"):
            values["date_of_joining"] = date.fromisoformat(d["date_of_joining"])
        employee = employee_service.create_basic_employee(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            values=values,
            audit_metadata={"import_id": str(imp.id)},
        )
    invitation, raw = invitation_service.create_invitation(
        db,
        tenant_id=ctx.tenant_id,
        actor=ctx,
        actor_user_id=ctx.user_id,
        email=d["email"],
        role=role,
        employee=employee,
        full_name=f"{d['first_name']} {d['last_name']}",
        import_id=imp.id,
    )
    row.employee_id = employee.id
    row.user_id = db.scalar(select(TenantMembership.user_id).where(TenantMembership.id == invitation.membership_id))
    if not imp.send_invitations:
        return []
    inviter = db.scalar(select(User.full_name).where(User.id == ctx.user_id))
    return [invitation_service._message(db, invitation, raw, inviter=inviter)]


def _error_message(exc: Exception) -> list[dict[str, str]]:
    if isinstance(exc, AppError):
        if isinstance(exc.details, list) and exc.details and isinstance(exc.details[0], dict):
            return [
                {"field": str(e.get("field", "row")), "message": str(e.get("message", exc.message))}
                for e in exc.details
            ]
        return [{"field": "row", "message": exc.message}]
    return [{"field": "row", "message": "Unexpected error; retry the import"}]


def _link_managers(db: Session, ctx: AuthContext, imp: UserImport) -> None:
    """Second pass: rows whose manager is another row of this file."""
    rows = db.scalars(
        select(UserImportRow).where(
            UserImportRow.import_id == imp.id,
            UserImportRow.status == ImportRowStatus.CREATED,
            UserImportRow.data["manager_email"].astext.is_not(None),
        )
    ).all()
    for row in rows:
        manager_email = row.data["manager_email"]
        manager_id = db.scalar(
            select(Employee.id).where(
                Employee.tenant_id == ctx.tenant_id,
                func.lower(Employee.work_email) == manager_email,
                Employee.archived_at.is_(None),
            )
        )
        emp = db.scalar(select(Employee).where(Employee.id == row.employee_id, Employee.tenant_id == ctx.tenant_id))
        if emp is None or manager_id is None or emp.manager_id is not None:
            continue
        if manager_id == emp.id or repo.manager_chain_contains(db, ctx.tenant_id, manager_id, emp.id):
            row.errors = [
                *row.errors,
                {"field": "manager_email", "message": "Not linked: would create a reporting cycle"},
            ]
            continue
        emp.manager_id = manager_id
        db.flush()
        employee_service.record_assignment(db, emp, changed_by=ctx.user_id)
        audit_service.record(
            db,
            ctx=ctx,
            action="employee.updated",
            resource_type="employee",
            resource_id=emp.id,
            metadata={"manager_id": {"from": None, "to": str(manager_id)}, "import_id": str(imp.id)},
        )
    db.commit()


def process(db: Session, import_id: uuid.UUID) -> UserImport:
    """Process one claimed import. Commits after every batch, so progress is visible and a
    crash loses at most one batch (its rows stay pending and are picked up on retry)."""
    batch_size = get_settings().import_batch_size
    imp = db.get_one(UserImport, import_id)
    try:
        ctx = _confirmer_context(db, imp)
    except AppError as exc:
        imp.status = ImportStatus.FAILED
        imp.last_error = exc.message
        imp.finished_at = datetime.now(UTC)
        db.commit()
        return imp

    while True:
        rows = db.scalars(
            select(UserImportRow)
            .where(UserImportRow.import_id == imp.id, UserImportRow.status == ImportRowStatus.PENDING)
            .order_by(UserImportRow.row_number)
            .limit(batch_size)
        ).all()
        if not rows:
            break
        messages: list[EmailMessage] = []
        for row in rows:
            try:
                with db.begin_nested():
                    messages += _process_row(db, ctx, imp, row)
                row.status = ImportRowStatus.CREATED
                imp.succeeded_rows += 1
            except Exception as exc:  # one bad row never stops the import
                if not isinstance(exc, AppError):
                    log.exception("import row failed", extra={"import_id": str(imp.id), "row": row.row_number})
                row.status = ImportRowStatus.FAILED
                row.errors = _error_message(exc)
                imp.failed_rows += 1
            row.processed_at = datetime.now(UTC)
            imp.processed_rows += 1
        db.commit()
        for message in messages:
            deliver(message)

    _link_managers(db, ctx, imp)
    imp.status = ImportStatus.COMPLETED
    imp.finished_at = datetime.now(UTC)
    audit_service.record(
        db,
        tenant_id=imp.tenant_id,
        actor_user_id=imp.confirmed_by,
        action="import.completed",
        resource_type="user_import",
        resource_id=imp.id,
        metadata={"succeeded": imp.succeeded_rows, "failed": imp.failed_rows},
    )
    db.commit()
    return imp


def claim_next(db: Session) -> uuid.UUID | None:
    """Take the oldest queued import (skipping ones another worker holds)."""
    imp = db.scalar(
        select(UserImport)
        .where(UserImport.status == ImportStatus.QUEUED)
        .order_by(UserImport.confirmed_at, UserImport.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if imp is None:
        db.rollback()
        return None
    imp.status = ImportStatus.PROCESSING
    imp.started_at = datetime.now(UTC)
    imp.attempts += 1
    db.commit()
    return imp.id


def process_pending(db: Session, *, limit: int = 10) -> int:
    """Process queued imports (worker entry point). Returns how many were processed."""
    done = 0
    for _ in range(limit):
        import_id = claim_next(db)
        if import_id is None:
            break
        try:
            process(db, import_id)
        except Exception as exc:
            db.rollback()
            log.exception("import failed", extra={"import_id": str(import_id)})
            db.execute(
                update(UserImport)
                .where(UserImport.id == import_id)
                .values(
                    status=ImportStatus.FAILED,
                    last_error=f"Processing stopped: {type(exc).__name__}",
                    finished_at=datetime.now(UTC),
                )
            )
            db.commit()
        done += 1
    return done


def recover_stuck(db: Session, *, older_than_minutes: int = 30) -> int:
    """Imports left 'processing' by a crashed worker (no row finished recently) go back
    to the queue; their pending rows are processed again, finished rows are kept."""
    count = cast(
        CursorResult[Any],
        db.execute(
            text(
                "UPDATE user_imports i SET status = 'queued' WHERE i.status = 'processing' "
                "AND i.started_at < now() - make_interval(mins => :m) "
                "AND NOT EXISTS (SELECT 1 FROM user_import_rows r WHERE r.import_id = i.id "
                "AND r.processed_at > now() - make_interval(mins => :m))"
            ),
            {"m": older_than_minutes},
        ),
    ).rowcount
    db.commit()
    return count
