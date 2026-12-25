"""Advanced pre-boarding (Growth plan: ``growth.advanced_preboarding``): HR management of future
joiners, the candidate portal (separate short-lived token, own record only) and the explicit
joining transition."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Request, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import DB, Auth, require, require_feature
from app.billing import entitlements
from app.billing.features import PREBOARDING
from app.core.config import get_settings
from app.core.errors import AuthenticationError, PayloadTooLargeError
from app.core.http import file_response
from app.core.permissions import Perm
from app.integrations.email import deliver
from app.models import PreboardingRecord
from app.schemas.common import Page
from app.schemas.preboarding import (
    JoinIn,
    JoinOut,
    PortalCompleteIn,
    PortalOut,
    PortalSessionIn,
    PortalSessionOut,
    RecordCreate,
    RecordDetail,
    RecordOut,
    RecordUpdate,
    TaskCreate,
    TaskUpdate,
)
from app.services import preboarding_service as svc
from app.tenancy.resolver import TenantHost

router = APIRouter(
    prefix="/preboarding",
    tags=["preboarding"],
    dependencies=[Depends(require_feature(PREBOARDING)), Depends(require(Perm.PREBOARDING_READ))],
)
write = [Depends(require_feature(PREBOARDING, write=True))]


@router.get("", response_model=Page[RecordOut])
def list_records(
    db: DB,
    ctx: Auth,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(draft|invited|in_progress|ready|joined|withdrawn)$")
    ] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_records(db, ctx, status=status_, search=search, page=page, page_size=page_size)


@router.post("", response_model=RecordDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_record(body: RecordCreate, db: DB, ctx: Auth):
    return svc.create_record(db, ctx, body)


@router.get("/{record_id}", response_model=RecordDetail)
def get_record(record_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_record(db, ctx, record_id)


@router.patch("/{record_id}", response_model=RecordDetail, dependencies=write)
def update_record(record_id: uuid.UUID, body: RecordUpdate, db: DB, ctx: Auth):
    return svc.update_record(db, ctx, record_id, body)


@router.post("/{record_id}/tasks", response_model=RecordDetail, status_code=201, dependencies=write)
def add_task(record_id: uuid.UUID, body: TaskCreate, db: DB, ctx: Auth):
    return svc.add_task(db, ctx, record_id, body)


@router.post("/{record_id}/tasks/{task_id}", response_model=RecordDetail, dependencies=write)
def update_task(record_id: uuid.UUID, task_id: uuid.UUID, body: TaskUpdate, db: DB, ctx: Auth):
    return svc.update_task(db, ctx, record_id, task_id, body)


@router.get("/{record_id}/tasks/{task_id}/file")
def task_file(record_id: uuid.UUID, task_id: uuid.UUID, db: DB, ctx: Auth):
    content, content_type, name = svc.task_file(db, ctx, record_id, task_id)
    return file_response(content, content_type, name)


@router.post("/{record_id}/invite", response_model=RecordDetail, dependencies=write)
def invite(record_id: uuid.UUID, db: DB, ctx: Auth, background: BackgroundTasks):
    """E-mail a personal portal link (earlier links stop working)."""
    detail, message = svc.invite(db, ctx, record_id)
    background.add_task(deliver, message)
    return detail


@router.post("/{record_id}/revoke", response_model=RecordDetail, dependencies=write)
def revoke(record_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.revoke_invitations(db, ctx, record_id)


@router.post("/{record_id}/withdraw", response_model=RecordDetail, dependencies=write)
def withdraw(record_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.withdraw(db, ctx, record_id)


@router.post("/{record_id}/join", response_model=JoinOut, dependencies=write)
def join(record_id: uuid.UUID, body: JoinIn, db: DB, ctx: Auth):
    """The explicit joining transition (never automatic)."""
    return svc.join(db, ctx, record_id, body)


# --- Candidate portal ---------------------------------------------------------------------

portal = APIRouter(prefix="/preboarding-portal", tags=["preboarding-portal"])
_bearer = HTTPBearer(auto_error=False)


def _available(db: DB, host: TenantHost) -> uuid.UUID:
    assert host.tenant_id is not None
    if not entitlements.allowed(db, host.tenant_id, PREBOARDING):
        # Same answer as a bad link: reveals nothing about the company's plan.
        raise AuthenticationError(svc.INVALID_LINK)
    return host.tenant_id


def portal_record(
    db: DB,
    tenant_id: Annotated[uuid.UUID, Depends(_available)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> PreboardingRecord:
    if credentials is None:
        raise AuthenticationError("Open the link from your e-mail to continue.")
    return svc.portal_record(db, tenant_id, credentials.credentials)


Candidate = Annotated[PreboardingRecord, Depends(portal_record)]


@portal.post("/session", response_model=PortalSessionOut)
def open_session(body: PortalSessionIn, request: Request, db: DB, tenant_id: Annotated[uuid.UUID, Depends(_available)]):
    """Exchange the e-mailed token for a short portal session."""
    return svc.open_session(db, tenant_id, body.token, request.client.host if request.client else None)


@portal.get("/me", response_model=PortalOut)
def me(db: DB, record: Candidate):
    return svc.portal_view(db, record)


@portal.post("/tasks/{task_id}/complete", response_model=PortalOut)
def complete(task_id: uuid.UUID, body: PortalCompleteIn, db: DB, record: Candidate):
    return svc.portal_complete(db, record, task_id, body)


@portal.post("/tasks/{task_id}/upload", response_model=PortalOut)
async def upload(task_id: uuid.UUID, db: DB, record: Candidate, file: Annotated[UploadFile, File()]):
    """PDF, image, DOCX or XLSX (checked by content)."""
    limit = get_settings().preboarding_upload_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return svc.portal_upload(db, record, task_id, data, file.filename)
