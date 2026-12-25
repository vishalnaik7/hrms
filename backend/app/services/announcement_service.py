"""Company announcements.

Drafts can be edited; publishing makes an announcement visible to its audience (everyone in
the company, or members whose employee record is in one of the chosen departments or
locations) and records ``published_at``. Published announcements are not edited — archive
and write a new one, so what people read stays on record. Archiving hides it from readers.
Managing needs ``announcements:manage``; reading needs only company membership.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Announcement, AnnouncementRead, Department, Employee, Location, User
from app.schemas.common import Page
from app.schemas.notification import AnnouncementOut, AnnouncementUpdate, AnnouncementWrite, Audience
from app.services import audit_service


def _validate_audience(db: Session, tenant_id: uuid.UUID, audience: Audience) -> dict[str, Any]:
    for ids, model, field in (
        (audience.department_ids, Department, "department_ids"),
        (audience.location_ids, Location, "location_ids"),
    ):
        if ids:
            found = db.scalar(select(func.count()).where(model.tenant_id == tenant_id, model.id.in_(ids)))
            if found != len(set(ids)):
                raise ValidationFailedError(
                    "Invalid audience", details=[{"field": field, "message": "Not found in this company"}]
                )
    return audience.model_dump(mode="json")


def audience_expression(db: Session, ctx: AuthContext, column: Any):
    """Rows whose JSON audience ``column`` includes the caller (everyone, their department or
    their location). Shared by announcements and polls."""
    dept = loc = None
    if ctx.employee_id:
        row = db.execute(
            select(Employee.department_id, Employee.location_id).where(Employee.id == ctx.employee_id)
        ).first()
        if row:
            dept, loc = row
    conditions = [column["all"].astext == "true"]
    if dept:
        conditions.append(column["department_ids"].contains([str(dept)]))
    if loc:
        conditions.append(column["location_ids"].contains([str(loc)]))
    return or_(*conditions)


def _audience_condition(db: Session, ctx: AuthContext):
    """Published announcements the caller is in the audience of."""
    return audience_expression(db, ctx, Announcement.audience)


def _out(ctx: AuthContext, a: Announcement, author: str | None, read: bool = False) -> AnnouncementOut:
    return AnnouncementOut(
        id=a.id,
        title=a.title,
        body=a.body,
        audience=a.audience,
        status=a.status,
        published_at=a.published_at,
        archived_at=a.archived_at,
        created_by=author,
        created_at=a.created_at,
        updated_at=a.updated_at,
        can_manage=ctx.has(Perm.ANNOUNCEMENTS_MANAGE),
        read=read,
    )


def list_announcements(
    db: Session, ctx: AuthContext, *, status: str | None, page: int, page_size: int
) -> Page[AnnouncementOut]:
    manage = ctx.has(Perm.ANNOUNCEMENTS_MANAGE)
    conditions: list[Any] = [Announcement.tenant_id == ctx.tenant_id]
    if not manage:
        conditions += [Announcement.status == "published", _audience_condition(db, ctx)]
    elif status:
        conditions.append(Announcement.status == status)
    author = User.__table__.alias("author")
    total = db.scalar(select(func.count()).select_from(Announcement).where(*conditions)) or 0
    rows = db.execute(
        select(Announcement, author.c.full_name)
        .outerjoin(author, author.c.id == Announcement.created_by)
        .where(*conditions)
        .order_by(Announcement.published_at.desc().nulls_first(), Announcement.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    read = set(
        db.scalars(
            select(AnnouncementRead.announcement_id).where(
                AnnouncementRead.user_id == ctx.user_id,
                AnnouncementRead.announcement_id.in_([a.id for a, _ in rows]),
            )
        )
    )
    return Page.build([_out(ctx, a, n, a.id in read) for a, n in rows], total, page, page_size)


def _get(db: Session, ctx: AuthContext, announcement_id: uuid.UUID, *, lock: bool = False) -> Announcement:
    stmt = select(Announcement).where(Announcement.id == announcement_id, Announcement.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    a = db.scalar(stmt)
    if a is None:
        raise NotFoundError("Announcement not found")
    return a


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.ANNOUNCEMENTS_MANAGE):
        raise PermissionDeniedError("You cannot manage announcements")


def _result(db: Session, ctx: AuthContext, a: Announcement) -> AnnouncementOut:
    author = db.scalar(select(User.full_name).where(User.id == a.created_by)) if a.created_by else None
    return _out(ctx, a, author)


def create(db: Session, ctx: AuthContext, data: AnnouncementWrite) -> AnnouncementOut:
    _manage(ctx)
    a = Announcement(
        tenant_id=ctx.tenant_id,
        title=data.title,
        body=data.body,
        audience=_validate_audience(db, ctx.tenant_id, data.audience),
        created_by=ctx.user_id,
        updated_by=ctx.user_id,
    )
    db.add(a)
    db.flush()
    audit_service.record(db, ctx=ctx, action="announcement.created", resource_type="announcement", resource_id=a.id)
    db.commit()
    return _result(db, ctx, a)


def update(db: Session, ctx: AuthContext, announcement_id: uuid.UUID, data: AnnouncementUpdate) -> AnnouncementOut:
    _manage(ctx)
    a = _get(db, ctx, announcement_id, lock=True)
    if a.status != "draft":
        raise ConflictError("Only drafts can be edited. Archive this announcement and write a new one.")
    values = data.model_dump(exclude_unset=True)
    if values.get("title"):
        a.title = values["title"].strip()
    if values.get("body"):
        a.body = values["body"].strip()
    if data.audience is not None:
        a.audience = _validate_audience(db, ctx.tenant_id, data.audience)
    a.updated_by = ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="announcement.updated",
        resource_type="announcement",
        resource_id=a.id,
        metadata={"fields": sorted(values)},
    )
    db.commit()
    return _result(db, ctx, a)


def publish(db: Session, ctx: AuthContext, announcement_id: uuid.UUID) -> AnnouncementOut:
    _manage(ctx)
    a = _get(db, ctx, announcement_id, lock=True)
    if a.status != "draft":
        raise ConflictError(f"This announcement is already {a.status}")
    a.status, a.published_at, a.updated_by = "published", datetime.now(UTC), ctx.user_id
    audit_service.record(db, ctx=ctx, action="announcement.published", resource_type="announcement", resource_id=a.id)
    db.commit()
    return _result(db, ctx, a)


def archive(db: Session, ctx: AuthContext, announcement_id: uuid.UUID) -> AnnouncementOut:
    _manage(ctx)
    a = _get(db, ctx, announcement_id, lock=True)
    if a.status != "archived":
        a.status, a.archived_at, a.updated_by = "archived", datetime.now(UTC), ctx.user_id
        audit_service.record(
            db, ctx=ctx, action="announcement.archived", resource_type="announcement", resource_id=a.id
        )
        db.commit()
    return _result(db, ctx, a)


def mark_read(db: Session, ctx: AuthContext, announcement_id: uuid.UUID) -> AnnouncementOut:
    """Record that the caller read a published announcement they are in the audience of."""
    a = db.scalar(
        select(Announcement).where(
            Announcement.id == announcement_id,
            Announcement.tenant_id == ctx.tenant_id,
            Announcement.status == "published",
            _audience_condition(db, ctx),
        )
    )
    if a is None:
        raise NotFoundError("Announcement not found")
    db.execute(
        pg_insert(AnnouncementRead)
        .values(announcement_id=a.id, user_id=ctx.user_id, tenant_id=ctx.tenant_id)
        .on_conflict_do_nothing(index_elements=["announcement_id", "user_id"])
    )
    db.commit()
    return _out(
        ctx, a, db.scalar(select(User.full_name).where(User.id == a.created_by)) if a.created_by else None, True
    )
