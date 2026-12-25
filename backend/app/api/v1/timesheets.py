"""Weekly timesheets, approvals, lock date, billing rates and billable hours (Phase 18):
``/timesheets``. Gated by the projects add-on; time itself is logged on project tasks."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import PROJECTS
from app.core.http import file_response
from app.services import project_service, report_exports
from app.services import timesheet_service as svc
from app.services.workflow_service import company_today

router = APIRouter(prefix="/timesheets", tags=["timesheets"], dependencies=[Depends(require_feature(PROJECTS))])
Page = Annotated[int, Query(ge=1)]


class EntryIn(BaseModel):
    task_id: uuid.UUID
    work_date: date
    minutes: int = Field(ge=1, le=1440)
    note: str | None = Field(default=None, max_length=300)
    billable: bool | None = None


class EntryPatch(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=1440)
    note: str | None = Field(default=None, max_length=300)
    billable: bool | None = None


class SubmitIn(BaseModel):
    week_start: date
    version: int | None = None


class Decision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class Reopen(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class SettingsIn(BaseModel):
    lock_before: date | None = None


class RateIn(BaseModel):
    project_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    hourly_rate: Decimal = Field(gt=0, le=Decimal("9999999999"), max_digits=12, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_from: date


@router.get("/week")
def my_week(week_start: date, db: DB, ctx: Auth):
    """The caller's week: entries, per-day totals, status and whether it can still be changed."""
    return svc.my_week(db, ctx, week_start)


@router.get("/tasks")
def loggable_tasks(db: DB, ctx: Auth, q: Annotated[str | None, Query(max_length=100)] = None):
    return svc.loggable_tasks(db, ctx, q)


@router.post("/entries", status_code=status.HTTP_201_CREATED)
def add_entry(body: EntryIn, db: DB, ctx: Auth):
    project_service.log_time(
        db,
        ctx,
        body.task_id,
        body.minutes,
        body.work_date,
        body.note,
        company_today(db, ctx.tenant_id),
        billable=body.billable,
    )
    return svc.my_week(db, ctx, svc.week_of(body.work_date))


@router.patch("/entries/{entry_id}")
def update_entry(entry_id: uuid.UUID, body: EntryPatch, db: DB, ctx: Auth):
    return svc.update_entry(db, ctx, entry_id, body.model_dump(exclude_unset=True))


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.delete_entry(db, ctx, entry_id)


@router.post("/submit")
def submit(body: SubmitIn, db: DB, ctx: Auth):
    return svc.submit(db, ctx, body.week_start, body.version)


@router.get("")
def list_sheets(
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", pattern="^(draft|submitted|approved|rejected)$")] = None,
    week_start: date | None = None,
    employee_id: uuid.UUID | None = None,
    mine: bool = False,
    page: Page = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Own timesheets plus those the caller may review (reporting line or everyone)."""
    return svc.list_sheets(
        db,
        ctx,
        status=status_,
        week_start=week_start,
        employee_id=employee_id,
        mine=mine,
        page=page,
        page_size=page_size,
    )


@router.get("/settings")
def get_settings(db: DB, ctx: Auth):
    return svc.get_settings(db, ctx)


@router.put("/settings")
def save_settings(body: SettingsIn, db: DB, ctx: Auth):
    return svc.save_settings(db, ctx, body.lock_before)


@router.get("/rates")
def list_rates(db: DB, ctx: Auth, project_id: uuid.UUID | None = None):
    return svc.list_rates(db, ctx, project_id)


@router.post("/rates", status_code=status.HTTP_201_CREATED)
def create_rate(body: RateIn, db: DB, ctx: Auth):
    return svc.create_rate(db, ctx, body.model_dump())


@router.delete("/rates/{rate_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rate(rate_id: uuid.UUID, db: DB, ctx: Auth):
    svc.delete_rate(db, ctx, rate_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/billable")
def billable(
    db: DB,
    ctx: Auth,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    group_by: Literal["project", "employee", "client"] = "project",
    project_id: uuid.UUID | None = None,
    format: Literal["csv", "xlsx", "pdf"] | None = None,
):
    """Billable hours from approved timesheets only (amounts with ``projects:budget``)."""
    if format is None:
        return svc.billable_report(
            db, ctx, date_from=date_from, date_to=date_to, group_by=group_by, project_id=project_id
        )
    cols, rows = svc.billable_rows(
        db, ctx, date_from=date_from, date_to=date_to, group_by=group_by, project_id=project_id
    )
    data, _ = report_exports.write(format, "Billable hours (approved timesheets)", cols, rows, 10000)
    return file_response(data, report_exports.CONTENT_TYPES[format], f"billable-hours.{format}")


@router.get("/{sheet_id}")
def get_sheet(sheet_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_sheet(db, ctx, sheet_id)


@router.post("/{sheet_id}/decision")
def decide(sheet_id: uuid.UUID, body: Decision, db: DB, ctx: Auth):
    return svc.decide(db, ctx, sheet_id, body.approve, body.comment)


@router.post("/{sheet_id}/reopen")
def reopen(sheet_id: uuid.UUID, body: Reopen, db: DB, ctx: Auth):
    return svc.reopen(db, ctx, sheet_id, body.reason)
