import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DB, AuthContext, require, require_any, require_feature
from app.billing.features import ORG_STRUCTURE
from app.core.permissions import Perm
from app.schemas.org import (
    AssignmentOut,
    DepartmentCreate,
    DepartmentOut,
    DepartmentUpdate,
    DesignationIn,
    DesignationOut,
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
from app.services import org_service

router = APIRouter(prefix="/org", tags=["org structure"], dependencies=[Depends(require_feature(ORG_STRUCTURE))])
WRITE = [Depends(require_feature(ORG_STRUCTURE, write=True))]

Reader = Annotated[AuthContext, Depends(require(Perm.ORG_READ))]
DepartmentManager = Annotated[AuthContext, Depends(require(Perm.ORG_DEPARTMENTS_MANAGE))]
LocationManager = Annotated[AuthContext, Depends(require(Perm.ORG_LOCATIONS_MANAGE))]
TeamManager = Annotated[AuthContext, Depends(require(Perm.ORG_TEAMS_MANAGE))]
DirectoryReader = Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_READ_ALL))]
HistoryReader = Annotated[AuthContext, Depends(require_any(Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_UPDATE))]
StatusFilter = Annotated[str | None, Query(pattern=r"^(active|inactive)$")]


# --- Departments ------------------------------------------------------------------------


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(
    db: DB,
    ctx: Reader,
    parent_id: uuid.UUID | None = None,
    roots: bool = False,
    status: StatusFilter = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
):
    """All departments, or one tree level (``roots=true`` or ``parent_id``) for lazy loading."""
    return org_service.list_departments(db, ctx, parent_id=parent_id, roots=roots, status=status, q=q)


@router.get("/departments/{department_id}", response_model=DepartmentOut)
def get_department(department_id: uuid.UUID, db: DB, ctx: Reader):
    return org_service.get_department(db, ctx, department_id)


@router.post("/departments", response_model=DepartmentOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_department(body: DepartmentCreate, db: DB, ctx: DepartmentManager):
    return org_service.create_department(db, ctx, body)


@router.patch("/departments/{department_id}", response_model=DepartmentOut, dependencies=WRITE)
def update_department(department_id: uuid.UUID, body: DepartmentUpdate, db: DB, ctx: DepartmentManager):
    """Change, move (re-parent), deactivate or reactivate a department."""
    return org_service.update_department(db, ctx, department_id, body)


# --- Locations --------------------------------------------------------------------------


@router.get("/locations", response_model=list[LocationOut])
def list_locations(db: DB, ctx: Reader, status: StatusFilter = None):
    return org_service.list_locations(db, ctx, status=status)


@router.post("/locations", response_model=LocationOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_location(body: LocationCreate, db: DB, ctx: LocationManager):
    return org_service.create_location(db, ctx, body)


@router.patch("/locations/{location_id}", response_model=LocationOut, dependencies=WRITE)
def update_location(location_id: uuid.UUID, body: LocationUpdate, db: DB, ctx: LocationManager):
    return org_service.update_location(db, ctx, location_id, body)


# --- Teams ------------------------------------------------------------------------------


@router.get("/teams", response_model=list[TeamOut])
def list_teams(db: DB, ctx: Reader, department_id: uuid.UUID | None = None, status: StatusFilter = None):
    return org_service.list_teams(db, ctx, department_id=department_id, status=status)


@router.get("/teams/{team_id}", response_model=TeamOut)
def get_team(team_id: uuid.UUID, db: DB, ctx: Reader):
    return org_service.get_team(db, ctx, team_id)


@router.post("/teams", response_model=TeamOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_team(body: TeamCreate, db: DB, ctx: TeamManager):
    return org_service.create_team(db, ctx, body)


@router.patch("/teams/{team_id}", response_model=TeamOut, dependencies=WRITE)
def update_team(team_id: uuid.UUID, body: TeamUpdate, db: DB, ctx: TeamManager):
    return org_service.update_team(db, ctx, team_id, body)


@router.get("/teams/{team_id}/members", response_model=list[TeamMemberOut])
def list_team_members(team_id: uuid.UUID, db: DB, ctx: Reader):
    return org_service.list_members(db, ctx, team_id)


@router.post("/teams/{team_id}/members", response_model=TeamOut, dependencies=WRITE)
def add_team_members(team_id: uuid.UUID, body: TeamMembersAdd, db: DB, ctx: TeamManager):
    return org_service.add_members(db, ctx, team_id, body)


@router.delete("/teams/{team_id}/members/{employee_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=WRITE)
def remove_team_member(team_id: uuid.UUID, employee_id: uuid.UUID, db: DB, ctx: TeamManager) -> Response:
    """End the membership (kept in history)."""
    org_service.remove_member(db, ctx, team_id, employee_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Designations -----------------------------------------------------------------------


@router.get("/designations", response_model=list[DesignationOut])
def list_designations(db: DB, ctx: Reader):
    return org_service.list_designations(db, ctx)


@router.post("/designations", response_model=DesignationOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_designation(body: DesignationIn, db: DB, ctx: DepartmentManager):
    return org_service.create_designation(db, ctx, body)


@router.patch("/designations/{designation_id}", response_model=DesignationOut, dependencies=WRITE)
def update_designation(designation_id: uuid.UUID, body: DesignationUpdate, db: DB, ctx: DepartmentManager):
    return org_service.update_designation(db, ctx, designation_id, body)


# --- Reporting lines --------------------------------------------------------------------


@router.get("/chart", response_model=list[OrgChartNode])
def org_chart(db: DB, ctx: DirectoryReader, manager_id: uuid.UUID | None = None):
    """One level of the reporting tree (top level when ``manager_id`` is omitted)."""
    return org_service.org_chart(db, ctx, manager_id=manager_id)


@router.get("/employees/{employee_id}/assignments", response_model=list[AssignmentOut])
def assignment_history(employee_id: uuid.UUID, db: DB, ctx: HistoryReader):
    """Department, location and manager history of one employee, newest first."""
    return org_service.assignment_history(db, ctx, employee_id)
