"""Travel desk (Strength plan: ``strength.travel_desk``)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status

from app.api.deps import DB, Auth, require_any, require_feature
from app.billing.features import TRAVEL
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.http import file_response
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.travel import (
    DecisionIn,
    TravelCreate,
    TravelDetail,
    TravelOut,
    TravelStatus,
    TravelSummary,
    TravelUpdate,
)
from app.services import travel_service as svc

router = APIRouter(
    prefix="/travel-requests",
    tags=["travel"],
    dependencies=[
        Depends(require_feature(TRAVEL)),
        Depends(require_any(Perm.TRAVEL_REQUEST, Perm.TRAVEL_APPROVE, Perm.TRAVEL_READ_ALL)),
    ],
)
write = [Depends(require_feature(TRAVEL, write=True))]


@router.get("", response_model=Page[TravelOut])
def list_requests(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Annotated[TravelStatus | None, Query()] = None,
    pending: bool = False,
    employee_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_requests(
        db,
        ctx,
        mine=mine,
        status="pending" if pending else status,
        employee_id=employee_id,
        department_id=department_id,
        start=start,
        end=end,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=TravelDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create(body: TravelCreate, db: DB, ctx: Auth):
    return svc.create(db, ctx, body)


@router.get("/summary", response_model=TravelSummary)
def summary(db: DB, ctx: Auth, year: Annotated[int, Query(ge=2000, le=2100)]):
    return svc.summary(db, ctx, year)


@router.get("/{request_id}", response_model=TravelDetail)
def get_request(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_request(db, ctx, request_id)


@router.put("/{request_id}", response_model=TravelDetail, dependencies=write)
def update(request_id: uuid.UUID, body: TravelUpdate, db: DB, ctx: Auth):
    return svc.update(db, ctx, request_id, body)


@router.post("/{request_id}/submit", response_model=TravelDetail, dependencies=write)
def submit(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.submit(db, ctx, request_id)


@router.post("/{request_id}/withdraw", response_model=TravelDetail, dependencies=write)
def withdraw(request_id: uuid.UUID, db: DB, ctx: Auth, body: DecisionIn | None = None):
    return svc.withdraw(db, ctx, request_id, body or DecisionIn())


@router.post("/{request_id}/review", response_model=TravelDetail, dependencies=write)
def start_review(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.start_review(db, ctx, request_id)


@router.post("/{request_id}/approve", response_model=TravelDetail, dependencies=write)
def approve(request_id: uuid.UUID, db: DB, ctx: Auth, body: DecisionIn | None = None):
    return svc.decide(db, ctx, request_id, True, body or DecisionIn())


@router.post("/{request_id}/reject", response_model=TravelDetail, dependencies=write)
def reject(request_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return svc.decide(db, ctx, request_id, False, body)


@router.post("/{request_id}/complete", response_model=TravelDetail, dependencies=write)
def complete(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.complete(db, ctx, request_id)


@router.post("/{request_id}/attachments", response_model=TravelDetail, dependencies=write)
async def add_attachment(request_id: uuid.UUID, db: DB, ctx: Auth, file: Annotated[UploadFile, File()]):
    """PDF, image, DOCX or XLSX up to 5 MB (checked by content), on one's own undecided request."""
    limit = get_settings().travel_attachment_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return svc.add_attachment(db, ctx, request_id, data=data, filename=file.filename)


@router.get("/{request_id}/attachments/{attachment_id}")
def read_attachment(request_id: uuid.UUID, attachment_id: uuid.UUID, db: DB, ctx: Auth):
    content, content_type, filename = svc.read_attachment(db, ctx, request_id, attachment_id)
    return file_response(content, content_type, filename)
