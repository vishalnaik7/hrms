"""Bulk user import (CSV)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status

from app.api.deps import DB, AuthContext, require
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.imports import ImportConfirm, ImportOut, ImportRowOut
from app.services import import_service

router = APIRouter(prefix="/company/imports", tags=["bulk import"])

Importer = Annotated[AuthContext, Depends(require(Perm.USERS_INVITE))]

_CSV_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}


@router.get("/template.csv", response_class=Response)
def template(_: Importer) -> Response:
    return Response(
        content=import_service.template_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="user-import-template.csv"', **_CSV_HEADERS},
    )


@router.post("", response_model=ImportOut, status_code=status.HTTP_201_CREATED)
async def upload(db: DB, ctx: Importer, file: Annotated[UploadFile, File()]) -> ImportOut:
    """Upload and validate a CSV (max 5 MB, 10,000 rows). Nothing is created until confirmed."""
    limit = get_settings().import_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return import_service.upload(db, ctx, data, file.filename)


@router.get("", response_model=Page[ImportOut])
def list_imports(
    db: DB,
    ctx: Importer,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
):
    return import_service.list_imports(db, ctx, page=page, page_size=page_size)


@router.get("/{import_id}", response_model=ImportOut)
def get_import(import_id: uuid.UUID, db: DB, ctx: Importer):
    """Status and progress (poll while queued or processing)."""
    return import_service.get_import(db, ctx, import_id)


@router.get("/{import_id}/rows", response_model=Page[ImportRowOut])
def list_rows(
    import_id: uuid.UUID,
    db: DB,
    ctx: Importer,
    status: Annotated[str | None, Query(pattern="^(invalid|pending|created|failed|errors)$")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return import_service.list_rows(db, ctx, import_id, status=status, page=page, page_size=page_size)


@router.get("/{import_id}/errors.csv", response_class=Response)
def error_report(import_id: uuid.UUID, db: DB, ctx: Importer) -> Response:
    """Rows with errors, with formula-like cells escaped for spreadsheets."""
    return Response(
        content=import_service.error_report(db, ctx, import_id),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-{import_id}-errors.csv"', **_CSV_HEADERS},
    )


@router.post("/{import_id}/confirm", response_model=ImportOut)
def confirm(import_id: uuid.UUID, body: ImportConfirm, db: DB, ctx: Importer):
    """Queue the valid rows for processing by the background worker."""
    return import_service.confirm(db, ctx, import_id, body)


@router.post("/{import_id}/cancel", response_model=ImportOut)
def cancel(import_id: uuid.UUID, db: DB, ctx: Importer):
    return import_service.cancel(db, ctx, import_id)


@router.post("/{import_id}/retry", response_model=ImportOut)
def retry(import_id: uuid.UUID, db: DB, ctx: Importer):
    """Queue again the rows that failed during processing."""
    return import_service.retry(db, ctx, import_id)
