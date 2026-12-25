"""Selfie and location checks at clock-in/out (``strength.selfie_attendance`` and
``attendance.geofencing``). The attendance module itself stays on its own feature; each check
follows its feature, and a check the plan lacks is simply off."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status

from app.api.deps import DB, Auth, require_feature
from app.billing.features import TIME_TRACKING
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.http import file_response
from app.schemas.common import Page
from app.schemas.time import TodayStatus
from app.schemas.verification import (
    ConsentIn,
    ExemptionIn,
    ExemptionOut,
    GeofenceOut,
    GeofenceWrite,
    LocationCheckIn,
    LocationCheckOut,
    MyVerificationPolicy,
    PolicyOut,
    PolicyWrite,
    ReviewIn,
    VerificationOut,
)
from app.services import verification_service as svc

router = APIRouter(
    prefix="/attendance", tags=["attendance verification"], dependencies=[Depends(require_feature(TIME_TRACKING))]
)
write = [Depends(require_feature(TIME_TRACKING, write=True))]
LocationError = Literal["permission_denied", "unavailable", "timeout", "unsupported"]


@router.get("/verification/policy", response_model=PolicyOut)
def get_policy(db: DB, ctx: Auth):
    return svc.get_policy(db, ctx)


@router.put("/verification/policy", response_model=PolicyOut, dependencies=write)
def update_policy(body: PolicyWrite, db: DB, ctx: Auth):
    return svc.update_policy(db, ctx, body)


@router.get("/verification/mine", response_model=MyVerificationPolicy)
def my_policy(db: DB, ctx: Auth):
    """What this employee is asked for at clock-in, and their consent status."""
    return svc.my_policy(db, ctx)


@router.post("/verification/consent", response_model=MyVerificationPolicy, dependencies=write)
def give_consent(body: ConsentIn, db: DB, ctx: Auth):
    return svc.give_consent(db, ctx, body)


@router.delete("/verification/consent/{kind}", response_model=MyVerificationPolicy, dependencies=write)
def withdraw_consent(kind: Literal["selfie", "location"], db: DB, ctx: Auth):
    return svc.withdraw_consent(db, ctx, kind)


@router.get("/verification/exemptions", response_model=list[ExemptionOut])
def list_exemptions(db: DB, ctx: Auth):
    return svc.list_exemptions(db, ctx)


@router.post("/verification/exemptions", response_model=list[ExemptionOut], dependencies=write)
def grant_exemption(body: ExemptionIn, db: DB, ctx: Auth):
    return svc.grant_exemption(db, ctx, body)


@router.delete("/verification/exemptions/{exemption_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=write)
def revoke_exemption(exemption_id: uuid.UUID, db: DB, ctx: Auth):
    svc.revoke_exemption(db, ctx, exemption_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/geofences", response_model=list[GeofenceOut])
def list_geofences(db: DB, ctx: Auth):
    return svc.list_geofences(db, ctx)


@router.post("/geofences", response_model=GeofenceOut, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_geofence(body: GeofenceWrite, db: DB, ctx: Auth):
    return svc.save_geofence(db, ctx, body)


@router.put("/geofences/{geofence_id}", response_model=GeofenceOut, dependencies=write)
def update_geofence(geofence_id: uuid.UUID, body: GeofenceWrite, db: DB, ctx: Auth):
    return svc.save_geofence(db, ctx, body, geofence_id)


@router.post("/location-check", response_model=LocationCheckOut)
def location_check(body: LocationCheckIn, db: DB, ctx: Auth):
    """Would this reading be accepted? Nothing is stored."""
    return svc.location_check(db, ctx, body)


@router.post("/verified-punch/{kind}", response_model=TodayStatus, dependencies=write)
async def verified_punch(
    kind: Literal["in", "out"],
    db: DB,
    ctx: Auth,
    latitude: Annotated[float | None, Form(ge=-90, le=90)] = None,
    longitude: Annotated[float | None, Form(ge=-180, le=180)] = None,
    accuracy_m: Annotated[int | None, Form(ge=0, le=100_000)] = None,
    location_error: Annotated[LocationError | None, Form()] = None,
    selfie_error: Annotated[str | None, Form(max_length=60)] = None,
    source: Annotated[Literal["web", "mobile"], Form()] = "web",
    selfie: Annotated[UploadFile | None, File()] = None,
):
    """Clock in or out with the checks the company asks for (multipart form)."""
    data = None
    if selfie is not None:
        limit = get_settings().selfie_max_bytes
        data = await selfie.read(limit + 1)
        if len(data) > limit:
            raise PayloadTooLargeError(f"The photo must be at most {limit // (1024 * 1024)} MB")
    return svc.verified_punch(
        db,
        ctx,
        kind,
        location=LocationCheckIn(latitude=latitude, longitude=longitude, accuracy_m=accuracy_m),
        location_error=location_error,
        selfie=data or None,
        selfie_error=selfie_error,
        source=source,
    )


@router.get("/verifications", response_model=Page[VerificationOut])
def list_verifications(
    db: DB,
    ctx: Auth,
    review_status: Annotated[Literal["not_needed", "pending", "accepted", "rejected"] | None, Query()] = None,
    employee_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_verifications(
        db,
        ctx,
        review_status=review_status,
        employee_id=employee_id,
        start=start,
        end=end,
        page=page,
        page_size=page_size,
    )


@router.get("/verifications/{verification_id}/selfie")
def read_selfie(verification_id: uuid.UUID, db: DB, ctx: Auth):
    data, content_type = svc.read_selfie(db, ctx, verification_id)
    return file_response(data, content_type, "attendance-photo", inline=True)


@router.post("/verifications/{verification_id}/review", response_model=VerificationOut, dependencies=write)
def review(verification_id: uuid.UUID, body: ReviewIn, db: DB, ctx: Auth):
    return svc.review(db, ctx, verification_id, body)
