"""Employee experience: company polls and colleague recognition."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Query, Response, status

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.billing.features import POLLS, RECOGNITION
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.experience import (
    CategoryOut,
    CategoryWrite,
    ModerationIn,
    ModerationOut,
    PollOut,
    PollResponseRow,
    PollWrite,
    RecognitionOut,
    RecognitionWrite,
    ReportIn,
    VoteIn,
)
from app.services import poll_service, recognition_service

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]

polls = APIRouter(
    prefix="/company/polls",
    tags=["polls"],
    dependencies=[Depends(require_feature(POLLS)), Depends(require_any(Perm.POLLS_VOTE, Perm.POLLS_MANAGE))],
)
poll_write = [Depends(require_feature(POLLS, write=True))]
manage = [*poll_write, Depends(require(Perm.POLLS_MANAGE))]


@polls.get("", response_model=Page[PollOut])
def list_polls(
    db: DB,
    ctx: Auth,
    status: Annotated[str | None, Query(pattern=r"^(draft|published|closed|archived)$")] = None,
    page: PageNo = 1,
    page_size: PageSize = 20,
):
    return poll_service.list_polls(db, ctx, status=status, page=page, page_size=page_size)


@polls.post("", response_model=PollOut, status_code=status.HTTP_201_CREATED, dependencies=manage)
def create_poll(body: PollWrite, db: DB, ctx: Auth):
    return poll_service.create_poll(db, ctx, body)


@polls.get("/{poll_id}", response_model=PollOut)
def get_poll(poll_id: uuid.UUID, db: DB, ctx: Auth):
    return poll_service.get_poll(db, ctx, poll_id)


@polls.put("/{poll_id}", response_model=PollOut, dependencies=manage)
def update_poll(poll_id: uuid.UUID, body: PollWrite, db: DB, ctx: Auth):
    return poll_service.update_poll(db, ctx, poll_id, body)


@polls.delete("/{poll_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=manage)
def delete_poll(poll_id: uuid.UUID, db: DB, ctx: Auth):
    poll_service.delete_poll(db, ctx, poll_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@polls.post(
    "/{poll_id}/responses", response_model=PollOut, dependencies=[*poll_write, Depends(require(Perm.POLLS_VOTE))]
)
def vote(poll_id: uuid.UUID, body: VoteIn, db: DB, ctx: Auth):
    return poll_service.vote(db, ctx, poll_id, body)


@polls.get(
    "/{poll_id}/responses", response_model=list[PollResponseRow], dependencies=[Depends(require(Perm.POLLS_MANAGE))]
)
def responses(poll_id: uuid.UUID, db: DB, ctx: Auth):
    """Named polls only; anonymous polls have no individual answers to list."""
    return poll_service.responses(db, ctx, poll_id)


@polls.post("/{poll_id}/{action}", response_model=PollOut, dependencies=manage)
def transition(poll_id: uuid.UUID, action: Literal["publish", "close", "archive"], db: DB, ctx: Auth):
    return poll_service.transition(db, ctx, poll_id, action)


recognition = APIRouter(
    prefix="/company/recognition",
    tags=["recognition"],
    dependencies=[
        Depends(require_feature(RECOGNITION)),
        Depends(require_any(Perm.RECOGNITION_CREATE, Perm.RECOGNITION_MODERATE)),
    ],
)
rec_write = [Depends(require_feature(RECOGNITION, write=True))]


@recognition.get("", response_model=Page[RecognitionOut])
def feed(
    db: DB,
    ctx: Auth,
    queue: bool = False,
    recipient_id: uuid.UUID | None = None,
    page: PageNo = 1,
    page_size: PageSize = 20,
):
    return recognition_service.feed(db, ctx, queue=queue, recipient_id=recipient_id, page=page, page_size=page_size)


@recognition.post("", response_model=RecognitionOut, status_code=status.HTTP_201_CREATED, dependencies=rec_write)
def create(body: RecognitionWrite, db: DB, ctx: Auth):
    return recognition_service.create(db, ctx, body)


@recognition.get("/categories", response_model=list[CategoryOut])
def categories(db: DB, ctx: Auth, include_inactive: bool = False):
    return recognition_service.list_categories(db, ctx, include_inactive=include_inactive)


@recognition.post(
    "/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED, dependencies=rec_write
)
def create_category(body: CategoryWrite, db: DB, ctx: Auth):
    return recognition_service.create_category(db, ctx, body)


@recognition.patch("/categories/{category_id}", response_model=CategoryOut, dependencies=rec_write)
def set_category_status(
    category_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    status_: Annotated[Literal["active", "inactive"], Body(embed=True, alias="status")],
):
    return recognition_service.set_category_status(db, ctx, category_id, status_)


@recognition.post("/{post_id}/report", response_model=RecognitionOut, dependencies=rec_write)
def report(post_id: uuid.UUID, body: ReportIn, db: DB, ctx: Auth):
    return recognition_service.report(db, ctx, post_id, body)


@recognition.post("/{post_id}/moderation", response_model=RecognitionOut, dependencies=rec_write)
def moderate(post_id: uuid.UUID, body: ModerationIn, db: DB, ctx: Auth):
    return recognition_service.moderate(db, ctx, post_id, body)


@recognition.get("/{post_id}/moderation", response_model=list[ModerationOut])
def moderation_history(post_id: uuid.UUID, db: DB, ctx: Auth):
    return recognition_service.moderation_history(db, ctx, post_id)
