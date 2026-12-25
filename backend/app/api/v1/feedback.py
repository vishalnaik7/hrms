"""Continuous feedback (``/feedback``) and employee–manager 1:1 meetings (``/one-on-ones``),
Phase 18. Gated by the performance-reviews feature; relationships and visibility are checked in
the services. Feedback never drives pay, promotion or employment decisions."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import PERF_REVIEWS
from app.services import feedback_service, one_on_one_service
from app.services.workflow_service import company_today

feedback = APIRouter(prefix="/feedback", tags=["feedback"], dependencies=[Depends(require_feature(PERF_REVIEWS))])
one_on_ones = APIRouter(
    prefix="/one-on-ones", tags=["one-on-ones"], dependencies=[Depends(require_feature(PERF_REVIEWS))]
)
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FeedbackIn(_Strict):
    recipient_employee_id: uuid.UUID
    kind: Literal["praise", "constructive", "general"]
    visibility: Literal["shared", "manager_only"] = "shared"
    body: str = Field(min_length=3, max_length=4000)
    request_id: uuid.UUID | None = None


class RequestIn(_Strict):
    responder_user_id: uuid.UUID
    subject_employee_id: uuid.UUID | None = None
    message: str | None = Field(default=None, max_length=1000)
    due_date: date | None = None


class Removal(_Strict):
    reason: str = Field(min_length=5, max_length=500)


@feedback.post("", status_code=status.HTTP_201_CREATED)
def give(body: FeedbackIn, db: DB, ctx: Auth):
    return feedback_service.give(db, ctx, body.model_dump())


@feedback.get("")
def list_feedback(
    db: DB,
    ctx: Auth,
    scope: Literal["received", "given", "team", "all"] = "received",
    employee_id: uuid.UUID | None = None,
    kind: Literal["praise", "constructive", "general"] | None = None,
    page: Page = 1,
    page_size: PageSize = 20,
):
    return feedback_service.list_feedback(
        db, ctx, scope=scope, employee_id=employee_id, kind=kind, page=page, page_size=page_size
    )


@feedback.get("/summary")
def summary(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None):
    return feedback_service.summary(db, ctx, employee_id)


@feedback.get("/colleagues")
def colleagues(db: DB, ctx: Auth, q: Annotated[str | None, Query(max_length=100)] = None):
    return feedback_service.colleagues(db, ctx, q)


@feedback.post("/requests", status_code=status.HTTP_201_CREATED)
def create_request(body: RequestIn, db: DB, ctx: Auth):
    return feedback_service.create_request(db, ctx, body.model_dump(), company_today(db, ctx.tenant_id))


@feedback.get("/requests")
def list_requests(
    db: DB,
    ctx: Auth,
    direction: Literal["incoming", "outgoing"] = "incoming",
    status_: Annotated[str | None, Query(alias="status", pattern="^(open|completed|declined|cancelled)$")] = None,
    page: Page = 1,
    page_size: PageSize = 20,
):
    return feedback_service.list_requests(db, ctx, direction=direction, status=status_, page=page, page_size=page_size)


@feedback.post("/requests/{request_id}/decline")
def decline(request_id: uuid.UUID, db: DB, ctx: Auth):
    return feedback_service.close_request(db, ctx, request_id, "decline")


@feedback.post("/requests/{request_id}/cancel")
def cancel_request(request_id: uuid.UUID, db: DB, ctx: Auth):
    return feedback_service.close_request(db, ctx, request_id, "cancel")


@feedback.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(entry_id: uuid.UUID, body: Removal, db: DB, ctx: Auth):
    feedback_service.remove(db, ctx, entry_id, body.reason)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 1:1 meetings ------------------------------------------------------------------------------------


class AgendaItem(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    text: str = Field(min_length=1, max_length=300)
    done: bool = False
    added_by: str | None = Field(default=None, max_length=64)


class MeetingIn(_Strict):
    with_employee_id: uuid.UUID
    scheduled_at: datetime
    duration_minutes: int = Field(default=30, ge=5, le=480)
    recurrence: Literal["none", "weekly", "biweekly", "monthly"] = "none"
    title: str | None = Field(default=None, min_length=2, max_length=150)
    agenda: list[AgendaItem] = Field(default_factory=list, max_length=30)


class MeetingPatch(_Strict):
    scheduled_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    recurrence: Literal["none", "weekly", "biweekly", "monthly"] | None = None
    title: str | None = Field(default=None, min_length=2, max_length=150)
    agenda: list[AgendaItem] | None = Field(default=None, max_length=30)
    shared_notes: str | None = Field(default=None, max_length=20000)
    follow_up_date: date | None = None
    version: int | None = None


class NoteIn(_Strict):
    body: str | None = Field(default=None, max_length=20000)


class ItemIn(_Strict):
    title: str = Field(min_length=2, max_length=300)
    owner_employee_id: uuid.UUID | None = None
    due_date: date | None = None


class ItemDone(_Strict):
    done: bool


class CompleteIn(_Strict):
    follow_up_date: date | None = None


class CancelIn(_Strict):
    series: bool = False


def _dump(body: BaseModel, **kw: Any) -> dict[str, Any]:
    return body.model_dump(**kw)


@one_on_ones.post("", status_code=status.HTTP_201_CREATED)
def create_meeting(body: MeetingIn, db: DB, ctx: Auth):
    return one_on_one_service.create(db, ctx, _dump(body))


@one_on_ones.get("")
def list_meetings(
    db: DB,
    ctx: Auth,
    scope: Literal["upcoming", "past", "all", "company"] = "upcoming",
    with_employee_id: uuid.UUID | None = None,
    page: Page = 1,
    page_size: PageSize = 20,
):
    return one_on_one_service.list_meetings(
        db, ctx, scope=scope, with_employee_id=with_employee_id, page=page, page_size=page_size
    )


@one_on_ones.get("/{meeting_id}")
def get_meeting(meeting_id: uuid.UUID, db: DB, ctx: Auth):
    return one_on_one_service.get(db, ctx, meeting_id)


@one_on_ones.patch("/{meeting_id}")
def update_meeting(meeting_id: uuid.UUID, body: MeetingPatch, db: DB, ctx: Auth):
    return one_on_one_service.update(db, ctx, meeting_id, _dump(body, exclude_unset=True))


@one_on_ones.put("/{meeting_id}/private-note")
def private_note(meeting_id: uuid.UUID, body: NoteIn, db: DB, ctx: Auth):
    """The caller's own private note; visible to nobody else."""
    return one_on_one_service.save_private_note(db, ctx, meeting_id, body.body)


@one_on_ones.post("/{meeting_id}/action-items", status_code=status.HTTP_201_CREATED)
def add_item(meeting_id: uuid.UUID, body: ItemIn, db: DB, ctx: Auth):
    return one_on_one_service.add_item(db, ctx, meeting_id, _dump(body))


@one_on_ones.post("/action-items/{item_id}")
def set_item_done(item_id: uuid.UUID, body: ItemDone, db: DB, ctx: Auth):
    return one_on_one_service.set_item_done(db, ctx, item_id, body.done)


@one_on_ones.post("/{meeting_id}/complete")
def complete(meeting_id: uuid.UUID, body: CompleteIn, db: DB, ctx: Auth):
    return one_on_one_service.complete(db, ctx, meeting_id, body.follow_up_date)


@one_on_ones.post("/{meeting_id}/cancel")
def cancel(meeting_id: uuid.UUID, body: CancelIn, db: DB, ctx: Auth):
    return one_on_one_service.cancel(db, ctx, meeting_id, body.series)
