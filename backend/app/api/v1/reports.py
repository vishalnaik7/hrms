"""Basic HR reports (``reports:read``) and their CSV exports (``reports:export``)."""

from collections.abc import Iterator
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.api.deps import DB, AuthContext, require, require_feature
from app.billing.features import HR_REPORTS
from app.core.csv_safe import stream_csv
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.report import ChecklistReport, DocumentCompletionReport, GroupRow, HeadcountReport
from app.services import audit_service, report_service

router = APIRouter(prefix="/reports", tags=["reports"], dependencies=[Depends(require_feature(HR_REPORTS))])
Reader = Annotated[AuthContext, Depends(require(Perm.REPORTS_READ))]
Exporter = Annotated[AuthContext, Depends(require(Perm.REPORTS_READ, Perm.REPORTS_EXPORT))]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def _csv(
    db: DB, ctx: AuthContext, name: str, header: list[str], rows: Iterator[list[Any]], filters: dict
) -> StreamingResponse:
    audit_service.record(
        db,
        ctx=ctx,
        action="report.exported",
        resource_type="report",
        resource_id=name,
        metadata={k: str(v) for k, v in filters.items() if v is not None},
    )
    db.commit()
    return StreamingResponse(
        stream_csv(header, rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}-report.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/headcount", response_model=HeadcountReport)
def headcount(db: DB, ctx: Reader, date_from: date | None = None, date_to: date | None = None):
    """Headcount by status and employment type, accounts by status, joiners and leavers in a period."""
    return report_service.headcount(db, ctx, date_from=date_from, date_to=date_to)


@router.get("/departments", response_model=Page[GroupRow])
def departments(db: DB, ctx: Reader, page: PageNo = 1, page_size: PageSize = 25):
    rows, total = report_service.group_summary(db, ctx, "department", page=page, page_size=page_size)
    return Page.build(rows, total, page, page_size)


@router.get("/locations", response_model=Page[GroupRow])
def locations(db: DB, ctx: Reader, page: PageNo = 1, page_size: PageSize = 25):
    rows, total = report_service.group_summary(db, ctx, "location", page=page, page_size=page_size)
    return Page.build(rows, total, page, page_size)


@router.get("/onboarding", response_model=ChecklistReport)
def onboarding(
    db: DB,
    ctx: Reader,
    date_from: date | None = None,
    date_to: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return report_service.checklist_report(
        db, ctx, "onboarding", date_from=date_from, date_to=date_to, page=page, page_size=page_size
    )


@router.get("/offboarding", response_model=ChecklistReport)
def offboarding(
    db: DB,
    ctx: Reader,
    date_from: date | None = None,
    date_to: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    """Offboarding progress. Exit reasons are never part of reports."""
    return report_service.checklist_report(
        db, ctx, "offboarding", date_from=date_from, date_to=date_to, page=page, page_size=page_size
    )


@router.get("/documents", response_model=DocumentCompletionReport)
def documents(db: DB, ctx: Reader, page: PageNo = 1, page_size: PageSize = 25):
    """Coverage of the company's *required* document categories."""
    return report_service.document_completion(db, ctx, page=page, page_size=page_size)


@router.get("/departments.csv", response_class=StreamingResponse)
def departments_csv(db: DB, ctx: Exporter):
    header, rows = report_service.group_csv(db, ctx, "department")
    return _csv(db, ctx, "departments", header, rows, {})


@router.get("/locations.csv", response_class=StreamingResponse)
def locations_csv(db: DB, ctx: Exporter):
    header, rows = report_service.group_csv(db, ctx, "location")
    return _csv(db, ctx, "locations", header, rows, {})


@router.get("/onboarding.csv", response_class=StreamingResponse)
def onboarding_csv(db: DB, ctx: Exporter, date_from: date | None = None, date_to: date | None = None):
    header, rows = report_service.checklist_csv(db, ctx, "onboarding", date_from=date_from, date_to=date_to)
    return _csv(db, ctx, "onboarding", header, rows, {"date_from": date_from, "date_to": date_to})


@router.get("/offboarding.csv", response_class=StreamingResponse)
def offboarding_csv(db: DB, ctx: Exporter, date_from: date | None = None, date_to: date | None = None):
    header, rows = report_service.checklist_csv(db, ctx, "offboarding", date_from=date_from, date_to=date_to)
    return _csv(db, ctx, "offboarding", header, rows, {"date_from": date_from, "date_to": date_to})


@router.get("/documents.csv", response_class=StreamingResponse)
def documents_csv(db: DB, ctx: Exporter):
    header, rows = report_service.document_csv(db, ctx)
    return _csv(db, ctx, "documents", header, rows, {})
