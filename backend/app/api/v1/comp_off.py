"""Compensatory off (Phase 19): ``/comp-off``. Gated by leave management; credits are used through
ordinary leave requests on the configured comp-off leave type."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import LEAVE
from app.services import comp_off_service as svc

router = APIRouter(prefix="/comp-off", tags=["comp-off"], dependencies=[Depends(require_feature(LEAVE))])
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]


class SettingsIn(BaseModel):
    enabled: bool
    leave_type_id: uuid.UUID | None = None
    create_leave_type: bool = False
    validity_days: int = Field(ge=1, le=365)
    half_day_minutes: int = Field(ge=30, le=1440)
    full_day_minutes: int = Field(ge=60, le=1440)
    allow_weekly_off: bool = True
    allow_holiday: bool = True
    allow_working_day_extra: bool = False
    working_day_extra_minutes: int = Field(default=240, ge=30, le=1440)
    request_window_days: int = Field(ge=1, le=365)


class RequestIn(BaseModel):
    work_date: date
    days: Decimal = Field(ge=Decimal("0.5"), le=Decimal("1"))
    reason: str = Field(min_length=5, max_length=1000)


class DecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class RevokeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


@router.get("/settings")
def get_settings(db: DB, ctx: Auth):
    return svc.get_settings(db, ctx)


@router.put("/settings")
def save_settings(body: SettingsIn, db: DB, ctx: Auth):
    return svc.save_settings(db, ctx, body.model_dump())


@router.get("/eligible-days")
def eligible_days(db: DB, ctx: Auth):
    return svc.eligible_days(db, ctx)


@router.get("/balance")
def balance(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None):
    return svc.balance(db, ctx, employee_id)


@router.get("/requests")
def list_requests(
    db: DB,
    ctx: Auth,
    scope: Literal["mine", "team"] = "mine",
    status_: Annotated[str | None, Query(alias="status", max_length=10)] = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return svc.list_requests(db, ctx, scope=scope, status=status_, page=page, page_size=page_size)


@router.post("/requests", status_code=status.HTTP_201_CREATED)
def create_request(body: RequestIn, db: DB, ctx: Auth):
    return svc.create_request(db, ctx, body.model_dump())


@router.post("/requests/{request_id}/decide")
def decide(request_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return svc.decide(db, ctx, request_id, body.approve, body.comment)


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.cancel(db, ctx, request_id)


@router.post("/requests/{request_id}/revoke")
def revoke(request_id: uuid.UUID, body: RevokeIn, db: DB, ctx: Auth):
    return svc.revoke(db, ctx, request_id, body.reason)
