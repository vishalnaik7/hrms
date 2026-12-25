"""Onboarding and offboarding checklists, and the caller's own tasks."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require_feature
from app.billing.features import OFFBOARDING, ONBOARDING
from app.schemas.checklist import (
    FinalizeRequest,
    MyTask,
    OffboardingCreate,
    OnboardingCreate,
    RecordDetail,
    RecordSummary,
    RecordUpdate,
    TaskUpdate,
    TaskWrite,
)
from app.schemas.common import Page
from app.services import checklist_service as svc

StatusFilter = Annotated[str | None, Query(pattern=r"^(open|not_started|in_progress|completed|cancelled)$")]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def _router(kind: svc.Kind, feature: str, create_model: type) -> APIRouter:
    router = APIRouter(prefix=f"/{kind.name}", tags=[kind.name], dependencies=[Depends(require_feature(feature))])
    write = [Depends(require_feature(feature, write=True))]

    @router.get("", response_model=Page[RecordSummary])
    def list_records(
        db: DB,
        ctx: Auth,
        status: StatusFilter = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
        overdue_only: bool = False,
        page: PageNo = 1,
        page_size: PageSize = 25,
    ):
        return svc.list_records(
            db, ctx, kind, status=status, q=q, overdue_only=overdue_only, page=page, page_size=page_size
        )

    @router.post("", response_model=RecordDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
    def create_record(body: create_model, db: DB, ctx: Auth):  # type: ignore[valid-type]
        return svc.create_record(db, ctx, kind, body)

    @router.get("/{record_id}", response_model=RecordDetail)
    def get_record(record_id: uuid.UUID, db: DB, ctx: Auth):
        return svc.get_record(db, ctx, kind, record_id)

    @router.patch("/{record_id}", response_model=RecordDetail, dependencies=write)
    def update_record(record_id: uuid.UUID, body: RecordUpdate, db: DB, ctx: Auth):
        return svc.update_record(db, ctx, kind, record_id, body)

    @router.post(
        "/{record_id}/tasks", response_model=RecordDetail, status_code=status.HTTP_201_CREATED, dependencies=write
    )
    def add_task(record_id: uuid.UUID, body: TaskWrite, db: DB, ctx: Auth):
        return svc.add_task(db, ctx, kind, record_id, body)

    @router.patch("/tasks/{task_id}", response_model=RecordDetail, dependencies=write)
    def update_task(task_id: uuid.UUID, body: TaskUpdate, db: DB, ctx: Auth):
        """Managers change anything; a task's owner may mark it done or not done."""
        return svc.update_task(db, ctx, kind, task_id, body)

    return router


onboarding = _router(svc.ONBOARDING, ONBOARDING, OnboardingCreate)
offboarding = _router(svc.OFFBOARDING, OFFBOARDING, OffboardingCreate)


@offboarding.post(
    "/{record_id}/finalize",
    response_model=RecordDetail,
    dependencies=[Depends(require_feature(OFFBOARDING, write=True))],
)
def finalize(record_id: uuid.UUID, body: FinalizeRequest, db: DB, ctx: Auth):
    """Explicitly finish an offboarding: employment status becomes *exited*; the account is
    deactivated only when asked (and allowed). Requires every task to be done or cancelled."""
    return svc.finalize(db, ctx, record_id, body)


tasks = APIRouter(prefix="/tasks", tags=["tasks"])


@tasks.get("/mine", response_model=list[MyTask])
def my_tasks(db: DB, ctx: Auth, include_done: bool = False):
    """Onboarding and offboarding tasks assigned to the signed-in user."""
    return svc.my_tasks(db, ctx, include_done=include_done)
