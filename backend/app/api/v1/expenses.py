"""Expense categories, claims, receipts, approvals and reimbursement records."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.api.v1.attendance import csv_response
from app.billing.features import EXPENSES
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError, ValidationFailedError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.expense import (
    CategoryOut,
    CategoryUpdate,
    CategoryWrite,
    ClaimCreate,
    ClaimDecision,
    ClaimOut,
    ClaimUpdate,
    ItemWrite,
    Reimbursement,
)
from app.schemas.time import ApprovalOut
from app.services import expense_service as svc

P = Perm
ANY_EXPENSES = (P.EXPENSES_SUBMIT, P.EXPENSES_APPROVE, P.EXPENSES_READ_ALL, P.EXPENSES_REIMBURSE, P.EXPENSES_MANAGE)
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]

router = APIRouter(
    prefix="/expenses",
    tags=["expenses"],
    dependencies=[Depends(require_feature(EXPENSES)), Depends(require_any(*ANY_EXPENSES))],
)
write = [Depends(require_feature(EXPENSES, write=True))]
submitter = [Depends(require(P.EXPENSES_SUBMIT)), *write]


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(db: DB, ctx: Auth, include_inactive: bool = False):
    return svc.list_categories(db, ctx, include_inactive=include_inactive and ctx.has(P.EXPENSES_MANAGE))


@router.post(
    "/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(P.EXPENSES_MANAGE)), *write],
)
def create_category(body: CategoryWrite, db: DB, ctx: Auth):
    return svc.create_category(db, ctx, body)


@router.patch(
    "/categories/{category_id}", response_model=CategoryOut, dependencies=[Depends(require(P.EXPENSES_MANAGE)), *write]
)
def update_category(category_id: uuid.UUID, body: CategoryUpdate, db: DB, ctx: Auth):
    return svc.update_category(db, ctx, category_id, body)


@router.post("/claims", response_model=ClaimOut, status_code=status.HTTP_201_CREATED, dependencies=submitter)
def create_claim(body: ClaimCreate, db: DB, ctx: Auth):
    return svc.create_claim(db, ctx, body)


@router.get("/claims", response_model=Page[ClaimOut])
def list_claims(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Annotated[str | None, Query(max_length=30)] = None,
    employee_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return svc.list_claims(
        db, ctx, mine=mine, status=status, employee_id=employee_id, start=start, end=end, page=page, page_size=page_size
    )


@router.get(
    "/export.csv", dependencies=[Depends(require_any(P.EXPENSES_READ_ALL, P.EXPENSES_REIMBURSE, P.EXPENSES_APPROVE))]
)
def export(db: DB, ctx: Auth, start: date, end: date):
    if (end - start).days > 366 or end < start:
        raise ValidationFailedError("Choose a range of at most one year")
    return csv_response(f"expenses-{start}-{end}.csv", svc.export_rows(db, ctx, start, end))


@router.get("/claims/{claim_id}", response_model=ClaimOut)
def get_claim(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_claim(db, ctx, claim_id)


@router.patch("/claims/{claim_id}", response_model=ClaimOut, dependencies=submitter)
def update_claim(claim_id: uuid.UUID, body: ClaimUpdate, db: DB, ctx: Auth):
    return svc.update_claim(db, ctx, claim_id, body)


@router.post(
    "/claims/{claim_id}/items", response_model=ClaimOut, status_code=status.HTTP_201_CREATED, dependencies=submitter
)
def add_item(claim_id: uuid.UUID, body: ItemWrite, db: DB, ctx: Auth):
    return svc.add_item(db, ctx, claim_id, body)


@router.delete("/claims/{claim_id}/items/{item_id}", response_model=ClaimOut, dependencies=submitter)
def remove_item(claim_id: uuid.UUID, item_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.remove_item(db, ctx, claim_id, item_id)


@router.post("/claims/{claim_id}/items/{item_id}/receipt", response_model=ClaimOut, dependencies=submitter)
async def attach_receipt(
    claim_id: uuid.UUID, item_id: uuid.UUID, db: DB, ctx: Auth, file: Annotated[UploadFile, File()]
):
    """PDF, PNG, JPEG or WebP up to 5 MB, checked by content."""
    limit = get_settings().receipt_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The receipt must be at most {limit // (1024 * 1024)} MB")
    return svc.attach_receipt(db, ctx, claim_id, item_id, data=data, filename=file.filename)


@router.get("/claims/{claim_id}/items/{item_id}/receipt")
def read_receipt(claim_id: uuid.UUID, item_id: uuid.UUID, db: DB, ctx: Auth):
    content, content_type, filename = svc.read_receipt(db, ctx, claim_id, item_id)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/claims/{claim_id}/submit", response_model=ClaimOut, dependencies=submitter)
def submit(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.submit(db, ctx, claim_id)


@router.post("/claims/{claim_id}/cancel", response_model=ClaimOut, dependencies=submitter)
def cancel(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.cancel(db, ctx, claim_id)


@router.post("/claims/{claim_id}/decision", response_model=ClaimOut, dependencies=write)
def decide(claim_id: uuid.UUID, body: ClaimDecision, db: DB, ctx: Auth):
    return svc.decide(db, ctx, claim_id, body)


@router.post(
    "/claims/{claim_id}/reimburse",
    response_model=ClaimOut,
    dependencies=[Depends(require(P.EXPENSES_REIMBURSE)), *write],
)
def reimburse(claim_id: uuid.UUID, body: Reimbursement, db: DB, ctx: Auth):
    return svc.reimburse(db, ctx, claim_id, body)


@router.get("/claims/{claim_id}/history", response_model=list[ApprovalOut])
def history(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.history(db, ctx, claim_id)
