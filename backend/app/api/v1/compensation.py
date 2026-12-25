"""Compensation revision cycles (Phase 18): ``/compensation``.

Cycles and proposals need ``compensation:manage`` (read also with ``compensation:approve``);
decisions need ``compensation:approve`` and a different person from the proposer and the employee.
Employees read only their own issued letters. Gated by the payroll feature.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import PAYROLL
from app.core.http import file_response
from app.services import compensation_service as svc

router = APIRouter(prefix="/compensation", tags=["compensation"], dependencies=[Depends(require_feature(PAYROLL))])
write = [Depends(require_feature(PAYROLL, write=True))]
EmploymentTypes = list[Literal["full_time", "part_time", "contract", "intern"]]


class CycleWrite(BaseModel):
    name: str = Field(min_length=3, max_length=150)
    effective_date: date
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    designation_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    employment_types: EmploymentTypes = Field(default_factory=list)
    min_service_months: int | None = Field(default=None, ge=0, le=600)
    budget_percent: Decimal | None = Field(default=None, ge=0, le=100, max_digits=6, decimal_places=2)
    note: str | None = Field(default=None, max_length=1000)


class CycleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=150)
    effective_date: date | None = None
    department_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    designation_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    employment_types: EmploymentTypes | None = None
    min_service_months: int | None = Field(default=None, ge=0, le=600)
    budget_percent: Decimal | None = Field(default=None, ge=0, le=100, max_digits=6, decimal_places=2)
    note: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class Transition(BaseModel):
    to: Literal["open", "closed", "cancelled"]


class ProposalWrite(BaseModel):
    employee_id: uuid.UUID
    change_type: Literal["percent", "fixed"]
    change_value: Decimal = Field(max_digits=14, decimal_places=2)
    justification: str | None = Field(default=None, max_length=1000)


class ProposalUpdate(BaseModel):
    change_type: Literal["percent", "fixed"] | None = None
    change_value: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    justification: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class Decision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


Page = Annotated[int, Query(ge=1)]


@router.get("/cycles")
def list_cycles(
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", pattern="^(draft|open|closed|applied|cancelled)$")] = None,
    page: Page = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return svc.list_cycles(db, ctx, status=status_, page=page, page_size=page_size)


@router.post("/cycles", status_code=status.HTTP_201_CREATED, dependencies=write)
def create_cycle(body: CycleWrite, db: DB, ctx: Auth):
    return svc.create_cycle(db, ctx, body.model_dump())


@router.get("/cycles/{cycle_id}")
def get_cycle(cycle_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_cycle(db, ctx, cycle_id)


@router.patch("/cycles/{cycle_id}", dependencies=write)
def update_cycle(cycle_id: uuid.UUID, body: CycleUpdate, db: DB, ctx: Auth):
    return svc.update_cycle(db, ctx, cycle_id, body.model_dump(exclude_unset=True))


@router.post("/cycles/{cycle_id}/transition", dependencies=write)
def transition(cycle_id: uuid.UUID, body: Transition, db: DB, ctx: Auth):
    return svc.transition_cycle(db, ctx, cycle_id, body.to)


@router.post("/cycles/{cycle_id}/apply", dependencies=write)
def apply_cycle(cycle_id: uuid.UUID, db: DB, ctx: Auth):
    """Turn every approved proposal into a new effective-dated salary configuration."""
    return svc.apply_cycle(db, ctx, cycle_id)


@router.get("/cycles/{cycle_id}/eligible")
def eligible(
    cycle_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Page = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return svc.eligible(db, ctx, cycle_id, q=q, page=page, page_size=page_size)


@router.get("/cycles/{cycle_id}/budget")
def budget(cycle_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.budget(db, ctx, cycle_id)


@router.get("/cycles/{cycle_id}/events")
def events(cycle_id: uuid.UUID, db: DB, ctx: Auth, page: Page = 1, page_size: Annotated[int, Query(ge=1, le=200)] = 50):
    return svc.events(db, ctx, cycle_id, page, page_size)


@router.get("/cycles/{cycle_id}/proposals")
def list_proposals(
    cycle_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(draft|submitted|approved|rejected|applied|withdrawn)$")
    ] = None,
    page: Page = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return svc.list_proposals(db, ctx, cycle_id, status=status_, page=page, page_size=page_size)


@router.post("/cycles/{cycle_id}/proposals", status_code=status.HTTP_201_CREATED, dependencies=write)
def create_proposal(cycle_id: uuid.UUID, body: ProposalWrite, db: DB, ctx: Auth):
    return svc.create_proposal(db, ctx, cycle_id, body.model_dump())


@router.patch("/proposals/{proposal_id}", dependencies=write)
def update_proposal(proposal_id: uuid.UUID, body: ProposalUpdate, db: DB, ctx: Auth):
    return svc.update_proposal(db, ctx, proposal_id, body.model_dump(exclude_unset=True))


@router.post("/proposals/{proposal_id}/submit", dependencies=write)
def submit_proposal(proposal_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.submit_proposal(db, ctx, proposal_id)


@router.post("/proposals/{proposal_id}/withdraw", dependencies=write)
def withdraw_proposal(proposal_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.withdraw_proposal(db, ctx, proposal_id)


@router.post("/proposals/{proposal_id}/decision", dependencies=write)
def decide_proposal(proposal_id: uuid.UUID, body: Decision, db: DB, ctx: Auth):
    return svc.decide_proposal(db, ctx, proposal_id, body.approve, body.comment)


@router.get("/my-letters")
def my_letters(db: DB, ctx: Auth):
    return svc.my_letters(db, ctx)


@router.get("/proposals/{proposal_id}/letter")
def letter(proposal_id: uuid.UUID, db: DB, ctx: Auth):
    data, name = svc.letter_pdf(db, ctx, proposal_id)
    return file_response(data, "application/pdf", name)
