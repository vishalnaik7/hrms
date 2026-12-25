"""Unified enterprise dashboard (Phase 11): cross-module metrics for management, with filters,
drill-down links and a CSV export of exactly what the viewer can see."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Response

from app.api.deps import DB, Auth, require
from app.core.permissions import Perm
from app.schemas.enterprise_dashboard import DashboardOut
from app.services import audit_service
from app.services import enterprise_dashboard_service as svc

router = APIRouter(prefix="/enterprise-dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
def get_dashboard(
    db: DB,
    ctx: Auth,
    start: date | None = None,
    end: date | None = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
):
    return svc.dashboard(db, ctx, svc.resolve_filters(db, ctx, start, end, department_id, location_id))


@router.get("/export", dependencies=[Depends(require(Perm.REPORTS_EXPORT))])
def export_dashboard(
    db: DB,
    ctx: Auth,
    start: date | None = None,
    end: date | None = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
):
    f = svc.resolve_filters(db, ctx, start, end, department_id, location_id)
    body = svc.export_csv(svc.dashboard(db, ctx, f))
    audit_service.record(
        db,
        ctx=ctx,
        action="enterprise_dashboard.exported",
        resource_type="enterprise_dashboard",
        resource_id=None,
        metadata={"start": f.start.isoformat(), "end": f.end.isoformat()},
    )
    db.commit()
    return Response(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="enterprise-dashboard-{f.start}-{f.end}.csv"'},
    )
