"""Grievance management (Phase 18): ``/grievances``. Employees raise and follow their own cases;
handlers (``grievances:manage``; confidential cases ``grievances:confidential`` or the assigned
handler) investigate and resolve. No reporting-line access. Core HR feature (no plan gate)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth
from app.services import grievance_service as svc

router = APIRouter(prefix="/grievances", tags=["grievances"])
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CategoryIn(_Strict):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    sla_days: int = Field(default=15, ge=1, le=365)
    sensitive: bool = False
    status: Literal["active", "inactive"] = "active"


class CaseIn(_Strict):
    category_id: uuid.UUID
    subject: str = Field(min_length=5, max_length=200)
    description: str = Field(min_length=20, max_length=10000)
    respondent_employee_id: uuid.UUID | None = None
    confidential: bool = False
    priority: Literal["low", "normal", "high", "urgent"] = "normal"


class Reason(_Strict):
    reason: str | None = Field(default=None, max_length=1000)


class ReopenIn(_Strict):
    reason: str = Field(min_length=5, max_length=1000)


class TransitionIn(_Strict):
    action: Literal["acknowledge", "investigate", "resolve", "close", "reject"]
    note: str | None = Field(default=None, max_length=5000)
    version: int | None = None


class AssignIn(_Strict):
    user_id: uuid.UUID | None = None


class CaseUpdate(_Strict):
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    confidential: bool | None = None


class MessageIn(_Strict):
    body: str = Field(min_length=1, max_length=5000)
    internal: bool = False


@router.get("/categories")
def categories(db: DB, ctx: Auth, include_inactive: bool = False):
    return svc.list_categories(db, ctx, include_inactive)


@router.post("/categories", status_code=status.HTTP_201_CREATED)
def create_category(body: CategoryIn, db: DB, ctx: Auth):
    return svc.save_category(db, ctx, body.model_dump())


@router.put("/categories/{category_id}")
def update_category(category_id: uuid.UUID, body: CategoryIn, db: DB, ctx: Auth):
    return svc.save_category(db, ctx, body.model_dump(), category_id)


@router.post("/cases", status_code=status.HTTP_201_CREATED)
def submit(body: CaseIn, db: DB, ctx: Auth):
    return svc.submit(db, ctx, body.model_dump())


@router.get("/mine")
def my_cases(db: DB, ctx: Auth, page: Page = 1, page_size: PageSize = 20):
    return svc.my_cases(db, ctx, page, page_size)


@router.get("/cases")
def list_cases(
    db: DB,
    ctx: Auth,
    status_: Annotated[
        str | None,
        Query(alias="status", pattern="^(submitted|acknowledged|investigating|resolved|closed|withdrawn|rejected)$"),
    ] = None,
    category_id: uuid.UUID | None = None,
    priority: Literal["low", "normal", "high", "urgent"] | None = None,
    assigned_to_me: bool = False,
    overdue: bool = False,
    page: Page = 1,
    page_size: PageSize = 20,
):
    """Handler queue. Confidential cases appear only for confidential handlers or their assignee."""
    return svc.list_cases(
        db,
        ctx,
        status=status_,
        category_id=category_id,
        priority=priority,
        assigned_to_me=assigned_to_me,
        overdue=overdue,
        page=page,
        page_size=page_size,
    )


@router.get("/report")
def report(db: DB, ctx: Auth):
    return svc.report(db, ctx)


@router.get("/handlers")
def handlers(db: DB, ctx: Auth, confidential: bool = False):
    return svc.handlers(db, ctx, confidential)


@router.get("/cases/{case_id}")
def get_case(case_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get(db, ctx, case_id)


@router.patch("/cases/{case_id}")
def update_case(case_id: uuid.UUID, body: CaseUpdate, db: DB, ctx: Auth):
    return svc.update_case(db, ctx, case_id, body.model_dump(exclude_unset=True))


@router.post("/cases/{case_id}/transition")
def transition(case_id: uuid.UUID, body: TransitionIn, db: DB, ctx: Auth):
    return svc.transition(db, ctx, case_id, body.action, body.note, body.version)


@router.post("/cases/{case_id}/assign")
def assign(case_id: uuid.UUID, body: AssignIn, db: DB, ctx: Auth):
    return svc.assign(db, ctx, case_id, body.user_id)


@router.post("/cases/{case_id}/messages", status_code=status.HTTP_201_CREATED)
def message(case_id: uuid.UUID, body: MessageIn, db: DB, ctx: Auth):
    return svc.add_message(db, ctx, case_id, body.body, body.internal)


@router.post("/cases/{case_id}/withdraw")
def withdraw(case_id: uuid.UUID, body: Reason, db: DB, ctx: Auth):
    return svc.withdraw(db, ctx, case_id, body.reason)


@router.post("/cases/{case_id}/reopen")
def reopen(case_id: uuid.UUID, body: ReopenIn, db: DB, ctx: Auth):
    return svc.reopen(db, ctx, case_id, body.reason)
