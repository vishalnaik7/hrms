"""Grievance management (Phase 18).

Access (checked on every read and write; tenant filter on every query, plus RLS):
- **Complainant** (``grievances:submit``): their own cases only, without internal messages,
  internal history or the handler's identity.
- **Handlers**: ``grievances:manage`` for ordinary cases; **confidential** cases only for holders of
  ``grievances:confidential`` and the handler assigned to the case. Cases in a sensitive
  category are always confidential.
- **Nobody else**: managers have no access through the reporting line, and the person a case is
  about (respondent) has none. Unknown or invisible cases answer 404.
- Narratives (subject, description, messages, resolution) never go to audit metadata,
  notifications or logs; those carry the reference and status only.

Workflow: submitted → acknowledged → investigating → resolved → closed; rejected (with a reason)
from submitted / acknowledged; withdrawn by the complainant while open; the complainant may
reopen a resolved case. The worker escalates overdue open cases (up to level 3) once per level.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, GrievanceCase, GrievanceCategory, GrievanceEvent, GrievanceMessage, User
from app.services import approval_service, audit_service, notification_service
from app.services.settlement_common import permission_holders

OPEN = ("submitted", "acknowledged", "investigating")
TRANSITIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "acknowledge": (("submitted",), "acknowledged"),
    "investigate": (("submitted", "acknowledged"), "investigating"),
    "resolve": (("acknowledged", "investigating"), "resolved"),
    "close": (("resolved",), "closed"),
    "reject": (("submitted", "acknowledged"), "rejected"),
}


def _now() -> datetime:
    return datetime.now(UTC)


def _is_handler(ctx: AuthContext) -> bool:
    return ctx.has(Perm.GRIEVANCES_MANAGE) or ctx.has(Perm.GRIEVANCES_CONFIDENTIAL)


def _handles(ctx: AuthContext, c: GrievanceCase) -> bool:
    # The person a case is about never handles (or sees) it, whatever their permissions.
    if ctx.employee_id is not None and c.respondent_employee_id == ctx.employee_id:
        return False
    if c.assigned_to == ctx.user_id and _is_handler(ctx):
        return True
    if c.confidential:
        return ctx.has(Perm.GRIEVANCES_CONFIDENTIAL)
    return _is_handler(ctx)


def _handler_filter(ctx: AuthContext) -> ColumnElement[bool]:
    if ctx.has(Perm.GRIEVANCES_CONFIDENTIAL):
        return GrievanceCase.id.is_not(None)
    return or_(GrievanceCase.confidential.is_(False), GrievanceCase.assigned_to == ctx.user_id)


def _owns(ctx: AuthContext, c: GrievanceCase) -> bool:
    return c.complainant_user_id == ctx.user_id or (
        ctx.employee_id is not None and c.complainant_employee_id == ctx.employee_id
    )


def _case(db: Session, ctx: AuthContext, case_id: uuid.UUID, *, lock: bool = False) -> GrievanceCase:
    stmt = select(GrievanceCase).where(GrievanceCase.id == case_id, GrievanceCase.tenant_id == ctx.tenant_id)
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Case not found")
    return c


def _event(
    db: Session,
    ctx: AuthContext,
    c: GrievanceCase,
    action: str,
    frm: str | None,
    note: str | None = None,
    *,
    visible: bool = True,
) -> None:
    db.add(
        GrievanceEvent(
            tenant_id=ctx.tenant_id,
            case_id=c.id,
            action=action,
            from_status=frm,
            to_status=c.status,
            actor_user_id=ctx.user_id,
            note=note,
            visible_to_complainant=visible,
        )
    )


def _audit(db: Session, ctx: AuthContext, c: GrievanceCase, action: str, **meta: Any) -> None:
    audit_service.record(
        db,
        ctx=ctx,
        action=f"grievance.{action}",
        resource_type="grievance_case",
        resource_id=c.id,
        metadata={"reference": c.reference, "status": c.status, **meta},
    )


def _handlers_to_notify(db: Session, tenant_id: uuid.UUID, c: GrievanceCase) -> list[uuid.UUID]:
    users = set(permission_holders(db, tenant_id, Perm.GRIEVANCES_CONFIDENTIAL))
    if not c.confidential:
        users |= set(permission_holders(db, tenant_id, Perm.GRIEVANCES_MANAGE))
    if c.assigned_to:
        users.add(c.assigned_to)
    users.discard(c.complainant_user_id)
    if c.respondent_employee_id:
        users.discard(approval_service.user_for_employee(db, tenant_id, c.respondent_employee_id))
    return sorted(users, key=str)


def _notify(db: Session, tenant_id: uuid.UUID, users: list, c: GrievanceCase, kind: str, title: str, exclude=None):
    notification_service.notify(
        db,
        tenant_id=tenant_id,
        user_ids=users,
        type=f"grievance.{kind}",
        title=title,
        body=f"Case {c.reference}",
        resource_type="grievance_case",
        resource_id=c.id,
        link=f"/grievances/{c.id}",
        exclude_user=exclude,
    )


# --- Categories ---------------------------------------------------------------------------------------


def _cat_out(c: GrievanceCategory) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "sla_days": c.sla_days,
        "sensitive": c.sensitive,
        "status": c.status,
    }


def list_categories(db: Session, ctx: AuthContext, include_inactive: bool = False) -> list[dict[str, Any]]:
    if not (ctx.has(Perm.GRIEVANCES_SUBMIT) or _is_handler(ctx)):
        raise PermissionDeniedError("You cannot use grievances")
    stmt = select(GrievanceCategory).where(GrievanceCategory.tenant_id == ctx.tenant_id)
    if not (include_inactive and _is_handler(ctx)):
        stmt = stmt.where(GrievanceCategory.status == "active")
    return [_cat_out(c) for c in db.scalars(stmt.order_by(GrievanceCategory.name))]


def save_category(
    db: Session, ctx: AuthContext, data: dict[str, Any], category_id: uuid.UUID | None = None
) -> dict[str, Any]:
    if not ctx.has(Perm.GRIEVANCES_MANAGE):
        raise PermissionDeniedError("Managing grievance categories needs the grievance manage permission")
    clash = db.scalar(
        select(GrievanceCategory.id).where(
            GrievanceCategory.tenant_id == ctx.tenant_id,
            func.lower(GrievanceCategory.name) == data["name"].strip().lower(),
            GrievanceCategory.id != category_id if category_id else GrievanceCategory.id.is_not(None),
        )
    )
    if clash:
        raise ConflictError("A category with this name exists", code="category_exists")
    c: GrievanceCategory | None
    if category_id is None:
        c = GrievanceCategory(tenant_id=ctx.tenant_id)
        db.add(c)
    else:
        c = db.scalar(
            select(GrievanceCategory).where(
                GrievanceCategory.id == category_id, GrievanceCategory.tenant_id == ctx.tenant_id
            )
        )
        if c is None:
            raise NotFoundError("Category not found")
    c.name, c.description = data["name"].strip(), data.get("description")
    c.sla_days, c.sensitive, c.status = data["sla_days"], data["sensitive"], data.get("status") or "active"
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="grievance.category_saved",
        resource_type="grievance_category",
        resource_id=c.id,
        metadata={"name": c.name, "sensitive": c.sensitive, "sla_days": c.sla_days},
    )
    db.commit()
    return _cat_out(c)


# --- Output --------------------------------------------------------------------------------------------


def _names(db: Session, user_ids: set, emp_ids: set) -> tuple[dict, dict]:
    users = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))).tuples().all())
        if user_ids
        else {}
    )
    emps = {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))} if emp_ids else {}
    return users, emps


def _summary(c: GrievanceCase, cats: dict, users: dict, emps: dict, *, handler: bool) -> dict[str, Any]:
    out = {
        "id": c.id,
        "reference": c.reference,
        "category": cats.get(c.category_id),
        "category_id": c.category_id,
        "subject": c.subject,
        "status": c.status,
        "priority": c.priority,
        "confidential": c.confidential,
        "due_at": c.due_at,
        "overdue": c.status in OPEN and c.due_at < _now(),
        "created_at": c.created_at,
        "resolved_at": c.resolved_at,
        "closed_at": c.closed_at,
    }
    if handler:
        out |= {
            "complainant_employee_id": c.complainant_employee_id,
            "complainant": emps.get(c.complainant_employee_id),
            "assigned_to": c.assigned_to,
            "assignee": users.get(c.assigned_to),
            "escalation_level": c.escalation_level,
        }
    return out


def _detail(db: Session, ctx: AuthContext, c: GrievanceCase) -> dict[str, Any]:
    handler = _handles(ctx, c)
    cats = {c.category_id: db.scalar(select(GrievanceCategory.name).where(GrievanceCategory.id == c.category_id))}
    msgs_stmt = select(GrievanceMessage).where(GrievanceMessage.case_id == c.id)
    events_stmt = select(GrievanceEvent).where(GrievanceEvent.case_id == c.id)
    if not handler:
        msgs_stmt = msgs_stmt.where(GrievanceMessage.internal.is_(False))
        events_stmt = events_stmt.where(GrievanceEvent.visible_to_complainant.is_(True))
    msgs = list(db.scalars(msgs_stmt.order_by(GrievanceMessage.created_at)))
    events = list(db.scalars(events_stmt.order_by(GrievanceEvent.id)))
    user_ids = {m.author_user_id for m in msgs} | {e.actor_user_id for e in events} | {c.assigned_to}
    users, emps = _names(db, {u for u in user_ids if u}, {c.complainant_employee_id, c.respondent_employee_id} - {None})
    out = _summary(c, cats, users, emps, handler=handler)

    def who(uid: uuid.UUID | None) -> str | None:
        if uid is None:
            return None
        if uid == ctx.user_id:
            return "You"
        return users.get(uid) if handler else ("Complainant" if uid == c.complainant_user_id else "Case handler")

    out |= {
        "description": c.description,
        "resolution": c.resolution,
        "respondent_employee_id": c.respondent_employee_id if handler else None,
        "respondent": emps.get(c.respondent_employee_id) if handler else None,
        "messages": [
            {
                "id": m.id,
                "author": who(m.author_user_id),
                "body": m.body,
                "internal": m.internal,
                "created_at": m.created_at,
            }
            for m in msgs
        ],
        "history": [
            {
                "action": e.action,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "actor": who(e.actor_user_id),
                "note": e.note,
                "internal": not e.visible_to_complainant,
                "created_at": e.created_at,
            }
            for e in events
        ],
        "is_handler": handler,
        "is_complainant": _owns(ctx, c),
        "version": c.version,
    }
    return out


# --- Complainant ------------------------------------------------------------------------------------


def _reference(db: Session, tenant_id: uuid.UUID) -> str:
    year = _now().year
    approval_service.lock(db, tenant_id, "grievance_reference", year)
    n = db.scalar(
        select(func.count()).where(GrievanceCase.tenant_id == tenant_id, GrievanceCase.reference.like(f"GRV-{year}-%"))
    )
    return f"GRV-{year}-{(n or 0) + 1:05d}"


def submit(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.GRIEVANCES_SUBMIT):
        raise PermissionDeniedError("You cannot raise grievances")
    if ctx.employee_id is None:
        raise ValidationFailedError("Raising a grievance needs an employee record")
    cat = db.scalar(
        select(GrievanceCategory).where(
            GrievanceCategory.id == data["category_id"],
            GrievanceCategory.tenant_id == ctx.tenant_id,
            GrievanceCategory.status == "active",
        )
    )
    if cat is None:
        raise ValidationFailedError("Choose an active category", details=[{"field": "category_id"}])
    respondent = data.get("respondent_employee_id")
    if respondent is not None:
        if respondent == ctx.employee_id:
            raise ValidationFailedError("The respondent is someone else", details=[{"field": "respondent_employee_id"}])
        approval_service.employee_or_404(db, ctx.tenant_id, respondent)
    c = GrievanceCase(
        tenant_id=ctx.tenant_id,
        reference=_reference(db, ctx.tenant_id),
        complainant_employee_id=ctx.employee_id,
        complainant_user_id=ctx.user_id,
        category_id=cat.id,
        subject=data["subject"].strip(),
        description=data["description"].strip(),
        respondent_employee_id=respondent,
        confidential=bool(data.get("confidential")) or cat.sensitive,
        priority=data.get("priority") or "normal",
        due_at=_now() + timedelta(days=cat.sla_days),
    )
    db.add(c)
    db.flush()
    _event(db, ctx, c, "submitted", None)
    _audit(db, ctx, c, "submitted", confidential=c.confidential)
    _notify(
        db, ctx.tenant_id, _handlers_to_notify(db, ctx.tenant_id, c), c, "submitted", "New grievance case", ctx.user_id
    )
    db.commit()
    return _detail(db, ctx, c)


def my_cases(db: Session, ctx: AuthContext, page: int = 1, page_size: int = 20) -> dict[str, Any]:
    if not ctx.has(Perm.GRIEVANCES_SUBMIT):
        raise PermissionDeniedError("You cannot use grievances")
    stmt = select(GrievanceCase).where(
        GrievanceCase.tenant_id == ctx.tenant_id,
        or_(
            GrievanceCase.complainant_user_id == ctx.user_id,
            GrievanceCase.complainant_employee_id == ctx.employee_id if ctx.employee_id else GrievanceCase.id.is_(None),
        ),
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(stmt.order_by(GrievanceCase.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    )
    cats: dict[uuid.UUID, str] = dict(
        db.execute(
            select(GrievanceCategory.id, GrievanceCategory.name).where(GrievanceCategory.tenant_id == ctx.tenant_id)
        )
        .tuples()
        .all()
    )
    return {
        "items": [_summary(c, cats, {}, {}, handler=False) for c in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get(db: Session, ctx: AuthContext, case_id: uuid.UUID) -> dict[str, Any]:
    c = _case(db, ctx, case_id)
    if not (_owns(ctx, c) or _handles(ctx, c)):
        raise NotFoundError("Case not found")
    if _handles(ctx, c) and not _owns(ctx, c):
        _audit(db, ctx, c, "viewed")
        db.commit()
    return _detail(db, ctx, c)


def withdraw(db: Session, ctx: AuthContext, case_id: uuid.UUID, reason: str | None) -> dict[str, Any]:
    c = _case(db, ctx, case_id, lock=True)
    if not _owns(ctx, c):
        raise NotFoundError("Case not found")
    if c.status not in OPEN:
        raise ConflictError("Only an open case can be withdrawn", code="not_open")
    before, c.status, c.closed_at = c.status, "withdrawn", _now()
    _event(db, ctx, c, "withdrawn", before, reason)
    _audit(db, ctx, c, "withdrawn")
    db.commit()
    return _detail(db, ctx, c)


def reopen(db: Session, ctx: AuthContext, case_id: uuid.UUID, reason: str) -> dict[str, Any]:
    c = _case(db, ctx, case_id, lock=True)
    if not _owns(ctx, c):
        raise NotFoundError("Case not found")
    if c.status != "resolved":
        raise ConflictError("Only a resolved case can be reopened", code="not_resolved")
    before, c.status, c.resolved_at = c.status, "investigating", None
    cat = db.get(GrievanceCategory, c.category_id)
    c.due_at = _now() + timedelta(days=cat.sla_days if cat else 15)
    _event(db, ctx, c, "reopened", before, reason)
    _audit(db, ctx, c, "reopened")
    _notify(
        db,
        ctx.tenant_id,
        _handlers_to_notify(db, ctx.tenant_id, c),
        c,
        "reopened",
        "Grievance case reopened",
        ctx.user_id,
    )
    db.commit()
    return _detail(db, ctx, c)


# --- Handlers --------------------------------------------------------------------------------------------


def _need_handler(db: Session, ctx: AuthContext, case_id: uuid.UUID, *, lock: bool = False) -> GrievanceCase:
    if not _is_handler(ctx):
        raise PermissionDeniedError("Handling grievances needs the grievance manage permission")
    c = _case(db, ctx, case_id, lock=lock)
    if not _handles(ctx, c):
        raise NotFoundError("Case not found")
    if _owns(ctx, c):
        raise PermissionDeniedError("You cannot handle a case you raised", code="own_case")
    if c.respondent_employee_id is not None and c.respondent_employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot handle a case about you", code="conflict_of_interest")
    return c


def list_cases(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    category_id: uuid.UUID | None = None,
    priority: str | None = None,
    assigned_to_me: bool = False,
    overdue: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    if not _is_handler(ctx):
        raise PermissionDeniedError("Handling grievances needs the grievance manage permission")
    stmt = select(GrievanceCase).where(GrievanceCase.tenant_id == ctx.tenant_id, _handler_filter(ctx))
    if ctx.employee_id is not None:  # never one's own case or a case about oneself
        stmt = stmt.where(
            GrievanceCase.complainant_employee_id != ctx.employee_id,
            or_(
                GrievanceCase.respondent_employee_id.is_(None), GrievanceCase.respondent_employee_id != ctx.employee_id
            ),
        )
    if status:
        stmt = stmt.where(GrievanceCase.status == status)
    if category_id:
        stmt = stmt.where(GrievanceCase.category_id == category_id)
    if priority:
        stmt = stmt.where(GrievanceCase.priority == priority)
    if assigned_to_me:
        stmt = stmt.where(GrievanceCase.assigned_to == ctx.user_id)
    if overdue:
        stmt = stmt.where(GrievanceCase.status.in_(OPEN), GrievanceCase.due_at < _now())
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(GrievanceCase.due_at).offset((page - 1) * page_size).limit(page_size)))
    cats: dict[uuid.UUID, str] = dict(
        db.execute(
            select(GrievanceCategory.id, GrievanceCategory.name).where(GrievanceCategory.tenant_id == ctx.tenant_id)
        )
        .tuples()
        .all()
    )
    users, emps = _names(db, {c.assigned_to for c in rows if c.assigned_to}, {c.complainant_employee_id for c in rows})
    return {
        "items": [_summary(c, cats, users, emps, handler=True) for c in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def transition(
    db: Session, ctx: AuthContext, case_id: uuid.UUID, action: str, note: str | None, version: int | None
) -> dict[str, Any]:
    c = _need_handler(db, ctx, case_id, lock=True)
    if version is not None and version != c.version:
        raise ConflictError("The case changed; reload it", code="stale_version")
    allowed, to = TRANSITIONS[action]
    if c.status not in allowed:
        raise ConflictError(f"A {c.status} case cannot be moved to {to}", code="invalid_transition")
    if action in ("resolve", "reject") and not (note and note.strip()):
        raise ValidationFailedError(
            "Record the resolution" if action == "resolve" else "Give a reason", details=[{"field": "note"}]
        )
    before, c.status = c.status, to
    now = _now()
    if to == "acknowledged" or (to == "investigating" and c.acknowledged_at is None):
        c.acknowledged_at = c.acknowledged_at or now
    if to == "resolved":
        c.resolved_at, c.resolution = now, note.strip() if note else None
    if to in ("closed", "rejected"):
        c.closed_at = now
        if to == "rejected":
            c.resolution = note.strip() if note else None
    if c.assigned_to is None:
        c.assigned_to = ctx.user_id
    _event(db, ctx, c, action, before, None if action == "resolve" else note)
    _audit(db, ctx, c, action)
    _notify(db, ctx.tenant_id, [c.complainant_user_id], c, action, f"Your grievance is {to}")
    db.commit()
    return _detail(db, ctx, c)


def assign(db: Session, ctx: AuthContext, case_id: uuid.UUID, user_id: uuid.UUID | None) -> dict[str, Any]:
    c = _need_handler(db, ctx, case_id, lock=True)
    if user_id is not None:
        # Confidential cases go only to confidential handlers; ordinary cases to any handler.
        holders = set(permission_holders(db, ctx.tenant_id, Perm.GRIEVANCES_CONFIDENTIAL, limit=1000))
        if not c.confidential:
            holders |= set(permission_holders(db, ctx.tenant_id, Perm.GRIEVANCES_MANAGE, limit=1000))
        if user_id not in holders:
            raise ValidationFailedError("Assign the case to a grievance handler", details=[{"field": "user_id"}])
        if user_id == c.complainant_user_id or (
            c.respondent_employee_id
            and user_id == approval_service.user_for_employee(db, ctx.tenant_id, c.respondent_employee_id)
        ):
            raise ValidationFailedError("The handler cannot be a party to the case", details=[{"field": "user_id"}])
    c.assigned_to = user_id
    _event(db, ctx, c, "assigned", c.status, visible=False)
    _audit(db, ctx, c, "assigned", assigned_to=str(user_id) if user_id else None)
    if user_id and user_id != ctx.user_id:
        _notify(db, ctx.tenant_id, [user_id], c, "assigned", "A grievance case was assigned to you")
    db.commit()
    return _detail(db, ctx, c)


def update_case(db: Session, ctx: AuthContext, case_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    c = _need_handler(db, ctx, case_id, lock=True)
    changed = []
    if data.get("priority") and data["priority"] != c.priority:
        c.priority = data["priority"]
        changed.append("priority")
    if data.get("confidential") is not None and data["confidential"] != c.confidential:
        if not ctx.has(Perm.GRIEVANCES_CONFIDENTIAL):
            raise PermissionDeniedError("Changing confidentiality needs the confidential grievance permission")
        cat = db.get(GrievanceCategory, c.category_id)
        if not data["confidential"] and cat is not None and cat.sensitive:
            raise ConflictError("Cases in a sensitive category stay confidential", code="sensitive_category")
        c.confidential = data["confidential"]
        changed.append("confidential")
    if changed:
        _event(db, ctx, c, "updated", c.status, ", ".join(changed), visible=False)
        _audit(db, ctx, c, "updated", fields=changed)
    db.commit()
    return _detail(db, ctx, c)


def add_message(db: Session, ctx: AuthContext, case_id: uuid.UUID, body: str, internal: bool) -> dict[str, Any]:
    c = _case(db, ctx, case_id, lock=True)
    owner, handler = _owns(ctx, c), _handles(ctx, c) and _is_handler(ctx)
    if not (owner or handler):
        raise NotFoundError("Case not found")
    if internal and not handler:
        raise PermissionDeniedError("Only case handlers can write internal notes")
    if owner and not handler:
        internal = False
    if c.status in ("closed", "withdrawn", "rejected"):
        raise ConflictError("The case is closed", code="case_closed")
    db.add(
        GrievanceMessage(
            tenant_id=ctx.tenant_id, case_id=c.id, author_user_id=ctx.user_id, body=body.strip(), internal=internal
        )
    )
    _audit(db, ctx, c, "message_added", internal=internal)
    if owner:
        _notify(
            db,
            ctx.tenant_id,
            _handlers_to_notify(db, ctx.tenant_id, c),
            c,
            "message",
            "New message on a grievance case",
            ctx.user_id,
        )
    elif not internal:
        _notify(db, ctx.tenant_id, [c.complainant_user_id], c, "message", "New message on your grievance")
    db.commit()
    return _detail(db, ctx, c)


def report(db: Session, ctx: AuthContext) -> dict[str, Any]:
    """Counts only (no narratives): by status, category and priority; overdue; resolution time."""
    if not _is_handler(ctx):
        raise PermissionDeniedError("Grievance reports need the grievance manage permission")
    base = select(GrievanceCase).where(GrievanceCase.tenant_id == ctx.tenant_id, _handler_filter(ctx))
    rows = list(db.scalars(base))
    cats: dict[uuid.UUID, str] = dict(
        db.execute(
            select(GrievanceCategory.id, GrievanceCategory.name).where(GrievanceCategory.tenant_id == ctx.tenant_id)
        )
        .tuples()
        .all()
    )
    now = _now()
    by_status: dict[str, int] = {}
    by_cat: dict[str, int] = {}
    by_priority: dict[str, int] = {}
    days = []
    for c in rows:
        by_status[c.status] = by_status.get(c.status, 0) + 1
        by_cat[cats.get(c.category_id, "?")] = by_cat.get(cats.get(c.category_id, "?"), 0) + 1
        by_priority[c.priority] = by_priority.get(c.priority, 0) + 1
        if c.resolved_at:
            days.append((c.resolved_at - c.created_at).total_seconds() / 86400)
    return {
        "total": len(rows),
        "open": sum(1 for c in rows if c.status in OPEN),
        "overdue": sum(1 for c in rows if c.status in OPEN and c.due_at < now),
        "escalated": sum(1 for c in rows if c.escalation_level > 0 and c.status in OPEN),
        "by_status": by_status,
        "by_category": by_cat,
        "by_priority": by_priority,
        "average_resolution_days": f"{sum(days) / len(days):.1f}" if days else None,
        "includes_confidential": ctx.has(Perm.GRIEVANCES_CONFIDENTIAL),
    }


def handlers(db: Session, ctx: AuthContext, confidential: bool) -> list[dict[str, Any]]:
    if not _is_handler(ctx):
        raise PermissionDeniedError("Handling grievances needs the grievance manage permission")
    ids = set(permission_holders(db, ctx.tenant_id, Perm.GRIEVANCES_CONFIDENTIAL, limit=1000))
    if not confidential:
        ids |= set(permission_holders(db, ctx.tenant_id, Perm.GRIEVANCES_MANAGE, limit=1000))
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).tuples().all()) if ids else {}
    return sorted(({"user_id": u, "name": n} for u, n in names.items()), key=lambda x: x["name"] or "")


# --- Worker -----------------------------------------------------------------------------------------------


def escalate_overdue(db: Session, now: datetime | None = None) -> int:
    """System scope: raise the escalation level of overdue open cases (once per level, up to 3),
    give a new due date and tell the confidential handlers (or all handlers for ordinary cases)."""
    now = now or _now()
    rows = list(
        db.scalars(
            select(GrievanceCase)
            .where(GrievanceCase.status.in_(OPEN), GrievanceCase.due_at < now, GrievanceCase.escalation_level < 3)
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    )
    for c in rows:
        cat = db.get(GrievanceCategory, c.category_id)
        c.escalation_level += 1
        c.due_at = now + timedelta(days=max(1, (cat.sla_days if cat else 14) // 2))
        if c.escalation_level >= 2 and c.priority in ("low", "normal"):
            c.priority = "high"
        db.add(
            GrievanceEvent(
                tenant_id=c.tenant_id,
                case_id=c.id,
                action="escalated",
                from_status=c.status,
                to_status=c.status,
                actor_user_id=None,
                note=f"Overdue: escalation level {c.escalation_level}",
                visible_to_complainant=False,
            )
        )
        notification_service.notify(
            db,
            tenant_id=c.tenant_id,
            user_ids=_handlers_to_notify(db, c.tenant_id, c),
            type="grievance.escalated",
            title=f"Overdue grievance escalated to level {c.escalation_level}",
            body=f"Case {c.reference}",
            resource_type="grievance_case",
            resource_id=c.id,
            link=f"/grievances/{c.id}",
            dedupe_key=f"grievance-escalation:{c.id}:{c.escalation_level}",
        )
    db.commit()
    return len(rows)
