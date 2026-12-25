import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, PlatformContext, require_platform, require_platform_step_up
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.dashboard import AuditLogOut
from app.schemas.platform import PlatformOverview, TenantDetail, TenantListItem, TenantStatusUpdate
from app.services import audit_service, platform_service, tenant_admin_service

# Served only on PLATFORM_HOSTS, to callers with an active platform membership.
router = APIRouter(prefix="/platform", tags=["platform"])

Reader = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_TENANTS_READ))]
Manager = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_TENANTS_MANAGE))]
# Phase 20: changing a company's access needs a recent second factor (step-up).
ManagerStepUp = Annotated[PlatformContext, Depends(require_platform_step_up(Perm.PLATFORM_TENANTS_MANAGE))]
AuditReader = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_AUDIT_READ))]


@router.get("/overview", response_model=PlatformOverview)
def overview(db: DB, _: Reader):
    return platform_service.overview(db)


@router.get("/tenants", response_model=Page[TenantListItem])
def list_tenants(
    db: DB,
    _: Reader,
    q: Annotated[str | None, Query(max_length=100, description="Name or subdomain")] = None,
    status: Literal["active", "inactive"] | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return platform_service.list_tenants(db, q=q, status=status, page=page, page_size=page_size)


@router.get("/tenants/{tenant_id}", response_model=TenantDetail)
def get_tenant(tenant_id: uuid.UUID, db: DB, _: Reader):
    return platform_service.get_tenant(db, tenant_id)


@router.get("/tenants/{tenant_id}/usage")
def tenant_usage(tenant_id: uuid.UUID, db: DB, ctx: Reader) -> dict:
    """Phase 17: counts only (employees, users, storage, API, background jobs, plan, limits, health).
    No employee data."""
    return tenant_admin_service.usage_report(db, ctx, tenant_id)


@router.get("/tenants/{tenant_id}/history", response_model=Page[AuditLogOut])
def tenant_history(
    tenant_id: uuid.UUID,
    db: DB,
    ctx: AuditReader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Phase 17: platform administration actions about this company or its subscription."""
    return tenant_admin_service.admin_history(db, ctx, tenant_id, page=page, page_size=page_size)


@router.patch("/tenants/{tenant_id}/status", response_model=TenantDetail)
def set_tenant_status(tenant_id: uuid.UUID, body: TenantStatusUpdate, db: DB, ctx: ManagerStepUp):
    """Activate or deactivate a company. Deactivation blocks sign-in and API access; no data is deleted."""
    return platform_service.set_status(db, ctx, tenant_id, body)


@router.get("/audit-logs", response_model=Page[AuditLogOut])
def platform_audit_logs(
    db: DB,
    _: AuditReader,
    action: Annotated[str | None, Query(max_length=60)] = None,
    resource_id: Annotated[str | None, Query(max_length=64)] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Platform-level events (platform-owner actions), not tenants' own audit trails."""
    return audit_service.list_logs(
        db,
        tenant_id=None,
        resource_type=None,
        resource_id=resource_id,
        action=action,
        created_from=created_from,
        created_to=created_to,
        page=page,
        page_size=page_size,
    )
