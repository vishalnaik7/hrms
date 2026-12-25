"""Asset tracking (Strength plan: ``strength.asset_tracking``)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require_any, require_feature
from app.api.v1.attendance import csv_response
from app.billing.features import ASSETS
from app.core.errors import ConflictError
from app.core.permissions import Perm
from app.schemas.assets import (
    AssetCategoryOut,
    AssetCategoryWrite,
    AssetDetail,
    AssetEventOut,
    AssetOut,
    AssetStatus,
    AssetSummary,
    AssetTasksResult,
    AssetUpdate,
    AssetWrite,
    AssignIn,
    MyAssetOut,
    ReturnIn,
    StatusChange,
    TransferIn,
)
from app.schemas.common import Page
from app.services import asset_service as svc

router = APIRouter(
    prefix="/assets",
    tags=["assets"],
    dependencies=[
        Depends(require_feature(ASSETS)),
        Depends(require_any(Perm.ASSETS_READ_SELF, Perm.ASSETS_READ, Perm.ASSETS_MANAGE)),
    ],
)
write = [Depends(require_feature(ASSETS, write=True))]


@router.get("", response_model=Page[AssetOut])
def list_assets(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: AssetStatus | None = None,
    category_id: uuid.UUID | None = None,
    employee_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    overdue: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_assets(
        db,
        ctx,
        q=q,
        status=status,
        category_id=category_id,
        employee_id=employee_id,
        location_id=location_id,
        overdue_only=overdue,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=AssetDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_asset(body: AssetWrite, db: DB, ctx: Auth):
    return svc.create_asset(db, ctx, body)


@router.get("/categories", response_model=list[AssetCategoryOut])
def list_categories(db: DB, ctx: Auth):
    return svc.list_categories(db, ctx)


@router.post("/categories", response_model=AssetCategoryOut, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_category(body: AssetCategoryWrite, db: DB, ctx: Auth):
    return svc.create_category(db, ctx, body)


@router.put("/categories/{category_id}", response_model=AssetCategoryOut, dependencies=write)
def update_category(category_id: uuid.UUID, body: AssetCategoryWrite, db: DB, ctx: Auth):
    return svc.update_category(db, ctx, category_id, body)


@router.get("/summary", response_model=AssetSummary)
def summary(db: DB, ctx: Auth):
    return svc.summary(db, ctx)


@router.get("/export.csv")
def export(db: DB, ctx: Auth):
    return csv_response("assets.csv", svc.export_rows(db, ctx))


@router.get("/mine", response_model=list[MyAssetOut])
def mine(db: DB, ctx: Auth, include_returned: bool = False):
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee record", code="no_employee_record")
    return svc.employee_assets(db, ctx, ctx.employee_id, include_returned=include_returned)


@router.get("/employees/{employee_id}", response_model=list[MyAssetOut])
def employee_assets(employee_id: uuid.UUID, db: DB, ctx: Auth, include_returned: bool = True):
    return svc.employee_assets(db, ctx, employee_id, include_returned=include_returned)


@router.post("/offboarding/{record_id}/tasks", response_model=AssetTasksResult, dependencies=write)
def offboarding_tasks(record_id: uuid.UUID, db: DB, ctx: Auth):
    """Add a "return asset" task to the offboarding checklist for each asset the leaver holds."""
    return svc.add_offboarding_tasks(db, ctx, record_id)


@router.get("/{asset_id}", response_model=AssetDetail)
def get_asset(asset_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_asset(db, ctx, asset_id)


@router.put("/{asset_id}", response_model=AssetDetail, dependencies=write)
def update_asset(asset_id: uuid.UUID, body: AssetUpdate, db: DB, ctx: Auth):
    return svc.update_asset(db, ctx, asset_id, body)


@router.get("/{asset_id}/history", response_model=list[AssetEventOut])
def history(asset_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.history(db, ctx, asset_id)


@router.post("/{asset_id}/assign", response_model=AssetDetail, dependencies=write)
def assign(asset_id: uuid.UUID, body: AssignIn, db: DB, ctx: Auth):
    return svc.assign(db, ctx, asset_id, body)


@router.post("/{asset_id}/return", response_model=AssetDetail, dependencies=write)
def return_asset(asset_id: uuid.UUID, body: ReturnIn, db: DB, ctx: Auth):
    return svc.return_asset(db, ctx, asset_id, body)


@router.post("/{asset_id}/transfer", response_model=AssetDetail, dependencies=write)
def transfer(asset_id: uuid.UUID, body: TransferIn, db: DB, ctx: Auth):
    return svc.transfer(db, ctx, asset_id, body)


@router.post("/{asset_id}/status", response_model=AssetDetail, dependencies=write)
def change_status(asset_id: uuid.UUID, body: StatusChange, db: DB, ctx: Auth):
    return svc.change_status(db, ctx, asset_id, body)
