"""Biometric devices (Phase 19): ``/biometric`` (administration, gated by time tracking) and the
device-authenticated ingestion endpoints (no user session; HMAC-signed by the device)."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing import entitlements
from app.billing.features import TIME_TRACKING
from app.core.errors import EntitlementDeniedError, PayloadTooLargeError
from app.services import biometric_service as svc
from app.tenancy.resolver import TenantHost

router = APIRouter(prefix="/biometric", tags=["biometric"], dependencies=[Depends(require_feature(TIME_TRACKING))])
devices_api = APIRouter(prefix="/biometric", tags=["biometric-devices"])
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
MAX_BODY = 512 * 1024


class DeviceIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    serial_number: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    provider: str = Field(max_length=30)
    location_id: uuid.UUID | None = None
    duplicate_window_seconds: int = Field(default=60, ge=0, le=600)


class DevicePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    location_id: uuid.UUID | None = None
    duplicate_window_seconds: int | None = Field(default=None, ge=0, le=600)
    status: Literal["active", "disabled"] | None = None


class EnrollmentIn(BaseModel):
    device_user_code: str = Field(min_length=1, max_length=40)
    employee_id: uuid.UUID


class RetryIn(BaseModel):
    event_ids: list[int] | None = Field(default=None, max_length=1000)
    status: Literal["failed", "unmapped"] | None = None


@router.get("/providers")
def providers(ctx: Auth):
    return svc.providers()


@router.get("/devices")
def list_devices(db: DB, ctx: Auth):
    return svc.list_devices(db, ctx)


@router.post("/devices", status_code=status.HTTP_201_CREATED)
def create_device(body: DeviceIn, db: DB, ctx: Auth):
    """Returns the device secret once; store it in the device or middleware configuration."""
    return svc.create_device(db, ctx, body.model_dump())


@router.patch("/devices/{device_id}")
def update_device(device_id: uuid.UUID, body: DevicePatch, db: DB, ctx: Auth):
    return svc.update_device(db, ctx, device_id, body.model_dump(exclude_unset=True))


@router.post("/devices/{device_id}/rotate-secret")
def rotate_secret(device_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.rotate_secret(db, ctx, device_id)


@router.get("/enrollments")
def list_enrollments(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    return svc.list_enrollments(db, ctx, q, page, page_size)


@router.post("/enrollments", status_code=status.HTTP_201_CREATED)
def add_enrollment(body: EnrollmentIn, db: DB, ctx: Auth):
    return svc.add_enrollment(db, ctx, body.device_user_code, body.employee_id)


@router.delete("/enrollments/{enrollment_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_enrollment(enrollment_id: uuid.UUID, db: DB, ctx: Auth):
    svc.remove_enrollment(db, ctx, enrollment_id)


@router.get("/events")
def list_events(
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", max_length=10)] = None,
    device_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    return svc.list_events(
        db, ctx, status=status_, device_id=device_id, start=start, end=end, page=page, page_size=page_size
    )


@router.post("/events/retry")
def retry(body: RetryIn, db: DB, ctx: Auth):
    return svc.retry(db, ctx, body.event_ids, body.status)


@router.get("/reconciliation")
def reconciliation(start: date, end: date, db: DB, ctx: Auth):
    return svc.reconciliation(db, ctx, start, end)


@router.get("/health")
def health(db: DB, ctx: Auth):
    return svc.health(db, ctx)


# --- Device-authenticated -----------------------------------------------------------------------


async def _signed(request: Request) -> tuple[dict[str, str], bytes]:
    body = await request.body()
    if len(body) > MAX_BODY:
        raise PayloadTooLargeError("The request body is too large")
    return {k.lower(): v for k, v in request.headers.items()}, body


def _entitled(db: DB, host: TenantHost) -> uuid.UUID:
    assert host.tenant_id is not None
    if not entitlements.allowed(db, host.tenant_id, TIME_TRACKING):
        raise EntitlementDeniedError("Attendance is not available on this company's plan")
    return host.tenant_id


@devices_api.post("/ingest")
async def ingest(request: Request, db: DB, host: TenantHost):
    headers, body = await _signed(request)
    return svc.ingest(db, _entitled(db, host), headers, body)


@devices_api.post("/heartbeat")
async def heartbeat(request: Request, db: DB, host: TenantHost):
    headers, body = await _signed(request)
    return svc.heartbeat(db, _entitled(db, host), headers, body)
