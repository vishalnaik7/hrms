"""Phase 17 company APIs: cost centres and dated organisation changes (``/org``), privacy
requests, legal holds and data classification (``/privacy``), and employee data-access history."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.billing.features import ORG_STRUCTURE
from app.core.permissions import Perm
from app.models.governance import ORG_CHANGE_STATUSES, PRIVACY_STATUSES
from app.schemas.common import Page
from app.schemas.governance import (
    AccessHistoryEntry,
    ClassifiedField,
    CostCenterOut,
    CostCenterUpdate,
    CostCenterWrite,
    DepartmentCostCenter,
    LegalHoldOut,
    LegalHoldRelease,
    LegalHoldWrite,
    OrgChangeBatch,
    OrgChangeBatchOut,
    OrgChangeOut,
    PrivacyRequestOut,
    PrivacyRequestUpdate,
    PrivacyRequestWrite,
)
from app.services import governance_service, org_admin_service

org = APIRouter(prefix="/org", tags=["org structure"], dependencies=[Depends(require_feature(ORG_STRUCTURE))])
WRITE = [Depends(require_feature(ORG_STRUCTURE, write=True))]


@org.get("/cost-centers", response_model=list[CostCenterOut], dependencies=[Depends(require(Perm.ORG_READ))])
def list_cost_centers(db: DB, ctx: Auth, include_inactive: bool = False):
    return org_admin_service.list_cost_centers(db, ctx, include_inactive=include_inactive)


@org.post(
    "/cost-centers",
    response_model=CostCenterOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE, Depends(require(Perm.ORG_CHANGES_MANAGE))],
)
def create_cost_center(body: CostCenterWrite, db: DB, ctx: Auth):
    return org_admin_service.create_cost_center(db, ctx, body)


@org.patch(
    "/cost-centers/{cost_center_id}",
    response_model=CostCenterOut,
    dependencies=[*WRITE, Depends(require(Perm.ORG_CHANGES_MANAGE))],
)
def update_cost_center(cost_center_id: uuid.UUID, body: CostCenterUpdate, db: DB, ctx: Auth):
    return org_admin_service.update_cost_center(db, ctx, cost_center_id, body)


@org.put(
    "/departments/{department_id}/cost-center",
    response_model=CostCenterOut | None,
    dependencies=[*WRITE, Depends(require(Perm.ORG_CHANGES_MANAGE))],
)
def set_department_cost_center(department_id: uuid.UUID, body: DepartmentCostCenter, db: DB, ctx: Auth):
    return org_admin_service.set_department_cost_center(db, ctx, department_id, body.cost_center_id)


@org.get("/changes", response_model=Page[OrgChangeOut], dependencies=[Depends(require(Perm.ORG_CHANGES_MANAGE))])
def list_changes(
    db: DB,
    ctx: Auth,
    status_: Annotated[Literal[ORG_CHANGE_STATUSES] | None, Query(alias="status")] = None,  # type: ignore[valid-type]
    employee_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Company-wide organisation change history (scheduled, applied, cancelled, failed)."""
    return org_admin_service.list_changes(
        db,
        ctx,
        status=status_,
        employee_id=employee_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@org.post(
    "/changes",
    response_model=OrgChangeBatchOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE, Depends(require(Perm.ORG_CHANGES_MANAGE))],
)
def submit_changes(body: OrgChangeBatch, db: DB, ctx: Auth):
    """Schedule one or many transfers (up to 500). All-or-nothing validation; changes dated today
    are applied at once, later ones on their date by the worker."""
    return org_admin_service.submit(db, ctx, body)


@org.post(
    "/changes/{change_id}/cancel",
    response_model=OrgChangeOut,
    dependencies=[*WRITE, Depends(require(Perm.ORG_CHANGES_MANAGE))],
)
def cancel_change(change_id: uuid.UUID, db: DB, ctx: Auth):
    return org_admin_service.cancel(db, ctx, change_id)


privacy = APIRouter(prefix="/privacy", tags=["privacy"])


@privacy.get(
    "/classification",
    response_model=list[ClassifiedField],
    dependencies=[Depends(require_any(Perm.AUDIT_READ, Perm.PRIVACY_MANAGE))],
)
def classification(ctx: Auth):
    return governance_service.classification(ctx)


@privacy.get("/requests", response_model=Page[PrivacyRequestOut], dependencies=[Depends(require(Perm.PRIVACY_MANAGE))])
def list_requests(
    db: DB,
    ctx: Auth,
    status_: Annotated[Literal[PRIVACY_STATUSES] | None, Query(alias="status")] = None,  # type: ignore[valid-type]
    open_only: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return governance_service.list_requests(
        db, ctx, status=status_, open_only=open_only, page=page, page_size=page_size
    )


@privacy.post(
    "/requests",
    response_model=PrivacyRequestOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Perm.PRIVACY_MANAGE))],
)
def create_request(body: PrivacyRequestWrite, db: DB, ctx: Auth):
    return governance_service.create_request(db, ctx, body)


@privacy.patch(
    "/requests/{request_id}", response_model=PrivacyRequestOut, dependencies=[Depends(require(Perm.PRIVACY_MANAGE))]
)
def update_request(request_id: uuid.UUID, body: PrivacyRequestUpdate, db: DB, ctx: Auth):
    return governance_service.update_request(db, ctx, request_id, body)


@privacy.get("/legal-holds", response_model=list[LegalHoldOut], dependencies=[Depends(require(Perm.PRIVACY_MANAGE))])
def list_holds(db: DB, ctx: Auth, include_released: bool = False):
    return governance_service.list_holds(db, ctx, include_released=include_released)


@privacy.post(
    "/legal-holds",
    response_model=LegalHoldOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Perm.PRIVACY_MANAGE))],
)
def place_hold(body: LegalHoldWrite, db: DB, ctx: Auth):
    return governance_service.place_hold(db, ctx, body)


@privacy.post(
    "/legal-holds/{hold_id}/release", response_model=LegalHoldOut, dependencies=[Depends(require(Perm.PRIVACY_MANAGE))]
)
def release_hold(hold_id: uuid.UUID, body: LegalHoldRelease, db: DB, ctx: Auth):
    return governance_service.release_hold(db, ctx, hold_id, body)


@privacy.get(
    "/employees/{employee_id}/access-history",
    response_model=Page[AccessHistoryEntry],
    dependencies=[Depends(require(Perm.AUDIT_READ))],
)
def access_history(
    employee_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Who viewed, revealed, exported or changed this employee's records, and when (no values)."""
    return governance_service.access_history(db, ctx, employee_id, page=page, page_size=page_size)
