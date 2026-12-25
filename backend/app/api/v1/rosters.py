"""Roster planning, availability and shift rotation (Phase 19): ``/rosters``. Gated by the shift
management feature; permissions are checked in ``roster_service``."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field, model_validator

from app.api.deps import DB, Auth, require_feature
from app.billing.features import SHIFTS
from app.services import roster_service as svc

router = APIRouter(prefix="/rosters", tags=["rosters"], dependencies=[Depends(require_feature(SHIFTS))])
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]


class RulesIn(BaseModel):
    min_rest_hours: int = Field(ge=0, le=24)
    max_weekly_hours: int = Field(ge=1, le=168)
    max_consecutive_days: int = Field(ge=1, le=31)


class RosterIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    department_id: uuid.UUID | None = None
    period_start: date
    period_end: date
    note: str | None = Field(default=None, max_length=1000)


class RosterPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    note: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class EntryIn(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    kind: Literal["shift", "off"]
    shift_template_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _shift(self) -> "EntryIn":
        if self.kind == "shift" and self.shift_template_id is None:
            raise ValueError("A shift entry needs shift_template_id")
        return self


class EntryKey(BaseModel):
    employee_id: uuid.UUID
    work_date: date


class EntriesIn(BaseModel):
    items: list[EntryIn] = Field(default_factory=list, max_length=5000)
    remove: list[EntryKey] = Field(default_factory=list, max_length=5000)


class CommentIn(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class DecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class OverrideIn(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    kind: Literal["shift", "off"]
    shift_template_id: uuid.UUID | None = None
    reason: str = Field(min_length=5, max_length=1000)


class ApplyRotationIn(BaseModel):
    group_id: uuid.UUID
    overwrite: bool = False


class AvailabilityIn(BaseModel):
    employee_id: uuid.UUID | None = None
    start_date: date
    end_date: date
    kind: Literal["unavailable", "preferred_off", "preferred_shift"]
    shift_template_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=300)


class PatternIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    unit: Literal["day", "week", "month"]
    steps: list[uuid.UUID | None] = Field(min_length=1, max_length=62)
    rest_days: list[int] = Field(default_factory=list, max_length=7)
    status: Literal["active", "inactive"] | None = None


class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    pattern_id: uuid.UUID
    anchor_date: date
    department_id: uuid.UUID | None = None
    status: Literal["active", "inactive"] | None = None


class MemberIn(BaseModel):
    employee_id: uuid.UUID
    step_offset: int = Field(default=0, ge=0, le=61)


class MembersIn(BaseModel):
    members: list[MemberIn] = Field(max_length=1000)


# --- Rules --------------------------------------------------------------------------------------


@router.get("/rules")
def get_rules(db: DB, ctx: Auth):
    return svc.get_rules(db, ctx)


@router.put("/rules")
def save_rules(body: RulesIn, db: DB, ctx: Auth):
    return svc.save_rules(db, ctx, body.model_dump())


# --- Published schedules and availability (before /{roster_id}) ---------------------------------


@router.get("/me")
def my_schedule(start: date, end: date, db: DB, ctx: Auth):
    return svc.my_schedule(db, ctx, start, end)


@router.get("/team")
def team_schedule(start: date, end: date, db: DB, ctx: Auth, page: PageNo = 1, page_size: PageSize = 50):
    return svc.team_schedule(db, ctx, start, end, page, page_size)


@router.get("/availability")
def list_availability(
    db: DB, ctx: Auth, employee_id: uuid.UUID | None = None, start: date | None = None, end: date | None = None
):
    return svc.list_availability(db, ctx, employee_id, start, end)


@router.post("/availability", status_code=status.HTTP_201_CREATED)
def add_availability(body: AvailabilityIn, db: DB, ctx: Auth):
    return svc.add_availability(db, ctx, body.model_dump())


@router.post("/availability/{availability_id}/withdraw")
def withdraw_availability(availability_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.withdraw_availability(db, ctx, availability_id)


# --- Rotation -----------------------------------------------------------------------------------


def _pattern(body: PatternIn) -> dict:
    data = body.model_dump()
    data["steps"] = [str(s) if s else None for s in body.steps]
    return data


@router.get("/rotation/patterns")
def list_patterns(db: DB, ctx: Auth):
    return svc.list_patterns(db, ctx)


@router.post("/rotation/patterns/validate")
def validate_pattern(body: PatternIn, db: DB, ctx: Auth):
    return svc.validate_pattern(db, ctx, _pattern(body))


@router.post("/rotation/patterns", status_code=status.HTTP_201_CREATED)
def create_pattern(body: PatternIn, db: DB, ctx: Auth):
    return svc.save_pattern(db, ctx, None, _pattern(body))


@router.put("/rotation/patterns/{pattern_id}")
def update_pattern(pattern_id: uuid.UUID, body: PatternIn, db: DB, ctx: Auth):
    return svc.save_pattern(db, ctx, pattern_id, _pattern(body))


@router.get("/rotation/groups")
def list_groups(db: DB, ctx: Auth):
    return svc.list_groups(db, ctx)


@router.post("/rotation/groups", status_code=status.HTTP_201_CREATED)
def create_group(body: GroupIn, db: DB, ctx: Auth):
    return svc.save_group(db, ctx, None, body.model_dump())


@router.put("/rotation/groups/{group_id}")
def update_group(group_id: uuid.UUID, body: GroupIn, db: DB, ctx: Auth):
    return svc.save_group(db, ctx, group_id, body.model_dump())


@router.put("/rotation/groups/{group_id}/members")
def set_members(group_id: uuid.UUID, body: MembersIn, db: DB, ctx: Auth):
    return svc.set_members(db, ctx, group_id, [m.model_dump() for m in body.members])


# --- Rosters ------------------------------------------------------------------------------------


@router.get("")
def list_rosters(
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", max_length=10)] = None,
    department_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return svc.list_rosters(
        db, ctx, status=status_, department_id=department_id, start=start, end=end, page=page, page_size=page_size
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_roster(body: RosterIn, db: DB, ctx: Auth):
    return svc.create_roster(db, ctx, body.model_dump())


@router.get("/{roster_id}")
def get_roster(roster_id: uuid.UUID, db: DB, ctx: Auth, page: PageNo = 1, page_size: PageSize = 100):
    return svc.get_roster(db, ctx, roster_id, page=page, page_size=page_size)


@router.patch("/{roster_id}")
def update_roster(roster_id: uuid.UUID, body: RosterPatch, db: DB, ctx: Auth):
    return svc.update_roster(db, ctx, roster_id, body.model_dump(exclude_unset=True))


@router.put("/{roster_id}/entries")
def set_entries(roster_id: uuid.UUID, body: EntriesIn, db: DB, ctx: Auth):
    return svc.set_entries(
        db, ctx, roster_id, [i.model_dump() for i in body.items], [k.model_dump() for k in body.remove]
    )


@router.post("/{roster_id}/apply-rotation")
def apply_rotation(roster_id: uuid.UUID, body: ApplyRotationIn, db: DB, ctx: Auth):
    return svc.apply_rotation(db, ctx, roster_id, body.group_id, body.overwrite)


@router.get("/{roster_id}/conflicts")
def conflicts(roster_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.conflicts(db, ctx, roster_id)


@router.post("/{roster_id}/submit")
def submit(roster_id: uuid.UUID, body: CommentIn, db: DB, ctx: Auth):
    return svc.submit(db, ctx, roster_id, body.comment)


@router.post("/{roster_id}/decide")
def decide(roster_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return svc.decide(db, ctx, roster_id, body.approve, body.comment)


@router.post("/{roster_id}/revise")
def revise(roster_id: uuid.UUID, body: ReasonIn, db: DB, ctx: Auth):
    return svc.revise(db, ctx, roster_id, body.reason)


@router.post("/{roster_id}/cancel")
def cancel(roster_id: uuid.UUID, body: ReasonIn, db: DB, ctx: Auth):
    return svc.cancel(db, ctx, roster_id, body.reason)


@router.post("/{roster_id}/override")
def override(roster_id: uuid.UUID, body: OverrideIn, db: DB, ctx: Auth):
    return svc.override(db, ctx, roster_id, body.model_dump())


@router.get("/{roster_id}/history")
def history(roster_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.history(db, ctx, roster_id)
