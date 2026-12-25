"""Basic HR reports, computed in SQL for the caller's company.

Counts cover non-archived employees unless stated. Detail rows are paginated; CSV exports
stream the same rows (``reports:export``) and are not stored on the server, so there are no
export files to retain or clean up. Exports contain only what each report needs: no
personal contact details, salaries or exit reasons.
"""

import math
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

from sqlalchemy import and_, case, exists, func, literal, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.models import (
    Department,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    EmployeeStatus,
    Location,
    OffboardingRecord,
    TenantMembership,
)
from app.schemas.dashboard import CountBucket
from app.schemas.report import (
    CategoryCompletion,
    ChecklistReport,
    ChecklistReportRow,
    DocumentCompletionReport,
    GroupRow,
    HeadcountReport,
    MissingDocumentsRow,
)
from app.services import checklist_service as checklists
from app.services import document_service


def _live(tenant_id: uuid.UUID) -> list[Any]:
    return [Employee.tenant_id == tenant_id, Employee.archived_at.is_(None)]


def _value(v: Any) -> str:
    return str(getattr(v, "value", v))


def headcount(db: Session, ctx: AuthContext, *, date_from: date | None, date_to: date | None) -> HeadcountReport:
    t = ctx.tenant_id
    live = _live(t)
    total = db.scalar(select(func.count()).select_from(Employee).where(*live)) or 0
    by_status = db.execute(select(Employee.status, func.count()).where(*live).group_by(Employee.status)).all()
    by_type = db.execute(
        select(Employee.employment_type, func.count()).where(*live).group_by(Employee.employment_type)
    ).all()
    accounts = db.execute(
        select(TenantMembership.status, func.count())
        .where(TenantMembership.tenant_id == t)
        .group_by(TenantMembership.status)
    ).all()
    joined_q = select(func.count()).select_from(Employee).where(Employee.tenant_id == t)
    exited_q = (
        select(func.count())
        .select_from(OffboardingRecord)
        .where(OffboardingRecord.tenant_id == t, OffboardingRecord.finalized_at.is_not(None))
    )
    if date_from:
        joined_q = joined_q.where(Employee.date_of_joining >= date_from)
        exited_q = exited_q.where(OffboardingRecord.exit_date >= date_from)
    if date_to:
        joined_q = joined_q.where(Employee.date_of_joining <= date_to)
        exited_q = exited_q.where(OffboardingRecord.exit_date <= date_to)
    return HeadcountReport(
        total=total,
        by_status=[CountBucket(label=_value(s), count=c) for s, c in by_status],
        by_employment_type=[CountBucket(label=_value(s), count=c) for s, c in by_type],
        accounts=[CountBucket(label=s, count=c) for s, c in accounts],
        joined_in_period=db.scalar(joined_q) or 0,
        exited_in_period=db.scalar(exited_q) or 0,
        period_from=date_from,
        period_to=date_to,
    )


def _group_query(tenant_id: uuid.UUID, model: Any, column: Any):
    status = Employee.status
    return (
        select(
            model.id,
            func.coalesce(model.name, "Unassigned"),
            func.count(Employee.id),
            func.count().filter(status == EmployeeStatus.ACTIVE),
            func.count().filter(status == EmployeeStatus.PROBATION),
            func.count().filter(status == EmployeeStatus.ON_NOTICE),
        )
        .select_from(Employee)
        .outerjoin(model, model.id == column)
        .where(*_live(tenant_id))
        .group_by(model.id, model.name)
        .order_by(func.count(Employee.id).desc(), model.name)
    )


def group_summary(db: Session, ctx: AuthContext, by: str, *, page: int, page_size: int) -> tuple[list[GroupRow], int]:
    model, column = (Department, Employee.department_id) if by == "department" else (Location, Employee.location_id)
    stmt = _group_query(ctx.tenant_id, model, column)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return [GroupRow(id=i, name=n, employees=e, active=a, probation=p, on_notice=o) for i, n, e, a, p, o in rows], total


def group_csv(db: Session, ctx: AuthContext, by: str) -> tuple[list[str], Iterator[list[Any]]]:
    model, column = (Department, Employee.department_id) if by == "department" else (Location, Employee.location_id)
    rows = db.execute(_group_query(ctx.tenant_id, model, column).execution_options(yield_per=500))
    return [by.title(), "Employees", "Active", "Probation", "On notice"], (list(r[1:]) for r in rows)


# --- Onboarding / offboarding -----------------------------------------------------------


def _checklist_rows_query(
    ctx: AuthContext, kind: checklists.Kind, today: date, date_from: date | None, date_to: date | None
):
    R, T = kind.record, kind.task
    date_col = R.start_date if kind is checklists.ONBOARDING else R.exit_date
    progress = (
        select(
            T.record_id.label("rid"),
            func.count().filter(T.status != "cancelled").label("total"),
            func.count().filter(T.status == "completed").label("done"),
            func.count().filter(and_(T.status == "pending", T.due_date < today)).label("overdue"),
        )
        .where(T.tenant_id == ctx.tenant_id)
        .group_by(T.record_id)
        .subquery()
    )
    stmt = (
        select(
            R.id,
            func.concat(Employee.first_name, " ", Employee.last_name),
            Employee.employee_code,
            Department.name,
            R.status,
            date_col,
            func.coalesce(progress.c.total, 0),
            func.coalesce(progress.c.done, 0),
            func.coalesce(progress.c.overdue, 0),
        )
        .join(Employee, Employee.id == R.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(progress, progress.c.rid == R.id)
        .where(R.tenant_id == ctx.tenant_id)
        .order_by(date_col.desc(), R.id)
    )
    if date_from:
        stmt = stmt.where(date_col >= date_from)
    if date_to:
        stmt = stmt.where(date_col <= date_to)
    return stmt


def checklist_report(
    db: Session,
    ctx: AuthContext,
    kind_name: str,
    *,
    date_from: date | None,
    date_to: date | None,
    page: int,
    page_size: int,
) -> ChecklistReport:
    kind = checklists.KINDS[kind_name]
    today = checklists.company_today(db, ctx.tenant_id)
    R, T = kind.record, kind.task
    by_status = db.execute(select(R.status, func.count()).where(R.tenant_id == ctx.tenant_id).group_by(R.status)).all()
    overdue = (
        db.scalar(
            select(func.count())
            .select_from(T)
            .join(R, R.id == T.record_id)
            .where(
                T.tenant_id == ctx.tenant_id, T.status == "pending", T.due_date < today, R.status.in_(checklists.OPEN)
            )
        )
        or 0
    )
    stmt = _checklist_rows_query(ctx, kind, today, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    counts: dict[str, int] = {s: c for s, c in by_status}
    return ChecklistReport(
        by_status=[CountBucket(label=s, count=c) for s, c in by_status],
        open_records=sum(counts.get(s, 0) for s in checklists.OPEN),
        overdue_tasks=overdue,
        rows=[
            ChecklistReportRow(
                record_id=r[0],
                employee=r[1],
                employee_code=r[2],
                department=r[3],
                status=r[4],
                date=r[5],
                tasks_total=r[6],
                tasks_completed=r[7],
                tasks_overdue=r[8],
            )
            for r in rows
        ],
        total_rows=total,
        page=page,
        pages=math.ceil(total / page_size) if total else 0,
    )


def checklist_csv(
    db: Session, ctx: AuthContext, kind_name: str, *, date_from: date | None, date_to: date | None
) -> tuple[list[str], Iterator[list[Any]]]:
    kind = checklists.KINDS[kind_name]
    today = checklists.company_today(db, ctx.tenant_id)
    rows = db.execute(_checklist_rows_query(ctx, kind, today, date_from, date_to).execution_options(yield_per=500))
    date_label = "Start date" if kind is checklists.ONBOARDING else "Exit date"
    header = ["Employee", "Employee code", "Department", "Status", date_label, "Tasks", "Completed", "Overdue"]
    return header, ([*r[1:5], r[5].isoformat() if r[5] else "", *r[6:]] for r in rows)


# --- Document completion ----------------------------------------------------------------


def _missing_query(ctx: AuthContext, required: list[DocumentCategory]):
    """Live employees missing an active document in at least one required category, with
    the missing category names (one CASE per category; concat_ws skips NULLs)."""
    cases = [
        case(
            (
                ~exists().where(
                    EmployeeDocument.employee_id == Employee.id,
                    EmployeeDocument.category_id == c.id,
                    EmployeeDocument.status == "active",
                ),
                literal(c.name),
            ),
            else_=None,
        )
        for c in required
    ]
    missing = func.nullif(func.concat_ws(", ", *cases), "")
    return (
        select(
            Employee.id,
            func.concat(Employee.first_name, " ", Employee.last_name),
            Employee.employee_code,
            Department.name,
            missing,
        )
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*_live(ctx.tenant_id), missing.is_not(None))
        .order_by(Employee.last_name, Employee.first_name, Employee.id)
    )


def document_completion(db: Session, ctx: AuthContext, *, page: int, page_size: int) -> DocumentCompletionReport:
    document_service.ensure_default_categories(db, ctx.tenant_id)
    db.commit()
    employees = db.scalar(select(func.count()).select_from(Employee).where(*_live(ctx.tenant_id))) or 0
    required = list(
        db.scalars(
            select(DocumentCategory)
            .where(
                DocumentCategory.tenant_id == ctx.tenant_id,
                DocumentCategory.is_required.is_(True),
                DocumentCategory.status == "active",
            )
            .order_by(DocumentCategory.name)
        )
    )
    completion = []
    for c in required:
        with_doc = (
            db.scalar(
                select(func.count(func.distinct(EmployeeDocument.employee_id)))
                .join(Employee, Employee.id == EmployeeDocument.employee_id)
                .where(*_live(ctx.tenant_id), EmployeeDocument.category_id == c.id, EmployeeDocument.status == "active")
            )
            or 0
        )
        completion.append(
            CategoryCompletion(category=c.name, employees_with=with_doc, employees_missing=employees - with_doc)
        )
    if not required:
        return DocumentCompletionReport(
            employees=employees,
            required_categories=[],
            complete_employees=employees,
            rows=[],
            total_rows=0,
            page=page,
            pages=0,
        )
    stmt = _missing_query(ctx, required)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return DocumentCompletionReport(
        employees=employees,
        required_categories=completion,
        complete_employees=employees - total,
        rows=[
            MissingDocumentsRow(
                employee_id=r[0], employee=r[1], employee_code=r[2], department=r[3], missing=r[4].split(", ")
            )
            for r in rows
        ],
        total_rows=total,
        page=page,
        pages=math.ceil(total / page_size) if total else 0,
    )


def document_csv(db: Session, ctx: AuthContext) -> tuple[list[str], Iterator[list[Any]]]:
    required = list(
        db.scalars(
            select(DocumentCategory).where(
                DocumentCategory.tenant_id == ctx.tenant_id,
                DocumentCategory.is_required.is_(True),
                DocumentCategory.status == "active",
            )
        )
    )
    header = ["Employee", "Employee code", "Department", "Missing documents"]
    if not required:
        return header, iter([])
    rows = db.execute(_missing_query(ctx, required).execution_options(yield_per=500))
    return header, (list(r[1:]) for r in rows)
