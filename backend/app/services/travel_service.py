"""Travel desk (Phase 7, feature ``strength.travel_desk``).

Statuses: draft → submitted → under_review → approved | rejected; the requester may withdraw
(cancelled) a draft, a pending request, or an approved trip that has not started; HR marks an
approved trip completed once it has started. Approval records permission to travel and an
estimated budget only: the application books nothing and never shows a trip as booked.

Reviewers: managers for their reporting line (``travel:approve``) or HR with ``travel:approve``
and ``travel:read:all``. Nobody reviews their own request. Every transition is written to the
approval history and the audit log.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, extract, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Department, Employee, StoredFile, TravelAttachment, TravelRequest, User
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.travel import (
    AttachmentOut,
    BudgetRow,
    DecisionIn,
    HistoryItem,
    TravelCreate,
    TravelDetail,
    TravelOut,
    TravelSummary,
    TravelUpdate,
    TravelWrite,
)
from app.services import approval_service, audit_service, file_service, notification_service
from app.services.checklist_service import company_today

SUBJECT = "travel_request"
PENDING = ("submitted", "under_review")
MAX_ATTACHMENTS = 5
ATTACHMENT_PURPOSE = "travel_attachment"

_VIS = {
    "all_perms": (Perm.TRAVEL_READ_ALL,),
    "team_perms": (Perm.TRAVEL_APPROVE,),
    "self_perms": (Perm.TRAVEL_REQUEST,),
}


def _now() -> datetime:
    return datetime.now(UTC)


def _can_review(db: Session, ctx: AuthContext, r: TravelRequest) -> bool:
    if r.status not in PENDING or ctx.employee_id == r.employee_id:
        return False
    if ctx.has(Perm.TRAVEL_APPROVE, Perm.TRAVEL_READ_ALL):
        return True
    return ctx.has(Perm.TRAVEL_APPROVE) and approval_service.in_reporting_line(db, ctx, r.employee_id)


def _out(db: Session, ctx: AuthContext, r: TravelRequest, emp: Employee, dept: str | None, extra: dict) -> dict:
    today = company_today(db, ctx.tenant_id)
    own = ctx.employee_id == r.employee_id
    return {
        "id": r.id,
        "employee": EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
        "department": dept,
        "purpose": r.purpose,
        "origin": r.origin,
        "destination": r.destination,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "days": (r.end_date - r.start_date).days + 1,
        "estimated_amount": r.estimated_amount,
        "currency": r.currency,
        "notes": r.notes,
        "status": r.status,
        "submitted_at": r.submitted_at,
        "decided_at": r.decided_at,
        "decided_by": extra.get("decided_by"),
        "decision_comment": r.decision_comment,
        "completed_at": r.completed_at,
        "created_at": r.created_at,
        "version": r.version,
        "attachment_count": extra.get("attachments", 0),
        "can_edit": own and r.status == "draft",
        "can_submit": own and r.status == "draft",
        "can_withdraw": own and (r.status in ("draft", *PENDING) or (r.status == "approved" and r.start_date > today)),
        "can_review": _can_review(db, ctx, r),
        "can_complete": ctx.has(Perm.TRAVEL_MANAGE) and r.status == "approved" and r.start_date <= today,
    }


def _load(db: Session, ctx: AuthContext, request_id: uuid.UUID, *, lock: bool = False) -> TravelRequest:
    stmt = select(TravelRequest).where(TravelRequest.id == request_id, TravelRequest.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    r = db.scalar(stmt)
    if r is None or not approval_service.can_view(db, ctx, r.employee_id, **_VIS):
        raise NotFoundError("Travel request not found")
    return r


def _detail(db: Session, ctx: AuthContext, r: TravelRequest) -> TravelDetail:
    emp = db.get_one(Employee, r.employee_id)
    dept = db.scalar(select(Department.name).where(Department.id == emp.department_id)) if emp.department_id else None
    decided_by = db.scalar(select(User.full_name).where(User.id == r.decided_by)) if r.decided_by else None
    files = db.execute(
        select(TravelAttachment, StoredFile)
        .join(StoredFile, StoredFile.id == TravelAttachment.file_id)
        .where(TravelAttachment.request_id == r.id)
        .order_by(TravelAttachment.created_at)
    ).all()
    records = approval_service.history(db, ctx.tenant_id, SUBJECT, r.id)
    actors = {x.actor_user_id for x in records if x.actor_user_id}
    names = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(actors))).tuples().all()) if actors else {}
    )
    data = _out(db, ctx, r, emp, dept, {"decided_by": decided_by, "attachments": len(files)})
    return TravelDetail(
        **data,
        attachments=[
            AttachmentOut(
                id=a.id,
                name=f.original_name,
                content_type=f.content_type,
                size_bytes=f.size_bytes,
                uploaded_at=a.created_at,
            )
            for a, f in files
        ],
        history=[
            HistoryItem(
                action=x.action,
                actor=names.get(x.actor_user_id) if x.actor_user_id else None,
                comment=x.comment,
                at=x.created_at,
            )
            for x in records
        ],
    )


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool,
    status: str | None,
    employee_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    start: Any,
    end: Any,
    page: int,
    page_size: int,
) -> Page[TravelOut]:
    T = TravelRequest
    conditions: list[Any] = [T.tenant_id == ctx.tenant_id, approval_service.visibility(ctx, T.employee_id, **_VIS)]
    if mine:
        conditions.append(T.employee_id == ctx.employee_id if ctx.employee_id else T.id.is_(None))
    else:
        # Other people's drafts are private to the requester.
        conditions.append((T.status != "draft") | (T.employee_id == ctx.employee_id))
    if status == "pending":
        conditions.append(T.status.in_(PENDING))
    elif status:
        conditions.append(T.status == status)
    if employee_id:
        conditions.append(T.employee_id == employee_id)
    if department_id:
        conditions.append(Employee.department_id == department_id)
    if start:
        conditions.append(T.end_date >= start)
    if end:
        conditions.append(T.start_date <= end)
    base = (
        select(T, Employee, Department.name)
        .join(Employee, Employee.id == T.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(T.id).subquery())) or 0
    rows = db.execute(
        base.order_by(T.start_date.desc(), T.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    ids = [r.id for r, _, _ in rows]
    counts = (
        dict(
            db.execute(
                select(TravelAttachment.request_id, func.count())
                .where(TravelAttachment.request_id.in_(ids))
                .group_by(TravelAttachment.request_id)
            )
            .tuples()
            .all()
        )
        if ids
        else {}
    )
    deciders = {r.decided_by for r, _, _ in rows if r.decided_by}
    names = (
        dict(db.execute(select(User.id, User.full_name).where(User.id.in_(deciders))).tuples().all())
        if deciders
        else {}
    )
    items = [
        TravelOut(
            **_out(
                db,
                ctx,
                r,
                e,
                d,
                {"attachments": counts.get(r.id, 0), "decided_by": names.get(r.decided_by) if r.decided_by else None},
            )
        )
        for r, e, d in rows
    ]
    return Page.build(items, total, page, page_size)


def get_request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelDetail:
    r = _load(db, ctx, request_id)
    if r.status == "draft" and r.employee_id != ctx.employee_id:
        raise NotFoundError("Travel request not found")
    return _detail(db, ctx, r)


def _own_employee(db: Session, ctx: AuthContext) -> Employee:
    if not ctx.has(Perm.TRAVEL_REQUEST):
        raise PermissionDeniedError("You cannot request travel")
    emp = (
        db.scalar(select(Employee).where(Employee.id == ctx.employee_id, Employee.tenant_id == ctx.tenant_id))
        if ctx.employee_id
        else None
    )
    if emp is None or emp.archived_at is not None:
        raise ConflictError("Your account is not linked to an employee record", code="no_employee_record")
    return emp


def _apply(r: TravelRequest, data: TravelWrite) -> None:
    r.purpose = data.purpose
    r.origin = data.origin
    r.destination = data.destination
    r.start_date = data.start_date
    r.end_date = data.end_date
    r.estimated_amount = data.estimated_amount
    r.currency = data.currency
    r.notes = data.notes


def _check_submittable(db: Session, ctx: AuthContext, r: TravelRequest) -> None:
    if r.start_date < company_today(db, ctx.tenant_id):
        raise ValidationFailedError(
            "The trip cannot start in the past", details=[{"field": "start_date", "message": "In the past"}]
        )


def _submit(db: Session, ctx: AuthContext, r: TravelRequest, emp: Employee) -> None:
    _check_submittable(db, ctx, r)
    r.status = "submitted"
    r.submitted_at = _now()
    approval_service.record(db, ctx, tenant_id=ctx.tenant_id, subject_type=SUBJECT, subject_id=r.id, action="submitted")
    audit_service.record(
        db,
        ctx=ctx,
        action="travel.submitted",
        resource_type=SUBJECT,
        resource_id=r.id,
        metadata={"employee_id": str(r.employee_id), "start_date": r.start_date.isoformat()},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, emp.id)],
        type="travel.submitted",
        title=f"Travel request from {emp.full_name}",
        resource_type=SUBJECT,
        resource_id=r.id,
        link=f"/travel/{r.id}",
        exclude_user=ctx.user_id,
    )


def create(db: Session, ctx: AuthContext, data: TravelCreate) -> TravelDetail:
    emp = _own_employee(db, ctx)
    r = TravelRequest(tenant_id=ctx.tenant_id, employee_id=emp.id, created_by=ctx.user_id, status="draft")
    _apply(r, data)
    db.add(r)
    db.flush()
    audit_service.record(
        db, ctx=ctx, action="travel.created", resource_type=SUBJECT, resource_id=r.id, metadata={"status": "draft"}
    )
    if data.submit:
        _submit(db, ctx, r, emp)
    db.commit()
    return _detail(db, ctx, r)


def _own_draft(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelRequest:
    r = _load(db, ctx, request_id, lock=True)
    if r.employee_id != ctx.employee_id:
        raise (
            NotFoundError("Travel request not found")
            if r.status == "draft"
            else PermissionDeniedError("Only the requester can change this request")
        )
    return r


def update(db: Session, ctx: AuthContext, request_id: uuid.UUID, data: TravelUpdate) -> TravelDetail:
    r = _own_draft(db, ctx, request_id)
    if r.status != "draft":
        raise ConflictError("Only drafts can be edited", code="not_draft")
    if r.version != data.version:
        raise ConflictError("The request was changed by someone else. Reload and try again.", code="stale_version")
    _apply(r, data)
    r.version += 1
    audit_service.record(db, ctx=ctx, action="travel.updated", resource_type=SUBJECT, resource_id=r.id)
    db.commit()
    return _detail(db, ctx, r)


def submit(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelDetail:
    r = _own_draft(db, ctx, request_id)
    if r.status != "draft":
        raise ConflictError("This request was already submitted", code="not_draft")
    _submit(db, ctx, r, db.get_one(Employee, r.employee_id))
    r.version += 1
    db.commit()
    return _detail(db, ctx, r)


def withdraw(db: Session, ctx: AuthContext, request_id: uuid.UUID, data: DecisionIn) -> TravelDetail:
    r = _own_draft(db, ctx, request_id)
    today = company_today(db, ctx.tenant_id)
    if not (r.status in ("draft", *PENDING) or (r.status == "approved" and r.start_date > today)):
        raise ConflictError("This request can no longer be withdrawn", code="not_withdrawable")
    previous = r.status
    r.status = "cancelled"
    r.version += 1
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type=SUBJECT,
        subject_id=r.id,
        action="withdrawn",
        comment=data.comment,
    )
    audit_service.record(
        db, ctx=ctx, action="travel.withdrawn", resource_type=SUBJECT, resource_id=r.id, metadata={"from": previous}
    )
    if previous == "approved" and r.decided_by:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[r.decided_by],
            type="travel.withdrawn",
            title="An approved trip was withdrawn",
            resource_type=SUBJECT,
            resource_id=r.id,
            link=f"/travel/{r.id}",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return _detail(db, ctx, r)


def _reviewable(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelRequest:
    r = _load(db, ctx, request_id, lock=True)
    if r.status == "draft":
        raise NotFoundError("Travel request not found")
    approval_service.check_reviewer(
        db, ctx, r.employee_id, approve_perm=Perm.TRAVEL_APPROVE, all_perm=Perm.TRAVEL_READ_ALL, label="travel request"
    )
    if r.status not in PENDING:
        raise ConflictError("This request has already been decided", code="already_decided")
    return r


def start_review(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelDetail:
    r = _reviewable(db, ctx, request_id)
    if r.status == "submitted":
        r.status = "under_review"
        r.version += 1
        approval_service.record(
            db, ctx, tenant_id=ctx.tenant_id, subject_type=SUBJECT, subject_id=r.id, action="review_started"
        )
        audit_service.record(db, ctx=ctx, action="travel.review_started", resource_type=SUBJECT, resource_id=r.id)
        db.commit()
    return _detail(db, ctx, r)


def decide(db: Session, ctx: AuthContext, request_id: uuid.UUID, approve: bool, data: DecisionIn) -> TravelDetail:
    r = _reviewable(db, ctx, request_id)
    if not approve and not (data.comment and data.comment.strip()):
        raise ValidationFailedError(
            "Give a reason for the rejection", details=[{"field": "comment", "message": "Required"}]
        )
    r.status = "approved" if approve else "rejected"
    r.decided_by = ctx.user_id
    r.decided_at = _now()
    r.decision_comment = data.comment
    r.version += 1
    action = "approved" if approve else "rejected"
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type=SUBJECT, subject_id=r.id, action=action, comment=data.comment
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"travel.{action}",
        resource_type=SUBJECT,
        resource_id=r.id,
        metadata={
            "employee_id": str(r.employee_id),
            "estimated_amount": str(r.estimated_amount),
            "currency": r.currency,
        },
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, r.employee_id)],
        type=f"travel.{action}",
        title=f"Your travel request was {action}",
        resource_type=SUBJECT,
        resource_id=r.id,
        link=f"/travel/{r.id}",
    )
    db.commit()
    return _detail(db, ctx, r)


def complete(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> TravelDetail:
    if not ctx.has(Perm.TRAVEL_MANAGE):
        raise PermissionDeniedError("You cannot mark trips completed")
    r = _load(db, ctx, request_id, lock=True)
    if r.status != "approved":
        raise ConflictError("Only approved trips can be completed", code="not_approved")
    if r.start_date > company_today(db, ctx.tenant_id):
        raise ConflictError("The trip has not started yet", code="not_started")
    r.status = "completed"
    r.completed_at = _now()
    r.version += 1
    approval_service.record(db, ctx, tenant_id=ctx.tenant_id, subject_type=SUBJECT, subject_id=r.id, action="completed")
    audit_service.record(db, ctx=ctx, action="travel.completed", resource_type=SUBJECT, resource_id=r.id)
    db.commit()
    return _detail(db, ctx, r)


# --- Attachments ------------------------------------------------------------------------


def add_attachment(
    db: Session, ctx: AuthContext, request_id: uuid.UUID, *, data: bytes, filename: str | None
) -> TravelDetail:
    r = _own_draft(db, ctx, request_id)
    if r.status not in ("draft", *PENDING):
        raise ConflictError("Documents can be added before the request is decided", code="not_editable")
    count = db.scalar(select(func.count()).select_from(TravelAttachment).where(TravelAttachment.request_id == r.id))
    if (count or 0) >= MAX_ATTACHMENTS:
        raise ConflictError(f"At most {MAX_ATTACHMENTS} documents per request", code="too_many_files")
    stored = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose=ATTACHMENT_PURPOSE,
        data=data,
        filename=filename,
        accept="document",
        max_bytes=get_settings().travel_attachment_max_bytes,
        uploaded_by=ctx.user_id,
    )
    db.add(TravelAttachment(tenant_id=ctx.tenant_id, request_id=r.id, file_id=stored.id, uploaded_by=ctx.user_id))
    audit_service.record(
        db,
        ctx=ctx,
        action="travel.attachment_added",
        resource_type=SUBJECT,
        resource_id=r.id,
        metadata={"size_bytes": len(data)},
    )
    db.commit()
    return _detail(db, ctx, r)


def read_attachment(
    db: Session, ctx: AuthContext, request_id: uuid.UUID, attachment_id: uuid.UUID
) -> tuple[bytes, str, str]:
    r = _load(db, ctx, request_id)
    if r.status == "draft" and r.employee_id != ctx.employee_id:
        raise NotFoundError("Travel request not found")
    a = db.scalar(
        select(TravelAttachment).where(TravelAttachment.id == attachment_id, TravelAttachment.request_id == r.id)
    )
    found = file_service.read(db, ctx.tenant_id, a.file_id) if a else None
    if found is None:
        raise NotFoundError("Document not found")
    content, f = found
    if r.employee_id != ctx.employee_id:
        audit_service.record(db, ctx=ctx, action="travel.attachment_viewed", resource_type=SUBJECT, resource_id=r.id)
        db.commit()
    return content, f.content_type, f.original_name or f"travel-document.{f.storage_key.rsplit('.', 1)[-1]}"


# --- Budget summary ---------------------------------------------------------------------


def summary(db: Session, ctx: AuthContext, year: int) -> TravelSummary:
    """Approved (and completed) estimated budgets by trip start month and department."""
    if not ctx.has(Perm.TRAVEL_READ_ALL):
        raise PermissionDeniedError("You cannot view travel budgets")
    T = TravelRequest
    approved = and_(
        T.tenant_id == ctx.tenant_id, T.status.in_(("approved", "completed")), extract("year", T.start_date) == year
    )

    def rows(key: Any) -> list[BudgetRow]:
        result = db.execute(
            select(key, T.currency, func.count(), func.sum(T.estimated_amount))
            .select_from(T)
            .join(Employee, Employee.id == T.employee_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(approved)
            .group_by(key, T.currency)
            .order_by(key, T.currency)
        ).all()
        return [
            BudgetRow(
                key=str(k) if k is not None else "No department", currency=c, trips=n, estimated_amount=s or Decimal(0)
            )
            for k, c, n, s in result
        ]

    month = func.to_char(T.start_date, "YYYY-MM")
    pending = db.scalar(select(func.count()).select_from(T).where(T.tenant_id == ctx.tenant_id, T.status.in_(PENDING)))
    totals = db.execute(
        select(T.currency, func.count(), func.sum(T.estimated_amount)).where(approved).group_by(T.currency)
    ).all()
    return TravelSummary(
        year=year,
        by_month=rows(month),
        by_department=rows(Department.name),
        totals=[BudgetRow(key="total", currency=c, trips=n, estimated_amount=s or Decimal(0)) for c, n, s in totals],
        pending=pending or 0,
    )
