"""Onboarding and offboarding templates (Phase 7, feature ``strength.advanced_onboarding``).

Rules:
- A template's tasks live in immutable versions. Saving new tasks creates version N+1 and
  makes it current; checklists already generated keep the version they were made from
  (``template_version_id``) and their tasks are never rewritten.
- Generation is idempotent: every generated task carries ``source_key = "tpl:<template task
  id>"`` and a partial unique index on (checklist, source_key) means generating the same version
  twice (a retried request, a duplicate event) creates nothing new. A checklist generated from
  one version cannot be regenerated from another.
- Conditional tasks are included only when the employee matches every given condition.
- Owners: the employee, their manager, the person who started the checklist, or a named
  active user. When an owner cannot be resolved (e.g. no manager) the task is assigned to the
  person who started the checklist.
- Templates are chosen explicitly or matched automatically by department, location,
  designation and employment type (most specific active match wins).
"""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    AuditLog,
    Department,
    Designation,
    DocumentCategory,
    Employee,
    Location,
    MembershipStatus,
    OnboardingTemplate,
    OnboardingTemplateTask,
    OnboardingTemplateVersion,
    PreboardingRecord,
    PreboardingTask,
    TaskStatus,
    TenantMembership,
    User,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.templates import (
    ActivityItem,
    GenerateResult,
    OnboardingDashboard,
    OverdueTaskRow,
    TaskConditions,
    TemplateCreate,
    TemplateDetail,
    TemplateSummary,
    TemplateTaskOut,
    TemplateTaskWrite,
    TemplateUpdate,
    VersionCreate,
    VersionOut,
)
from app.services import audit_service
from app.services.checklist_service import (
    KINDS,
    OPEN,
    Kind,
    _employee_user,
    _load,
    _notify_assignees,
    company_today,
)

# Templates also serve pre-boarding (Growth plan); generation for employees stays
# onboarding/offboarding only (pre-boarding generates its own tasks).
TEMPLATE_KINDS = {
    **KINDS,
    "preboarding": Kind(
        "preboarding",
        "Pre-boarding",
        PreboardingRecord,
        PreboardingTask,
        Perm.PREBOARDING_READ,
        Perm.PREBOARDING_MANAGE,
        "/preboarding",
    ),
}


def kind_of(name: str) -> Kind:
    kind = TEMPLATE_KINDS.get(name)
    if kind is None:
        raise NotFoundError("Unknown checklist kind")
    return kind


def _check_manage(ctx: AuthContext, kind: Kind) -> None:
    if not ctx.has(kind.manage):
        raise PermissionDeniedError(f"You cannot manage {kind.label.lower()} templates")


def _template(db: Session, ctx: AuthContext, template_id: uuid.UUID, *, lock: bool = False) -> OnboardingTemplate:
    stmt = select(OnboardingTemplate).where(
        OnboardingTemplate.id == template_id, OnboardingTemplate.tenant_id == ctx.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    t = db.scalar(stmt)
    if t is None:
        raise NotFoundError("Template not found")
    return t


# --- Validation -------------------------------------------------------------------------


def _ids_in_tenant(db: Session, ctx: AuthContext, model: Any, ids: set[uuid.UUID], field: str) -> None:
    if not ids:
        return
    found = set(db.scalars(select(model.id).where(model.tenant_id == ctx.tenant_id, model.id.in_(ids))))
    if found != ids:
        raise ValidationFailedError("Invalid template", details=[{"field": field, "message": "Unknown value"}])


def _validate_criteria(db: Session, ctx: AuthContext, data: Any) -> None:
    _ids_in_tenant(db, ctx, Department, {data.department_id} - {None}, "department_id")
    _ids_in_tenant(db, ctx, Location, {data.location_id} - {None}, "location_id")
    _ids_in_tenant(db, ctx, Designation, {data.designation_id} - {None}, "designation_id")


def _validate_tasks(db: Session, ctx: AuthContext, tasks: list[TemplateTaskWrite]) -> None:
    deps, locs, desigs, cats, users = set(), set(), set(), set(), set()
    for t in tasks:
        if t.conditions:
            deps |= set(t.conditions.department_ids or [])
            locs |= set(t.conditions.location_ids or [])
            desigs |= set(t.conditions.designation_ids or [])
        if t.document_category_id:
            cats.add(t.document_category_id)
        if t.owner_user_id:
            users.add(t.owner_user_id)
    _ids_in_tenant(db, ctx, Department, deps, "conditions.department_ids")
    _ids_in_tenant(db, ctx, Location, locs, "conditions.location_ids")
    _ids_in_tenant(db, ctx, Designation, desigs, "conditions.designation_ids")
    _ids_in_tenant(db, ctx, DocumentCategory, cats, "document_category_id")
    if users:
        active = set(
            db.scalars(
                select(TenantMembership.user_id).where(
                    TenantMembership.tenant_id == ctx.tenant_id,
                    TenantMembership.user_id.in_(users),
                    TenantMembership.status == MembershipStatus.ACTIVE,
                )
            )
        )
        if active != users:
            raise ValidationFailedError(
                "Invalid template", details=[{"field": "owner_user_id", "message": "Not an active user"}]
            )


# --- Output -----------------------------------------------------------------------------


def _summaries(db: Session, templates: list[OnboardingTemplate]) -> list[TemplateSummary]:
    if not templates:
        return []
    version_ids = [t.current_version_id for t in templates if t.current_version_id]
    versions = dict(
        db.execute(
            select(OnboardingTemplateVersion.id, OnboardingTemplateVersion.version).where(
                OnboardingTemplateVersion.id.in_(version_ids)
            )
        )
        .tuples()
        .all()
    )
    counts = dict(
        db.execute(
            select(OnboardingTemplateTask.version_id, func.count())
            .where(OnboardingTemplateTask.version_id.in_(version_ids))
            .group_by(OnboardingTemplateTask.version_id)
        )
        .tuples()
        .all()
    )

    def names(model: Any, ids: set) -> dict:
        ids = ids - {None}
        return dict(db.execute(select(model.id, model.name).where(model.id.in_(ids))).tuples().all()) if ids else {}

    deps = names(Department, {t.department_id for t in templates})
    locs = names(Location, {t.location_id for t in templates})
    desigs = names(Designation, {t.designation_id for t in templates})
    return [
        TemplateSummary(
            id=t.id,
            kind=t.kind,
            name=t.name,
            description=t.description,
            status=t.status,
            department_id=t.department_id,
            location_id=t.location_id,
            designation_id=t.designation_id,
            employment_type=t.employment_type,
            department=deps.get(t.department_id) if t.department_id else None,
            location=locs.get(t.location_id) if t.location_id else None,
            designation=desigs.get(t.designation_id) if t.designation_id else None,
            current_version=versions.get(t.current_version_id) if t.current_version_id else None,
            task_count=counts.get(t.current_version_id, 0) if t.current_version_id else 0,
            updated_at=t.updated_at,
        )
        for t in templates
    ]


def _version_tasks(db: Session, version_id: uuid.UUID | None) -> list[OnboardingTemplateTask]:
    if version_id is None:
        return []
    return list(
        db.scalars(
            select(OnboardingTemplateTask)
            .where(OnboardingTemplateTask.version_id == version_id)
            .order_by(OnboardingTemplateTask.position)
        )
    )


def _detail(db: Session, ctx: AuthContext, t: OnboardingTemplate) -> TemplateDetail:
    tasks = _version_tasks(db, t.current_version_id)
    users = {x.owner_user_id for x in tasks if x.owner_user_id}
    user_names = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(users))).tuples().all()) if users else {}
    )
    cats = {x.document_category_id for x in tasks if x.document_category_id}
    cat_names: dict[Any, str] = (
        dict(
            db.execute(select(DocumentCategory.id, DocumentCategory.name).where(DocumentCategory.id.in_(cats)))
            .tuples()
            .all()
        )
        if cats
        else {}
    )
    kind = kind_of(t.kind)
    versions = db.execute(
        select(OnboardingTemplateVersion, User.full_name)
        .outerjoin(User, User.id == OnboardingTemplateVersion.created_by)
        .where(OnboardingTemplateVersion.template_id == t.id)
        .order_by(OnboardingTemplateVersion.version.desc())
    ).all()
    v_ids = [v.id for v, _ in versions]
    task_counts = dict(
        db.execute(
            select(OnboardingTemplateTask.version_id, func.count())
            .where(OnboardingTemplateTask.version_id.in_(v_ids))
            .group_by(OnboardingTemplateTask.version_id)
        )
        .tuples()
        .all()
    )
    using = dict(
        db.execute(
            select(kind.record.template_version_id, func.count())
            .where(kind.record.tenant_id == ctx.tenant_id, kind.record.template_version_id.in_(v_ids))
            .group_by(kind.record.template_version_id)
        )
        .tuples()
        .all()
    )
    summary = _summaries(db, [t])[0]
    return TemplateDetail(
        **summary.model_dump(),
        tasks=[
            TemplateTaskOut(
                id=x.id,
                position=x.position,
                title=x.title,
                description=x.description,
                category=x.category,
                owner_type=x.owner_type,
                owner_user_id=x.owner_user_id,
                owner_name=user_names.get(x.owner_user_id) if x.owner_user_id else None,
                due_offset_days=x.due_offset_days,
                employee_visible=x.employee_visible,
                document_category_id=x.document_category_id,
                document_category=cat_names.get(x.document_category_id) if x.document_category_id else None,
                conditions=x.conditions,
            )
            for x in tasks
        ],
        versions=[
            VersionOut(
                id=v.id,
                version=v.version,
                note=v.note,
                created_at=v.created_at,
                created_by=name,
                task_count=task_counts.get(v.id, 0),
                records_using=using.get(v.id, 0),
            )
            for v, name in versions
        ],
    )


# --- CRUD -------------------------------------------------------------------------------


def list_templates(db: Session, ctx: AuthContext, kind_name: str, *, include_archived: bool) -> list[TemplateSummary]:
    kind = kind_of(kind_name)
    if not (ctx.has(kind.manage) or ctx.has(kind.read)):
        raise PermissionDeniedError(f"You cannot view {kind.label.lower()} templates")
    conditions = [OnboardingTemplate.tenant_id == ctx.tenant_id, OnboardingTemplate.kind == kind.name]
    if not include_archived:
        conditions.append(OnboardingTemplate.status == "active")
    rows = list(db.scalars(select(OnboardingTemplate).where(*conditions).order_by(OnboardingTemplate.name)))
    return _summaries(db, rows)


def get_template(db: Session, ctx: AuthContext, template_id: uuid.UUID) -> TemplateDetail:
    t = _template(db, ctx, template_id)
    kind = kind_of(t.kind)
    if not (ctx.has(kind.manage) or ctx.has(kind.read)):
        raise NotFoundError("Template not found")
    return _detail(db, ctx, t)


def _add_version(
    db: Session, ctx: AuthContext, t: OnboardingTemplate, tasks: list[TemplateTaskWrite], note: str | None
) -> OnboardingTemplateVersion:
    number = (
        db.scalar(
            select(func.max(OnboardingTemplateVersion.version)).where(OnboardingTemplateVersion.template_id == t.id)
        )
        or 0
    ) + 1
    v = OnboardingTemplateVersion(
        tenant_id=ctx.tenant_id, template_id=t.id, version=number, note=note, created_by=ctx.user_id
    )
    db.add(v)
    db.flush()
    for i, task in enumerate(tasks):
        conditions = task.conditions.model_dump(mode="json", exclude_none=True) if task.conditions else None
        db.add(
            OnboardingTemplateTask(
                tenant_id=ctx.tenant_id,
                version_id=v.id,
                position=i,
                title=task.title,
                description=task.description,
                category=task.category,
                owner_type=task.owner_type,
                owner_user_id=task.owner_user_id,
                due_offset_days=task.due_offset_days,
                employee_visible=task.employee_visible or task.owner_type == "employee",
                document_category_id=task.document_category_id,
                conditions=conditions or None,
            )
        )
    t.current_version_id = v.id
    db.flush()
    return v


def create_template(db: Session, ctx: AuthContext, data: TemplateCreate) -> TemplateDetail:
    kind = kind_of(data.kind)
    _check_manage(ctx, kind)
    _validate_criteria(db, ctx, data)
    _validate_tasks(db, ctx, data.tasks)
    t = OnboardingTemplate(
        tenant_id=ctx.tenant_id,
        kind=kind.name,
        name=data.name.strip(),
        description=data.description,
        department_id=data.department_id,
        location_id=data.location_id,
        designation_id=data.designation_id,
        employment_type=data.employment_type,
        created_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(t)
            db.flush()
    except IntegrityError:
        raise ConflictError("A template with this name already exists", code="duplicate_name") from None
    v = _add_version(db, ctx, t, data.tasks, "Initial version")
    audit_service.record(
        db,
        ctx=ctx,
        action="template.created",
        resource_type="onboarding_template",
        resource_id=t.id,
        metadata={"kind": kind.name, "version": v.version, "tasks": len(data.tasks)},
    )
    db.commit()
    return _detail(db, ctx, t)


def update_template(db: Session, ctx: AuthContext, template_id: uuid.UUID, data: TemplateUpdate) -> TemplateDetail:
    t = _template(db, ctx, template_id, lock=True)
    _check_manage(ctx, kind_of(t.kind))
    _validate_criteria(db, ctx, data)
    before = {
        "name": t.name,
        "description": t.description,
        "status": t.status,
        "department_id": t.department_id,
        "location_id": t.location_id,
        "designation_id": t.designation_id,
        "employment_type": t.employment_type,
    }
    t.name = data.name.strip()
    t.description = data.description
    t.status = data.status
    t.department_id = data.department_id
    t.location_id = data.location_id
    t.designation_id = data.designation_id
    t.employment_type = data.employment_type
    after = {k: getattr(t, k) for k in before}
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("A template with this name already exists", code="duplicate_name") from None
    changes = audit_service.diff(
        {k: str(v) if v is not None else None for k, v in before.items()},
        {k: str(v) if v is not None else None for k, v in after.items()},
    )
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="template.updated",
            resource_type="onboarding_template",
            resource_id=t.id,
            metadata=changes,
        )
    db.commit()
    return _detail(db, ctx, t)


def create_version(db: Session, ctx: AuthContext, template_id: uuid.UUID, data: VersionCreate) -> TemplateDetail:
    t = _template(db, ctx, template_id, lock=True)
    _check_manage(ctx, kind_of(t.kind))
    if t.status != "active":
        raise ConflictError("Archived templates cannot be changed", code="archived")
    _validate_tasks(db, ctx, data.tasks)
    v = _add_version(db, ctx, t, data.tasks, data.note)
    audit_service.record(
        db,
        ctx=ctx,
        action="template.version_created",
        resource_type="onboarding_template",
        resource_id=t.id,
        metadata={"version": v.version, "tasks": len(data.tasks)},
    )
    db.commit()
    return _detail(db, ctx, t)


# --- Matching and generation ------------------------------------------------------------


def best_match(db: Session, ctx: AuthContext, kind: Kind, emp: Employee) -> OnboardingTemplate | None:
    T = OnboardingTemplate

    def criterion(column: Any, value: Any):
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
            T.kind == kind.name,
            T.status == "active",
            T.current_version_id.is_not(None),
            criterion(T.department_id, emp.department_id),
            criterion(T.location_id, emp.location_id),
            criterion(T.designation_id, emp.designation_id),
            criterion(T.employment_type, emp.employment_type.value if emp.employment_type else None),
        )
        .order_by(specificity.desc(), T.name)
        .limit(1)
    )


def match_for_employee(db: Session, ctx: AuthContext, kind_name: str, employee_id: uuid.UUID) -> TemplateSummary | None:
    kind = kind_of(kind_name)
    _check_manage(ctx, kind)
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    t = best_match(db, ctx, kind, emp)
    return _summaries(db, [t])[0] if t else None


def _matches(conditions: dict | None, emp: Employee) -> bool:
    return _matches_values(
        conditions,
        emp.employment_type.value if emp.employment_type else None,
        emp.department_id,
        emp.location_id,
        emp.designation_id,
    )


def _matches_values(
    conditions: dict | None,
    employment_type: str | None,
    department_id: uuid.UUID | None,
    location_id: uuid.UUID | None,
    designation_id: uuid.UUID | None,
) -> bool:
    if not conditions:
        return True
    c = TaskConditions.model_validate(conditions)
    checks = [
        (c.employment_types, employment_type),
        (c.department_ids, department_id),
        (c.location_ids, location_id),
        (c.designation_ids, designation_id),
    ]
    return all(values is None or current in values for values, current in checks)


def _active_member(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID | None) -> uuid.UUID | None:
    if user_id is None:
        return None
    return db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


def generate(
    db: Session, ctx: AuthContext, kind_name: str, record_id: uuid.UUID, template_id: uuid.UUID | None
) -> GenerateResult:
    kind = kind_of(kind_name)
    _check_manage(ctx, kind)
    rec = _load(db, ctx, kind, record_id, lock=True)
    if rec.status not in OPEN:
        raise ConflictError("Tasks can only be generated for an open checklist", code="not_open")
    emp = db.get_one(Employee, rec.employee_id)
    if template_id is not None:
        t = _template(db, ctx, template_id)
        if t.kind != kind.name:
            raise ValidationFailedError("This template is for a different checklist kind")
    else:
        found = best_match(db, ctx, kind, emp)
        if found is None:
            raise NotFoundError("No active template matches this employee", code="no_template")
        t = found
    if t.status != "active" or t.current_version_id is None:
        raise ConflictError("Archived templates cannot be used", code="archived")
    version_id = rec.template_version_id or t.current_version_id
    if rec.template_version_id is not None:
        applied = db.get_one(OnboardingTemplateVersion, rec.template_version_id)
        if applied.template_id != t.id:
            raise ConflictError(
                "Tasks from another template were already generated for this checklist", code="template_already_applied"
            )
    version = db.get_one(OnboardingTemplateVersion, version_id)
    tasks = _version_tasks(db, version.id)

    employee_user = _employee_user(db, ctx.tenant_id, emp.id)
    manager_user = _employee_user(db, ctx.tenant_id, emp.manager_id) if emp.manager_id else None
    creator = _active_member(db, ctx.tenant_id, rec.created_by) or ctx.user_id
    anchor = rec.start_date if kind.name == "onboarding" else rec.exit_date
    next_position = (db.scalar(select(func.max(kind.task.position)).where(kind.task.record_id == rec.id)) or 0) + 1
    rows, skipped_condition = [], 0
    for i, task in enumerate(tasks):
        if not _matches(task.conditions, emp):
            skipped_condition += 1
            continue
        owner = {
            "employee": employee_user,
            "manager": manager_user,
            "record_creator": creator,
            "user": _active_member(db, ctx.tenant_id, task.owner_user_id),
        }[task.owner_type] or creator
        offset = timedelta(days=task.due_offset_days)
        rows.append(
            {
                "id": uuid.uuid4(),
                "tenant_id": ctx.tenant_id,
                "record_id": rec.id,
                "title": task.title,
                "description": task.description,
                "assignee_user_id": owner,
                "due_date": anchor + offset if kind.name == "onboarding" else anchor - offset,
                "position": next_position + i,
                "employee_visible": task.employee_visible or owner == employee_user,
                "category": task.category,
                "document_category_id": task.document_category_id,
                "source_key": f"tpl:{task.id}",
            }
        )
    created_ids: list[uuid.UUID] = []
    if rows:
        created_ids = list(
            db.scalars(
                pg_insert(kind.task)
                .values(rows)
                .on_conflict_do_nothing(
                    index_elements=["record_id", "source_key"], index_where=kind.task.source_key.is_not(None)
                )
                .returning(kind.task.id)
            )
        )
    rec.template_version_id = version.id
    if created_ids:
        new_tasks = list(db.scalars(select(kind.task).where(kind.task.id.in_(created_ids))))
        _notify_assignees(db, ctx, kind, rec, new_tasks)
        audit_service.record(
            db,
            ctx=ctx,
            action=f"{kind.name}.tasks_generated",
            resource_type=kind.name,
            resource_id=rec.id,
            metadata={"template_id": str(t.id), "version": version.version, "tasks": len(created_ids)},
        )
    db.commit()
    return GenerateResult(
        template_id=t.id,
        template_name=t.name,
        version=version.version,
        created=len(created_ids),
        skipped_existing=len(rows) - len(created_ids),
        skipped_by_condition=skipped_condition,
    )


# --- Dashboard, overdue report, activity -------------------------------------------------


def _check_read(ctx: AuthContext, kind: Kind) -> None:
    if not (ctx.has(kind.read) or ctx.has(kind.manage)):
        raise PermissionDeniedError(f"You cannot view {kind.label.lower()}")


def dashboard(db: Session, ctx: AuthContext, kind_name: str) -> OnboardingDashboard:
    kind = kind_of(kind_name)
    _check_read(ctx, kind)
    R, T = kind.record, kind.task
    today = company_today(db, ctx.tenant_id)
    counts = db.execute(
        select(
            func.count().filter(R.status.in_(OPEN)),
            func.count().filter(R.status == "not_started"),
            func.count().filter(R.status == "in_progress"),
            func.count().filter(and_(R.status == "completed", R.completed_at >= func.now() - timedelta(days=30))),
        ).where(R.tenant_id == ctx.tenant_id)
    ).one()
    overdue = (T.status == TaskStatus.PENDING) & (T.due_date < today)
    open_tasks = (
        select(T).join(R, R.id == T.record_id).where(T.tenant_id == ctx.tenant_id, R.status.in_(OPEN)).subquery()
    )
    ot = open_tasks.c
    overdue_row = db.execute(
        select(
            func.count().filter((ot.status == TaskStatus.PENDING) & (ot.due_date < today)),
            func.count(func.distinct(ot.record_id)).filter((ot.status == TaskStatus.PENDING) & (ot.due_date < today)),
        )
    ).one()
    per_record = (
        select(
            T.record_id,
            (
                func.count().filter(T.status == TaskStatus.COMPLETED)
                * 100.0
                / func.nullif(func.count().filter(T.status != TaskStatus.CANCELLED), 0)
            ).label("pct"),
        )
        .join(R, R.id == T.record_id)
        .where(T.tenant_id == ctx.tenant_id, R.status.in_(OPEN))
        .group_by(T.record_id)
        .subquery()
    )
    avg = db.scalar(select(func.avg(per_record.c.pct)))
    by_dept = db.execute(
        select(Department.name, func.count(R.id))
        .select_from(R)
        .join(Employee, Employee.id == R.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(R.tenant_id == ctx.tenant_id, R.status.in_(OPEN))
        .group_by(Department.name)
        .order_by(func.count(R.id).desc())
        .limit(20)
    ).all()
    by_cat = db.execute(
        select(T.category, func.count())
        .join(R, R.id == T.record_id)
        .where(T.tenant_id == ctx.tenant_id, R.status.in_(OPEN), overdue)
        .group_by(T.category)
        .order_by(func.count().desc())
    ).all()
    return OnboardingDashboard(
        kind=kind.name,
        open_records=counts[0],
        not_started=counts[1],
        in_progress=counts[2],
        completed_last_30_days=counts[3],
        overdue_tasks=overdue_row[0],
        records_with_overdue=overdue_row[1],
        average_completion_percent=round(float(avg), 1) if avg is not None else None,
        by_department=[{"department": d or "No department", "open": n} for d, n in by_dept],
        overdue_by_category=[{"category": c or "uncategorised", "overdue": n} for c, n in by_cat],
    )


def _overdue_query(ctx: AuthContext, kind: Kind, today: Any):
    R, T = kind.record, kind.task
    return (
        select(T, R.id, Employee, Department.name, User.full_name)
        .join(R, R.id == T.record_id)
        .join(Employee, Employee.id == R.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(User, User.id == T.assignee_user_id)
        .where(T.tenant_id == ctx.tenant_id, R.status.in_(OPEN), T.status == TaskStatus.PENDING, T.due_date < today)
    )


def _overdue_row(task: Any, record_id: uuid.UUID, emp: Employee, dept: str | None, assignee: str | None, today: Any):
    return OverdueTaskRow(
        task_id=task.id,
        record_id=record_id,
        title=task.title,
        category=task.category,
        employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
        department=dept,
        assignee=assignee,
        due_date=task.due_date,
        days_overdue=(today - task.due_date).days,
    )


def overdue_tasks(db: Session, ctx: AuthContext, kind_name: str, *, page: int, page_size: int) -> Page[OverdueTaskRow]:
    kind = kind_of(kind_name)
    _check_read(ctx, kind)
    today = company_today(db, ctx.tenant_id)
    q = _overdue_query(ctx, kind, today)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(kind.task.id).subquery())) or 0
    rows = db.execute(
        q.order_by(kind.task.due_date, kind.task.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page.build([_overdue_row(r[0], r[1], r[2], r[3], r[4], today) for r in rows], total, page, page_size)


def overdue_csv(db: Session, ctx: AuthContext, kind_name: str) -> Iterator[list[Any]]:
    """Header row first, then one row per overdue task. Access is checked before streaming."""
    kind = kind_of(kind_name)
    _check_read(ctx, kind)
    today = company_today(db, ctx.tenant_id)
    return _overdue_csv_rows(db, _overdue_query(ctx, kind, today).order_by(kind.task.due_date, kind.task.id), today)


def _overdue_csv_rows(db: Session, q: Any, today: Any) -> Iterator[list[Any]]:
    yield ["Employee code", "Employee", "Department", "Task", "Category", "Owner", "Due date", "Days overdue"]
    for r in db.execute(q.execution_options(yield_per=1000)):
        o = _overdue_row(r[0], r[1], r[2], r[3], r[4], today)
        yield [
            o.employee.employee_code,
            o.employee.full_name,
            o.department or "",
            o.title,
            o.category or "",
            o.assignee or "",
            o.due_date.isoformat(),
            o.days_overdue,
        ]


def activity(db: Session, ctx: AuthContext, kind_name: str, record_id: uuid.UUID) -> list[ActivityItem]:
    """The checklist's history from the audit trail: action, actor and which fields changed
    (values are not repeated here)."""
    kind = kind_of(kind_name)
    _check_read(ctx, kind)
    _load(db, ctx, kind, record_id)
    rows = db.execute(
        select(AuditLog, User.full_name)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(
            AuditLog.tenant_id == ctx.tenant_id,
            AuditLog.resource_type == kind.name,
            AuditLog.resource_id == str(record_id),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(200)
    ).all()
    hidden = {"reason_category", "reason_notes"} if not ctx.has(kind.manage) else set()
    return [
        ActivityItem(
            action=log.action,
            actor=name,
            at=log.created_at,
            fields=sorted(k for k in (log.meta or {}) if k not in hidden),
        )
        for log, name in rows
    ]
