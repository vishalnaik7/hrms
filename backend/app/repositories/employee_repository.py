import uuid
from collections.abc import Sequence

from sqlalchemy import ColumnElement, Select, false, func, or_, select, true
from sqlalchemy.orm import Session, aliased, joinedload

from app.core.context import AuthContext
from app.core.permissions import Perm
from app.models import Employee
from app.schemas.employee import EmployeeFilters, EmployeeSort

_SORT_COLUMNS = {
    EmployeeSort.NAME: (Employee.last_name, Employee.first_name),
    EmployeeSort.EMPLOYEE_CODE: (Employee.employee_code,),
    EmployeeSort.DATE_OF_JOINING: (Employee.date_of_joining,),
    EmployeeSort.CREATED_AT: (Employee.created_at,),
    EmployeeSort.STATUS: (Employee.status,),
}


def _with_refs(stmt: Select) -> Select:
    return stmt.options(
        joinedload(Employee.department),
        joinedload(Employee.designation),
        joinedload(Employee.location),
        joinedload(Employee.manager),
    )


def reporting_line_ids(tenant_id: uuid.UUID, manager_id: uuid.UUID) -> Select:
    """All direct and indirect reports of ``manager_id`` (UNION stops on cycles)."""
    reports = (
        select(Employee.id)
        .where(Employee.tenant_id == tenant_id, Employee.manager_id == manager_id)
        .cte("reports", recursive=True)
    )
    child = aliased(Employee)
    reports = reports.union(select(child.id).where(child.tenant_id == tenant_id, child.manager_id == reports.c.id))
    return select(reports.c.id)


def visibility_condition(ctx: AuthContext) -> ColumnElement[bool]:
    """Row-level filter for the employees a caller may read. Always combined with the tenant filter."""
    if ctx.has(Perm.EMPLOYEES_READ_ALL):
        return true()
    conditions: list[ColumnElement[bool]] = []
    if ctx.employee_id and ctx.has(Perm.EMPLOYEES_READ_TEAM):
        conditions.append(Employee.id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    if ctx.employee_id and ctx.has_any(Perm.EMPLOYEES_READ_SELF, Perm.EMPLOYEES_READ_TEAM):
        conditions.append(Employee.id == ctx.employee_id)
    return or_(*conditions) if conditions else false()


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def filter_conditions(ctx: AuthContext, filters: EmployeeFilters) -> list[ColumnElement[bool]]:
    """Tenant, visibility and directory filters, shared by the list and the export."""
    conditions: list[ColumnElement[bool]] = [
        Employee.tenant_id == ctx.tenant_id,
        visibility_condition(ctx),
    ]
    if not filters.include_archived:
        conditions.append(Employee.archived_at.is_(None))
    if filters.q and (term := filters.q.strip().lower()):
        conditions.append(Employee.search_text.like(f"%{escape_like(term)}%", escape="\\"))
    for field in ("department_id", "designation_id", "location_id", "manager_id", "status", "employment_type"):
        value = getattr(filters, field)
        if value is not None:
            conditions.append(getattr(Employee, field) == value)
    return conditions


def order_by(filters: EmployeeFilters) -> list:
    columns = _SORT_COLUMNS[filters.sort]
    return [*(c.desc() if filters.order == "desc" else c.asc() for c in columns), Employee.id]


def search(db: Session, ctx: AuthContext, filters: EmployeeFilters) -> tuple[Sequence[Employee], int]:
    conditions = filter_conditions(ctx, filters)
    total = db.scalar(select(func.count()).select_from(Employee).where(*conditions)) or 0
    stmt = (
        _with_refs(select(Employee))
        .where(*conditions)
        .order_by(*order_by(filters))
        .offset((filters.page - 1) * filters.page_size)
        .limit(filters.page_size)
    )
    return db.scalars(stmt).unique().all(), total


def get_visible(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee | None:
    stmt = _with_refs(select(Employee)).where(
        Employee.id == employee_id,
        Employee.tenant_id == ctx.tenant_id,
        visibility_condition(ctx),
    )
    return db.scalars(stmt).unique().one_or_none()


def get_in_org(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, *, for_update: bool = False
) -> Employee | None:
    stmt = _with_refs(select(Employee)).where(Employee.id == employee_id, Employee.tenant_id == tenant_id)
    if for_update:
        stmt = stmt.with_for_update(of=Employee)
    return db.scalars(stmt).unique().one_or_none()


def exists_with(db: Session, tenant_id: uuid.UUID, *, exclude_id: uuid.UUID | None = None, **values) -> bool:
    stmt = select(Employee.id).where(Employee.tenant_id == tenant_id)
    for key, value in values.items():
        stmt = stmt.where(getattr(Employee, key) == value)
    if exclude_id:
        stmt = stmt.where(Employee.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def manager_chain_contains(
    db: Session, tenant_id: uuid.UUID, start_manager_id: uuid.UUID, target_id: uuid.UUID
) -> bool:
    """True if ``target_id`` is ``start_manager_id`` or one of its managers (would create a cycle)."""
    chain = (
        select(Employee.id, Employee.manager_id)
        .where(Employee.tenant_id == tenant_id, Employee.id == start_manager_id)
        .cte("chain", recursive=True)
    )
    parent = aliased(Employee)
    chain = chain.union(
        select(parent.id, parent.manager_id).where(parent.tenant_id == tenant_id, parent.id == chain.c.manager_id)
    )
    return db.scalar(select(chain.c.id).where(chain.c.id == target_id).limit(1)) is not None


def count_active_direct_reports(db: Session, tenant_id: uuid.UUID, manager_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Employee)
            .where(
                Employee.tenant_id == tenant_id,
                Employee.manager_id == manager_id,
                Employee.archived_at.is_(None),
            )
        )
        or 0
    )
