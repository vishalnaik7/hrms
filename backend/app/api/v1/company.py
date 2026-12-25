from typing import Annotated

from fastapi import APIRouter, Depends, File, Response, UploadFile

from app.api.deps import DB, AuthContext, require, require_any
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.permissions import Perm
from app.schemas.company import CompanyProfileOut, CompanyProfileUpdate, CompanySettings, CompanySettingsUpdate
from app.schemas.dashboard import AdminOverview
from app.services import company_service, dashboard_service
from app.tenancy.resolver import TenantHost

router = APIRouter(prefix="/company", tags=["company"])

Reader = Annotated[AuthContext, Depends(require(Perm.ORG_READ))]
ProfileManager = Annotated[AuthContext, Depends(require(Perm.ORG_SETTINGS_MANAGE))]
Administrator = Annotated[
    AuthContext,
    Depends(
        require_any(
            Perm.USERS_READ,
            Perm.ORG_SETTINGS_MANAGE,
            Perm.ORG_DEPARTMENTS_MANAGE,
            Perm.ORG_LOCATIONS_MANAGE,
            Perm.ORG_TEAMS_MANAGE,
            Perm.ROLES_READ,
        )
    ),
]


@router.get("/profile", response_model=CompanyProfileOut)
def get_profile(db: DB, ctx: Reader):
    """The company's profile. Readable by every member, since clients need the timezone and currency."""
    return company_service.get_profile(db, ctx)


@router.patch("/profile", response_model=CompanyProfileOut)
def update_profile(body: CompanyProfileUpdate, db: DB, ctx: ProfileManager):
    return company_service.update_profile(db, ctx, body)


@router.get("/settings", response_model=CompanySettings)
def get_settings_(db: DB, ctx: Reader):
    """Typed company settings (language, date and time formats, ...), with defaults applied."""
    return company_service.load_settings(db, ctx.tenant_id)


@router.patch("/settings", response_model=CompanySettings)
def update_settings(body: CompanySettingsUpdate, db: DB, ctx: ProfileManager):
    return company_service.update_settings(db, ctx, body)


async def _read_upload(file: UploadFile, limit: int) -> bytes:
    # Read at most one byte past the limit, so an oversized upload is never held in full.
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // 1024} KB")
    return data


@router.post("/logo", response_model=CompanyProfileOut)
async def upload_logo(db: DB, ctx: ProfileManager, file: Annotated[UploadFile, File()]) -> CompanyProfileOut:
    """Upload a PNG, JPEG or WebP logo (max 512 KB). SVG is not accepted."""
    data = await _read_upload(file, get_settings().logo_max_bytes)
    return company_service.upload_logo(db, ctx, data, file.filename)


@router.delete("/logo", response_model=CompanyProfileOut)
def remove_logo(db: DB, ctx: ProfileManager):
    return company_service.remove_logo(db, ctx)


@router.get("/logo", response_class=Response, responses={200: {"content": {"image/png": {}}}})
def get_logo(db: DB, host: TenantHost) -> Response:
    """The company's logo, public on the company's own host (shown on the sign-in page)."""
    assert host.tenant_id is not None
    data, content_type, etag = company_service.read_logo(db, host.tenant_id)
    return Response(
        content=data,
        media_type=content_type,
        headers={
            # URLs carry the file id (?v=...), so a new logo is a new URL.
            "Cache-Control": "public, max-age=86400",
            "ETag": f'"{etag}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/overview", response_model=AdminOverview)
def admin_overview(db: DB, ctx: Administrator):
    """Administration overview: users, invitations, structure gaps, usage and recent changes."""
    return dashboard_service.admin_overview(db, ctx)
