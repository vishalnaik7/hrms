"""Job board distribution (Phase 19, module 6).

A company creates channels; the live adapter is a private pull feed (XML and JSON) that boards and
aggregators fetch. Recruiters choose which published requisitions go on which channel (or turn on
auto-posting for a channel). The feed only ever contains requisitions that are published and not
past their deadline, with the same public fields as the career page; a paused or closed requisition
drops out of every feed at once. Each job links to the career page with the channel id, so
applications are attributed to the channel that brought them.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, RateLimitedError, ValidationFailedError
from app.core.permissions import Perm
from app.core.redis import incr_window
from app.integrations import job_boards as adapters
from app.models import (
    Application,
    CareerSite,
    CareerSubmission,
    Department,
    JobBoardChannel,
    JobPosting,
    JobRequisition,
    Tenant,
    TenantDomain,
)
from app.services import audit_service
from app.services.schedule_service import local_today

FEED_LIMIT = 500


def _now() -> datetime:
    return datetime.now(UTC)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _require(ctx: AuthContext, *, write: bool = False) -> None:
    perms = (Perm.RECRUITMENT_MANAGE,) if write else (Perm.RECRUITMENT_MANAGE, Perm.RECRUITMENT_READ)
    if not ctx.has_any(*perms):
        raise PermissionDeniedError("You cannot manage job boards")


def providers() -> list[dict[str, Any]]:
    return [
        {"key": p.key, "name": p.name, "kind": p.kind, "live": p.live, "description": p.description}
        for p in adapters.PROVIDERS.values()
    ]


def _host(db: Session, tenant_id: uuid.UUID) -> str | None:
    return db.scalar(
        select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant_id, TenantDomain.is_primary.is_(True))
    )


def _feed_urls(db: Session, tenant_id: uuid.UUID, token: str) -> dict[str, str | None]:
    host = _host(db, tenant_id)
    s = get_settings()
    if not host:
        return {"xml": None, "json": None}
    return {
        "xml": s.public_url(host, f"/api/v1/job-feeds/{token}.xml"),
        "json": s.public_url(host, f"/api/v1/job-feeds/{token}.json"),
    }


def _channel_out(db: Session, c: JobBoardChannel) -> dict[str, Any]:
    postings = db.scalar(
        select(func.count()).select_from(JobPosting).where(JobPosting.channel_id == c.id, JobPosting.status == "live")
    )
    applications = db.scalar(
        select(func.count()).select_from(CareerSubmission).where(CareerSubmission.channel_id == c.id)
    )
    hired = db.scalar(
        select(func.count())
        .select_from(CareerSubmission)
        .join(Application, Application.id == CareerSubmission.application_id)
        .where(CareerSubmission.channel_id == c.id, Application.status == "hired")
    )
    p = adapters.PROVIDERS.get(c.provider)
    return {
        "id": c.id,
        "name": c.name,
        "provider": c.provider,
        "provider_name": p.name if p else c.provider,
        "live": bool(p and p.live),
        "status": c.status,
        "auto_post": c.auto_post,
        "token_hint": f"…{c.token_hint}" if c.token_hint else None,
        "last_fetched_at": c.last_fetched_at,
        "fetch_count": c.fetch_count,
        "live_postings": postings or 0,
        "applications": applications or 0,
        "hired": hired or 0,
        "created_at": c.created_at,
    }


def _channel(db: Session, ctx: AuthContext, channel_id: uuid.UUID) -> JobBoardChannel:
    c = db.scalar(
        select(JobBoardChannel).where(JobBoardChannel.id == channel_id, JobBoardChannel.tenant_id == ctx.tenant_id)
    )
    if c is None:
        raise NotFoundError("Channel not found")
    return c


def list_channels(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx)
    rows = db.scalars(
        select(JobBoardChannel).where(JobBoardChannel.tenant_id == ctx.tenant_id).order_by(JobBoardChannel.name)
    )
    return [_channel_out(db, c) for c in rows]


def create_channel(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, write=True)
    p = adapters.PROVIDERS.get(data["provider"])
    if p is None:
        raise ValidationFailedError("Unknown job board", code="unknown_provider")
    if not p.live:
        raise ConflictError(f"{p.name} is not connected yet; use the job feed instead", code="provider_not_connected")
    name = data["name"].strip()
    if db.scalar(
        select(JobBoardChannel.id).where(JobBoardChannel.tenant_id == ctx.tenant_id, JobBoardChannel.name == name)
    ):
        raise ConflictError("A channel with this name already exists", code="duplicate_name")
    token = secrets.token_urlsafe(24)
    c = JobBoardChannel(
        tenant_id=ctx.tenant_id,
        provider=p.key,
        name=name,
        auto_post=bool(data.get("auto_post")),
        feed_token_hash=_sha(token),
        token_hint=token[-4:],
        created_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="job_board.channel_created",
        resource_type="job_board_channel",
        resource_id=c.id,
        metadata={"provider": p.key, "auto_post": c.auto_post},
    )
    db.commit()
    return {**_channel_out(db, c), "feed_token": token, "feed_urls": _feed_urls(db, ctx.tenant_id, token)}


def update_channel(db: Session, ctx: AuthContext, channel_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx, write=True)
    c = _channel(db, ctx, channel_id)
    changes: dict[str, Any] = {}
    for field in ("status", "auto_post"):
        if data.get(field) is not None and getattr(c, field) != data[field]:
            changes[field] = {"from": getattr(c, field), "to": data[field]}
            setattr(c, field, data[field])
    if data.get("name") and data["name"].strip() != c.name:
        name = data["name"].strip()
        if db.scalar(
            select(JobBoardChannel.id).where(
                JobBoardChannel.tenant_id == ctx.tenant_id, JobBoardChannel.name == name, JobBoardChannel.id != c.id
            )
        ):
            raise ConflictError("A channel with this name already exists", code="duplicate_name")
        changes["name"] = {"from": c.name, "to": name}
        c.name = name
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="job_board.channel_updated",
            resource_type="job_board_channel",
            resource_id=c.id,
            metadata=changes,
        )
    db.commit()
    return _channel_out(db, c)


def rotate_token(db: Session, ctx: AuthContext, channel_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx, write=True)
    c = _channel(db, ctx, channel_id)
    token = secrets.token_urlsafe(24)
    c.feed_token_hash, c.token_hint = _sha(token), token[-4:]
    audit_service.record(
        db, ctx=ctx, action="job_board.token_rotated", resource_type="job_board_channel", resource_id=c.id, metadata={}
    )
    db.commit()
    return {**_channel_out(db, c), "feed_token": token, "feed_urls": _feed_urls(db, ctx.tenant_id, token)}


# --- Postings -----------------------------------------------------------------------------------


def _requisition(db: Session, ctx: AuthContext, requisition_id: uuid.UUID) -> JobRequisition:
    r = db.scalar(
        select(JobRequisition).where(JobRequisition.id == requisition_id, JobRequisition.tenant_id == ctx.tenant_id)
    )
    if r is None:
        raise NotFoundError("Requisition not found")
    return r


def postings_for(db: Session, ctx: AuthContext, requisition_id: uuid.UUID) -> list[dict[str, Any]]:
    _require(ctx)
    r = _requisition(db, ctx, requisition_id)
    rows = db.execute(
        select(JobPosting, JobBoardChannel)
        .join(JobBoardChannel, JobBoardChannel.id == JobPosting.channel_id)
        .where(JobPosting.requisition_id == r.id, JobPosting.tenant_id == ctx.tenant_id)
        .order_by(JobBoardChannel.name)
    ).all()
    counts = dict(
        db.execute(
            select(CareerSubmission.channel_id, func.count())
            .where(CareerSubmission.requisition_id == r.id, CareerSubmission.channel_id.is_not(None))
            .group_by(CareerSubmission.channel_id)
        )
        .tuples()
        .all()
    )
    return [
        {
            "id": p.id,
            "channel_id": c.id,
            "channel": c.name,
            "provider": c.provider,
            # A live posting on a disabled channel or for an unpublished job is not on any feed.
            "status": p.status,
            "visible": p.status == "live" and c.status == "active" and r.status == "published",
            "posted_at": p.posted_at,
            "removed_at": p.removed_at,
            "applications": counts.get(c.id, 0),
        }
        for p, c in rows
    ]


def post(
    db: Session, ctx: AuthContext, requisition_id: uuid.UUID, channel_ids: list[uuid.UUID]
) -> list[dict[str, Any]]:
    _require(ctx, write=True)
    r = _requisition(db, ctx, requisition_id)
    if r.status != "published":
        raise ConflictError("Publish the requisition before posting it to job boards", code="not_published")
    for cid in dict.fromkeys(channel_ids):
        c = _channel(db, ctx, cid)
        if c.status != "active":
            raise ConflictError(f"The channel {c.name} is disabled", code="channel_disabled")
        p = db.scalar(select(JobPosting).where(JobPosting.channel_id == c.id, JobPosting.requisition_id == r.id))
        if p is None:
            p = JobPosting(tenant_id=ctx.tenant_id, channel_id=c.id, requisition_id=r.id, created_by=ctx.user_id)
            db.add(p)
        # Feed channels are live as soon as the posting exists: the feed is read on demand.
        p.status, p.posted_at, p.removed_at, p.last_error = "live", _now(), None, None
        audit_service.record(
            db,
            ctx=ctx,
            action="job_board.posted",
            resource_type="job_requisition",
            resource_id=r.id,
            metadata={"channel_id": str(c.id), "provider": c.provider},
        )
    db.commit()
    return postings_for(db, ctx, r.id)


def unpost(db: Session, ctx: AuthContext, requisition_id: uuid.UUID, channel_id: uuid.UUID) -> list[dict[str, Any]]:
    _require(ctx, write=True)
    r = _requisition(db, ctx, requisition_id)
    p = db.scalar(
        select(JobPosting).where(
            JobPosting.channel_id == channel_id,
            JobPosting.requisition_id == r.id,
            JobPosting.tenant_id == ctx.tenant_id,
        )
    )
    if p is None:
        raise NotFoundError("This job is not posted on that channel")
    if p.status != "removed":
        p.status, p.removed_at = "removed", _now()
        audit_service.record(
            db,
            ctx=ctx,
            action="job_board.removed",
            resource_type="job_requisition",
            resource_id=r.id,
            metadata={"channel_id": str(channel_id)},
        )
    db.commit()
    return postings_for(db, ctx, r.id)


# --- Public feed --------------------------------------------------------------------------------


def _feed_channel(db: Session, tenant_id: uuid.UUID, token: str) -> JobBoardChannel:
    c = db.scalar(
        select(JobBoardChannel).where(
            JobBoardChannel.feed_token_hash == _sha(token or ""),
            JobBoardChannel.tenant_id == tenant_id,
            JobBoardChannel.status == "active",
        )
    )
    site = db.get(CareerSite, tenant_id)
    # One answer for a wrong token, a disabled channel and a company without a live career page.
    if c is None or site is None or not site.enabled:
        raise NotFoundError("Feed not found")
    return c


def feed(db: Session, tenant_id: uuid.UUID, token: str) -> tuple[str, str, list[dict[str, Any]]]:
    """(publisher, career page URL, jobs) for a channel's feed."""
    from app.billing import entitlements
    from app.billing.features import RECRUITMENT

    c = _feed_channel(db, tenant_id, token)
    if not entitlements.check_entitlement(db, tenant_id, RECRUITMENT).allowed:
        raise NotFoundError("Feed not found")
    count, retry = incr_window(f"rl:jobfeed:{c.id}", 60)
    if count > 60:
        raise RateLimitedError("Too many feed requests", retry_after=retry)
    today = local_today(db, tenant_id)
    conds: list[Any] = [
        JobRequisition.tenant_id == tenant_id,
        JobRequisition.status == "published",
        or_(JobRequisition.deadline.is_(None), JobRequisition.deadline >= today),
    ]
    if not c.auto_post:
        conds.append(
            JobRequisition.id.in_(
                select(JobPosting.requisition_id).where(JobPosting.channel_id == c.id, JobPosting.status == "live")
            )
        )
    rows = db.execute(
        select(JobRequisition, Department.name)
        .outerjoin(Department, Department.id == JobRequisition.department_id)
        .where(*conds)
        .order_by(JobRequisition.published_at.desc().nulls_last())
        .limit(FEED_LIMIT)
    ).all()
    host = _host(db, tenant_id) or ""
    s = get_settings()
    company = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id)) or ""
    jobs = []
    for r, dept in rows:
        salary = None
        if r.salary_public and r.salary_min is not None:
            salary = f"{r.salary_currency or ''} {r.salary_min:.0f}" + (f"-{r.salary_max:.0f}" if r.salary_max else "+")
        jobs.append(
            {
                "id": r.id,
                "title": r.title,
                "department": dept,
                "location": r.location,
                "employment_type": r.employment_type,
                "workplace": r.workplace,
                "published_at": r.published_at,
                "deadline": r.deadline,
                "description": r.description,
                "salary_text": salary.strip() if salary else None,
                "url": s.public_url(host, f"/careers/jobs/{r.id}?ch={c.id}"),
            }
        )
    c.last_fetched_at = _now()
    c.fetch_count = (c.fetch_count or 0) + 1
    db.commit()
    return company, s.public_url(host, "/careers"), jobs


def feed_xml(db: Session, tenant_id: uuid.UUID, token: str) -> bytes:
    company, url, jobs = feed(db, tenant_id, token)
    return adapters.feed_xml(company, url, jobs, _now())


def feed_json(db: Session, tenant_id: uuid.UUID, token: str) -> dict[str, Any]:
    company, url, jobs = feed(db, tenant_id, token)
    return {
        "publisher": company,
        "career_page": url,
        "generated_at": _now(),
        "jobs": [{k: v for k, v in j.items() if v is not None} for j in jobs],
    }


def channel_for_application(db: Session, tenant_id: uuid.UUID, channel_id: str | None) -> uuid.UUID | None:
    """The channel an applicant came from (``?ch=`` on the job link), if it is this company's."""
    if not channel_id:
        return None
    try:
        cid = uuid.UUID(channel_id)
    except ValueError:
        return None
    return db.scalar(
        select(JobBoardChannel.id).where(JobBoardChannel.id == cid, JobBoardChannel.tenant_id == tenant_id)
    )
