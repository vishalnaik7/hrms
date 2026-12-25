"""Phase 19, batch 4: receipt scans (OCR) and mileage, inside the expenses feature."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.billing.features import EXPENSES
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.http import plain_json
from app.core.permissions import Perm as P
from app.services import mileage_service, receipt_ocr_service

router = APIRouter(
    prefix="/expenses",
    tags=["expenses"],
    dependencies=[
        Depends(require_feature(EXPENSES)),
        Depends(
            require_any(
                P.EXPENSES_SUBMIT, P.EXPENSES_APPROVE, P.EXPENSES_READ_ALL, P.EXPENSES_REIMBURSE, P.EXPENSES_MANAGE
            )
        ),
    ],
)
write = [Depends(require_feature(EXPENSES, write=True))]
submitter = [Depends(require(P.EXPENSES_SUBMIT)), *write]


async def _read(file: UploadFile) -> bytes:
    limit = get_settings().receipt_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return data


class ConfirmIn(BaseModel):
    merchant: str = Field(min_length=1, max_length=120)
    receipt_date: date
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    currency: str = Field(min_length=3, max_length=3)
    tax_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class ToItemIn(BaseModel):
    claim_id: uuid.UUID
    category_id: uuid.UUID
    description: str = Field(min_length=2, max_length=300)


class MileageSettingsIn(BaseModel):
    category_id: uuid.UUID
    evidence_required_above_km: Decimal | None = Field(default=None, ge=0, max_digits=8, decimal_places=2)
    max_km_per_trip: Decimal = Field(default=Decimal("1000"), gt=0, max_digits=8, decimal_places=2)


class RateIn(BaseModel):
    vehicle_type: str
    rate_per_km: Decimal = Field(gt=0, max_digits=10, decimal_places=4)
    currency: str = Field(min_length=3, max_length=3)
    effective_from: date
    effective_to: date | None = None
    note: str | None = Field(default=None, max_length=300)


class EndRateIn(BaseModel):
    effective_to: date


class TripIn(BaseModel):
    trip_date: date
    purpose: str = Field(min_length=3, max_length=300)
    start_location: str = Field(min_length=2, max_length=200)
    end_location: str = Field(min_length=2, max_length=200)
    distance_km: Decimal = Field(gt=0, max_digits=8, decimal_places=2)
    round_trip: bool = False
    vehicle_type: str
    vehicle_registration: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=1000)


# --- receipts ----------------------------------------------------------------------------------


@router.post("/receipts", status_code=status.HTTP_201_CREATED, dependencies=submitter)
async def upload_receipt(db: DB, ctx: Auth, file: Annotated[UploadFile, File()]):
    """PDF, PNG, JPEG or WebP. Values read from it are unverified until confirmed."""
    data = await _read(file)
    return plain_json(receipt_ocr_service.upload(db, ctx, data=data, filename=file.filename))


@router.get("/receipts", dependencies=[Depends(require(P.EXPENSES_SUBMIT))])
def list_receipts(db: DB, ctx: Auth):
    return plain_json(receipt_ocr_service.list_mine(db, ctx))


@router.get("/receipts/{scan_id}", dependencies=[Depends(require(P.EXPENSES_SUBMIT))])
def get_receipt(scan_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(receipt_ocr_service.get(db, ctx, scan_id))


@router.post("/receipts/{scan_id}/confirm", dependencies=submitter)
def confirm_receipt(scan_id: uuid.UUID, body: ConfirmIn, db: DB, ctx: Auth):
    return plain_json(receipt_ocr_service.confirm(db, ctx, scan_id, body.model_dump()))


@router.post("/receipts/{scan_id}/expense", dependencies=submitter)
def receipt_to_expense(scan_id: uuid.UUID, body: ToItemIn, db: DB, ctx: Auth):
    return receipt_ocr_service.to_item(
        db, ctx, scan_id, claim_id=body.claim_id, category_id=body.category_id, description=body.description
    )


@router.delete("/receipts/{scan_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=submitter)
def discard_receipt(scan_id: uuid.UUID, db: DB, ctx: Auth) -> None:
    receipt_ocr_service.discard(db, ctx, scan_id)


@router.get("/claims/{claim_id}/receipt-checks")
def receipt_checks(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(receipt_ocr_service.claim_checks(db, ctx, claim_id))


# --- mileage -----------------------------------------------------------------------------------


@router.get("/mileage/settings")
def mileage_settings(db: DB, ctx: Auth):
    return plain_json(mileage_service.get_settings(db, ctx))


@router.put("/mileage/settings", dependencies=write)
def save_mileage_settings(body: MileageSettingsIn, db: DB, ctx: Auth):
    return plain_json(mileage_service.save_settings(db, ctx, body.model_dump()))


@router.get("/mileage/rates")
def mileage_rates(db: DB, ctx: Auth):
    return plain_json(mileage_service.list_rates(db, ctx))


@router.post("/mileage/rates", status_code=status.HTTP_201_CREATED, dependencies=write)
def create_rate(body: RateIn, db: DB, ctx: Auth):
    return plain_json(mileage_service.create_rate(db, ctx, body.model_dump()))


@router.post("/mileage/rates/{rate_id}/end", dependencies=write)
def end_rate(rate_id: uuid.UUID, body: EndRateIn, db: DB, ctx: Auth):
    return plain_json(mileage_service.end_rate(db, ctx, rate_id, body.effective_to))


@router.get("/mileage/report")
def mileage_report(db: DB, ctx: Auth, start: Annotated[date, Query()], end: Annotated[date, Query()]):
    return plain_json(mileage_service.report(db, ctx, start=start, end=end))


@router.get("/claims/{claim_id}/trips")
def list_trips(claim_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(mileage_service.list_trips(db, ctx, claim_id))


@router.post("/claims/{claim_id}/trips", status_code=status.HTTP_201_CREATED, dependencies=submitter)
def add_trip(claim_id: uuid.UUID, body: TripIn, db: DB, ctx: Auth):
    return plain_json(mileage_service.add_trip(db, ctx, claim_id, body.model_dump()))


@router.delete("/claims/{claim_id}/trips/{trip_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=submitter)
def remove_trip(claim_id: uuid.UUID, trip_id: uuid.UUID, db: DB, ctx: Auth) -> None:
    mileage_service.remove_trip(db, ctx, claim_id, trip_id)


@router.post("/claims/{claim_id}/trips/{trip_id}/evidence", dependencies=submitter)
async def trip_evidence(
    claim_id: uuid.UUID, trip_id: uuid.UUID, db: DB, ctx: Auth, file: Annotated[UploadFile, File()]
):
    data = await _read(file)
    return plain_json(mileage_service.attach_evidence(db, ctx, claim_id, trip_id, data=data, filename=file.filename))
