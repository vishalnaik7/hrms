"""Leave types and policies, balances, requests, approvals and the team calendar."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.api.v1.attendance import csv_response
from app.billing.features import LEAVE
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError, ValidationFailedError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.leave import (
    BalanceAdjustment,
    BalanceOut,
    LeaveDecision,
    LeavePolicyOut,
    LeavePolicyWrite,
    LeavePreview,
    LeaveRequestCreate,
    LeaveRequestOut,
    LeaveTypeOut,
    LeaveTypeUpdate,
    LeaveTypeWrite,
    LedgerEntry,
    TeamCalendar,
)
from app.schemas.time import ApprovalOut
from app.services import leave_service, leave_year_service

P = Perm
ANY_LEAVE = (P.LEAVE_REQUEST, P.LEAVE_READ_ALL, P.LEAVE_APPROVE, P.LEAVE_MANAGE)
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]

router = APIRouter(
    prefix="/leave", tags=["leave"], dependencies=[Depends(require_feature(LEAVE)), Depends(require_any(*ANY_LEAVE))]
)
write = [Depends(require_feature(LEAVE, write=True))]
manage = [Depends(require(P.LEAVE_MANAGE)), *write]


@router.get("/types", response_model=list[LeaveTypeOut])
def list_types(db: DB, ctx: Auth, include_inactive: bool = False):
    return leave_service.list_types(db, ctx, include_inactive=include_inactive and ctx.has(P.LEAVE_MANAGE))


@router.post("/types", response_model=LeaveTypeOut, status_code=status.HTTP_201_CREATED, dependencies=manage)
def create_type(
    db: DB,
    ctx: Auth,
    leave_type: Annotated[LeaveTypeWrite, Body()],
    policy: Annotated[LeavePolicyWrite | None, Body()] = None,
):
    return leave_service.create_type(db, ctx, leave_type, policy)


@router.patch("/types/{type_id}", response_model=LeaveTypeOut, dependencies=manage)
def update_type(type_id: uuid.UUID, body: LeaveTypeUpdate, db: DB, ctx: Auth):
    return leave_service.update_type(db, ctx, type_id, body)


@router.get("/types/{type_id}/policies", response_model=list[LeavePolicyOut])
def list_policies(type_id: uuid.UUID, db: DB, ctx: Auth):
    return leave_service.list_policies(db, ctx, type_id)


@router.post(
    "/types/{type_id}/policies", response_model=LeavePolicyOut, status_code=status.HTTP_201_CREATED, dependencies=manage
)
def add_policy(type_id: uuid.UUID, body: LeavePolicyWrite, db: DB, ctx: Auth):
    return leave_service.add_policy(db, ctx, type_id, body)


@router.get("/balances", response_model=list[BalanceOut])
def balances(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None):
    return leave_service.balances(db, ctx, employee_id)


@router.get("/ledger", response_model=list[LedgerEntry])
def ledger(db: DB, ctx: Auth, employee_id: uuid.UUID, leave_type_id: uuid.UUID):
    return leave_service.ledger(db, ctx, employee_id, leave_type_id)


@router.post("/balances/adjust", response_model=list[BalanceOut], dependencies=manage)
def adjust(body: BalanceAdjustment, db: DB, ctx: Auth):
    return leave_service.adjust_balance(db, ctx, body)


@router.post("/requests/preview", response_model=LeavePreview)
def preview(body: LeaveRequestCreate, db: DB, ctx: Auth):
    return leave_service.preview(db, ctx, body)


@router.post("/requests", response_model=LeaveRequestOut, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_request(body: LeaveRequestCreate, db: DB, ctx: Auth):
    return leave_service.create_request(db, ctx, body)


@router.get("/requests", response_model=Page[LeaveRequestOut])
def list_requests(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Annotated[str | None, Query(max_length=20)] = None,
    employee_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return leave_service.list_requests(
        db, ctx, mine=mine, status=status, employee_id=employee_id, start=start, end=end, page=page, page_size=page_size
    )


@router.get("/requests/{request_id}", response_model=LeaveRequestOut)
def get_request(request_id: uuid.UUID, db: DB, ctx: Auth):
    return leave_service.get_request(db, ctx, request_id)


@router.post("/requests/{request_id}/decision", response_model=LeaveRequestOut, dependencies=write)
def decide(request_id: uuid.UUID, body: LeaveDecision, db: DB, ctx: Auth):
    return leave_service.decide(db, ctx, request_id, body)


@router.post("/requests/{request_id}/cancel", response_model=LeaveRequestOut, dependencies=write)
def cancel(
    request_id: uuid.UUID, db: DB, ctx: Auth, comment: Annotated[str | None, Body(embed=True, max_length=1000)] = None
):
    return leave_service.cancel(db, ctx, request_id, comment)


@router.get("/requests/{request_id}/history", response_model=list[ApprovalOut])
def history(request_id: uuid.UUID, db: DB, ctx: Auth):
    return leave_service.history(db, ctx, request_id)


@router.get("/calendar", response_model=TeamCalendar)
def calendar(db: DB, ctx: Auth, start: date, end: date):
    return leave_service.team_calendar(db, ctx, start, end)


@router.get("/export.csv", dependencies=[Depends(require_any(P.LEAVE_READ_ALL, P.LEAVE_APPROVE))])
def export(db: DB, ctx: Auth, start: date, end: date):
    if (end - start).days > 366 or end < start:
        raise ValidationFailedError("Choose a range of at most one year")
    return csv_response(f"leave-{start}-{end}.csv", leave_service.export_rows(db, ctx, start, end))


@router.post("/requests/{request_id}/attachment", response_model=LeaveRequestOut, dependencies=write)
async def add_attachment(request_id: uuid.UUID, db: DB, ctx: Auth, file: Annotated[UploadFile, File()]):
    """PDF, PNG, JPEG or WebP up to 5 MB (checked by content), on one's own pending request."""
    limit = get_settings().receipt_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return leave_service.attach(db, ctx, request_id, data=data, filename=file.filename)


@router.get("/requests/{request_id}/attachment")
def read_attachment(request_id: uuid.UUID, db: DB, ctx: Auth):
    content, content_type, filename = leave_service.read_attachment(db, ctx, request_id)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- Phase 18: leave year and accrual administration -------------------------------------------


class LeaveYearConfigIn(BaseModel):
    start_month: int = Field(ge=1, le=12)
    effective_from: date
    note: str | None = Field(default=None, max_length=500)


@router.get("/year")
def leave_year(db: DB, ctx: Auth):
    """The current and next leave year, the configurations and the history of leave years."""
    return leave_year_service.overview(db, ctx)


@router.post("/year/configs", status_code=status.HTTP_201_CREATED, dependencies=manage)
def add_leave_year_config(body: LeaveYearConfigIn, db: DB, ctx: Auth):
    return leave_year_service.add_config(db, ctx, body.start_month, body.effective_from, body.note)


@router.delete("/year/configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=manage)
def delete_leave_year_config(config_id: uuid.UUID, db: DB, ctx: Auth):
    leave_year_service.delete_config(db, ctx, config_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/accruals/run", dependencies=manage)
def run_accruals(db: DB, ctx: Auth):
    """Run the leave jobs now (only periods not yet credited are credited)."""
    return leave_service.run_now(db, ctx)


@router.get("/accruals/runs", dependencies=[Depends(require(P.LEAVE_MANAGE))])
def accrual_runs(db: DB, ctx: Auth, page: PageNo = 1, page_size: PageSize = 20):
    return leave_service.accrual_runs(db, ctx, page, page_size)


@router.get("/accruals/history")
def accrual_history(
    db: DB,
    ctx: Auth,
    employee_id: uuid.UUID | None = None,
    leave_type_id: uuid.UUID | None = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    """Accrual history (entitled vs credited, capped periods) of one's own record or, with leave
    visibility, of a team member or anyone."""
    target = employee_id or ctx.employee_id
    if target is None:
        raise ValidationFailedError("Choose an employee")
    return leave_service.accrual_history(db, ctx, target, leave_type_id, page, page_size)
