"""Employee timeline (Strength plan: ``strength.employee_timeline``)."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, Auth, require_any, require_feature
from app.billing.features import TIMELINE
from app.core.errors import ConflictError
from app.core.permissions import Perm
from app.schemas.timeline import TimelinePage
from app.services import timeline_service

router = APIRouter(
    tags=["timeline"],
    dependencies=[
        Depends(require_feature(TIMELINE)),
        Depends(require_any(Perm.TIMELINE_READ, Perm.TIMELINE_READ_SELF)),
    ],
)

EventType = Literal[
    "employee", "employment", "document", "onboarding", "offboarding", "leave", "attendance", "asset", "travel"
]


def _page(
    db: DB,
    ctx: Auth,
    employee_id: uuid.UUID,
    types: list[EventType] | None,
    start: date | None,
    end: date | None,
    page: int,
    page_size: int,
) -> TimelinePage:
    return timeline_service.timeline(
        db, ctx, employee_id, types=list(types) if types else None, start=start, end=end, page=page, page_size=page_size
    )


@router.get("/employees/{employee_id}/timeline", response_model=TimelinePage)
def employee_timeline(
    employee_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    type: Annotated[list[EventType] | None, Query()] = None,
    start: date | None = None,
    end: date | None = None,
    page: Annotated[int, Query(ge=1, le=200)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 25,
):
    return _page(db, ctx, employee_id, type, start, end, page, page_size)


@router.get("/me/timeline", response_model=TimelinePage)
def my_timeline(
    db: DB,
    ctx: Auth,
    type: Annotated[list[EventType] | None, Query()] = None,
    start: date | None = None,
    end: date | None = None,
    page: Annotated[int, Query(ge=1, le=200)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 25,
):
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee record", code="no_employee_record")
    return _page(db, ctx, ctx.employee_id, type, start, end, page, page_size)
