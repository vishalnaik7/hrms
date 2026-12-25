"""People analytics (``analytics.people_analytics``): aggregated, descriptive figures only."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import PEOPLE_ANALYTICS
from app.core.permissions import Perm
from app.schemas.analytics import AnalyticsOut
from app.services import analytics_service

router = APIRouter(
    prefix="/people-analytics",
    tags=["analytics"],
    dependencies=[Depends(require_feature(PEOPLE_ANALYTICS)), Depends(require(Perm.ANALYTICS_READ))],
)


@router.get("", response_model=AnalyticsOut)
def people_analytics(
    db: DB,
    ctx: Auth,
    start: date | None = None,
    end: date | None = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
):
    return analytics_service.people(db, ctx, start=start, end=end, department_id=department_id, location_id=location_id)
