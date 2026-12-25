"""Colleague recognition (praise) with reporting and moderation.

- Anyone with ``recognition:create`` and an employee record can recognise an active colleague
  in the same company (never themselves), optionally with a company category. At most 20
  posts per person per 24 hours.
- Published posts are visible to every member of the company who can use the feature. Posts
  show names, codes and the message only — no other employee data — and are never turned into
  ratings or scores.
- Members can report a post once each. Moderators (``recognition:moderate``) hide, restore or
  remove posts and dismiss reports; every decision is stored in an insert-only moderation table
  and the audit log. Removing a post erases its message immediately (retention: the record of
  who recognised whom and the moderation trail remain; deleting the employee deletes their
  posts).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, RateLimitedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    EmployeeStatus,
    RecognitionCategory,
    RecognitionModeration,
    RecognitionPost,
    RecognitionReport,
    User,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.experience import (
    CategoryOut,
    CategoryWrite,
    ModerationIn,
    ModerationOut,
    RecognitionOut,
    RecognitionWrite,
    ReportIn,
)
from app.services import approval_service, audit_service, notification_service

DAILY_LIMIT = 20


def _moderator(ctx: AuthContext) -> bool:
    return ctx.has(Perm.RECOGNITION_MODERATE)


# --- Categories -------------------------------------------------------------------------


def list_categories(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[CategoryOut]:
    stmt = select(RecognitionCategory).where(RecognitionCategory.tenant_id == ctx.tenant_id)
    if not (include_inactive and _moderator(ctx)):
        stmt = stmt.where(RecognitionCategory.status == "active")
    return [
        CategoryOut(id=c.id, name=c.name, description=c.description, status=c.status)
        for c in db.scalars(stmt.order_by(RecognitionCategory.name))
    ]


def create_category(db: Session, ctx: AuthContext, data: CategoryWrite) -> CategoryOut:
    if not _moderator(ctx):
        raise PermissionDeniedError("You cannot manage recognition categories")
    c = RecognitionCategory(tenant_id=ctx.tenant_id, name=data.name.strip(), description=data.description)
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise ConflictError("A category with this name already exists") from None
    audit_service.record(
        db,
        action="recognition.category_created",
        resource_type="recognition_category",
        resource_id=c.id,
        ctx=ctx,
        metadata={"name": c.name},
    )
    db.commit()
    return CategoryOut(id=c.id, name=c.name, description=c.description, status=c.status)


def set_category_status(db: Session, ctx: AuthContext, category_id: uuid.UUID, status: str) -> CategoryOut:
    if not _moderator(ctx):
        raise PermissionDeniedError("You cannot manage recognition categories")
    c = db.scalar(
        select(RecognitionCategory).where(
            RecognitionCategory.tenant_id == ctx.tenant_id, RecognitionCategory.id == category_id
        )
    )
    if c is None:
        raise NotFoundError("Category not found")
    c.status = status
    audit_service.record(
        db,
        action="recognition.category_updated",
        resource_type="recognition_category",
        resource_id=c.id,
        ctx=ctx,
        metadata={"status": status},
    )
    db.commit()
    return CategoryOut(id=c.id, name=c.name, description=c.description, status=c.status)


# --- Posts ------------------------------------------------------------------------------


def _out(db: Session, ctx: AuthContext, p: RecognitionPost, reported: set[uuid.UUID]) -> RecognitionOut:
    author = db.get(Employee, p.author_employee_id) if p.author_employee_id else None
    recipient = db.get(Employee, p.recipient_employee_id)
    category = (
        db.scalar(select(RecognitionCategory.name).where(RecognitionCategory.id == p.category_id))
        if p.category_id
        else None
    )
    return RecognitionOut(
        id=p.id,
        author=EmployeeRef.model_validate(author) if author else None,
        recipient=EmployeeRef.model_validate(recipient),
        category=category,
        message=p.message,
        status=p.status,
        open_reports=p.open_reports if _moderator(ctx) else None,
        created_at=p.created_at,
        can_report=p.author_user_id != ctx.user_id and p.id not in reported and p.status == "published",
        reported_by_me=p.id in reported,
    )


def _reported(db: Session, ctx: AuthContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(
        db.scalars(
            select(RecognitionReport.post_id).where(
                RecognitionReport.post_id.in_(ids), RecognitionReport.reporter_user_id == ctx.user_id
            )
        )
    )


def feed(
    db: Session,
    ctx: AuthContext,
    *,
    queue: bool = False,
    recipient_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> Page[RecognitionOut]:
    stmt = select(RecognitionPost).where(RecognitionPost.tenant_id == ctx.tenant_id)
    if queue:
        if not _moderator(ctx):
            raise PermissionDeniedError("You cannot moderate recognition")
        stmt = stmt.where((RecognitionPost.open_reports > 0) | (RecognitionPost.status == "hidden"))
    else:
        stmt = stmt.where(RecognitionPost.status == "published")
    if recipient_id:
        stmt = stmt.where(RecognitionPost.recipient_employee_id == recipient_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(RecognitionPost.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    reported = _reported(db, ctx, [p.id for p in rows])
    return Page.build([_out(db, ctx, p, reported) for p in rows], total, page, page_size)


def create(db: Session, ctx: AuthContext, data: RecognitionWrite) -> RecognitionOut:
    if not ctx.has(Perm.RECOGNITION_CREATE):
        raise PermissionDeniedError("You cannot recognise colleagues")
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    if data.recipient_employee_id == ctx.employee_id:
        raise ValidationFailedError("You cannot recognise yourself", code="self_recognition")
    recipient = db.scalar(
        select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id == data.recipient_employee_id)
    )
    if recipient is None or recipient.archived_at is not None or recipient.status == EmployeeStatus.EXITED:
        raise NotFoundError("Colleague not found")
    if (
        data.category_id is not None
        and db.scalar(
            select(RecognitionCategory.id).where(
                RecognitionCategory.tenant_id == ctx.tenant_id,
                RecognitionCategory.id == data.category_id,
                RecognitionCategory.status == "active",
            )
        )
        is None
    ):
        raise ValidationFailedError("Choose an active category")
    approval_service.lock(db, ctx.tenant_id, ctx.user_id, "recognition")
    recent = (
        db.scalar(
            select(func.count())
            .select_from(RecognitionPost)
            .where(
                RecognitionPost.tenant_id == ctx.tenant_id,
                RecognitionPost.author_user_id == ctx.user_id,
                RecognitionPost.created_at > datetime.now(UTC) - timedelta(hours=24),
            )
        )
        or 0
    )
    if recent >= DAILY_LIMIT:
        raise RateLimitedError(f"You can post at most {DAILY_LIMIT} recognitions a day", retry_after=3600)
    p = RecognitionPost(
        tenant_id=ctx.tenant_id,
        author_user_id=ctx.user_id,
        author_employee_id=ctx.employee_id,
        recipient_employee_id=recipient.id,
        category_id=data.category_id,
        message=data.message,
    )
    db.add(p)
    db.flush()
    audit_service.record(
        db,
        action="recognition.created",
        resource_type="recognition_post",
        resource_id=p.id,
        ctx=ctx,
        metadata={"recipient_employee_id": str(recipient.id)},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, recipient.id)],
        type="recognition.received",
        title="You were recognised by a colleague",
        resource_type="recognition_post",
        resource_id=p.id,
        link="/recognition",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _out(db, ctx, p, set())


def _post(db: Session, ctx: AuthContext, post_id: uuid.UUID) -> RecognitionPost:
    p = db.scalar(
        select(RecognitionPost)
        .where(RecognitionPost.tenant_id == ctx.tenant_id, RecognitionPost.id == post_id)
        .with_for_update()
    )
    if p is None or (p.status != "published" and not _moderator(ctx)):
        raise NotFoundError("Post not found")
    return p


def report(db: Session, ctx: AuthContext, post_id: uuid.UUID, data: ReportIn) -> RecognitionOut:
    if not ctx.has(Perm.RECOGNITION_CREATE):
        raise PermissionDeniedError("You cannot report posts")
    p = _post(db, ctx, post_id)
    if p.author_user_id == ctx.user_id:
        raise ValidationFailedError("You cannot report your own post")
    try:
        with db.begin_nested():
            db.add(
                RecognitionReport(
                    tenant_id=ctx.tenant_id, post_id=p.id, reporter_user_id=ctx.user_id, reason=data.reason.strip()
                )
            )
            db.flush()
    except IntegrityError:
        raise ConflictError("You have already reported this post", code="already_reported") from None
    p.open_reports += 1
    audit_service.record(db, action="recognition.reported", resource_type="recognition_post", resource_id=p.id, ctx=ctx)
    db.commit()
    return _out(db, ctx, p, {p.id})


def moderate(db: Session, ctx: AuthContext, post_id: uuid.UUID, data: ModerationIn) -> RecognitionOut:
    if not _moderator(ctx):
        raise PermissionDeniedError("You cannot moderate recognition")
    p = _post(db, ctx, post_id)
    if p.status == "removed":
        raise ConflictError("This post was removed", code="post_removed")
    if data.action == "hide":
        p.status = "hidden"
    elif data.action == "restore":
        p.status = "published"
    elif data.action == "remove":
        p.status, p.message = "removed", ""
    if data.action in ("hide", "remove", "dismiss_reports"):
        db.execute(
            update(RecognitionReport)
            .where(RecognitionReport.post_id == p.id, RecognitionReport.status == "open")
            .values(status="resolved")
        )
        p.open_reports = 0
    db.add(
        RecognitionModeration(
            tenant_id=ctx.tenant_id, post_id=p.id, action=data.action, reason=data.reason, actor_user_id=ctx.user_id
        )
    )
    audit_service.record(
        db,
        action=f"recognition.{data.action}",
        resource_type="recognition_post",
        resource_id=p.id,
        ctx=ctx,
        metadata={"reason": data.reason},
    )
    db.commit()
    return _out(db, ctx, p, _reported(db, ctx, [p.id]))


def moderation_history(db: Session, ctx: AuthContext, post_id: uuid.UUID) -> list[ModerationOut]:
    if not _moderator(ctx):
        raise PermissionDeniedError("You cannot moderate recognition")
    if (
        db.scalar(
            select(RecognitionPost.id).where(RecognitionPost.tenant_id == ctx.tenant_id, RecognitionPost.id == post_id)
        )
        is None
    ):
        raise NotFoundError("Post not found")
    rows = db.execute(
        select(RecognitionModeration, User.email)
        .outerjoin(User, User.id == RecognitionModeration.actor_user_id)
        .where(RecognitionModeration.tenant_id == ctx.tenant_id, RecognitionModeration.post_id == post_id)
        .order_by(RecognitionModeration.created_at)
    ).all()
    return [ModerationOut(action=m.action, reason=m.reason, actor_email=e, created_at=m.created_at) for m, e in rows]
