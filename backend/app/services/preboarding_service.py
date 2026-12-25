"""Advanced pre-boarding (Phase 8, feature ``growth.advanced_preboarding``).

A pre-boarding record is a person who accepted an offer and has not joined: not an employee,
no user account, no HRMS access. HR prepares tasks (from versioned pre-boarding templates or by
hand), with owners, due dates, exceptions and reminders.

Candidate portal: HR sends a personal link by e-mail. Only the SHA-256 of its token is stored;
the link expires (``PREBOARDING_INVITATION_TTL_DAYS``), is revoked when a new one is sent, when
the person withdraws or joins, or by HR. Opening it exchanges the token for a short portal
session token (``typ=preboarding``) that ``decode_access_token`` rejects, so it can never call
the HRMS API; every portal request re-checks the invitation, so revocation takes effect at
once. The portal shows only the candidate's own record and candidate tasks, never HR tasks,
internal notes or other people. Tokens and documents are never logged.

Joining is an explicit HR action (``join``): it links an existing employee or creates one
(refusing likely duplicates), moves uploaded documents to the employee's documents, revokes the
portal, optionally starts onboarding and raises the ``employee.joined`` workflow event. Nothing
happens automatically on the joining date: the worker only reminds HR. Candidate access is never
carried over — no user account is created.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import jwt
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import incr_window
from app.integrations.email import EmailMessage, deliver
from app.integrations.email import templates as email_templates
from app.models import (
    Department,
    Designation,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    HeadcountScenario,
    Location,
    MembershipStatus,
    OnboardingTemplate,
    OnboardingTemplateVersion,
    PlannedPosition,
    PositionFill,
    PreboardingInvitation,
    PreboardingRecord,
    PreboardingTask,
    Tenant,
    TenantDomain,
    TenantMembership,
    User,
)
from app.schemas.checklist import OnboardingCreate
from app.schemas.common import Page
from app.schemas.preboarding import (
    DuplicateOut,
    InvitationOut,
    JoinIn,
    JoinOut,
    PortalCompleteIn,
    PortalOut,
    PortalSessionOut,
    PortalTaskOut,
    RecordCreate,
    RecordDetail,
    RecordOut,
    RecordUpdate,
    TaskCreate,
    TaskOut,
    TaskUpdate,
)
from app.services import audit_service, file_service, notification_service

OPEN = ("draft", "invited", "in_progress", "ready")
PORTAL_OPEN = ("invited", "in_progress", "ready")
FILE_PURPOSE = "preboarding_document"
INVALID_LINK = "This link is invalid or has expired. Ask HR for a new one."
TOKEN_TYPE = "preboarding"


def _now() -> datetime:
    return datetime.now(UTC)


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today  # noqa: PLC0415 - import cycle

    return company_today(db, tenant_id)


def _need(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError(
            "You cannot manage pre-boarding" if perm == Perm.PREBOARDING_MANAGE else "You cannot view pre-boarding"
        )


def _load(db: Session, ctx: AuthContext, record_id: uuid.UUID, *, lock: bool = False) -> PreboardingRecord:
    stmt = select(PreboardingRecord).where(
        PreboardingRecord.id == record_id, PreboardingRecord.tenant_id == ctx.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    r = db.scalar(stmt)
    if r is None:
        raise NotFoundError("Pre-boarding record not found")
    return r


def _open(r: PreboardingRecord) -> None:
    if r.status not in OPEN:
        raise ConflictError(f"This record is {r.status}", code="closed")


# --- Output -------------------------------------------------------------------------------


def _counts(db: Session, ids: list[uuid.UUID], today: date) -> dict[uuid.UUID, tuple[int, int, int, int]]:
    T = PreboardingTask
    rows = db.execute(
        select(
            T.record_id,
            func.count().filter(T.status != "cancelled"),
            func.count().filter(T.status == "completed"),
            func.count().filter(T.status == "pending", T.due_date < today),
            func.count().filter(T.status == "exception"),
        )
        .where(T.record_id.in_(ids))
        .group_by(T.record_id)
    ).all()
    return {rid: (a, b, c, d) for rid, a, b, c, d in rows}


def _base(db: Session, r: PreboardingRecord, counts: dict, names: dict) -> dict:
    total, done, overdue, exceptions = counts.get(r.id, (0, 0, 0, 0))
    return {
        "id": r.id,
        "first_name": r.first_name,
        "last_name": r.last_name,
        "personal_email": r.personal_email,
        "phone": r.phone,
        "department_id": r.department_id,
        "department": names.get(("d", r.department_id)),
        "location_id": r.location_id,
        "location": names.get(("l", r.location_id)),
        "designation_id": r.designation_id,
        "designation": names.get(("g", r.designation_id)),
        "employment_type": r.employment_type,
        "planned_joining_date": r.planned_joining_date,
        "hr_owner_user_id": r.hr_owner_user_id,
        "hr_owner": names.get(("u", r.hr_owner_user_id)),
        "manager_employee_id": r.manager_employee_id,
        "manager": names.get(("e", r.manager_employee_id)),
        "position_id": r.position_id,
        "status": r.status,
        "employee_id": r.employee_id,
        "joined_at": r.joined_at,
        "version": r.version,
        "tasks_total": total,
        "tasks_done": done,
        "tasks_overdue": overdue,
        "exceptions": exceptions,
        "created_at": r.created_at,
    }


def _names(db: Session, tenant_id: uuid.UUID, records: list[PreboardingRecord]) -> dict:
    out: dict = {}
    for tag, model, col, attr in (
        ("d", Department, Department.name, "department_id"),
        ("l", Location, Location.name, "location_id"),
        ("g", Designation, Designation.title, "designation_id"),
    ):
        ids = {getattr(r, attr) for r in records if getattr(r, attr)}
        if ids:
            out.update({(tag, i): n for i, n in db.execute(select(model.id, col).where(model.id.in_(ids))).all()})
    users = {r.hr_owner_user_id for r in records if r.hr_owner_user_id}
    if users:
        out.update(
            {("u", i): n for i, n in db.execute(select(User.id, User.full_name).where(User.id.in_(users))).all()}
        )
    emps = {r.manager_employee_id for r in records if r.manager_employee_id}
    if emps:
        out.update(
            {
                ("e", i): f"{f} {lname}"
                for i, f, lname in db.execute(
                    select(Employee.id, Employee.first_name, Employee.last_name).where(Employee.id.in_(emps))
                ).all()
            }
        )
    return out


def list_records(
    db: Session, ctx: AuthContext, *, status: str | None, search: str | None, page: int, page_size: int
) -> Page[RecordOut]:
    _need(ctx, Perm.PREBOARDING_READ)
    conditions: list[Any] = [PreboardingRecord.tenant_id == ctx.tenant_id]
    if status:
        conditions.append(PreboardingRecord.status == status)
    if search:
        like = "%" + search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conditions.append(
            or_(
                func.concat(PreboardingRecord.first_name, " ", PreboardingRecord.last_name).ilike(like, escape="\\"),
                PreboardingRecord.personal_email.ilike(like, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(PreboardingRecord).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(PreboardingRecord)
            .where(*conditions)
            .order_by(PreboardingRecord.planned_joining_date, PreboardingRecord.last_name)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    counts = _counts(db, [r.id for r in rows], _today(db, ctx.tenant_id))
    names = _names(db, ctx.tenant_id, rows)
    return Page.build([RecordOut(**_base(db, r, counts, names)) for r in rows], total, page, page_size)


def _duplicates(db: Session, r: PreboardingRecord) -> list[DuplicateOut]:
    email = r.personal_email.lower()
    rows = db.scalars(
        select(Employee)
        .where(
            Employee.tenant_id == r.tenant_id,
            or_(
                func.lower(Employee.personal_email) == email,
                func.lower(Employee.work_email) == email,
                (func.lower(Employee.first_name) == r.first_name.lower())
                & (func.lower(Employee.last_name) == r.last_name.lower()),
            ),
        )
        .limit(10)
    ).all()
    out = []
    for e in rows:
        same_email = email in ((e.personal_email or "").lower(), e.work_email.lower())
        out.append(
            DuplicateOut(
                employee_id=e.id,
                employee_code=e.employee_code,
                name=e.full_name,
                reason="Same e-mail" if same_email else "Same name",
            )
        )
    return out


def get_record(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_READ)
    r = _load(db, ctx, record_id)
    today = _today(db, ctx.tenant_id)
    tasks = db.execute(
        select(PreboardingTask, User.full_name, DocumentCategory.name)
        .outerjoin(User, User.id == PreboardingTask.assignee_user_id)
        .outerjoin(DocumentCategory, DocumentCategory.id == PreboardingTask.document_category_id)
        .where(PreboardingTask.record_id == r.id)
        .order_by(PreboardingTask.position, PreboardingTask.created_at)
    ).all()
    invitations = db.scalars(
        select(PreboardingInvitation)
        .where(PreboardingInvitation.record_id == r.id)
        .order_by(PreboardingInvitation.created_at.desc())
    ).all()
    now = _now()
    manage = ctx.has(Perm.PREBOARDING_MANAGE)
    return RecordDetail(
        **_base(db, r, _counts(db, [r.id], today), _names(db, ctx.tenant_id, [r])),
        joining_instructions=r.joining_instructions,
        internal_notes=r.internal_notes if manage else None,
        tasks=[
            TaskOut(
                id=t.id,
                title=t.title,
                description=t.description,
                owner=t.owner,
                kind=t.kind,
                assignee_user_id=t.assignee_user_id,
                assignee=assignee,
                document_category_id=t.document_category_id,
                document_category=category,
                due_date=t.due_date,
                overdue=t.status == "pending" and t.due_date is not None and t.due_date < today,
                status=t.status,
                response_text=t.response_text,
                has_file=t.file_id is not None,
                exception_note=t.exception_note,
                completed_at=t.completed_at,
                completed_by_candidate=t.completed_by_candidate,
            )
            for t, assignee, category in tasks
        ],
        invitations=[
            InvitationOut(
                id=i.id,
                created_at=i.created_at,
                expires_at=i.expires_at,
                revoked_at=i.revoked_at,
                last_used_at=i.last_used_at,
                active=i.revoked_at is None and i.expires_at > now,
            )
            for i in invitations
        ],
        possible_duplicates=_duplicates(db, r) if r.status in OPEN else [],
        template_version_id=r.template_version_id,
    )


# --- HR: records and tasks ----------------------------------------------------------------


def _check_ref(db: Session, ctx: AuthContext, model: Any, value: Any, field: str) -> None:
    if value is None:
        return
    if not db.scalar(select(model.id).where(model.id == value, model.tenant_id == ctx.tenant_id)):
        raise ValidationFailedError("Invalid reference", details=[{"field": field, "message": "Unknown value"}])


def _check_member(db: Session, ctx: AuthContext, user_id: uuid.UUID | None, field: str) -> None:
    if user_id is None:
        return
    if not db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    ):
        raise ValidationFailedError(
            "Invalid user", details=[{"field": field, "message": "Not an active user of the company"}]
        )


def _check_refs(db: Session, ctx: AuthContext, data: Any) -> None:
    _check_ref(db, ctx, Department, data.department_id, "department_id")
    _check_ref(db, ctx, Location, data.location_id, "location_id")
    _check_ref(db, ctx, Designation, data.designation_id, "designation_id")
    _check_ref(db, ctx, Employee, data.manager_employee_id, "manager_employee_id")
    _check_member(db, ctx, data.hr_owner_user_id, "hr_owner_user_id")


def _match_template(db: Session, ctx: AuthContext, r: PreboardingRecord) -> OnboardingTemplate | None:
    from sqlalchemy import case  # noqa: PLC0415

    T = OnboardingTemplate

    def criterion(column: Any, value: Any) -> Any:
        return or_(column.is_(None), column == value) if value is not None else column.is_(None)

    specificity = (
        case((T.department_id.is_not(None), 1), else_=0)
        + case((T.location_id.is_not(None), 1), else_=0)
        + case((T.designation_id.is_not(None), 1), else_=0)
        + case((T.employment_type.is_not(None), 1), else_=0)
    )
    return db.scalar(
        select(T)
        .where(
            T.tenant_id == ctx.tenant_id,
            T.kind == "preboarding",
            T.status == "active",
            T.current_version_id.is_not(None),
            criterion(T.department_id, r.department_id),
            criterion(T.location_id, r.location_id),
            criterion(T.designation_id, r.designation_id),
            criterion(T.employment_type, r.employment_type),
        )
        .order_by(specificity.desc(), T.name)
        .limit(1)
    )


def _generate(db: Session, ctx: AuthContext, r: PreboardingRecord, t: OnboardingTemplate) -> int:
    """Tasks from the template's current version (idempotent per template task). Template
    "employee" tasks belong to the candidate; due offsets count days before joining."""
    from app.services.template_service import _matches_values, _version_tasks  # noqa: PLC0415 - import cycle

    version = db.get_one(OnboardingTemplateVersion, t.current_version_id)
    manager_user = None
    if r.manager_employee_id:
        manager_user = db.scalar(
            select(TenantMembership.user_id).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.employee_id == r.manager_employee_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
    hr_owner = r.hr_owner_user_id or ctx.user_id
    start = (db.scalar(select(func.max(PreboardingTask.position)).where(PreboardingTask.record_id == r.id)) or 0) + 1
    rows = []
    for i, task in enumerate(_version_tasks(db, version.id)):
        if not _matches_values(task.conditions, r.employment_type, r.department_id, r.location_id, r.designation_id):
            continue
        candidate = task.owner_type == "employee"
        assignee = None
        if not candidate:
            assignee = {"manager": manager_user, "record_creator": hr_owner, "user": task.owner_user_id}.get(
                task.owner_type
            ) or hr_owner
        rows.append(
            {
                "id": uuid.uuid4(),
                "tenant_id": ctx.tenant_id,
                "record_id": r.id,
                "position": start + i,
                "title": task.title,
                "description": task.description,
                "owner": "candidate" if candidate else "hr",
                "kind": "document" if task.document_category_id else "task",
                "assignee_user_id": assignee,
                "document_category_id": task.document_category_id,
                "due_date": r.planned_joining_date - timedelta(days=task.due_offset_days),
                "source_key": f"tpl:{task.id}",
                "completed_by_candidate": False,
            }
        )
    created = 0
    if rows:
        created = len(
            db.execute(
                pg_insert(PreboardingTask)
                .values(rows)
                .on_conflict_do_nothing(
                    index_elements=["record_id", "source_key"], index_where=PreboardingTask.source_key.is_not(None)
                )
                .returning(PreboardingTask.id)
            ).all()
        )
    r.template_version_id = version.id
    return created


def create_record(db: Session, ctx: AuthContext, data: RecordCreate) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    _check_refs(db, ctx, data)
    if data.position_id is not None:
        pos = db.scalar(
            select(PlannedPosition).where(
                PlannedPosition.id == data.position_id, PlannedPosition.tenant_id == ctx.tenant_id
            )
        )
        if pos is None:
            raise ValidationFailedError(
                "Invalid reference", details=[{"field": "position_id", "message": "Unknown value"}]
            )
    template = None
    if data.template_id is not None:
        template = db.scalar(
            select(OnboardingTemplate).where(
                OnboardingTemplate.id == data.template_id,
                OnboardingTemplate.tenant_id == ctx.tenant_id,
                OnboardingTemplate.kind == "preboarding",
                OnboardingTemplate.status == "active",
            )
        )
        if template is None or template.current_version_id is None:
            raise ValidationFailedError(
                "Invalid template", details=[{"field": "template_id", "message": "Unknown template"}]
            )
    r = PreboardingRecord(
        tenant_id=ctx.tenant_id,
        first_name=data.first_name.strip(),
        last_name=data.last_name.strip(),
        personal_email=str(data.personal_email).lower(),
        phone=data.phone,
        department_id=data.department_id,
        location_id=data.location_id,
        designation_id=data.designation_id,
        employment_type=data.employment_type,
        planned_joining_date=data.planned_joining_date,
        hr_owner_user_id=data.hr_owner_user_id or ctx.user_id,
        manager_employee_id=data.manager_employee_id,
        position_id=data.position_id,
        joining_instructions=data.joining_instructions,
        internal_notes=data.internal_notes,
        created_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(r)
            db.flush()
    except IntegrityError:
        raise ConflictError("Someone with this e-mail is already being pre-boarded", code="duplicate_email") from None
    if data.use_template:
        template = template or _match_template(db, ctx, r)
        if template is not None:
            _generate(db, ctx, r, template)
    audit_service.record(db, ctx=ctx, action="preboarding.created", resource_type="preboarding", resource_id=r.id)
    db.commit()
    return get_record(db, ctx, r.id)


def update_record(db: Session, ctx: AuthContext, record_id: uuid.UUID, data: RecordUpdate) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    if r.version != data.version:
        raise ConflictError("This record was changed by someone else. Reload and try again.", code="stale_version")
    values = data.model_dump(exclude_unset=True, exclude={"version"})
    _check_refs(db, ctx, data)
    if "personal_email" in values and values["personal_email"]:
        values["personal_email"] = str(values["personal_email"]).lower()
    for field in ("first_name", "last_name", "personal_email", "employment_type", "planned_joining_date"):
        if field in values and values[field] is None:
            raise ValidationFailedError("May not be empty", details=[{"field": field, "message": "Required"}])
    changed = sorted(k for k, v in values.items() if getattr(r, k) != v)
    for k, v in values.items():
        setattr(r, k, v)
    r.version += 1
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("Someone with this e-mail is already being pre-boarded", code="duplicate_email") from None
    # Field names only: values may be personal data.
    audit_service.record(
        db,
        ctx=ctx,
        action="preboarding.updated",
        resource_type="preboarding",
        resource_id=r.id,
        metadata={"fields": changed},
    )
    db.commit()
    return get_record(db, ctx, r.id)


def _recompute(db: Session, r: PreboardingRecord) -> None:
    if r.status not in ("in_progress", "ready"):
        return
    db.flush()
    pending = db.scalar(
        select(func.count())
        .select_from(PreboardingTask)
        .where(PreboardingTask.record_id == r.id, PreboardingTask.status.in_(("pending", "exception")))
    )
    r.status = "in_progress" if pending else "ready"


def add_task(db: Session, ctx: AuthContext, record_id: uuid.UUID, data: TaskCreate) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    _check_member(db, ctx, data.assignee_user_id, "assignee_user_id")
    _check_ref(db, ctx, DocumentCategory, data.document_category_id, "document_category_id")
    if data.kind == "document" and data.document_category_id is None:
        raise ValidationFailedError(
            "Choose the document category", details=[{"field": "document_category_id", "message": "Required"}]
        )
    if data.owner == "candidate" and data.assignee_user_id:
        raise ValidationFailedError(
            "Candidate tasks have no HR assignee", details=[{"field": "assignee_user_id", "message": "Not allowed"}]
        )
    position = (db.scalar(select(func.max(PreboardingTask.position)).where(PreboardingTask.record_id == r.id)) or 0) + 1
    t = PreboardingTask(
        tenant_id=ctx.tenant_id,
        record_id=r.id,
        position=position,
        title=data.title.strip(),
        description=data.description,
        owner=data.owner,
        kind=data.kind,
        assignee_user_id=data.assignee_user_id or (r.hr_owner_user_id if data.owner == "hr" else None),
        document_category_id=data.document_category_id,
        due_date=data.due_date,
    )
    db.add(t)
    db.flush()
    _recompute(db, r)
    if t.assignee_user_id and t.assignee_user_id != ctx.user_id:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[t.assignee_user_id],
            type="preboarding.task_assigned",
            title="A pre-boarding task was assigned to you",
            resource_type="preboarding",
            resource_id=r.id,
            link=f"/preboarding/{r.id}",
            dedupe_key=f"preboarding:assigned:{t.id}",
        )
    audit_service.record(db, ctx=ctx, action="preboarding.task_added", resource_type="preboarding", resource_id=r.id)
    db.commit()
    return get_record(db, ctx, r.id)


def update_task(
    db: Session, ctx: AuthContext, record_id: uuid.UUID, task_id: uuid.UUID, data: TaskUpdate
) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    t = db.scalar(select(PreboardingTask).where(PreboardingTask.id == task_id, PreboardingTask.record_id == r.id))
    if t is None:
        raise NotFoundError("Task not found")
    if data.action == "complete":
        if t.kind == "document" and t.file_id is None and not data.note:
            raise ValidationFailedError("No document was uploaded; add a note to complete it anyway")
        t.status, t.completed_at, t.completed_by_user_id, t.completed_by_candidate = (
            "completed",
            _now(),
            ctx.user_id,
            False,
        )
        if data.note:
            t.exception_note = data.note
    elif data.action == "reopen":
        t.status, t.completed_at, t.completed_by_user_id = "pending", None, None
    elif data.action == "exception":
        if not (data.note and data.note.strip()):
            raise ValidationFailedError("Describe the exception", details=[{"field": "note", "message": "Required"}])
        t.status, t.exception_note = "exception", data.note
    elif data.action == "cancel":
        t.status = "cancelled"
    else:
        _check_member(db, ctx, data.assignee_user_id, "assignee_user_id")
        if t.owner == "candidate":
            raise ValidationFailedError("Candidate tasks have no HR assignee")
        t.assignee_user_id = data.assignee_user_id
    if data.due_date is not None:
        t.due_date = data.due_date
    _recompute(db, r)
    audit_service.record(
        db,
        ctx=ctx,
        action=f"preboarding.task_{data.action}",
        resource_type="preboarding",
        resource_id=r.id,
        metadata={"task_id": str(t.id)},
    )
    db.commit()
    return get_record(db, ctx, r.id)


def task_file(db: Session, ctx: AuthContext, record_id: uuid.UUID, task_id: uuid.UUID) -> tuple[bytes, str, str]:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id)
    t = db.scalar(select(PreboardingTask).where(PreboardingTask.id == task_id, PreboardingTask.record_id == r.id))
    if t is None or t.file_id is None:
        raise NotFoundError("No file for this task")
    found = file_service.read(db, ctx.tenant_id, t.file_id)
    if found is None:
        raise NotFoundError("File not found")
    data, f = found
    audit_service.record(
        db,
        ctx=ctx,
        action="preboarding.document_viewed",
        resource_type="preboarding",
        resource_id=r.id,
        metadata={"task_id": str(t.id)},
    )
    db.commit()
    return data, f.content_type, f.original_name or "document"


# --- Invitations --------------------------------------------------------------------------


def _hostname(db: Session, tenant_id: uuid.UUID) -> str:
    tenant = db.get_one(Tenant, tenant_id)
    return (
        db.scalar(
            select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant_id, TenantDomain.is_primary.is_(True))
        )
        or tenant.slug
    )


def _revoke_all(db: Session, record_id: uuid.UUID) -> None:
    db.execute(
        update(PreboardingInvitation)
        .where(PreboardingInvitation.record_id == record_id, PreboardingInvitation.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def invite(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> tuple[RecordDetail, EmailMessage]:
    """Send (or resend) the portal link. Any earlier link stops working."""
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    key = f"rl:preboarding:invite:{ctx.tenant_id}"
    count, retry = incr_window(key, 3600)
    if count > 200:
        raise RateLimitedError("Too many invitations sent in the last hour. Try again later.", retry_after=retry)
    settings = get_settings()
    _revoke_all(db, r.id)
    raw = secrets.token_urlsafe(32)
    db.add(
        PreboardingInvitation(
            tenant_id=ctx.tenant_id,
            record_id=r.id,
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=_now() + timedelta(days=settings.preboarding_invitation_ttl_days),
            created_by=ctx.user_id,
        )
    )
    if r.status == "draft":
        r.status = "invited"
    company = db.get_one(Tenant, ctx.tenant_id).name
    # The token travels only in the fragment, so it never reaches server logs.
    message = email_templates.preboarding_invitation(
        to=r.personal_email,
        name=r.first_name,
        company=company,
        joining_date=r.planned_joining_date.isoformat(),
        link=settings.public_url(_hostname(db, ctx.tenant_id), f"/preboarding/portal#token={raw}"),
        ttl_days=settings.preboarding_invitation_ttl_days,
    )
    audit_service.record(db, ctx=ctx, action="preboarding.invited", resource_type="preboarding", resource_id=r.id)
    db.commit()
    return get_record(db, ctx, r.id), message


def revoke_invitations(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _revoke_all(db, r.id)
    audit_service.record(
        db, ctx=ctx, action="preboarding.portal_revoked", resource_type="preboarding", resource_id=r.id
    )
    db.commit()
    return get_record(db, ctx, r.id)


def withdraw(db: Session, ctx: AuthContext, record_id: uuid.UUID) -> RecordDetail:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    r.status = "withdrawn"
    r.version += 1
    _revoke_all(db, r.id)
    audit_service.record(db, ctx=ctx, action="preboarding.withdrawn", resource_type="preboarding", resource_id=r.id)
    db.commit()
    return get_record(db, ctx, r.id)


# --- Joining ------------------------------------------------------------------------------


def join(db: Session, ctx: AuthContext, record_id: uuid.UUID, data: JoinIn) -> JoinOut:
    _need(ctx, Perm.PREBOARDING_MANAGE)
    if not ctx.has(Perm.EMPLOYEES_CREATE) and data.mode == "create":
        raise PermissionDeniedError("You cannot create employee records")
    from app.services import checklist_service, employee_service, workflow_service  # noqa: PLC0415 - import cycle

    r = _load(db, ctx, record_id, lock=True)
    _open(r)
    open_tasks = db.scalar(
        select(func.count())
        .select_from(PreboardingTask)
        .where(PreboardingTask.record_id == r.id, PreboardingTask.status.in_(("pending", "exception")))
    )
    if open_tasks and not data.confirm_open_tasks:
        raise ConflictError(
            f"{open_tasks} task(s) are still open. Confirm to complete joining anyway.", code="open_tasks"
        )
    if data.mode == "link":
        if data.employee_id is None:
            raise ValidationFailedError(
                "Choose the employee", details=[{"field": "employee_id", "message": "Required"}]
            )
        emp = db.scalar(select(Employee).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id))
        if emp is None or emp.archived_at is not None:
            raise NotFoundError("Employee not found")
        if db.scalar(select(PreboardingRecord.id).where(PreboardingRecord.employee_id == emp.id)):
            raise ConflictError("This employee is already linked to a pre-boarding record", code="already_linked")
    else:
        if not data.work_email or not data.employee_code:
            raise ValidationFailedError(
                "Give the work e-mail and employee code",
                details=[
                    {"field": f, "message": "Required"} for f in ("work_email", "employee_code") if not getattr(data, f)
                ],
            )
        dupes = [d for d in _duplicates(db, r) if d.reason == "Same e-mail"]
        work = str(data.work_email).lower()
        if dupes or db.scalar(
            select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, func.lower(Employee.work_email) == work)
        ):
            raise ConflictError(
                "An employee with this e-mail already exists. Link the existing employee instead.",
                code="duplicate_employee",
            )
        emp = employee_service.create_basic_employee(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            values={
                "employee_code": data.employee_code,
                "first_name": r.first_name,
                "last_name": r.last_name,
                "work_email": work,
                "personal_email": r.personal_email,
                "phone": r.phone,
                "department_id": r.department_id,
                "location_id": r.location_id,
                "designation_id": r.designation_id,
                "manager_id": r.manager_employee_id,
                "employment_type": r.employment_type,
                "date_of_joining": data.date_of_joining or r.planned_joining_date,
            },
            audit_metadata={"source": "preboarding", "preboarding_id": str(r.id)},
        )
    # Uploaded documents become the employee's documents (same stored files).
    moved = 0
    for t in db.scalars(
        select(PreboardingTask).where(
            PreboardingTask.record_id == r.id,
            PreboardingTask.file_id.is_not(None),
            PreboardingTask.document_category_id.is_not(None),
        )
    ):
        db.add(
            EmployeeDocument(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                category_id=t.document_category_id,
                title=t.title[:200],
                file_id=t.file_id,
                uploaded_by=ctx.user_id,
                notes="Uploaded during pre-boarding",
            )
        )
        moved += 1
    _revoke_all(db, r.id)
    r.status, r.employee_id, r.joined_at = "joined", emp.id, _now()
    r.version += 1
    # Fill the planned position when its plan is approved and it has room (never required).
    if r.position_id:
        pos = db.get(PlannedPosition, r.position_id)
        scenario = db.get(HeadcountScenario, pos.scenario_id) if pos else None
        if pos and scenario and scenario.status == "approved" and pos.status == "planned":
            filled = (
                db.scalar(select(func.count()).select_from(PositionFill).where(PositionFill.position_id == pos.id)) or 0
            )
            if filled < pos.planned_count:
                db.execute(
                    pg_insert(PositionFill)
                    .values(
                        tenant_id=ctx.tenant_id,
                        scenario_id=scenario.id,
                        position_id=pos.id,
                        employee_id=emp.id,
                        filled_by=ctx.user_id,
                    )
                    .on_conflict_do_nothing(index_elements=["scenario_id", "employee_id"])
                )
    workflow_service.publish_event(
        db,
        tenant_id=ctx.tenant_id,
        event_type="employee.joined",
        subject_type="employee",
        subject_id=emp.id,
        employee_id=emp.id,
        payload=workflow_service.employee_payload(emp),
        actor_user_id=ctx.user_id,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="preboarding.joined",
        resource_type="preboarding",
        resource_id=r.id,
        metadata={"employee_id": str(emp.id), "mode": data.mode, "documents": moved},
    )
    db.commit()
    onboarding_id, onboarding_error = None, None
    if data.start_onboarding:
        try:
            rec = checklist_service.create_record(
                db,
                ctx,
                checklist_service.ONBOARDING,
                OnboardingCreate(
                    employee_id=emp.id,
                    start_date=emp.date_of_joining,
                    template_id=data.onboarding_template_id,
                    use_default_tasks=data.onboarding_template_id is None,
                ),
            )
            onboarding_id = rec.id
        except (ConflictError, PermissionDeniedError, ValidationFailedError, NotFoundError) as exc:
            db.rollback()
            onboarding_error = exc.message
        except Exception as exc:  # noqa: BLE001 - joining is already saved; report the problem
            db.rollback()
            onboarding_error = getattr(exc, "message", "Onboarding could not be started")
    return JoinOut(
        record=get_record(db, ctx, r.id),
        employee_id=emp.id,
        documents_moved=moved,
        onboarding_id=onboarding_id,
        onboarding_error=onboarding_error,
    )


# --- Candidate portal ---------------------------------------------------------------------


def _portal_token(r: PreboardingRecord, inv: PreboardingInvitation) -> tuple[str, int]:
    settings = get_settings()
    ttl = settings.preboarding_session_minutes * 60
    now = _now()
    exp = min(now + timedelta(seconds=ttl), inv.expires_at)
    payload = {
        "sub": str(r.id),
        "tid": str(r.tenant_id),
        "inv": str(inv.id),
        # Not "access": decode_access_token refuses it, so it is useless for the HRMS API.
        "typ": TOKEN_TYPE,
        "scp": TOKEN_TYPE,
        "iat": now,
        "exp": exp,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), int((exp - now).total_seconds())


def open_session(db: Session, tenant_id: uuid.UUID, token: str, ip: str | None) -> PortalSessionOut:
    count, retry = incr_window(f"rl:preboarding:portal:{ip or 'unknown'}", 3600)
    if count > 30:
        raise RateLimitedError("Too many attempts. Try again later.", retry_after=retry)
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = db.execute(
        select(PreboardingInvitation, PreboardingRecord)
        .join(PreboardingRecord, PreboardingRecord.id == PreboardingInvitation.record_id)
        .where(
            PreboardingInvitation.token_hash == digest,
            PreboardingInvitation.tenant_id == tenant_id,
            PreboardingInvitation.revoked_at.is_(None),
            PreboardingInvitation.expires_at > _now(),
            PreboardingRecord.status.in_(PORTAL_OPEN),
        )
        .with_for_update(of=PreboardingInvitation)
    ).first()
    if row is None:
        raise AuthenticationError(INVALID_LINK)
    inv, r = row
    inv.last_used_at = _now()
    if r.status == "invited":
        r.status = "in_progress"
        _recompute(db, r)
    audit_service.record(
        db, action="preboarding.portal_opened", resource_type="preboarding", resource_id=r.id, tenant_id=tenant_id
    )
    db.commit()
    access, ttl = _portal_token(r, inv)
    return PortalSessionOut(access_token=access, expires_in=ttl)


def portal_record(db: Session, tenant_id: uuid.UUID, token: str) -> PreboardingRecord:
    """The record behind a portal session token (checked on every request)."""
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "tid", "inv", "typ", "exp"]},
        )
        if claims.get("typ") != TOKEN_TYPE or claims.get("tid") != str(tenant_id):
            raise jwt.InvalidTokenError("wrong token")
        record_id, inv_id = uuid.UUID(claims["sub"]), uuid.UUID(claims["inv"])
    except (jwt.PyJWTError, ValueError):
        raise AuthenticationError("Your session has ended. Open the link from your e-mail again.") from None
    row = db.execute(
        select(PreboardingRecord)
        .join(PreboardingInvitation, PreboardingInvitation.record_id == PreboardingRecord.id)
        .where(
            PreboardingRecord.id == record_id,
            PreboardingRecord.tenant_id == tenant_id,
            PreboardingRecord.status.in_(PORTAL_OPEN),
            PreboardingInvitation.id == inv_id,
            PreboardingInvitation.revoked_at.is_(None),
            PreboardingInvitation.expires_at > _now(),
        )
    ).scalar_one_or_none()
    if row is None:
        raise AuthenticationError("Your session has ended. Open the link from your e-mail again.")
    return row


def portal_view(db: Session, r: PreboardingRecord) -> PortalOut:
    tasks = db.execute(
        select(PreboardingTask, DocumentCategory.name)
        .outerjoin(DocumentCategory, DocumentCategory.id == PreboardingTask.document_category_id)
        .where(
            PreboardingTask.record_id == r.id,
            PreboardingTask.owner == "candidate",
            PreboardingTask.status != "cancelled",
        )
        .order_by(PreboardingTask.position, PreboardingTask.created_at)
    ).all()
    names = _names(db, r.tenant_id, [r])
    return PortalOut(
        first_name=r.first_name,
        company=db.get_one(Tenant, r.tenant_id).name,
        planned_joining_date=r.planned_joining_date,
        department=names.get(("d", r.department_id)),
        location=names.get(("l", r.location_id)),
        designation=names.get(("g", r.designation_id)),
        joining_instructions=r.joining_instructions,
        hr_contact=names.get(("u", r.hr_owner_user_id)),
        status=r.status,
        tasks=[
            PortalTaskOut(
                id=t.id,
                title=t.title,
                description=t.description,
                kind=t.kind,
                document_category=category,
                due_date=t.due_date,
                # HR-side exception notes stay internal.
                status="pending" if t.status == "exception" else t.status,
                response_text=t.response_text,
                has_file=t.file_id is not None,
            )
            for t, category in tasks
        ],
    )


def _portal_task(db: Session, r: PreboardingRecord, task_id: uuid.UUID) -> PreboardingTask:
    t = db.scalar(
        select(PreboardingTask)
        .where(PreboardingTask.id == task_id, PreboardingTask.record_id == r.id, PreboardingTask.owner == "candidate")
        .with_for_update()
    )
    if t is None or t.status == "cancelled":
        raise NotFoundError("Task not found")
    return t


def portal_complete(db: Session, r: PreboardingRecord, task_id: uuid.UUID, data: PortalCompleteIn) -> PortalOut:
    t = _portal_task(db, r, task_id)
    if t.kind == "document":
        raise ValidationFailedError("Upload the document to complete this step")
    if t.kind == "information" and not (data.response_text and data.response_text.strip()):
        raise ValidationFailedError(
            "Fill in the requested information", details=[{"field": "response_text", "message": "Required"}]
        )
    t.response_text = data.response_text
    t.status, t.completed_at, t.completed_by_candidate = "completed", _now(), True
    _recompute(db, r)
    audit_service.record(
        db,
        action="preboarding.candidate_completed_task",
        resource_type="preboarding",
        resource_id=r.id,
        tenant_id=r.tenant_id,
        metadata={"task_id": str(t.id)},
    )
    db.commit()
    return portal_view(db, r)


def portal_upload(
    db: Session, r: PreboardingRecord, task_id: uuid.UUID, data: bytes, filename: str | None
) -> PortalOut:
    t = _portal_task(db, r, task_id)
    if t.kind != "document":
        raise ValidationFailedError("This step does not take a document")
    if t.status == "completed" and t.file_id is not None:
        raise ConflictError(
            "This document was already uploaded. Ask HR to reopen the step to replace it.", code="completed"
        )
    stored = file_service.store(
        db,
        tenant_id=r.tenant_id,
        purpose=FILE_PURPOSE,
        data=data,
        filename=filename,
        accept="document",
        max_bytes=get_settings().preboarding_upload_max_bytes,
        uploaded_by=None,
    )
    t.file_id = stored.id
    t.status, t.completed_at, t.completed_by_candidate = "completed", _now(), True
    _recompute(db, r)
    # Metadata only: never the file name or contents.
    audit_service.record(
        db,
        action="preboarding.candidate_uploaded",
        resource_type="preboarding",
        resource_id=r.id,
        tenant_id=r.tenant_id,
        metadata={"task_id": str(t.id), "size": len(data)},
    )
    if r.hr_owner_user_id:
        notification_service.notify(
            db,
            tenant_id=r.tenant_id,
            user_ids=[r.hr_owner_user_id],
            type="preboarding.document_uploaded",
            title="A candidate uploaded a pre-boarding document",
            resource_type="preboarding",
            resource_id=r.id,
            link=f"/preboarding/{r.id}",
            dedupe_key=f"preboarding:upload:{t.id}:{stored.id}",
        )
    db.commit()
    return portal_view(db, r)


# --- Worker: reminders and escalation -----------------------------------------------------


def _managers(db: Session, tenant_id: uuid.UUID) -> list[uuid.UUID]:
    from app.models import Permission, role_permissions  # noqa: PLC0415

    roles = (
        select(role_permissions.c.role_id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(Permission.code == Perm.PREBOARDING_MANAGE.value)
    )
    return list(
        db.scalars(
            select(TenantMembership.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
                TenantMembership.role_id.in_(roles),
            )
            .limit(50)
        )
    )


def run_reminders(db: Session) -> dict[str, int]:
    """Overdue reminders to assignees, escalation after 3 days, joining-date reminders to HR,
    and one e-mail reminder per candidate task due within 2 days. Each is sent once."""
    from app.billing import entitlements  # noqa: PLC0415
    from app.billing.features import PREBOARDING  # noqa: PLC0415

    report = {"overdue": 0, "escalated": 0, "joining": 0, "candidate_emails": 0}
    tenants = db.scalars(select(PreboardingRecord.tenant_id).where(PreboardingRecord.status.in_(OPEN)).distinct()).all()
    for tenant_id in tenants:
        if not entitlements.allowed(db, tenant_id, PREBOARDING):
            continue
        today = _today(db, tenant_id)
        rows = db.execute(
            select(PreboardingTask, PreboardingRecord)
            .join(PreboardingRecord, PreboardingRecord.id == PreboardingTask.record_id)
            .where(
                PreboardingTask.tenant_id == tenant_id,
                PreboardingTask.status == "pending",
                PreboardingTask.due_date.is_not(None),
                PreboardingTask.due_date <= today + timedelta(days=2),
                PreboardingRecord.status.in_(OPEN),
            )
            .limit(5000)
        ).all()
        managers: list[uuid.UUID] | None = None
        emails: list[EmailMessage] = []
        for t, r in rows:
            assert t.due_date is not None
            if t.due_date < today:
                hr_target = t.assignee_user_id if t.owner == "hr" else r.hr_owner_user_id
                report["overdue"] += notification_service.notify(
                    db,
                    tenant_id=tenant_id,
                    user_ids=[hr_target],
                    type="preboarding.task_overdue",
                    title="A pre-boarding task is overdue",
                    resource_type="preboarding",
                    resource_id=r.id,
                    link=f"/preboarding/{r.id}",
                    dedupe_key=f"preboarding:overdue:{t.id}:{t.due_date}",
                )
                if t.due_date <= today - timedelta(days=3):
                    managers = managers if managers is not None else _managers(db, tenant_id)
                    report["escalated"] += notification_service.notify(
                        db,
                        tenant_id=tenant_id,
                        user_ids=managers,
                        type="preboarding.task_escalated",
                        title="A pre-boarding task is more than 3 days overdue",
                        resource_type="preboarding",
                        resource_id=r.id,
                        link=f"/preboarding/{r.id}",
                        dedupe_key=f"preboarding:escalated:{t.id}:{t.due_date}",
                    )
            if t.owner == "candidate" and t.reminder_sent_at is None and r.status in PORTAL_OPEN:
                t.reminder_sent_at = _now()
                company = db.get_one(Tenant, tenant_id).name
                emails.append(
                    email_templates.preboarding_reminder(
                        to=r.personal_email,
                        name=r.first_name,
                        company=company,
                        link_hint="Open the pre-joining link from your invitation e-mail, or ask HR to send a new one.",
                    )
                )
        joining = db.scalars(
            select(PreboardingRecord).where(
                PreboardingRecord.tenant_id == tenant_id,
                PreboardingRecord.status.in_(OPEN),
                PreboardingRecord.planned_joining_date <= today + timedelta(days=3),
            )
        ).all()
        for r in joining:
            passed = r.planned_joining_date < today
            manager_user = (
                db.scalar(
                    select(TenantMembership.user_id).where(
                        TenantMembership.tenant_id == tenant_id,
                        TenantMembership.employee_id == r.manager_employee_id,
                        TenantMembership.status == MembershipStatus.ACTIVE,
                    )
                )
                if r.manager_employee_id
                else None
            )
            report["joining"] += notification_service.notify(
                db,
                tenant_id=tenant_id,
                user_ids=[r.hr_owner_user_id] + ([] if passed else [manager_user]),
                type="preboarding.joining_due",
                # Never automatic: HR completes (or reschedules) the joining.
                title="A joining date has passed: complete or reschedule the joining"
                if passed
                else "A new joiner starts soon",
                body=f"{r.first_name} {r.last_name}: {r.planned_joining_date.isoformat()}",
                resource_type="preboarding",
                resource_id=r.id,
                link=f"/preboarding/{r.id}",
                dedupe_key=f"preboarding:joining:{r.id}:{r.planned_joining_date}:{'passed' if passed else 'soon'}",
            )
        db.commit()
        for m in emails:
            deliver(m)
        report["candidate_emails"] += len(emails)
    return report
