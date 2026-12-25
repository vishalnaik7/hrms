"""Advanced reports (Strength plan: ``strength.advanced_reports``): report library, previews,
saved and scheduled reports, queued runs and downloads."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import ADVANCED_REPORTS
from app.core.http import file_response
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.report_library import (
    PreviewIn,
    PreviewOut,
    ReportDefinitionOut,
    ReportRunOut,
    RunIn,
    SavedReportOut,
    SavedReportWrite,
    SavedRunIn,
)
from app.services import report_library_service as svc

router = APIRouter(
    prefix="/reports/library",
    tags=["reports"],
    dependencies=[Depends(require_feature(ADVANCED_REPORTS)), Depends(require(Perm.REPORTS_READ))],
)
write = [Depends(require_feature(ADVANCED_REPORTS, write=True))]


@router.get("/definitions", response_model=list[ReportDefinitionOut])
def definitions(db: DB, ctx: Auth):
    return svc.definitions(db, ctx)


@router.post("/preview", response_model=PreviewOut)
def preview(body: PreviewIn, db: DB, ctx: Auth):
    """The first 50 rows, computed in the request."""
    return svc.preview(db, ctx, body.report_key, body.filters)


@router.get("/saved", response_model=list[SavedReportOut])
def list_saved(db: DB, ctx: Auth):
    return svc.list_saved(db, ctx)


@router.post("/saved", response_model=SavedReportOut, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_saved(body: SavedReportWrite, db: DB, ctx: Auth):
    return svc.save(db, ctx, body)


@router.put("/saved/{saved_id}", response_model=SavedReportOut, dependencies=write)
def update_saved(saved_id: uuid.UUID, body: SavedReportWrite, db: DB, ctx: Auth):
    return svc.save(db, ctx, body, saved_id)


@router.delete("/saved/{saved_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=write)
def delete_saved(saved_id: uuid.UUID, db: DB, ctx: Auth):
    svc.delete_saved(db, ctx, saved_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/saved/{saved_id}/run", response_model=ReportRunOut, status_code=status.HTTP_202_ACCEPTED, dependencies=write
)
def run_saved(saved_id: uuid.UUID, db: DB, ctx: Auth, body: SavedRunIn | None = None):
    return svc.request_run(db, ctx, RunIn(report_key="saved", format=body.format if body else "csv"), saved_id)


@router.post("/runs", response_model=ReportRunOut, status_code=status.HTTP_202_ACCEPTED, dependencies=write)
def request_run(body: RunIn, db: DB, ctx: Auth):
    """Queue a CSV export; the worker generates it and notifies the requester."""
    return svc.request_run(db, ctx, body)


@router.get("/runs", response_model=Page[ReportRunOut])
def list_runs(
    db: DB, ctx: Auth, page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25
):
    return svc.list_runs(db, ctx, page=page, page_size=page_size)


@router.get("/runs/{run_id}", response_model=ReportRunOut)
def get_run(run_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_run(db, ctx, run_id)


@router.get("/runs/{run_id}/download")
def download(run_id: uuid.UUID, db: DB, ctx: Auth):
    data, filename, content_type = svc.download(db, ctx, run_id)
    if content_type == "text/csv":
        content_type = "text/csv; charset=utf-8"
    return file_response(data, content_type, filename)
