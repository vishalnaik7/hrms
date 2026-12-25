"""Company polls.

- HR (``polls:manage``) creates a draft (question, 2–10 answers, audience, optional start and
  end, results visibility, anonymous or named), publishes, closes, archives and deletes it.
  Drafts can be edited; published polls cannot change their answers or anonymity.
- People in the audience with ``polls:vote`` vote once while the poll is open (published,
  after its start, before its end). Duplicate votes are refused by the participation primary
  key, also under concurrency.
- Anonymous polls store only per-answer counts and the fact that someone voted; no row links a
  person to an answer, so nobody (administrators included) can see individual choices through
  the application or its database. Named polls also store each person's answer, which
  ``polls:manage`` holders can list.
- Results are shown to managers always, and to voters according to the poll's setting:
  always, after voting, after the poll closes, or managers only.
- Retention: polls stay until deleted; only drafts and archived polls can be deleted, which
  removes their answers, counts and participation records.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, Poll, PollOption, PollParticipation, PollResponse, TenantMembership, User
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.experience import PollOptionOut, PollOut, PollResponseRow, PollWrite, VoteIn
from app.services import announcement_service, audit_service


def _now() -> datetime:
    return datetime.now(UTC)


def _manager(ctx: AuthContext) -> bool:
    return ctx.has(Perm.POLLS_MANAGE)


def _in_audience(db: Session, ctx: AuthContext, audience: dict[str, Any]) -> bool:
    if audience.get("all", True):
        return True
    if ctx.employee_id is None:
        return False
    dept, loc = db.execute(
        select(Employee.department_id, Employee.location_id).where(Employee.id == ctx.employee_id)
    ).one()
    return (dept is not None and str(dept) in audience.get("department_ids", [])) or (
        loc is not None and str(loc) in audience.get("location_ids", [])
    )


def _open(p: Poll, now: datetime) -> bool:
    return (
        p.status == "published"
        and (p.starts_at is None or p.starts_at <= now)
        and (p.ends_at is None or now < p.ends_at)
    )


def _closed(p: Poll, now: datetime) -> bool:
    return p.status in ("closed", "archived") or (
        p.status == "published" and p.ends_at is not None and p.ends_at <= now
    )


def _out(db: Session, ctx: AuthContext, p: Poll) -> PollOut:
    now = _now()
    options = db.scalars(select(PollOption).where(PollOption.poll_id == p.id).order_by(PollOption.position)).all()
    voted = (
        db.scalar(
            select(PollParticipation.user_id).where(
                PollParticipation.poll_id == p.id, PollParticipation.user_id == ctx.user_id
            )
        )
        is not None
    )
    mine = None
    if voted and not p.anonymous:
        mine = db.scalar(
            select(PollResponse.option_id).where(PollResponse.poll_id == p.id, PollResponse.user_id == ctx.user_id)
        )
    visible = (
        _manager(ctx)
        or {
            "always": True,
            "after_vote": voted or _closed(p, now),
            "after_close": _closed(p, now),
            "managers_only": False,
        }[p.results_visibility]
    )
    return PollOut(
        id=p.id,
        question=p.question,
        description=p.description,
        status=p.status,
        anonymous=p.anonymous,
        results_visibility=p.results_visibility,
        audience=p.audience,
        starts_at=p.starts_at,
        ends_at=p.ends_at,
        published_at=p.published_at,
        closed_at=p.closed_at,
        open_for_voting=_open(p, now),
        has_voted=voted,
        my_option_id=mine,
        results_visible=visible,
        total_votes=sum(o.vote_count for o in options) if visible else None,
        options=[PollOptionOut(id=o.id, label=o.label, votes=o.vote_count if visible else None) for o in options],
        can_manage=_manager(ctx),
        created_at=p.created_at,
    )


def _poll(db: Session, ctx: AuthContext, poll_id: uuid.UUID, *, lock: bool = False) -> Poll:
    stmt = select(Poll).where(Poll.tenant_id == ctx.tenant_id, Poll.id == poll_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None:
        raise NotFoundError("Poll not found")
    if not _manager(ctx) and (p.status in ("draft", "archived") or not _in_audience(db, ctx, p.audience)):
        raise NotFoundError("Poll not found")
    return p


def list_polls(db: Session, ctx: AuthContext, *, status: str | None, page: int, page_size: int) -> Page[PollOut]:
    stmt = select(Poll).where(Poll.tenant_id == ctx.tenant_id)
    if _manager(ctx):
        stmt = stmt.where(Poll.status == status) if status else stmt.where(Poll.status != "archived")
    else:
        stmt = stmt.where(
            Poll.status.in_(("published", "closed")), announcement_service.audience_expression(db, ctx, Poll.audience)
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Poll.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return Page.build([_out(db, ctx, p) for p in rows], total, page, page_size)


def get_poll(db: Session, ctx: AuthContext, poll_id: uuid.UUID) -> PollOut:
    return _out(db, ctx, _poll(db, ctx, poll_id))


def _require_manager(ctx: AuthContext) -> None:
    if not _manager(ctx):
        raise PermissionDeniedError("You cannot manage polls")


def _set_options(db: Session, poll: Poll, labels: list[str]) -> None:
    db.execute(delete(PollOption).where(PollOption.poll_id == poll.id))
    for i, label in enumerate(labels):
        db.add(PollOption(poll_id=poll.id, label=label, position=i))


def create_poll(db: Session, ctx: AuthContext, data: PollWrite) -> PollOut:
    _require_manager(ctx)
    audience = announcement_service._validate_audience(db, ctx.tenant_id, data.audience)
    p = Poll(
        tenant_id=ctx.tenant_id,
        question=data.question.strip(),
        description=data.description,
        anonymous=data.anonymous,
        results_visibility=data.results_visibility,
        audience=audience,
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        created_by=ctx.user_id,
    )
    db.add(p)
    db.flush()
    _set_options(db, p, data.options)
    audit_service.record(
        db,
        action="poll.created",
        resource_type="poll",
        resource_id=p.id,
        ctx=ctx,
        metadata={"question": p.question, "anonymous": p.anonymous},
    )
    db.commit()
    return _out(db, ctx, p)


def update_poll(db: Session, ctx: AuthContext, poll_id: uuid.UUID, data: PollWrite) -> PollOut:
    _require_manager(ctx)
    p = _poll(db, ctx, poll_id, lock=True)
    if p.status != "draft":
        raise ConflictError("Only draft polls can be edited", code="poll_not_draft")
    p.question, p.description, p.anonymous = data.question.strip(), data.description, data.anonymous
    p.results_visibility, p.starts_at, p.ends_at = data.results_visibility, data.starts_at, data.ends_at
    p.audience = announcement_service._validate_audience(db, ctx.tenant_id, data.audience)
    _set_options(db, p, data.options)
    audit_service.record(db, action="poll.updated", resource_type="poll", resource_id=p.id, ctx=ctx)
    db.commit()
    return _out(db, ctx, p)


_TRANSITIONS = {"publish": ("draft", "published"), "close": ("published", "closed"), "archive": (None, "archived")}


def transition(db: Session, ctx: AuthContext, poll_id: uuid.UUID, action: str) -> PollOut:
    _require_manager(ctx)
    p = _poll(db, ctx, poll_id, lock=True)
    source, target = _TRANSITIONS[action]
    if action == "archive":
        if p.status not in ("closed", "draft", "published"):
            raise ConflictError("This poll is already archived")
    elif p.status != source:
        raise ConflictError(f"Only {source} polls can be {target}", code="invalid_transition")
    now = _now()
    if action == "publish":
        if p.ends_at is not None and p.ends_at <= now:
            raise ValidationFailedError("The end date has passed; change it before publishing")
        p.published_at = now
    if target in ("closed", "archived") and p.closed_at is None and p.status == "published":
        p.closed_at = now
    p.status = target
    audit_service.record(db, action=f"poll.{target}", resource_type="poll", resource_id=p.id, ctx=ctx)
    db.commit()
    return _out(db, ctx, p)


def delete_poll(db: Session, ctx: AuthContext, poll_id: uuid.UUID) -> None:
    _require_manager(ctx)
    p = _poll(db, ctx, poll_id, lock=True)
    if p.status not in ("draft", "archived"):
        raise ConflictError("Archive the poll before deleting it", code="poll_not_archived")
    audit_service.record(
        db, action="poll.deleted", resource_type="poll", resource_id=p.id, ctx=ctx, metadata={"question": p.question}
    )
    db.delete(p)
    db.commit()


def vote(db: Session, ctx: AuthContext, poll_id: uuid.UUID, data: VoteIn) -> PollOut:
    if not ctx.has(Perm.POLLS_VOTE):
        raise PermissionDeniedError("You cannot vote in polls")
    p = _poll(db, ctx, poll_id)
    if not _in_audience(db, ctx, p.audience):
        raise NotFoundError("Poll not found")
    if not _open(p, _now()):
        raise ConflictError("This poll is not open for voting", code="poll_closed")
    option = db.scalar(select(PollOption).where(PollOption.id == data.option_id, PollOption.poll_id == p.id))
    if option is None:
        raise ValidationFailedError("Choose one of the poll's answers")
    try:
        with db.begin_nested():
            db.add(PollParticipation(poll_id=p.id, user_id=ctx.user_id, tenant_id=ctx.tenant_id))
            db.flush()
    except IntegrityError:
        raise ConflictError("You have already voted in this poll", code="already_voted") from None
    db.execute(update(PollOption).where(PollOption.id == option.id).values(vote_count=PollOption.vote_count + 1))
    if not p.anonymous:
        db.add(PollResponse(poll_id=p.id, user_id=ctx.user_id, option_id=option.id, tenant_id=ctx.tenant_id))
    # The answer is never written to the audit log (it would break anonymity).
    audit_service.record(db, action="poll.voted", resource_type="poll", resource_id=p.id, ctx=ctx)
    db.commit()
    db.expire_all()
    return _out(db, ctx, db.get_one(Poll, p.id))


def responses(db: Session, ctx: AuthContext, poll_id: uuid.UUID) -> list[PollResponseRow]:
    _require_manager(ctx)
    p = _poll(db, ctx, poll_id)
    if p.anonymous:
        raise ConflictError("This poll is anonymous: individual answers are not stored", code="poll_anonymous")
    rows = db.execute(
        select(PollResponse, User.email, PollOption.label, Employee)
        .join(User, User.id == PollResponse.user_id)
        .join(PollOption, PollOption.id == PollResponse.option_id)
        .outerjoin(
            TenantMembership,
            (TenantMembership.user_id == PollResponse.user_id) & (TenantMembership.tenant_id == p.tenant_id),
        )
        .outerjoin(Employee, Employee.id == TenantMembership.employee_id)
        .where(PollResponse.poll_id == p.id)
        .order_by(PollResponse.created_at)
        .limit(5000)
    ).all()
    audit_service.record(db, action="poll.responses_viewed", resource_type="poll", resource_id=p.id, ctx=ctx)
    db.commit()
    return [
        PollResponseRow(
            employee=EmployeeRef.model_validate(e) if e else None,
            user_email=email,
            option=label,
            created_at=r.created_at,
        )
        for r, email, label, e in rows
    ]
