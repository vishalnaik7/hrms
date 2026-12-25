"""Continuous feedback (Phase 18).

Feedback is a record that supports conversations. **Nothing in the product reads it to change
pay, promotion, ratings or employment**: this module publishes no workflow events, writes no
review, goal or compensation data and has no automation hooks. Summaries are counts only.

Visibility
- ``shared`` feedback: the recipient, the giver, the recipient's reporting line and HR
  (``performance:read:all``).
- ``manager_only`` feedback: the giver, the recipient's reporting line and HR, never the recipient.
- Feedback bodies are never written to logs, audit metadata or notifications.

Requests: anyone with ``feedback:give`` may ask a colleague for feedback about themselves; a
manager may also ask about someone in their reporting line. The responder answers, declines, or
the requester cancels.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, FeedbackEntry, FeedbackRequest, TenantMembership, User
from app.repositories.employee_repository import reporting_line_ids
from app.services import approval_service, audit_service, notification_service

NOTICE = (
    "Feedback is a record for conversations and development. It is not used to decide pay, promotion or employment."
)


def _now() -> datetime:
    return datetime.now(UTC)


def _need_give(ctx: AuthContext) -> None:
    if not ctx.has(Perm.FEEDBACK_GIVE):
        raise PermissionDeniedError("You cannot use feedback")


def _manages(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> bool:
    return approval_service.in_reporting_line(db, ctx, employee_id)


def _relationship(db: Session, ctx: AuthContext, recipient: Employee) -> str:
    if ctx.employee_id is None:
        return "other"
    if _manages(db, ctx, recipient.id):
        return "manager"
    me = db.get(Employee, ctx.employee_id)
    if me is not None and me.manager_id == recipient.id:
        return "direct_report"
    if me is not None and me.manager_id is not None and me.manager_id == recipient.manager_id:
        return "peer"
    return "other"


def _names(db: Session, user_ids: set[uuid.UUID], emp_ids: set[uuid.UUID]) -> tuple[dict, dict]:
    users = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))).tuples().all())
        if user_ids
        else {}
    )
    emps = {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))} if emp_ids else {}
    return users, emps


def _entry_out(e: FeedbackEntry, users: dict, emps: dict, *, show_giver: bool = True) -> dict[str, Any]:
    return {
        "id": e.id,
        "giver_user_id": e.giver_user_id if show_giver else None,
        "giver": users.get(e.giver_user_id) if show_giver else None,
        "recipient_employee_id": e.recipient_employee_id,
        "recipient": emps.get(e.recipient_employee_id),
        "relationship": e.relationship,
        "kind": e.kind,
        "visibility": e.visibility,
        "body": e.body,
        "request_id": e.request_id,
        "created_at": e.created_at,
    }


def give(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _need_give(ctx)
    recipient = approval_service.employee_or_404(db, ctx.tenant_id, data["recipient_employee_id"])
    if recipient.archived_at is not None:
        raise ValidationFailedError("This employee is no longer active", details=[{"field": "recipient_employee_id"}])
    if ctx.employee_id is not None and recipient.id == ctx.employee_id:
        raise ValidationFailedError("Feedback is for someone else", details=[{"field": "recipient_employee_id"}])
    request = None
    if data.get("request_id"):
        request = db.scalar(
            select(FeedbackRequest)
            .where(FeedbackRequest.id == data["request_id"], FeedbackRequest.tenant_id == ctx.tenant_id)
            .with_for_update()
        )
        if request is None or request.responder_user_id != ctx.user_id:
            raise NotFoundError("Feedback request not found")
        if request.status != "open":
            raise ConflictError("This request is no longer open", code="request_closed")
        if request.subject_employee_id != recipient.id:
            raise ValidationFailedError(
                "The request is about someone else", details=[{"field": "recipient_employee_id"}]
            )
    e = FeedbackEntry(
        tenant_id=ctx.tenant_id,
        giver_user_id=ctx.user_id,
        giver_employee_id=ctx.employee_id,
        recipient_employee_id=recipient.id,
        relationship=_relationship(db, ctx, recipient),
        kind=data["kind"],
        visibility=data["visibility"],
        body=data["body"].strip(),
        request_id=request.id if request else None,
    )
    db.add(e)
    if request is not None:
        request.status, request.responded_at = "completed", _now()
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="feedback.given",
        resource_type="feedback_entry",
        resource_id=e.id,
        metadata={"recipient_employee_id": str(recipient.id), "kind": e.kind, "visibility": e.visibility},
    )
    if e.visibility == "shared":
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, recipient.id)],
            type="feedback.received",
            title="You received feedback",
            resource_type="feedback_entry",
            resource_id=e.id,
            link="/feedback",
            exclude_user=ctx.user_id,
        )
    if request is not None:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[request.requester_user_id],
            type="feedback.request_answered",
            title="Your feedback request was answered",
            resource_type="feedback_request",
            resource_id=request.id,
            link="/feedback",
            exclude_user=ctx.user_id,
        )
    db.commit()
    users, emps = _names(db, {ctx.user_id}, {recipient.id})
    return _entry_out(e, users, emps)


def list_feedback(
    db: Session,
    ctx: AuthContext,
    *,
    scope: str = "received",
    employee_id: uuid.UUID | None = None,
    kind: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    _need_give(ctx)
    stmt = select(FeedbackEntry).where(FeedbackEntry.tenant_id == ctx.tenant_id)
    if scope == "received":
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size, "notice": NOTICE}
        stmt = stmt.where(FeedbackEntry.recipient_employee_id == ctx.employee_id, FeedbackEntry.visibility == "shared")
    elif scope == "given":
        stmt = stmt.where(FeedbackEntry.giver_user_id == ctx.user_id)
    elif scope == "team":
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size, "notice": NOTICE}
        stmt = stmt.where(FeedbackEntry.recipient_employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    elif scope == "all":
        if not ctx.has(Perm.PERFORMANCE_READ_ALL):
            raise PermissionDeniedError("Reading all feedback needs the performance read-all permission")
    else:
        raise ValidationFailedError("Unknown scope", details=[{"field": "scope"}])
    if employee_id and scope != "received":
        stmt = stmt.where(FeedbackEntry.recipient_employee_id == employee_id)
    if kind:
        stmt = stmt.where(FeedbackEntry.kind == kind)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(stmt.order_by(FeedbackEntry.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    )
    users, emps = _names(
        db, {r.giver_user_id for r in rows if r.giver_user_id}, {r.recipient_employee_id for r in rows}
    )
    return {
        "items": [_entry_out(r, users, emps) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "notice": NOTICE,
    }


def summary(db: Session, ctx: AuthContext, employee_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Counts by kind for the last twelve months (shared feedback only for the employee themself)."""
    _need_give(ctx)
    target = employee_id or ctx.employee_id
    if target is None:
        raise ValidationFailedError("Choose an employee", details=[{"field": "employee_id"}])
    own = target == ctx.employee_id
    if not own and not (ctx.has(Perm.PERFORMANCE_READ_ALL) or _manages(db, ctx, target)):
        raise NotFoundError("Employee not found")
    approval_service.employee_or_404(db, ctx.tenant_id, target)
    since = _now() - timedelta(days=365)
    stmt = select(FeedbackEntry.kind, func.count()).where(
        FeedbackEntry.tenant_id == ctx.tenant_id,
        FeedbackEntry.recipient_employee_id == target,
        FeedbackEntry.created_at >= since,
    )
    if own:
        stmt = stmt.where(FeedbackEntry.visibility == "shared")
    counts = {k: int(n) for k, n in db.execute(stmt.group_by(FeedbackEntry.kind)).all()}
    return {
        "employee_id": target,
        "since": since.date(),
        "by_kind": {k: counts.get(k, 0) for k in ("praise", "constructive", "general")},
        "total": sum(counts.values()),
        "notice": NOTICE,
    }


def remove(db: Session, ctx: AuthContext, entry_id: uuid.UUID, reason: str) -> None:
    """Moderation by HR (``performance:manage``): inappropriate content is removed, audited."""
    if not ctx.has(Perm.PERFORMANCE_MANAGE):
        raise PermissionDeniedError("Removing feedback needs the performance manage permission")
    e = db.scalar(select(FeedbackEntry).where(FeedbackEntry.id == entry_id, FeedbackEntry.tenant_id == ctx.tenant_id))
    if e is None:
        raise NotFoundError("Feedback not found")
    audit_service.record(
        db,
        ctx=ctx,
        action="feedback.removed",
        resource_type="feedback_entry",
        resource_id=e.id,
        metadata={"recipient_employee_id": str(e.recipient_employee_id), "reason": reason.strip()[:300]},
    )
    db.delete(e)
    db.commit()


# --- Requests ----------------------------------------------------------------------------------------


def _request_out(r: FeedbackRequest, users: dict, emps: dict) -> dict[str, Any]:
    return {
        "id": r.id,
        "requester_user_id": r.requester_user_id,
        "requester": users.get(r.requester_user_id),
        "responder_user_id": r.responder_user_id,
        "responder": users.get(r.responder_user_id),
        "subject_employee_id": r.subject_employee_id,
        "subject": emps.get(r.subject_employee_id),
        "message": r.message,
        "due_date": r.due_date,
        "status": r.status,
        "created_at": r.created_at,
        "responded_at": r.responded_at,
    }


def create_request(db: Session, ctx: AuthContext, data: dict[str, Any], today: date) -> dict[str, Any]:
    _need_give(ctx)
    subject = data.get("subject_employee_id") or ctx.employee_id
    if subject is None:
        raise ValidationFailedError("Choose whose feedback is requested", details=[{"field": "subject_employee_id"}])
    approval_service.employee_or_404(db, ctx.tenant_id, subject)
    if subject != ctx.employee_id and not _manages(db, ctx, subject):
        raise PermissionDeniedError("You can request feedback about yourself or someone in your reporting line")
    responder = data["responder_user_id"]
    if responder == ctx.user_id:
        raise ValidationFailedError("Ask someone else", details=[{"field": "responder_user_id"}])
    if not db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.user_id == responder
        )
    ):
        raise ValidationFailedError("Unknown colleague", details=[{"field": "responder_user_id"}])
    if subject == _employee_of(db, ctx.tenant_id, responder):
        raise ValidationFailedError(
            "A person cannot give feedback about themselves", details=[{"field": "responder_user_id"}]
        )
    if data.get("due_date") and data["due_date"] < today:
        raise ValidationFailedError("The due date is in the past", details=[{"field": "due_date"}])
    if db.scalar(
        select(FeedbackRequest.id).where(
            FeedbackRequest.tenant_id == ctx.tenant_id,
            FeedbackRequest.requester_user_id == ctx.user_id,
            FeedbackRequest.responder_user_id == responder,
            FeedbackRequest.subject_employee_id == subject,
            FeedbackRequest.status == "open",
        )
    ):
        raise ConflictError("An open request to this colleague already exists", code="request_exists")
    r = FeedbackRequest(
        tenant_id=ctx.tenant_id,
        requester_user_id=ctx.user_id,
        subject_employee_id=subject,
        responder_user_id=responder,
        message=data.get("message"),
        due_date=data.get("due_date"),
    )
    db.add(r)
    db.flush()
    audit_service.record(db, ctx=ctx, action="feedback.requested", resource_type="feedback_request", resource_id=r.id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[responder],
        type="feedback.requested",
        title="A colleague asked for your feedback",
        resource_type="feedback_request",
        resource_id=r.id,
        link="/feedback?tab=requests",
        dedupe_key=f"feedback-request:{r.id}",
    )
    db.commit()
    users, emps = _names(db, {ctx.user_id, responder}, {subject})
    return _request_out(r, users, emps)


def _employee_of(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(TenantMembership.employee_id).where(
            TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == user_id
        )
    )


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    direction: str = "incoming",
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    _need_give(ctx)
    stmt = select(FeedbackRequest).where(FeedbackRequest.tenant_id == ctx.tenant_id)
    stmt = stmt.where(
        FeedbackRequest.responder_user_id == ctx.user_id
        if direction == "incoming"
        else FeedbackRequest.requester_user_id == ctx.user_id
    )
    if status:
        stmt = stmt.where(FeedbackRequest.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(stmt.order_by(FeedbackRequest.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    )
    users, emps = _names(
        db,
        {r.requester_user_id for r in rows} | {r.responder_user_id for r in rows},
        {r.subject_employee_id for r in rows},
    )
    return {"items": [_request_out(r, users, emps) for r in rows], "total": total, "page": page, "page_size": page_size}


def close_request(db: Session, ctx: AuthContext, request_id: uuid.UUID, action: str) -> dict[str, Any]:
    _need_give(ctx)
    r = db.scalar(
        select(FeedbackRequest)
        .where(
            FeedbackRequest.id == request_id,
            FeedbackRequest.tenant_id == ctx.tenant_id,
            or_(FeedbackRequest.requester_user_id == ctx.user_id, FeedbackRequest.responder_user_id == ctx.user_id),
        )
        .with_for_update()
    )
    if r is None:
        raise NotFoundError("Feedback request not found")
    if r.status != "open":
        raise ConflictError("This request is no longer open", code="request_closed")
    if action == "decline" and r.responder_user_id != ctx.user_id:
        raise PermissionDeniedError("Only the person asked can decline")
    if action == "cancel" and r.requester_user_id != ctx.user_id:
        raise PermissionDeniedError("Only the requester can cancel")
    r.status, r.responded_at = ("declined" if action == "decline" else "cancelled"), _now()
    audit_service.record(
        db, ctx=ctx, action=f"feedback.request_{r.status}", resource_type="feedback_request", resource_id=r.id
    )
    db.commit()
    users, emps = _names(db, {r.requester_user_id, r.responder_user_id}, {r.subject_employee_id})
    return _request_out(r, users, emps)


def colleagues(db: Session, ctx: AuthContext, q: str | None = None) -> list[dict[str, Any]]:
    """People one may ask for feedback (active members of the company with an employee record)."""
    _need_give(ctx)
    stmt = (
        select(TenantMembership.user_id, Employee.id, Employee.first_name, Employee.last_name)
        .join(Employee, Employee.id == TenantMembership.employee_id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            Employee.archived_at.is_(None),
            TenantMembership.user_id != ctx.user_id,
        )
    )
    if q:
        stmt = stmt.where(Employee.search_text.contains(q.lower()))
    return [
        {"user_id": u, "employee_id": e, "name": f"{f} {last}"}
        for u, e, f, last in db.execute(stmt.order_by(Employee.first_name, Employee.last_name).limit(50))
    ]
