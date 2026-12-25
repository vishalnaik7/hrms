"""Career portal (Phase 19): the public ``/careers`` endpoints on a company's host (no sign-in)
and the administrators' ``/recruitment/careers`` settings (gated by recruitment)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, EmailStr, Field, ValidationError

from app.api.deps import DB, Auth, require_feature
from app.billing.features import RECRUITMENT
from app.core.errors import PayloadTooLargeError, ValidationFailedError
from app.integrations.email import deliver
from app.services import careers_service as svc
from app.tenancy.resolver import TenantHost

public = APIRouter(prefix="/careers", tags=["careers"])
admin = APIRouter(
    prefix="/recruitment/careers", tags=["recruitment"], dependencies=[Depends(require_feature(RECRUITMENT))]
)
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=50)]


class SiteIn(BaseModel):
    enabled: bool
    headline: str | None = Field(default=None, max_length=150)
    intro: str | None = Field(default=None, max_length=4000)
    privacy_notice: str | None = Field(default=None, max_length=8000)
    min_fill_seconds: int = Field(default=3, ge=0, le=120)


class ApplicationIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=32, pattern=r"^[0-9+()\- ]*$")
    location: str | None = Field(default=None, max_length=120)
    cover_note: str | None = Field(default=None, max_length=2000)
    consent: bool = False
    form_token: str = Field(max_length=200)
    website: str | None = Field(default=None, max_length=200)
    # Phase 19 batch 2: the job-board channel from the tracked job link (``?ch=``).
    channel: str | None = Field(default=None, max_length=40)


class StatusIn(BaseModel):
    reference: str = Field(min_length=4, max_length=16)
    token: str = Field(min_length=10, max_length=100)


@admin.get("/settings")
def get_settings(db: DB, ctx: Auth):
    return svc.get_settings_admin(db, ctx)


@admin.put("/settings")
def save_settings(body: SiteIn, db: DB, ctx: Auth):
    return svc.save_settings_admin(db, ctx, body.model_dump())


def _tenant(host: TenantHost) -> uuid.UUID:
    assert host.tenant_id is not None
    return host.tenant_id


@public.get("/site")
def site(db: DB, host: TenantHost):
    return svc.public_site(db, _tenant(host))


@public.get("/jobs")
def jobs(
    db: DB,
    host: TenantHost,
    q: Annotated[str | None, Query(max_length=100)] = None,
    department: Annotated[str | None, Query(max_length=100)] = None,
    location: Annotated[str | None, Query(max_length=120)] = None,
    page: PageNo = 1,
    page_size: PageSize = 20,
):
    return svc.public_jobs(
        db, _tenant(host), q=q, department=department, location=location, page=page, page_size=page_size
    )


@public.get("/jobs/{job_id}")
def job(job_id: uuid.UUID, db: DB, host: TenantHost):
    return svc.public_job(db, _tenant(host), job_id)


@public.get("/jobs/{job_id}/form")
def form(job_id: uuid.UUID, db: DB, host: TenantHost):
    """A signed form token; required to submit an application (spam protection)."""
    return svc.form_token(db, _tenant(host), job_id)


@public.post("/jobs/{job_id}/apply", status_code=201)
async def apply(
    job_id: uuid.UUID,
    request: Request,
    db: DB,
    host: TenantHost,
    background: BackgroundTasks,
    resume: Annotated[UploadFile, File()],
    first_name: Annotated[str, Form()],
    last_name: Annotated[str, Form()],
    email: Annotated[str, Form()],
    form_token: Annotated[str, Form()],
    phone: Annotated[str | None, Form()] = None,
    location: Annotated[str | None, Form()] = None,
    cover_note: Annotated[str | None, Form()] = None,
    consent: Annotated[bool, Form()] = False,
    website: Annotated[str | None, Form()] = None,
    channel: Annotated[str | None, Form()] = None,
):
    try:
        data = ApplicationIn(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone or None,
            location=location or None,
            cover_note=cover_note or None,
            consent=consent,
            form_token=form_token,
            website=website or None,
            channel=channel or None,
        )
    except ValidationError as exc:
        raise ValidationFailedError(
            "Please check the form",
            details=[{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()],
        ) from None
    content = await resume.read(svc.MAX_RESUME_BYTES + 1)
    if len(content) > svc.MAX_RESUME_BYTES:
        raise PayloadTooLargeError("The resume must be at most 5 MB")
    ip = request.client.host if request.client else None
    result, message = svc.apply(db, _tenant(host), job_id, data.model_dump(), content, resume.filename, ip=ip)
    if message is not None:
        background.add_task(deliver, message)
    return result


@public.post("/status")
def application_status(body: StatusIn, request: Request, db: DB, host: TenantHost):
    ip = request.client.host if request.client else None
    return svc.public_status(db, _tenant(host), body.reference, body.token, ip)
