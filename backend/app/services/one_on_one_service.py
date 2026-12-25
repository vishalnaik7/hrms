"""Employee–manager 1:1 meetings (Phase 18).

- A meeting is between an employee and a manager whose reporting line includes them (or the
  employee's own manager, when the employee schedules it). Either participant may schedule,
  reschedule, edit the agenda and shared notes, add or tick action items, complete or cancel.
- **Private notes** belong to their author and are returned only to the author: never to the other
  participant, never to HR, never in lists, exports, audit metadata or notifications.
- HR (``performance:read:all``) sees that meetings happen (who, when, status) without agenda,
  notes or action items.
- Recurring meetings: completing one schedules the next in the series (once); cancelling can
  cancel the rest of the series.
- Reminders: the worker notifies both participants once, the day before (``send_reminders``).
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, OneOnOneActionItem, OneOnOneMeeting, OneOnOnePrivateNote
from app.services import approval_service, audit_service, notification_service
from app.services.leave_year_service import add_months

STEP = {"weekly": timedelta(days=7), "biweekly": timedelta(days=14)}


def _now() -> datetime:
    return datetime.now(UTC)


def _need(ctx: AuthContext) -> None:
    if not ctx.has(Perm.ONE_ON_ONES_USE):
        raise PermissionDeniedError("You cannot use 1:1 meetings")


def _next_time(m: OneOnOneMeeting) -> datetime | None:
    if m.recurrence == "none":
        return None
    if m.recurrence == "monthly":
        d = add_months(m.scheduled_at.date(), 1)
        return m.scheduled_at.replace(year=d.year, month=d.month, day=d.day)
    return m.scheduled_at + STEP[m.recurrence]


def _role(ctx: AuthContext, m: OneOnOneMeeting) -> str | None:
    if ctx.employee_id is None:
        return None
    if ctx.employee_id == m.manager_employee_id:
        return "manager"
    if ctx.employee_id == m.employee_id:
        return "employee"
    return None


def _meeting(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, *, lock: bool = False) -> OneOnOneMeeting:
    stmt = select(OneOnOneMeeting).where(OneOnOneMeeting.id == meeting_id, OneOnOneMeeting.tenant_id == ctx.tenant_id)
    m = db.scalar(stmt.with_for_update() if lock else stmt)
    if m is None:
        raise NotFoundError("Meeting not found")
    return m


def _participant(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, *, lock: bool = False) -> OneOnOneMeeting:
    _need(ctx)
    m = _meeting(db, ctx, meeting_id, lock=lock)
    if _role(ctx, m) is None:
        raise NotFoundError("Meeting not found")
    return m


def _names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    return {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_(ids)))} if ids else {}


def _summary(m: OneOnOneMeeting, names: dict, role: str | None) -> dict[str, Any]:
    return {
        "id": m.id,
        "series_id": m.series_id,
        "manager_employee_id": m.manager_employee_id,
        "manager": names.get(m.manager_employee_id),
        "employee_id": m.employee_id,
        "employee": names.get(m.employee_id),
        "scheduled_at": m.scheduled_at,
        "duration_minutes": m.duration_minutes,
        "recurrence": m.recurrence,
        "status": m.status,
        "title": m.title,
        "follow_up_date": m.follow_up_date,
        "completed_at": m.completed_at,
        "cancelled_at": m.cancelled_at,
        "my_role": role,
        "version": m.version,
    }


def _item_out(i: OneOnOneActionItem, names: dict) -> dict[str, Any]:
    return {
        "id": i.id,
        "meeting_id": i.meeting_id,
        "title": i.title,
        "owner_employee_id": i.owner_employee_id,
        "owner": names.get(i.owner_employee_id),
        "due_date": i.due_date,
        "done": i.done_at is not None,
        "done_at": i.done_at,
        "created_at": i.created_at,
    }


def _detail(db: Session, ctx: AuthContext, m: OneOnOneMeeting) -> dict[str, Any]:
    names = _names(db, {m.manager_employee_id, m.employee_id})
    out = _summary(m, names, _role(ctx, m))
    items = list(
        db.scalars(
            select(OneOnOneActionItem)
            .join(OneOnOneMeeting, OneOnOneMeeting.id == OneOnOneActionItem.meeting_id)
            .where(
                OneOnOneMeeting.series_id == m.series_id,
                OneOnOneMeeting.tenant_id == ctx.tenant_id,
                or_(OneOnOneActionItem.meeting_id == m.id, OneOnOneActionItem.done_at.is_(None)),
            )
            .order_by(OneOnOneActionItem.created_at)
        )
    )
    note = db.scalar(
        select(OneOnOnePrivateNote).where(
            OneOnOnePrivateNote.meeting_id == m.id, OneOnOnePrivateNote.author_user_id == ctx.user_id
        )
    )
    out |= {
        "agenda": m.agenda,
        "shared_notes": m.shared_notes,
        "action_items": [_item_out(i, names) for i in items],
        "my_private_note": note.body if note else None,
    }
    return out


def _check_time(when: datetime) -> datetime:
    if when.tzinfo is None:
        raise ValidationFailedError("Give the time with its time zone", details=[{"field": "scheduled_at"}])
    if when < _now() - timedelta(minutes=5):
        raise ValidationFailedError("Choose a time in the future", details=[{"field": "scheduled_at"}])
    return when


def _agenda(items: list[dict[str, Any]], ctx: AuthContext) -> list[dict[str, Any]]:
    return [
        {
            "id": str(i.get("id") or uuid.uuid4()),
            "text": str(i["text"]).strip()[:300],
            "added_by": str(i.get("added_by") or ctx.user_id),
            "done": bool(i.get("done", False)),
        }
        for i in items
        if str(i.get("text", "")).strip()
    ]


def create(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need(ctx)
    if ctx.employee_id is None:
        raise ValidationFailedError("1:1 meetings need an employee record")
    other = approval_service.employee_or_404(db, ctx.tenant_id, data["with_employee_id"])
    if other.id == ctx.employee_id:
        raise ValidationFailedError("Choose someone else", details=[{"field": "with_employee_id"}])
    me = db.get(Employee, ctx.employee_id)
    if approval_service.in_reporting_line(db, ctx, other.id):
        manager_id, employee_id = ctx.employee_id, other.id
    elif me is not None and me.manager_id == other.id:
        manager_id, employee_id = other.id, ctx.employee_id
    else:
        raise PermissionDeniedError(
            "A 1:1 is with someone in your reporting line or with your own manager", code="not_in_reporting_line"
        )
    m = OneOnOneMeeting(
        tenant_id=ctx.tenant_id,
        series_id=uuid.uuid4(),
        manager_employee_id=manager_id,
        employee_id=employee_id,
        scheduled_at=_check_time(data["scheduled_at"]),
        duration_minutes=data.get("duration_minutes") or 30,
        recurrence=data.get("recurrence") or "none",
        title=(data.get("title") or "1:1").strip(),
        agenda=_agenda(data.get("agenda") or [], ctx),
        created_by=ctx.user_id,
    )
    db.add(m)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="one_on_one.scheduled",
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        metadata={"recurrence": m.recurrence},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, other.id)],
        type="one_on_one.scheduled",
        title="A 1:1 meeting was scheduled",
        body=m.scheduled_at.isoformat(timespec="minutes"),
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        link=f"/one-on-ones/{m.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _detail(db, ctx, m)


def list_meetings(
    db: Session,
    ctx: AuthContext,
    *,
    scope: str = "upcoming",
    with_employee_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    _need(ctx)
    stmt = select(OneOnOneMeeting).where(OneOnOneMeeting.tenant_id == ctx.tenant_id)
    if scope == "company":
        if not ctx.has(Perm.PERFORMANCE_READ_ALL):
            raise PermissionDeniedError("The company view needs the performance read-all permission")
    else:
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        stmt = stmt.where(
            or_(OneOnOneMeeting.manager_employee_id == ctx.employee_id, OneOnOneMeeting.employee_id == ctx.employee_id)
        )
    now = _now()
    if scope == "upcoming":
        stmt = stmt.where(
            OneOnOneMeeting.status == "scheduled", OneOnOneMeeting.scheduled_at >= now - timedelta(hours=12)
        )
        order = OneOnOneMeeting.scheduled_at.asc()
    else:
        if scope == "past":
            stmt = stmt.where(
                or_(OneOnOneMeeting.status != "scheduled", OneOnOneMeeting.scheduled_at < now - timedelta(hours=12))
            )
        order = OneOnOneMeeting.scheduled_at.desc()
    if with_employee_id:
        stmt = stmt.where(
            or_(
                OneOnOneMeeting.manager_employee_id == with_employee_id, OneOnOneMeeting.employee_id == with_employee_id
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(order).offset((page - 1) * page_size).limit(page_size)))
    names = _names(db, {r.manager_employee_id for r in rows} | {r.employee_id for r in rows})
    return {
        "items": [_summary(r, names, _role(ctx, r)) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get(db: Session, ctx: AuthContext, meeting_id: uuid.UUID) -> dict[str, Any]:
    _need(ctx)
    m = _meeting(db, ctx, meeting_id)
    if _role(ctx, m) is not None:
        return _detail(db, ctx, m)
    if ctx.has(Perm.PERFORMANCE_READ_ALL):  # HR: that it happens, never what was said
        return _summary(m, _names(db, {m.manager_employee_id, m.employee_id}), None)
    raise NotFoundError("Meeting not found")


def update(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    m = _participant(db, ctx, meeting_id, lock=True)
    if data.get("version") is not None and data["version"] != m.version:
        raise ConflictError("The meeting changed; reload it", code="stale_version")
    if m.status != "scheduled" and set(data) - {"shared_notes", "agenda", "follow_up_date", "version"}:
        raise ConflictError("A completed or cancelled meeting cannot be rescheduled", code="not_scheduled")
    if m.status == "cancelled":
        raise ConflictError("The meeting was cancelled", code="not_scheduled")
    changed = []
    if data.get("scheduled_at") is not None:
        m.scheduled_at = _check_time(data["scheduled_at"])
        m.reminder_sent_at = None
        changed.append("scheduled_at")
    for key in ("duration_minutes", "title", "shared_notes", "follow_up_date", "recurrence"):
        if key in data and (data[key] is not None or key in ("shared_notes", "follow_up_date")):
            setattr(m, key, data[key])
            changed.append(key)
    if data.get("agenda") is not None:
        m.agenda = _agenda(data["agenda"], ctx)
        changed.append("agenda")
    audit_service.record(
        db,
        ctx=ctx,
        action="one_on_one.updated",
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        metadata={"fields": sorted(changed)},
    )
    db.commit()
    return _detail(db, ctx, m)


def save_private_note(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, body: str | None) -> dict[str, Any]:
    m = _participant(db, ctx, meeting_id)
    note = db.scalar(
        select(OneOnOnePrivateNote).where(
            OneOnOnePrivateNote.meeting_id == m.id, OneOnOnePrivateNote.author_user_id == ctx.user_id
        )
    )
    if not (body and body.strip()):
        if note is not None:
            db.delete(note)
    elif note is None:
        db.add(OneOnOnePrivateNote(tenant_id=ctx.tenant_id, meeting_id=m.id, author_user_id=ctx.user_id, body=body))
    else:
        note.body = body
    db.commit()
    return _detail(db, ctx, m)


def add_item(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    m = _participant(db, ctx, meeting_id)
    if m.status == "cancelled":
        raise ConflictError("The meeting was cancelled", code="not_scheduled")
    owner = data.get("owner_employee_id")
    if owner is not None and owner not in (m.manager_employee_id, m.employee_id):
        raise ValidationFailedError(
            "The owner must be one of the participants", details=[{"field": "owner_employee_id"}]
        )
    db.add(
        OneOnOneActionItem(
            tenant_id=ctx.tenant_id,
            meeting_id=m.id,
            title=data["title"].strip(),
            owner_employee_id=owner,
            due_date=data.get("due_date"),
            created_by=ctx.user_id,
        )
    )
    db.commit()
    return _detail(db, ctx, m)


def set_item_done(db: Session, ctx: AuthContext, item_id: uuid.UUID, done: bool) -> dict[str, Any]:
    _need(ctx)
    item = db.scalar(
        select(OneOnOneActionItem).where(
            OneOnOneActionItem.id == item_id, OneOnOneActionItem.tenant_id == ctx.tenant_id
        )
    )
    if item is None:
        raise NotFoundError("Action item not found")
    m = _participant(db, ctx, item.meeting_id)
    item.done_at = _now() if done else None
    db.commit()
    return _detail(db, ctx, m)


def complete(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, follow_up_date: date | None) -> dict[str, Any]:
    m = _participant(db, ctx, meeting_id, lock=True)
    if m.status != "scheduled":
        raise ConflictError("Only a scheduled meeting can be completed", code="not_scheduled")
    m.status, m.completed_at = "completed", _now()
    if follow_up_date is not None:
        m.follow_up_date = follow_up_date
    nxt_at = _next_time(m)
    nxt = None
    if nxt_at is not None:
        nxt = OneOnOneMeeting(
            tenant_id=ctx.tenant_id,
            series_id=m.series_id,
            manager_employee_id=m.manager_employee_id,
            employee_id=m.employee_id,
            scheduled_at=max(nxt_at, _now() + timedelta(hours=1)),
            duration_minutes=m.duration_minutes,
            recurrence=m.recurrence,
            title=m.title,
            agenda=[],
            created_by=ctx.user_id,
        )
        db.add(nxt)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="one_on_one.completed",
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        metadata={"next_meeting_id": str(nxt.id) if nxt else None},
    )
    db.commit()
    out = _detail(db, ctx, m)
    out["next_meeting_id"] = nxt.id if nxt else None
    return out


def cancel(db: Session, ctx: AuthContext, meeting_id: uuid.UUID, series: bool) -> dict[str, Any]:
    m = _participant(db, ctx, meeting_id, lock=True)
    if m.status != "scheduled":
        raise ConflictError("Only a scheduled meeting can be cancelled", code="not_scheduled")
    now = _now()
    targets = [m]
    if series:
        targets = list(
            db.scalars(
                select(OneOnOneMeeting).where(
                    OneOnOneMeeting.tenant_id == ctx.tenant_id,
                    OneOnOneMeeting.series_id == m.series_id,
                    OneOnOneMeeting.status == "scheduled",
                )
            )
        )
    for t in targets:
        t.status, t.cancelled_at = "cancelled", now
        if series:
            t.recurrence = "none"
    if series:
        m.recurrence = "none"
    audit_service.record(
        db,
        ctx=ctx,
        action="one_on_one.cancelled",
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        metadata={"series": series, "count": len(targets)},
    )
    other = m.employee_id if _role(ctx, m) == "manager" else m.manager_employee_id
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, other)],
        type="one_on_one.cancelled",
        title="A 1:1 meeting was cancelled",
        resource_type="one_on_one_meeting",
        resource_id=m.id,
        link=f"/one-on-ones/{m.id}",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _detail(db, ctx, m)


def send_reminders(db: Session, now: datetime | None = None) -> int:
    """Worker (system scope): one reminder to both participants for meetings in the next 24 hours."""
    now = now or _now()
    rows = list(
        db.scalars(
            select(OneOnOneMeeting)
            .where(
                OneOnOneMeeting.status == "scheduled",
                OneOnOneMeeting.reminder_sent_at.is_(None),
                OneOnOneMeeting.scheduled_at > now,
                OneOnOneMeeting.scheduled_at <= now + timedelta(hours=24),
            )
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    )
    for m in rows:
        users = [
            approval_service.user_for_employee(db, m.tenant_id, m.manager_employee_id),
            approval_service.user_for_employee(db, m.tenant_id, m.employee_id),
        ]
        notification_service.notify(
            db,
            tenant_id=m.tenant_id,
            user_ids=users,
            type="one_on_one.reminder",
            title="1:1 meeting within a day",
            body=m.scheduled_at.isoformat(timespec="minutes"),
            resource_type="one_on_one_meeting",
            resource_id=m.id,
            link=f"/one-on-ones/{m.id}",
            dedupe_key=f"one-on-one-reminder:{m.id}:{m.scheduled_at.isoformat()}",
        )
        m.reminder_sent_at = now
    db.commit()
    return len(rows)
