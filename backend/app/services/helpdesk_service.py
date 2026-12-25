"""Employee helpdesk (Phase 19, module 14).

Anyone in the company raises a ticket in a category; each category sets a first-response and a
resolution target (calendar hours). Agents (``helpdesk:agent``) work the queue; tickets in
**confidential** categories are seen only by the requester and ``helpdesk:confidential`` agents,
never by other agents, whatever else they hold. Agents can leave internal notes the requester never
sees. The first agent reply records the first response; due dates and breaches are computed from
the category targets and the worker notifies once per breach. Resolved tickets can be reopened by
the requester for 7 days, after which the worker closes them. Everything is audited.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import HelpdeskCategory, HelpdeskMessage, HelpdeskTicket, StoredFile, User
from app.services import approval_service, audit_service, file_service, notification_service
from app.services.settlement_common import permission_holders

REOPEN_DAYS = 7
OPEN = ("open", "in_progress", "waiting")
MAX_ATTACHMENT = 5 * 1024 * 1024
AGENT_MOVES = {
    "open": {"in_progress", "waiting", "resolved"},
    "in_progress": {"waiting", "resolved"},
    "waiting": {"in_progress", "resolved"},
    "resolved": {"closed", "in_progress"},
    "closed": set(),
}


def _now() -> datetime:
    return datetime.now(UTC)


def _is_agent(ctx: AuthContext) -> bool:
    return ctx.has_any(Perm.HELPDESK_AGENT, Perm.HELPDESK_CONFIDENTIAL)


def _agent_sees(ctx: AuthContext, t: HelpdeskTicket) -> bool:
    if not _is_agent(ctx) or t.requester_user_id == ctx.user_id:
        return False
    return ctx.has(Perm.HELPDESK_CONFIDENTIAL) if t.confidential else True


def _agent_filter(ctx: AuthContext) -> ColumnElement[bool]:
    if ctx.has(Perm.HELPDESK_CONFIDENTIAL):
        return HelpdeskTicket.requester_user_id != ctx.user_id
    return and_(HelpdeskTicket.confidential.is_(False), HelpdeskTicket.requester_user_id != ctx.user_id)


def _ticket(db: Session, ctx: AuthContext, ticket_id: uuid.UUID, *, lock: bool = False) -> tuple[HelpdeskTicket, str]:
    stmt = select(HelpdeskTicket).where(HelpdeskTicket.id == ticket_id, HelpdeskTicket.tenant_id == ctx.tenant_id)
    t = db.scalar(stmt.with_for_update() if lock else stmt)
    if t is None:
        raise NotFoundError("Ticket not found")
    if t.requester_user_id == ctx.user_id:
        return t, "requester"
    if _agent_sees(ctx, t):
        return t, "agent"
    raise NotFoundError("Ticket not found")


def _sla(t: HelpdeskTicket, now: datetime) -> dict[str, Any]:
    first = t.first_responded_at or now
    resolved = t.resolved_at or now
    return {
        "first_response_due_at": t.first_response_due_at,
        "resolution_due_at": t.resolution_due_at,
        "first_response_breached": first > t.first_response_due_at,
        "resolution_breached": resolved > t.resolution_due_at,
    }


def _summary(t: HelpdeskTicket, cats: dict, users: dict, now: datetime) -> dict[str, Any]:
    return {
        "id": t.id,
        "number": t.number,
        "subject": t.subject,
        "category_id": t.category_id,
        "category": cats.get(t.category_id),
        "priority": t.priority,
        "status": t.status,
        "confidential": t.confidential,
        "requester": users.get(t.requester_user_id),
        "assignee_user_id": t.assignee_user_id,
        "assignee": users.get(t.assignee_user_id) if t.assignee_user_id else None,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "first_responded_at": t.first_responded_at,
        "resolved_at": t.resolved_at,
        "closed_at": t.closed_at,
        "satisfaction": t.satisfaction,
        **_sla(t, now),
    }


def _names(db: Session, ids: set) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).tuples().all())


def _cats(db: Session, tenant_id: uuid.UUID) -> dict[uuid.UUID, str]:
    return dict(
        db.execute(select(HelpdeskCategory.id, HelpdeskCategory.name).where(HelpdeskCategory.tenant_id == tenant_id))
        .tuples()
        .all()
    )


def _detail(db: Session, ctx: AuthContext, t: HelpdeskTicket, rel: str) -> dict[str, Any]:
    conds: list[Any] = [HelpdeskMessage.ticket_id == t.id]
    if rel == "requester":
        conds.append(HelpdeskMessage.internal.is_(False))
    msgs = list(db.scalars(select(HelpdeskMessage).where(*conds).order_by(HelpdeskMessage.id)))
    users = _names(db, {t.requester_user_id, t.assignee_user_id} | {m.author_user_id for m in msgs})
    files = {
        f.id: f for f in db.scalars(select(StoredFile).where(StoredFile.id.in_({m.file_id for m in msgs if m.file_id})))
    }
    now = _now()
    out = _summary(t, _cats(db, ctx.tenant_id), users, now)
    out.update(
        description=t.description,
        satisfaction_comment=t.satisfaction_comment,
        role=rel,
        can_reopen=rel == "requester"
        and t.status == "resolved"
        and t.resolved_at is not None
        and now - t.resolved_at <= timedelta(days=REOPEN_DAYS),
        messages=[
            {
                "id": m.id,
                "kind": m.kind,
                "body": m.body,
                "internal": m.internal,
                "author": users.get(m.author_user_id) if m.author_user_id else None,
                "mine": m.author_user_id == ctx.user_id,
                "created_at": m.created_at,
                "file": {
                    "id": m.file_id,
                    "name": files[m.file_id].original_name,
                    "available": file_service.is_servable(files[m.file_id]),
                }
                if m.file_id and m.file_id in files
                else None,
            }
            for m in msgs
        ],
    )
    return out


def _event(db: Session, t: HelpdeskTicket, kind: str, body: str, author: uuid.UUID | None, *, internal=False) -> None:
    db.add(
        HelpdeskMessage(
            tenant_id=t.tenant_id, ticket_id=t.id, author_user_id=author, kind=kind, body=body, internal=internal
        )
    )


def _audit(db: Session, ctx: AuthContext, t: HelpdeskTicket, action: str, **meta: Any) -> None:
    audit_service.record(
        db,
        ctx=ctx,
        action=f"helpdesk.{action}",
        resource_type="helpdesk_ticket",
        resource_id=t.id,
        metadata={"number": t.number, "status": t.status, **meta},
    )


def _agents(db: Session, tenant_id: uuid.UUID, t: HelpdeskTicket) -> list[uuid.UUID]:
    users = set(permission_holders(db, tenant_id, Perm.HELPDESK_CONFIDENTIAL))
    if not t.confidential:
        users |= set(permission_holders(db, tenant_id, Perm.HELPDESK_AGENT))
    users.discard(t.requester_user_id)
    return sorted(users, key=str)


def _notify(db: Session, t: HelpdeskTicket, users: list, kind: str, title: str, exclude: uuid.UUID | None) -> None:
    notification_service.notify(
        db,
        tenant_id=t.tenant_id,
        user_ids=users,
        type=f"helpdesk.{kind}",
        # Titles never carry the ticket content (confidential categories included).
        title=title,
        body=f"Ticket {t.number}",
        resource_type="helpdesk_ticket",
        resource_id=t.id,
        link=f"/helpdesk/{t.id}",
        exclude_user=exclude,
    )


# --- Categories ------------------------------------------------------------------------------------


def _cat_out(c: HelpdeskCategory) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "confidential": c.confidential,
        "first_response_hours": c.first_response_hours,
        "resolution_hours": c.resolution_hours,
        "active": c.active,
    }


def list_categories(db: Session, ctx: AuthContext, include_inactive: bool = False) -> list[dict[str, Any]]:
    conds: list[Any] = [HelpdeskCategory.tenant_id == ctx.tenant_id]
    if not (include_inactive and ctx.has(Perm.HELPDESK_MANAGE)):
        conds.append(HelpdeskCategory.active.is_(True))
    return [_cat_out(c) for c in db.scalars(select(HelpdeskCategory).where(*conds).order_by(HelpdeskCategory.name))]


def save_category(db: Session, ctx: AuthContext, category_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.HELPDESK_MANAGE):
        raise PermissionDeniedError("You cannot configure the helpdesk")
    name = data["name"].strip()
    if db.scalar(
        select(HelpdeskCategory.id).where(
            HelpdeskCategory.tenant_id == ctx.tenant_id,
            HelpdeskCategory.name == name,
            HelpdeskCategory.id != category_id,
        )
    ):
        raise ConflictError("A category with this name already exists", code="duplicate_name")
    if data["first_response_hours"] > data["resolution_hours"]:
        raise ValidationFailedError("The first response target must come before resolution", code="invalid_targets")
    c: HelpdeskCategory | None
    if category_id is None:
        c = HelpdeskCategory(tenant_id=ctx.tenant_id, name=name)
        db.add(c)
    else:
        c = db.scalar(
            select(HelpdeskCategory).where(
                HelpdeskCategory.id == category_id, HelpdeskCategory.tenant_id == ctx.tenant_id
            )
        )
        if c is None:
            raise NotFoundError("Category not found")
    # Changing confidentiality affects new tickets only: existing confidential tickets stay so.
    c.name = name
    c.description = (data.get("description") or "").strip() or None
    c.confidential = bool(data["confidential"])
    c.first_response_hours, c.resolution_hours = data["first_response_hours"], data["resolution_hours"]
    c.active = bool(data.get("active", True))
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="helpdesk.category_saved",
        resource_type="helpdesk_category",
        resource_id=c.id,
        metadata=_cat_out(c) | {"id": str(c.id)},
    )
    db.commit()
    return _cat_out(c)


# --- Tickets -------------------------------------------------------------------------------------


def _number(db: Session, tenant_id: uuid.UUID) -> str:
    year = _now().year
    approval_service.lock(db, tenant_id, "helpdesk_number", year)
    n = db.scalar(
        select(func.count()).where(HelpdeskTicket.tenant_id == tenant_id, HelpdeskTicket.number.like(f"HD-{year}-%"))
    )
    return f"HD-{year}-{(n or 0) + 1:05d}"


def create(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    cat = db.scalar(
        select(HelpdeskCategory).where(
            HelpdeskCategory.id == data["category_id"],
            HelpdeskCategory.tenant_id == ctx.tenant_id,
            HelpdeskCategory.active.is_(True),
        )
    )
    if cat is None:
        raise NotFoundError("Category not found")
    now = _now()
    t = HelpdeskTicket(
        tenant_id=ctx.tenant_id,
        number=_number(db, ctx.tenant_id),
        requester_user_id=ctx.user_id,
        requester_employee_id=ctx.employee_id,
        category_id=cat.id,
        subject=data["subject"].strip(),
        description=data["description"].strip(),
        priority=data.get("priority") or "normal",
        confidential=cat.confidential,
        first_response_due_at=now + timedelta(hours=cat.first_response_hours),
        resolution_due_at=now + timedelta(hours=cat.resolution_hours),
    )
    db.add(t)
    db.flush()
    _audit(db, ctx, t, "created", category=cat.name, confidential=t.confidential)
    _notify(db, t, _agents(db, ctx.tenant_id, t), "created", "New helpdesk ticket", ctx.user_id)
    db.commit()
    return _detail(db, ctx, t, "requester")


def my_tickets(db: Session, ctx: AuthContext, page: int, page_size: int) -> dict[str, Any]:
    conds = [HelpdeskTicket.tenant_id == ctx.tenant_id, HelpdeskTicket.requester_user_id == ctx.user_id]
    total = db.scalar(select(func.count()).select_from(HelpdeskTicket).where(*conds)) or 0
    rows = list(
        db.scalars(
            select(HelpdeskTicket)
            .where(*conds)
            .order_by(HelpdeskTicket.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    users = _names(db, {t.assignee_user_id for t in rows} | {ctx.user_id})
    cats, now = _cats(db, ctx.tenant_id), _now()
    return {
        "items": [_summary(t, cats, users, now) for t in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def queue(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None,
    category_id: uuid.UUID | None,
    mine: bool,
    breached: bool,
    q: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    if not _is_agent(ctx):
        raise PermissionDeniedError("You do not work on helpdesk tickets")
    now = _now()
    conds: list[Any] = [HelpdeskTicket.tenant_id == ctx.tenant_id, _agent_filter(ctx)]
    if status == "active":
        conds.append(HelpdeskTicket.status.in_(OPEN))
    elif status:
        conds.append(HelpdeskTicket.status == status)
    if category_id:
        conds.append(HelpdeskTicket.category_id == category_id)
    if mine:
        conds.append(HelpdeskTicket.assignee_user_id == ctx.user_id)
    if breached:
        conds.append(
            or_(
                and_(HelpdeskTicket.first_responded_at.is_(None), HelpdeskTicket.first_response_due_at < now),
                and_(HelpdeskTicket.resolved_at.is_(None), HelpdeskTicket.resolution_due_at < now),
            )
        )
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        conds.append(or_(HelpdeskTicket.number.ilike(like), HelpdeskTicket.subject.ilike(like)))
    total = db.scalar(select(func.count()).select_from(HelpdeskTicket).where(*conds)) or 0
    rows = list(
        db.scalars(
            select(HelpdeskTicket)
            .where(*conds)
            .order_by(HelpdeskTicket.resolution_due_at)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    users = _names(db, {t.assignee_user_id for t in rows} | {t.requester_user_id for t in rows})
    cats = _cats(db, ctx.tenant_id)
    return {
        "items": [_summary(t, cats, users, now) for t in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get(db: Session, ctx: AuthContext, ticket_id: uuid.UUID) -> dict[str, Any]:
    t, rel = _ticket(db, ctx, ticket_id)
    return _detail(db, ctx, t, rel)


def reply(db: Session, ctx: AuthContext, ticket_id: uuid.UUID, body: str, internal: bool) -> dict[str, Any]:
    t, rel = _ticket(db, ctx, ticket_id, lock=True)
    if t.status == "closed":
        raise ConflictError("This ticket is closed", code="closed")
    if internal and rel != "agent":
        raise PermissionDeniedError("Only agents write internal notes")
    db.add(
        HelpdeskMessage(
            tenant_id=t.tenant_id, ticket_id=t.id, author_user_id=ctx.user_id, body=body.strip(), internal=internal
        )
    )
    if rel == "agent" and not internal:
        if t.first_responded_at is None:
            t.first_responded_at = _now()
        if t.status == "open":
            t.status = "in_progress"
        _notify(db, t, [t.requester_user_id], "replied", "Your helpdesk ticket has a reply", ctx.user_id)
    elif rel == "requester":
        if t.status == "waiting":
            t.status = "in_progress"
        users = [t.assignee_user_id] if t.assignee_user_id else _agents(db, ctx.tenant_id, t)
        _notify(db, t, users, "requester_replied", "A requester replied to a ticket", ctx.user_id)
    _audit(db, ctx, t, "replied", internal=internal, by=rel)
    db.commit()
    return _detail(db, ctx, t, rel)


def attach(
    db: Session, ctx: AuthContext, ticket_id: uuid.UUID, data: bytes, filename: str | None, internal: bool
) -> dict[str, Any]:
    t, rel = _ticket(db, ctx, ticket_id, lock=True)
    if t.status == "closed":
        raise ConflictError("This ticket is closed", code="closed")
    if internal and rel != "agent":
        raise PermissionDeniedError("Only agents add internal files")
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="helpdesk_attachment",
        data=data,
        filename=filename,
        accept="pdf_or_image",
        max_bytes=MAX_ATTACHMENT,
        uploaded_by=ctx.user_id,
    )
    db.add(
        HelpdeskMessage(
            tenant_id=t.tenant_id,
            ticket_id=t.id,
            author_user_id=ctx.user_id,
            kind="attachment",
            body=(filename or "attachment")[:200],
            internal=internal,
            file_id=f.id,
        )
    )
    _audit(db, ctx, t, "attached", internal=internal, file_id=str(f.id), scan_status=f.scan_status)
    db.commit()
    return _detail(db, ctx, t, rel)


def download(db: Session, ctx: AuthContext, ticket_id: uuid.UUID, message_id: int) -> tuple[bytes, StoredFile]:
    t, rel = _ticket(db, ctx, ticket_id)
    m = db.scalar(select(HelpdeskMessage).where(HelpdeskMessage.id == message_id, HelpdeskMessage.ticket_id == t.id))
    if m is None or m.file_id is None or (m.internal and rel != "agent"):
        raise NotFoundError("File not found")
    found = file_service.read(db, ctx.tenant_id, m.file_id)
    if found is None:
        raise NotFoundError("File not found")
    return found


def assignable(db: Session, ctx: AuthContext, ticket_id: uuid.UUID) -> list[dict[str, Any]]:
    t, rel = _ticket(db, ctx, ticket_id)
    if rel != "agent":
        raise NotFoundError("Ticket not found")
    ids = _agents(db, ctx.tenant_id, t)
    names = _names(db, set(ids))
    return sorted(({"user_id": u, "name": names.get(u)} for u in ids), key=lambda x: x["name"] or "")


def assign(db: Session, ctx: AuthContext, ticket_id: uuid.UUID, user_id: uuid.UUID | None) -> dict[str, Any]:
    t, rel = _ticket(db, ctx, ticket_id, lock=True)
    if rel != "agent":
        raise NotFoundError("Ticket not found")
    if t.status == "closed":
        raise ConflictError("This ticket is closed", code="closed")
    if user_id is not None and user_id not in _agents(db, ctx.tenant_id, t):
        # The assignee must be allowed to see this ticket (confidential ones included).
        raise ValidationFailedError("This person cannot work on this ticket", code="invalid_assignee")
    t.assignee_user_id = user_id
    name = _names(db, {user_id}).get(user_id) if user_id else None
    _event(db, t, "assigned", f"Assigned to {name}" if name else "Unassigned", ctx.user_id, internal=True)
    _audit(db, ctx, t, "assigned", assignee=str(user_id) if user_id else None)
    if user_id and user_id != ctx.user_id:
        _notify(db, t, [user_id], "assigned", "A helpdesk ticket was assigned to you", ctx.user_id)
    db.commit()
    return _detail(db, ctx, t, rel)


def transition(
    db: Session, ctx: AuthContext, ticket_id: uuid.UUID, to: str, note: str | None, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    t, rel = _ticket(db, ctx, ticket_id, lock=True)
    now = _now()
    data = data or {}
    if rel == "agent":
        if to not in AGENT_MOVES[t.status]:
            raise ConflictError(f"A {t.status} ticket cannot move to {to}", code="invalid_transition")
        if to == "resolved" and not (note or "").strip():
            raise ValidationFailedError("Say how the ticket was resolved", code="note_required")
    else:
        if to == "closed" and t.status == "resolved":
            if data.get("satisfaction") is not None:
                t.satisfaction = data["satisfaction"]
                t.satisfaction_comment = (data.get("comment") or "").strip() or None
        elif to == "in_progress" and t.status == "resolved":
            if t.resolved_at is None or now - t.resolved_at > timedelta(days=REOPEN_DAYS):
                raise ConflictError("Resolved tickets can be reopened for 7 days", code="reopen_expired")
            if not (note or "").strip():
                raise ValidationFailedError("Say why you are reopening it", code="note_required")
        elif to == "closed" and t.status in OPEN:
            pass  # the requester withdraws their own ticket
        else:
            raise ConflictError(f"A {t.status} ticket cannot move to {to}", code="invalid_transition")
    before = t.status
    t.status = to
    if to == "resolved":
        t.resolved_at = now
        if t.first_responded_at is None:
            t.first_responded_at = now
    elif to == "closed":
        t.closed_at = now
    elif before == "resolved" and to == "in_progress":
        t.resolved_at = None
        t.resolution_due_at = max(t.resolution_due_at, now + timedelta(hours=8))
    if note and note.strip():
        db.add(
            HelpdeskMessage(
                tenant_id=t.tenant_id, ticket_id=t.id, author_user_id=ctx.user_id, body=note.strip(), internal=False
            )
        )
    _event(db, t, f"status:{to}", f"Status changed from {before} to {to}", ctx.user_id)
    _audit(db, ctx, t, "status_changed", from_status=before, by=rel, satisfaction=t.satisfaction)
    if rel == "agent" and to in ("resolved", "waiting"):
        title = "Your helpdesk ticket was resolved" if to == "resolved" else "Your helpdesk ticket needs your input"
        _notify(db, t, [t.requester_user_id], to, title, ctx.user_id)
    elif rel == "requester":
        users = [t.assignee_user_id] if t.assignee_user_id else _agents(db, ctx.tenant_id, t)
        _notify(db, t, users, "requester_" + to, f"A requester moved a ticket to {to}", ctx.user_id)
    db.commit()
    return _detail(db, ctx, t, rel)


def update(db: Session, ctx: AuthContext, ticket_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Agents change priority or category (a confidential category makes the ticket confidential;
    a ticket never stops being confidential once it was)."""
    t, rel = _ticket(db, ctx, ticket_id, lock=True)
    if rel != "agent":
        raise NotFoundError("Ticket not found")
    changes: dict[str, Any] = {}
    if data.get("priority") and data["priority"] != t.priority:
        changes["priority"] = [t.priority, data["priority"]]
        t.priority = data["priority"]
    if data.get("category_id") and data["category_id"] != t.category_id:
        cat = db.scalar(
            select(HelpdeskCategory).where(
                HelpdeskCategory.id == data["category_id"], HelpdeskCategory.tenant_id == ctx.tenant_id
            )
        )
        if cat is None:
            raise NotFoundError("Category not found")
        if t.confidential and not cat.confidential:
            raise ConflictError("A confidential ticket stays in a confidential category", code="confidential")
        changes["category"] = [str(t.category_id), str(cat.id)]
        t.category_id, t.confidential = cat.id, t.confidential or cat.confidential
        if t.confidential and t.assignee_user_id and t.assignee_user_id not in _agents(db, ctx.tenant_id, t):
            t.assignee_user_id = None
    if changes:
        _event(db, t, "updated", "Ticket details changed", ctx.user_id, internal=True)
        _audit(db, ctx, t, "updated", **changes)
    db.commit()
    if not _agent_sees(ctx, t):
        return {"id": t.id, "hidden": True}
    return _detail(db, ctx, t, rel)


def report(db: Session, ctx: AuthContext) -> dict[str, Any]:
    if not ctx.has(Perm.HELPDESK_MANAGE):
        raise PermissionDeniedError("You cannot see helpdesk reports")
    now = _now()
    conds = [HelpdeskTicket.tenant_id == ctx.tenant_id, _agent_filter(ctx)]
    by_status = dict(
        db.execute(select(HelpdeskTicket.status, func.count()).where(*conds).group_by(HelpdeskTicket.status))
        .tuples()
        .all()
    )
    cats = _cats(db, ctx.tenant_id)
    by_category = [
        {"category": cats.get(cid), "count": n}
        for cid, n in db.execute(
            select(HelpdeskTicket.category_id, func.count()).where(*conds).group_by(HelpdeskTicket.category_id)
        ).tuples()
    ]
    done = list(db.scalars(select(HelpdeskTicket).where(*conds, HelpdeskTicket.resolved_at.is_not(None)).limit(5000)))
    responded = list(
        db.scalars(select(HelpdeskTicket).where(*conds, HelpdeskTicket.first_responded_at.is_not(None)).limit(5000))
    )
    rating = db.scalar(select(func.avg(HelpdeskTicket.satisfaction)).where(*conds))
    open_breached = (
        db.scalar(
            select(func.count())
            .select_from(HelpdeskTicket)
            .where(*conds, HelpdeskTicket.status.in_(OPEN), HelpdeskTicket.resolution_due_at < now)
        )
        or 0
    )
    return {
        "by_status": by_status,
        "by_category": sorted(by_category, key=lambda x: -x["count"]),
        "resolution_within_target_pct": round(
            100 * sum(1 for t in done if t.resolved_at and t.resolved_at <= t.resolution_due_at) / len(done), 1
        )
        if done
        else None,
        "first_response_within_target_pct": round(
            100
            * sum(1 for t in responded if t.first_responded_at and t.first_responded_at <= t.first_response_due_at)
            / len(responded),
            1,
        )
        if responded
        else None,
        "average_satisfaction": round(float(rating), 2) if rating is not None else None,
        "open_past_target": open_breached,
        "note": "Targets are calendar hours from the ticket's creation.",
    }


# --- Worker --------------------------------------------------------------------------------------


def notify_breaches(db: Session, now: datetime | None = None) -> int:
    """System scope: tell the assignee (or the agents) once when a ticket passes a target."""
    now = now or _now()
    rows = list(
        db.scalars(
            select(HelpdeskTicket)
            .where(
                HelpdeskTicket.status.in_(OPEN),
                HelpdeskTicket.breach_notified_at.is_(None),
                or_(
                    and_(HelpdeskTicket.first_responded_at.is_(None), HelpdeskTicket.first_response_due_at < now),
                    HelpdeskTicket.resolution_due_at < now,
                ),
            )
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    )
    for t in rows:
        t.breach_notified_at = now
        users = [t.assignee_user_id] if t.assignee_user_id else _agents(db, t.tenant_id, t)
        _notify(db, t, users, "breached", "A helpdesk ticket is past its target", None)
        audit_service.record(
            db,
            action="helpdesk.target_breached",
            resource_type="helpdesk_ticket",
            resource_id=t.id,
            tenant_id=t.tenant_id,
            metadata={"number": t.number},
        )
    db.commit()
    return len(rows)


def auto_close(db: Session, now: datetime | None = None) -> int:
    """System scope: close tickets resolved more than 7 days ago."""
    now = now or _now()
    rows = list(
        db.scalars(
            select(HelpdeskTicket)
            .where(HelpdeskTicket.status == "resolved", HelpdeskTicket.resolved_at < now - timedelta(days=REOPEN_DAYS))
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    )
    for t in rows:
        t.status, t.closed_at = "closed", now
        _event(db, t, "status:closed", "Closed automatically 7 days after resolution", None)
    db.commit()
    return len(rows)
