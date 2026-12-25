"""Custom report builder (Growth plan: ``growth.custom_report_builder``): field catalog, previews,
saved reports, role sharing and queued CSV exports."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import REPORT_BUILDER
from app.core.http import file_response
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.report_builder import ReportDefinition, ReportOut, ReportWrite, ResultOut, ShareIn, SourceOut
from app.schemas.report_library import ReportRunOut
from app.services import report_builder_service as svc
from app.services import report_library_service

router = APIRouter(
    prefix="/report-builder",
    tags=["reports"],
    dependencies=[Depends(require_feature(REPORT_BUILDER)), Depends(require(Perm.REPORTS_READ))],
)
write = [Depends(require_feature(REPORT_BUILDER, write=True))]


@router.get("/sources", response_model=list[SourceOut])
def sources(db: DB, ctx: Auth):
    """Data sources and fields, marked unavailable where the caller lacks permission or plan."""
    return svc.catalog(db, ctx)


@router.post("/preview", response_model=ResultOut, dependencies=[Depends(require(Perm.REPORTS_BUILD))])
def preview(body: ReportDefinition, db: DB, ctx: Auth):
    """Run an unsaved definition (first rows only, time-limited)."""
    return svc.run_preview(db, ctx, body)


@router.get("/reports", response_model=list[ReportOut])
def list_reports(db: DB, ctx: Auth):
    """The caller's own reports and reports shared with their role."""
    return svc.list_reports(db, ctx)


@router.post("/reports", response_model=ReportOut, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_report(body: ReportWrite, db: DB, ctx: Auth):
    return svc.save(db, ctx, body)


@router.get("/reports/{report_id}", response_model=ReportOut)
def get_report(report_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_report(db, ctx, report_id)


@router.put("/reports/{report_id}", response_model=ReportOut, dependencies=write)
def update_report(report_id: uuid.UUID, body: ReportWrite, db: DB, ctx: Auth):
    return svc.save(db, ctx, body, report_id)


@router.delete("/reports/{report_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=write)
def delete_report(report_id: uuid.UUID, db: DB, ctx: Auth):
    svc.delete(db, ctx, report_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/reports/{report_id}/clone", response_model=ReportOut, status_code=201, dependencies=write)
def clone_report(report_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.clone(db, ctx, report_id)


@router.put("/reports/{report_id}/sharing", response_model=ReportOut, dependencies=write)
def share_report(report_id: uuid.UUID, body: ShareIn, db: DB, ctx: Auth):
    return svc.share(db, ctx, report_id, body)


@router.post("/reports/{report_id}/run", response_model=ResultOut)
def run_report(report_id: uuid.UUID, db: DB, ctx: Auth):
    """Results with the caller's own permissions (first rows only)."""
    return svc.run_saved(db, ctx, report_id)


@router.post(
    "/reports/{report_id}/export", response_model=ReportRunOut, status_code=status.HTTP_202_ACCEPTED, dependencies=write
)
def export_report(report_id: uuid.UUID, db: DB, ctx: Auth, format: Literal["csv", "xlsx", "pdf"] = "csv"):  # noqa: A002
    """Queue a CSV, Excel or PDF export; the worker generates it and notifies the requester."""
    return svc.request_export(db, ctx, report_id, format)


@router.get("/exports", response_model=Page[ReportRunOut])
def list_exports(
    db: DB, ctx: Auth, page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25
):
    """The caller's export history (custom reports only)."""
    return report_library_service.list_runs(db, ctx, page=page, page_size=page_size, custom=True)


@router.get("/exports/{run_id}/download")
def download_export(run_id: uuid.UUID, db: DB, ctx: Auth):
    data, name, content_type = report_library_service.download(db, ctx, run_id)
    return file_response(data, "text/csv; charset=utf-8" if content_type == "text/csv" else content_type, name)
