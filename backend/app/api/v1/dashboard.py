import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, Auth, AuthContext, require, require_feature
from app.billing.features import EMPLOYEE_DIRECTORY
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.dashboard import AuditLogOut, CompanyDashboard, SelfDashboard, TeamDashboard
from app.services import audit_service, dashboard_service

router = APIRouter(tags=["dashboard"])


@router.get(
    "/dashboard/company", response_model=CompanyDashboard, dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))]
)
def company(db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.DASHBOARD_ORG))]):
    return dashboard_service.company_dashboard(db, ctx)


@router.get(
    "/dashboard/team", response_model=TeamDashboard, dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))]
)
def team(db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.DASHBOARD_TEAM))]):
    return dashboard_service.team_dashboard(db, ctx)


@router.get("/dashboard/me", response_model=SelfDashboard, dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))])
def me(db: DB, ctx: Auth):
    return dashboard_service.self_dashboard(db, ctx)


@router.get("/audit-logs", response_model=Page[AuditLogOut], tags=["audit"])
def audit_logs(
    db: DB,
    ctx: Annotated[AuthContext, Depends(require(Perm.AUDIT_READ))],
    resource_type: Annotated[str | None, Query(max_length=60)] = None,
    resource_id: Annotated[str | None, Query(max_length=64)] = None,
    action: Annotated[str | None, Query(max_length=60)] = None,
    actor_user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    category: Annotated[
        Literal[
            "authentication",
            "access",
            "employees",
            "payroll",
            "workflows",
            "integrations",
            "administration",
            "approvals",
            "exports",
        ]
        | None,
        Query(),
    ] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return audit_service.list_logs(
        db,
        tenant_id=ctx.tenant_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        actor_user_id=actor_user_id,
        created_from=created_from,
        created_to=created_to,
        category=category,
        q=q,
        page=page,
        page_size=page_size,
    )
