"""Headcount planning (Growth plan: ``growth.headcount_planning``): planning dashboard,
scenarios with planned positions and expected departures, approval and comparison. Planning
never creates employees or job openings."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import HEADCOUNT
from app.core.permissions import Perm
from app.schemas.headcount import (
    CompareRow,
    DecisionIn,
    DeparturesIn,
    FillIn,
    PositionWrite,
    ScenarioDetail,
    ScenarioOut,
    ScenarioWrite,
    SubmitIn,
    SummaryOut,
)
from app.services import headcount_service as svc

router = APIRouter(
    prefix="/headcount",
    tags=["headcount"],
    dependencies=[Depends(require_feature(HEADCOUNT)), Depends(require(Perm.HEADCOUNT_READ))],
)
write = [Depends(require_feature(HEADCOUNT, write=True))]


@router.get("/summary", response_model=SummaryOut)
def summary(db: DB, ctx: Auth, scenario_id: uuid.UUID | None = None):
    """Dashboard metrics for a scenario (default: the approved plan covering today)."""
    return svc.summary(db, ctx, scenario_id)


@router.get("/compare", response_model=list[CompareRow])
def compare(db: DB, ctx: Auth, ids: Annotated[list[uuid.UUID], Query(max_length=4)]):
    return svc.compare(db, ctx, ids)


@router.get("/scenarios", response_model=list[ScenarioOut])
def list_scenarios(
    db: DB,
    ctx: Auth,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(draft|submitted|approved|rejected|archived)$")
    ] = None,
):
    return svc.list_scenarios(db, ctx, status=status_)


@router.post("/scenarios", response_model=ScenarioDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_scenario(body: ScenarioWrite, db: DB, ctx: Auth):
    return svc.create_scenario(db, ctx, body)


@router.get("/scenarios/{scenario_id}", response_model=ScenarioDetail)
def get_scenario(scenario_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_scenario(db, ctx, scenario_id)


@router.put("/scenarios/{scenario_id}", response_model=ScenarioDetail, dependencies=write)
def update_scenario(scenario_id: uuid.UUID, body: ScenarioWrite, db: DB, ctx: Auth):
    return svc.update_scenario(db, ctx, scenario_id, body)


@router.post("/scenarios/{scenario_id}/positions", response_model=ScenarioDetail, status_code=201, dependencies=write)
def add_position(scenario_id: uuid.UUID, body: PositionWrite, db: DB, ctx: Auth):
    return svc.add_position(db, ctx, scenario_id, body)


@router.put("/scenarios/{scenario_id}/positions/{position_id}", response_model=ScenarioDetail, dependencies=write)
def update_position(scenario_id: uuid.UUID, position_id: uuid.UUID, body: PositionWrite, db: DB, ctx: Auth):
    return svc.update_position(db, ctx, scenario_id, position_id, body)


@router.delete("/scenarios/{scenario_id}/positions/{position_id}", response_model=ScenarioDetail, dependencies=write)
def delete_position(scenario_id: uuid.UUID, position_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.delete_position(db, ctx, scenario_id, position_id)


@router.put("/scenarios/{scenario_id}/departures", response_model=ScenarioDetail, dependencies=write)
def set_departures(scenario_id: uuid.UUID, body: DeparturesIn, db: DB, ctx: Auth):
    return svc.set_departures(db, ctx, scenario_id, body)


@router.post("/scenarios/{scenario_id}/submit", response_model=ScenarioDetail, dependencies=write)
def submit(scenario_id: uuid.UUID, body: SubmitIn, db: DB, ctx: Auth):
    return svc.submit(db, ctx, scenario_id, body)


@router.post("/scenarios/{scenario_id}/decision", response_model=ScenarioDetail, dependencies=write)
def decide(scenario_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return svc.decide(db, ctx, scenario_id, body)


@router.post("/scenarios/{scenario_id}/archive", response_model=ScenarioDetail, dependencies=write)
def archive(scenario_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.archive(db, ctx, scenario_id)


@router.post("/scenarios/{scenario_id}/clone", response_model=ScenarioDetail, status_code=201, dependencies=write)
def clone(scenario_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.clone(db, ctx, scenario_id)


@router.post(
    "/scenarios/{scenario_id}/positions/{position_id}/fills", response_model=ScenarioDetail, dependencies=write
)
def add_fill(scenario_id: uuid.UUID, position_id: uuid.UUID, body: FillIn, db: DB, ctx: Auth):
    return svc.add_fill(db, ctx, scenario_id, position_id, body)


@router.delete(
    "/scenarios/{scenario_id}/positions/{position_id}/fills/{employee_id}",
    response_model=ScenarioDetail,
    dependencies=write,
)
def remove_fill(scenario_id: uuid.UUID, position_id: uuid.UUID, employee_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.remove_fill(db, ctx, scenario_id, position_id, employee_id)
