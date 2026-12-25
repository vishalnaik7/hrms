"""Organisation structure: departments, locations, teams, designations and reporting lines.

Every query is scoped to the caller's tenant, and every referenced record (parent
department, head, team lead, member) is checked to belong to the same tenant. Nothing
is deleted: departments, locations and teams are deactivated; team memberships end.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models import (
    Department,
    Designation,
    Employee,
    EmployeeOrgAssignment,
    Location,
    Team,
    TeamMembership,
)
from app.schemas.employee import EmployeeRef, NamedRef
from app.schemas.org import (
    AssignmentOut,
    DepartmentCreate,
    DepartmentOut,
    DepartmentUpdate,
    DesignationIn,
    DesignationUpdate,
    LocationCreate,
    LocationOut,
    LocationUpdate,
    OrgChartNode,
    TeamCreate,
    TeamMemberOut,
    TeamMembersAdd,
    TeamOut,
    TeamUpdate,
)
from app.services import audit_service


def _audit_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    def j(v: Any) -> Any:
        return str(v) if isinstance(v, uuid.UUID) else v

    return {k: {"from": j(before.get(k)), "to": j(v)} for k, v in after.items() if before.get(k) != v}


def _ensure_unique(
    db: Session, model: Any, tenant_id: uuid.UUID, label: str, exclude: uuid.UUID | None = None, **fields: Any
) -> None:
    """Refuse duplicates up front with a clear message (the unique constraints still back this up)."""
    for field, value in fields.items():
        if value is None:
            continue
        column = getattr(model, field)
        stmt = select(model.id).where(model.tenant_id == tenant_id, func.lower(column) == str(value).lower())
        if exclude is not None:
            stmt = stmt.where(model.id != exclude)
        if db.scalar(stmt.limit(1)) is not None:
            raise ConflictError(
                f"A {label} with this {field} already exists", details=[{"field": field, "message": "Already in use"}]
            )


def _flush_unique(db: Session, label: str) -> None:
    """Flush; a unique violation from a concurrent request becomes a 409."""
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        for obj in list(db.new):
            db.expunge(obj)
        raise ConflictError(f"A {label} with that name or code already exists") from None


def _live_employee(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, field: str) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == tenant_id))
    if emp is None or emp.archived_at is not None:
        raise ValidationFailedError("Invalid data", details=[{"field": field, "message": "Employee not found"}])
    return emp


def _ref(emp: Employee | None) -> EmployeeRef | None:
    return EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name) if emp else None


def _employee_counts(db: Session, tenant_id: uuid.UUID, column) -> dict[uuid.UUID, int]:
    rows = db.execute(
        select(column, func.count())
        .where(Employee.tenant_id == tenant_id, Employee.archived_at.is_(None), column.is_not(None))
        .group_by(column)
    )
    return dict(rows.tuples().all())


# --- Departments ------------------------------------------------------------------------


def _get_department(db: Session, tenant_id: uuid.UUID, department_id: uuid.UUID, *, lock: bool = False) -> Department:
    stmt = select(Department).where(Department.id == department_id, Department.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    dept = db.scalar(stmt)
    if dept is None:
        raise NotFoundError("Department not found")
    return dept


def _ancestor_ids(db: Session, tenant_id: uuid.UUID, start_id: uuid.UUID) -> set[uuid.UUID]:
    """``start_id`` and all its ancestors (recursive CTE, bounded by the tenant)."""
    chain = (
        select(Department.id, Department.parent_department_id)
        .where(Department.tenant_id == tenant_id, Department.id == start_id)
        .cte("chain", recursive=True)
    )
    parent = aliased(Department)
    chain = chain.union(
        select(parent.id, parent.parent_department_id).where(
            parent.tenant_id == tenant_id, parent.id == chain.c.parent_department_id
        )
    )
    return set(db.scalars(select(chain.c.id)))


def _check_parent(db: Session, tenant_id: uuid.UUID, parent_id: uuid.UUID, self_id: uuid.UUID | None) -> None:
    parent = db.scalar(select(Department).where(Department.id == parent_id, Department.tenant_id == tenant_id))
    errors = []
    if parent is None:
        errors.append({"field": "parent_department_id", "message": "Department not found"})
    elif parent.status != "active":
        errors.append({"field": "parent_department_id", "message": "The parent department is inactive"})
    elif self_id is not None and self_id in _ancestor_ids(db, tenant_id, parent_id):
        errors.append(
            {
                "field": "parent_department_id",
                "message": "A department cannot be placed under itself or a sub-department",
            }
        )
    if errors:
        raise ValidationFailedError("Invalid department", details=errors)


def _department_out(db: Session, depts: list[Department], tenant_id: uuid.UUID) -> list[DepartmentOut]:
    ids = [d.id for d in depts]
    counts = _employee_counts(db, tenant_id, Employee.department_id)
    children: dict[uuid.UUID | None, int] = dict(
        db.execute(
            select(Department.parent_department_id, func.count())
            .where(Department.tenant_id == tenant_id, Department.parent_department_id.in_(ids))
            .group_by(Department.parent_department_id)
        )
        .tuples()
        .all()
    )
    related_ids = {d.parent_department_id for d in depts if d.parent_department_id}
    parents = {
        d.id: d.name
        for d in db.scalars(select(Department).where(Department.tenant_id == tenant_id, Department.id.in_(related_ids)))
    }
    head_ids = {d.head_employee_id for d in depts if d.head_employee_id}
    heads = {
        e.id: e for e in db.scalars(select(Employee).where(Employee.tenant_id == tenant_id, Employee.id.in_(head_ids)))
    }
    return [
        DepartmentOut(
            id=d.id,
            name=d.name,
            code=d.code,
            description=d.description,
            parent_department_id=d.parent_department_id,
            parent=NamedRef(id=d.parent_department_id, name=parents[d.parent_department_id])
            if d.parent_department_id in parents
            else None,
            head=_ref(heads.get(d.head_employee_id)) if d.head_employee_id else None,
            status=d.status,
            employee_count=counts.get(d.id, 0),
            child_count=children.get(d.id, 0),
            created_at=d.created_at,
            updated_at=d.updated_at,
        )
        for d in depts
    ]


def list_departments(
    db: Session,
    ctx: AuthContext,
    *,
    parent_id: uuid.UUID | None = None,
    roots: bool = False,
    status: str | None = None,
    q: str | None = None,
) -> list[DepartmentOut]:
    """All departments, or one level of the tree (``roots`` or ``parent_id``) for lazy loading."""
    conditions = [Department.tenant_id == ctx.tenant_id]
    if roots:
        conditions.append(Department.parent_department_id.is_(None))
    elif parent_id is not None:
        conditions.append(Department.parent_department_id == parent_id)
    if status:
        conditions.append(Department.status == status)
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        conditions.append(func.lower(Department.name).like(term) | func.lower(Department.code).like(term))
    depts = list(db.scalars(select(Department).where(*conditions).order_by(Department.name, Department.id)))
    return _department_out(db, depts, ctx.tenant_id)


def get_department(db: Session, ctx: AuthContext, department_id: uuid.UUID) -> DepartmentOut:
    return _department_out(db, [_get_department(db, ctx.tenant_id, department_id)], ctx.tenant_id)[0]


def create_department(db: Session, ctx: AuthContext, data: DepartmentCreate) -> DepartmentOut:
    if data.parent_department_id:
        _check_parent(db, ctx.tenant_id, data.parent_department_id, None)
    if data.head_employee_id:
        _live_employee(db, ctx.tenant_id, data.head_employee_id, "head_employee_id")
    _ensure_unique(db, Department, ctx.tenant_id, "department", name=data.name, code=data.code)
    dept = Department(tenant_id=ctx.tenant_id, **data.model_dump())
    db.add(dept)
    _flush_unique(db, "department")
    audit_service.record(
        db,
        ctx=ctx,
        action="department.created",
        resource_type="department",
        resource_id=dept.id,
        metadata=_audit_changes({}, data.model_dump()),
    )
    db.commit()
    return get_department(db, ctx, dept.id)


def update_department(db: Session, ctx: AuthContext, department_id: uuid.UUID, data: DepartmentUpdate) -> DepartmentOut:
    dept = _get_department(db, ctx.tenant_id, department_id, lock=True)
    values = data.model_dump(exclude_unset=True)
    if values.get("parent_department_id") and values["parent_department_id"] != dept.parent_department_id:
        _check_parent(db, ctx.tenant_id, values["parent_department_id"], dept.id)
    if values.get("head_employee_id") and values["head_employee_id"] != dept.head_employee_id:
        _live_employee(db, ctx.tenant_id, values["head_employee_id"], "head_employee_id")
    _ensure_unique(
        db, Department, ctx.tenant_id, "department", exclude=dept.id, name=values.get("name"), code=values.get("code")
    )
    if values.get("status") == "inactive" and dept.status == "active":
        _check_can_deactivate_department(db, ctx.tenant_id, dept)
    if values.get("status") == "active" and dept.status == "inactive" and dept.parent_department_id:
        parent = db.get_one(Department, dept.parent_department_id)
        if parent.status != "active":
            raise ConflictError("Reactivate the parent department first")
    before = {k: getattr(dept, k) for k in values}
    for k, v in values.items():
        setattr(dept, k, v)
    _flush_unique(db, "department")
    changes = _audit_changes(before, values)
    if changes:
        action = "department.updated"
        if "status" in changes:
            action = "department.deactivated" if values["status"] == "inactive" else "department.reactivated"
        audit_service.record(
            db, ctx=ctx, action=action, resource_type="department", resource_id=dept.id, metadata=changes
        )
    db.commit()
    return get_department(db, ctx, dept.id)


def _check_can_deactivate_department(db: Session, tenant_id: uuid.UUID, dept: Department) -> None:
    children = db.scalar(
        select(func.count()).where(
            Department.tenant_id == tenant_id, Department.parent_department_id == dept.id, Department.status == "active"
        )
    )
    employees = db.scalar(
        select(func.count()).where(
            Employee.tenant_id == tenant_id, Employee.department_id == dept.id, Employee.archived_at.is_(None)
        )
    )
    teams = db.scalar(
        select(func.count()).where(Team.tenant_id == tenant_id, Team.department_id == dept.id, Team.status == "active")
    )
    if children or employees or teams:
        raise ConflictError(
            f"This department has {employees} employee(s), {children} active sub-department(s) and "
            f"{teams} active team(s). Move them before deactivating it.",
            code="department_in_use",
            details={"employees": employees, "sub_departments": children, "teams": teams},
        )


# --- Locations --------------------------------------------------------------------------


def _get_location(db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, *, lock: bool = False) -> Location:
    stmt = select(Location).where(Location.id == location_id, Location.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    loc = db.scalar(stmt)
    if loc is None:
        raise NotFoundError("Location not found")
    return loc


def _location_out(db: Session, locs: list[Location], tenant_id: uuid.UUID) -> list[LocationOut]:
    counts = _employee_counts(db, tenant_id, Employee.location_id)
    return [
        LocationOut.model_validate(loc).model_copy(update={"employee_count": counts.get(loc.id, 0)}) for loc in locs
    ]


def list_locations(db: Session, ctx: AuthContext, *, status: str | None = None) -> list[LocationOut]:
    conditions = [Location.tenant_id == ctx.tenant_id]
    if status:
        conditions.append(Location.status == status)
    locs = list(
        db.scalars(select(Location).where(*conditions).order_by(Location.is_primary.desc(), Location.name, Location.id))
    )
    return _location_out(db, locs, ctx.tenant_id)


def _clear_primary(db: Session, tenant_id: uuid.UUID, keep: uuid.UUID | None) -> None:
    stmt = update(Location).where(Location.tenant_id == tenant_id, Location.is_primary.is_(True))
    if keep is not None:
        stmt = stmt.where(Location.id != keep)
    db.execute(stmt.values(is_primary=False))


def create_location(db: Session, ctx: AuthContext, data: LocationCreate) -> LocationOut:
    _ensure_unique(db, Location, ctx.tenant_id, "location", code=data.code)
    if data.is_primary:
        _clear_primary(db, ctx.tenant_id, None)
    loc = Location(tenant_id=ctx.tenant_id, **data.model_dump())
    db.add(loc)
    _flush_unique(db, "location")
    audit_service.record(
        db,
        ctx=ctx,
        action="location.created",
        resource_type="location",
        resource_id=loc.id,
        metadata=_audit_changes({}, data.model_dump()),
    )
    db.commit()
    return _location_out(db, [loc], ctx.tenant_id)[0]


def update_location(db: Session, ctx: AuthContext, location_id: uuid.UUID, data: LocationUpdate) -> LocationOut:
    loc = _get_location(db, ctx.tenant_id, location_id, lock=True)
    values = data.model_dump(exclude_unset=True)
    _ensure_unique(db, Location, ctx.tenant_id, "location", exclude=loc.id, code=values.get("code"))
    deactivating = values.get("status") == "inactive" and loc.status == "active"
    if deactivating:
        if loc.is_primary and values.get("is_primary") is not False:
            raise ConflictError("Choose another primary location before deactivating this one")
        employees = db.scalar(
            select(func.count()).where(
                Employee.tenant_id == ctx.tenant_id, Employee.location_id == loc.id, Employee.archived_at.is_(None)
            )
        )
        if employees:
            raise ConflictError(
                f"{employees} employee(s) work at this location. Move them before deactivating it.",
                code="location_in_use",
                details={"employees": employees},
            )
    if values.get("is_primary") and not loc.is_primary:
        if (values.get("status") or loc.status) != "active":
            raise ConflictError("An inactive location cannot be the primary location")
        _clear_primary(db, ctx.tenant_id, loc.id)
    before = {k: getattr(loc, k) for k in values}
    for k, v in values.items():
        setattr(loc, k, v)
    _flush_unique(db, "location")
    changes = _audit_changes(before, values)
    if changes:
        action = "location.updated"
        if "status" in changes:
            action = "location.deactivated" if values["status"] == "inactive" else "location.reactivated"
        audit_service.record(db, ctx=ctx, action=action, resource_type="location", resource_id=loc.id, metadata=changes)
    db.commit()
    db.refresh(loc)
    return _location_out(db, [loc], ctx.tenant_id)[0]


# --- Teams ------------------------------------------------------------------------------


def _get_team(db: Session, tenant_id: uuid.UUID, team_id: uuid.UUID, *, lock: bool = False) -> Team:
    stmt = select(Team).where(Team.id == team_id, Team.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    team = db.scalar(stmt)
    if team is None:
        raise NotFoundError("Team not found")
    return team


def _team_out(db: Session, teams: list[Team], tenant_id: uuid.UUID) -> list[TeamOut]:
    ids = [t.id for t in teams]
    members: dict[uuid.UUID, int] = dict(
        db.execute(
            select(TeamMembership.team_id, func.count())
            .where(TeamMembership.team_id.in_(ids), TeamMembership.ended_at.is_(None))
            .group_by(TeamMembership.team_id)
        )
        .tuples()
        .all()
    )
    dept_ids = {t.department_id for t in teams if t.department_id}
    depts = {
        d.id: d.name
        for d in db.scalars(select(Department).where(Department.tenant_id == tenant_id, Department.id.in_(dept_ids)))
    }
    lead_ids = {t.lead_employee_id for t in teams if t.lead_employee_id}
    leads = {
        e.id: e for e in db.scalars(select(Employee).where(Employee.tenant_id == tenant_id, Employee.id.in_(lead_ids)))
    }
    return [
        TeamOut(
            id=t.id,
            name=t.name,
            description=t.description,
            department=NamedRef(id=t.department_id, name=depts[t.department_id]) if t.department_id in depts else None,
            lead=_ref(leads.get(t.lead_employee_id)) if t.lead_employee_id else None,
            status=t.status,
            member_count=members.get(t.id, 0),
            created_at=t.created_at,
            updated_at=t.updated_at,
        )
        for t in teams
    ]


def list_teams(
    db: Session, ctx: AuthContext, *, department_id: uuid.UUID | None = None, status: str | None = None
) -> list[TeamOut]:
    conditions = [Team.tenant_id == ctx.tenant_id]
    if department_id:
        conditions.append(Team.department_id == department_id)
    if status:
        conditions.append(Team.status == status)
    teams = list(db.scalars(select(Team).where(*conditions).order_by(Team.name, Team.id)))
    return _team_out(db, teams, ctx.tenant_id)


def get_team(db: Session, ctx: AuthContext, team_id: uuid.UUID) -> TeamOut:
    return _team_out(db, [_get_team(db, ctx.tenant_id, team_id)], ctx.tenant_id)[0]


def _check_team_refs(db: Session, tenant_id: uuid.UUID, values: dict[str, Any], current: Team | None) -> None:
    dept_id = values.get("department_id")
    if dept_id and (current is None or dept_id != current.department_id):
        dept = db.scalar(select(Department).where(Department.id == dept_id, Department.tenant_id == tenant_id))
        if dept is None or dept.status != "active":
            raise ValidationFailedError(
                "Invalid team", details=[{"field": "department_id", "message": "Active department not found"}]
            )
    lead_id = values.get("lead_employee_id")
    if lead_id and (current is None or lead_id != current.lead_employee_id):
        _live_employee(db, tenant_id, lead_id, "lead_employee_id")


def create_team(db: Session, ctx: AuthContext, data: TeamCreate) -> TeamOut:
    values = data.model_dump()
    _check_team_refs(db, ctx.tenant_id, values, None)
    _ensure_unique(db, Team, ctx.tenant_id, "team", name=data.name)
    team = Team(tenant_id=ctx.tenant_id, **values)
    db.add(team)
    _flush_unique(db, "team")
    if team.lead_employee_id:
        # The lead is a member of their team.
        db.add(
            TeamMembership(
                tenant_id=ctx.tenant_id, team_id=team.id, employee_id=team.lead_employee_id, created_by=ctx.user_id
            )
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="team.created",
        resource_type="team",
        resource_id=team.id,
        metadata=_audit_changes({}, values),
    )
    db.commit()
    return get_team(db, ctx, team.id)


def update_team(db: Session, ctx: AuthContext, team_id: uuid.UUID, data: TeamUpdate) -> TeamOut:
    team = _get_team(db, ctx.tenant_id, team_id, lock=True)
    values = data.model_dump(exclude_unset=True)
    _check_team_refs(db, ctx.tenant_id, values, team)
    _ensure_unique(db, Team, ctx.tenant_id, "team", exclude=team.id, name=values.get("name"))
    before = {k: getattr(team, k) for k in values}
    for k, v in values.items():
        setattr(team, k, v)
    _flush_unique(db, "team")
    if values.get("lead_employee_id") and values["lead_employee_id"] != before.get("lead_employee_id"):
        _add_members(db, ctx, team, [values["lead_employee_id"]])
    changes = _audit_changes(before, values)
    if changes:
        action = "team.updated"
        if "status" in changes:
            action = "team.deactivated" if values["status"] == "inactive" else "team.reactivated"
        audit_service.record(db, ctx=ctx, action=action, resource_type="team", resource_id=team.id, metadata=changes)
    db.commit()
    return get_team(db, ctx, team.id)


def _add_members(db: Session, ctx: AuthContext, team: Team, employee_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    wanted = set(employee_ids)
    found = set(
        db.scalars(
            select(Employee.id).where(
                Employee.tenant_id == ctx.tenant_id, Employee.id.in_(wanted), Employee.archived_at.is_(None)
            )
        )
    )
    if missing := wanted - found:
        raise ValidationFailedError(
            "Some employees were not found",
            details=[{"field": "employee_ids", "message": str(m)} for m in sorted(missing, key=str)],
        )
    existing = set(
        db.scalars(
            select(TeamMembership.employee_id).where(
                TeamMembership.team_id == team.id,
                TeamMembership.ended_at.is_(None),
                TeamMembership.employee_id.in_(wanted),
            )
        )
    )
    added = sorted(wanted - existing, key=str)
    for emp_id in added:
        db.add(TeamMembership(tenant_id=ctx.tenant_id, team_id=team.id, employee_id=emp_id, created_by=ctx.user_id))
    return added


def add_members(db: Session, ctx: AuthContext, team_id: uuid.UUID, data: TeamMembersAdd) -> TeamOut:
    team = _get_team(db, ctx.tenant_id, team_id, lock=True)
    if team.status != "active":
        raise ConflictError("Members cannot be added to an inactive team")
    added = _add_members(db, ctx, team, data.employee_ids)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:  # a concurrent request added the same member
        raise ConflictError("Some employees were added by someone else; reload and try again") from None
    if added:
        audit_service.record(
            db,
            ctx=ctx,
            action="team.members_added",
            resource_type="team",
            resource_id=team.id,
            metadata={"employee_ids": [str(e) for e in added]},
        )
    db.commit()
    return get_team(db, ctx, team.id)


def remove_member(db: Session, ctx: AuthContext, team_id: uuid.UUID, employee_id: uuid.UUID) -> None:
    team = _get_team(db, ctx.tenant_id, team_id, lock=True)
    membership = db.scalar(
        select(TeamMembership).where(
            TeamMembership.team_id == team.id,
            TeamMembership.employee_id == employee_id,
            TeamMembership.ended_at.is_(None),
        )
    )
    if membership is None:
        raise NotFoundError("This employee is not a member of the team")
    membership.ended_at = datetime.now(UTC)
    if team.lead_employee_id == employee_id:
        team.lead_employee_id = None
    audit_service.record(
        db,
        ctx=ctx,
        action="team.member_removed",
        resource_type="team",
        resource_id=team.id,
        metadata={"employee_id": str(employee_id)},
    )
    db.commit()


def list_members(db: Session, ctx: AuthContext, team_id: uuid.UUID) -> list[TeamMemberOut]:
    team = _get_team(db, ctx.tenant_id, team_id)
    rows = db.execute(
        select(TeamMembership, Employee, Designation.title)
        .join(Employee, Employee.id == TeamMembership.employee_id)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .where(TeamMembership.team_id == team.id, TeamMembership.ended_at.is_(None))
        .order_by(Employee.last_name, Employee.first_name)
    ).all()
    return [TeamMemberOut(employee=_ref(emp), designation=title, joined_at=m.joined_at) for m, emp, title in rows]


# --- Designations -----------------------------------------------------------------------


def list_designations(db: Session, ctx: AuthContext) -> list[Designation]:
    return list(
        db.scalars(
            select(Designation)
            .where(Designation.tenant_id == ctx.tenant_id)
            .order_by(Designation.level, Designation.title)
        )
    )


def create_designation(db: Session, ctx: AuthContext, data: DesignationIn) -> Designation:
    _ensure_unique(db, Designation, ctx.tenant_id, "designation", title=data.title)
    item = Designation(tenant_id=ctx.tenant_id, **data.model_dump())
    db.add(item)
    _flush_unique(db, "designation")
    audit_service.record(
        db,
        ctx=ctx,
        action="designation.created",
        resource_type="designation",
        resource_id=item.id,
        metadata=_audit_changes({}, data.model_dump()),
    )
    db.commit()
    return item


def update_designation(
    db: Session, ctx: AuthContext, designation_id: uuid.UUID, data: DesignationUpdate
) -> Designation:
    item = db.scalar(
        select(Designation)
        .where(Designation.id == designation_id, Designation.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if item is None:
        raise NotFoundError("Designation not found")
    values = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
    _ensure_unique(db, Designation, ctx.tenant_id, "designation", exclude=item.id, title=values.get("title"))
    before = {k: getattr(item, k) for k in values}
    for k, v in values.items():
        setattr(item, k, v)
    _flush_unique(db, "designation")
    if changes := _audit_changes(before, values):
        audit_service.record(
            db,
            ctx=ctx,
            action="designation.updated",
            resource_type="designation",
            resource_id=item.id,
            metadata=changes,
        )
    db.commit()
    return item


# --- Reporting lines --------------------------------------------------------------------


def org_chart(db: Session, ctx: AuthContext, *, manager_id: uuid.UUID | None) -> list[OrgChartNode]:
    """One level of the reporting tree: the direct reports of ``manager_id``, or the
    employees with no manager. Loaded level by level, so large companies stay fast."""
    if manager_id is not None:
        _live_employee(db, ctx.tenant_id, manager_id, "manager_id")
    report = aliased(Employee)
    report_count = (
        select(func.count())
        .where(report.manager_id == Employee.id, report.archived_at.is_(None), report.tenant_id == ctx.tenant_id)
        .correlate(Employee)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Employee, Designation.title, Department.name, report_count)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(
            Employee.tenant_id == ctx.tenant_id,
            Employee.archived_at.is_(None),
            Employee.manager_id == manager_id if manager_id else Employee.manager_id.is_(None),
        )
        .order_by(Employee.last_name, Employee.first_name)
        .limit(500)
    ).all()
    return [
        OrgChartNode(employee=_ref(emp), designation=title, department=dept, direct_report_count=count)
        for emp, title, dept, count in rows
    ]


def assignment_history(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> list[AssignmentOut]:
    if db.scalar(select(Employee.id).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id)) is None:
        raise NotFoundError("Employee not found")
    manager = aliased(Employee)
    rows = db.execute(
        select(EmployeeOrgAssignment, Department, Location, manager)
        .outerjoin(Department, Department.id == EmployeeOrgAssignment.department_id)
        .outerjoin(Location, Location.id == EmployeeOrgAssignment.location_id)
        .outerjoin(manager, manager.id == EmployeeOrgAssignment.manager_employee_id)
        .where(EmployeeOrgAssignment.tenant_id == ctx.tenant_id, EmployeeOrgAssignment.employee_id == employee_id)
        .order_by(EmployeeOrgAssignment.effective_from.desc(), EmployeeOrgAssignment.created_at.desc())
    ).all()
    return [
        AssignmentOut(
            department=NamedRef(id=d.id, name=d.name) if d else None,
            location=NamedRef(id=loc.id, name=loc.name) if loc else None,
            manager=_ref(m),
            effective_from=a.effective_from,
            effective_to=a.effective_to,
        )
        for a, d, loc, m in rows
    ]
