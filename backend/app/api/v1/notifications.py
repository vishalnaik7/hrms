"""The signed-in user's notification inbox, and company announcements."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require_feature
from app.billing.features import ANNOUNCEMENTS, NOTIFICATIONS
from app.schemas.common import Page
from app.schemas.notification import (
    AnnouncementOut,
    AnnouncementUpdate,
    AnnouncementWrite,
    ModuleCount,
    NotificationOut,
    UnreadCount,
)
from app.services import announcement_service, notification_service
from app.services import announcement_service as svc_announcements

notifications = APIRouter(
    prefix="/notifications", tags=["notifications"], dependencies=[Depends(require_feature(NOTIFICATIONS))]
)


@notifications.get("", response_model=Page[NotificationOut])
def list_notifications(
    db: DB,
    ctx: Auth,
    unread_only: bool = False,
    module: Annotated[str | None, Query(pattern=r"^[a-z_]{2,30}$")] = None,
    read: Literal["all", "unread", "read"] = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return notification_service.list_notifications(
        db, ctx, unread_only=unread_only, module=module, read=read, page=page, page_size=page_size
    )


@notifications.get("/modules", response_model=list[ModuleCount])
def modules(db: DB, ctx: Auth):
    """Modules in the caller's inbox, with total and unread counts."""
    return notification_service.modules(db, ctx)


@notifications.get("/delivery")
def delivery_health(db: DB, ctx: Auth, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict:
    """Company-wide delivery status per channel, counts only (``audit:read``)."""
    return notification_service.delivery_health(db, ctx, days)


@notifications.post("/delivery/retry-failed")
def retry_failed(db: DB, ctx: Auth, days: Annotated[int, Query(ge=1, le=30)] = 7) -> dict:
    """Queue failed e-mail copies again after a provider problem is fixed."""
    return {"queued": notification_service.retry_failed_emails(db, ctx, days)}


@notifications.get("/unread-count", response_model=UnreadCount)
def unread_count(db: DB, ctx: Auth):
    return UnreadCount(unread=notification_service.unread_count(db, ctx))


@notifications.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: int, db: DB, ctx: Auth):
    return notification_service.mark_read(db, ctx, notification_id)


@notifications.post("/read-all", response_model=UnreadCount)
def mark_all_read(db: DB, ctx: Auth):
    notification_service.mark_all_read(db, ctx)
    return UnreadCount(unread=0)


announcements = APIRouter(
    prefix="/announcements", tags=["announcements"], dependencies=[Depends(require_feature(ANNOUNCEMENTS))]
)
WRITE = [Depends(require_feature(ANNOUNCEMENTS, write=True))]


@announcements.get("", response_model=Page[AnnouncementOut])
def list_announcements(
    db: DB,
    ctx: Auth,
    status: Annotated[str | None, Query(pattern=r"^(draft|published|archived)$")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
):
    """Published announcements for the caller's audience; managers see every status."""
    return announcement_service.list_announcements(db, ctx, status=status, page=page, page_size=page_size)


@announcements.post("", response_model=AnnouncementOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_announcement(body: AnnouncementWrite, db: DB, ctx: Auth):
    return announcement_service.create(db, ctx, body)


@announcements.patch("/{announcement_id}", response_model=AnnouncementOut, dependencies=WRITE)
def update_announcement(announcement_id: uuid.UUID, body: AnnouncementUpdate, db: DB, ctx: Auth):
    return announcement_service.update(db, ctx, announcement_id, body)


@announcements.post("/{announcement_id}/publish", response_model=AnnouncementOut, dependencies=WRITE)
def publish_announcement(announcement_id: uuid.UUID, db: DB, ctx: Auth):
    return announcement_service.publish(db, ctx, announcement_id)


@announcements.post("/{announcement_id}/archive", response_model=AnnouncementOut, dependencies=WRITE)
def archive_announcement(announcement_id: uuid.UUID, db: DB, ctx: Auth):
    return announcement_service.archive(db, ctx, announcement_id)


@announcements.post("/{announcement_id}/read", response_model=AnnouncementOut)
def read_announcement(announcement_id: uuid.UUID, db: DB, ctx: Auth):
    """Record that the caller read a published announcement addressed to them."""
    return svc_announcements.mark_read(db, ctx, announcement_id)
