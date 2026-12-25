"""Phase 17 data governance: data classification, employee data-access history, privacy
requests and legal holds (``privacy:manage``; the access history needs ``audit:read``).

* **Privacy requests are tracked, not executed.** Completing an "erasure" request records the
  outcome. It deletes nothing by itself: HR carries out the request in the relevant modules,
  where the existing retention and archive rules apply. A request about an employee under an
  active legal hold cannot be completed as an erasure.
* **Legal holds preserve records.** While a hold is active, automatic retention jobs skip the
  employee (see ``not_held``).
* **The access history reads the audit trail.** It needs no new logging. It shows who viewed,
  revealed, exported or changed the employee's record, and when; never the values.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.models import AuditLog, Employee, LegalHold, PrivacyRequest, TenantMembership, User
from app.schemas.common import Page
from app.schemas.governance import (
    AccessHistoryEntry,
    ClassifiedField,
    LegalHoldOut,
    LegalHoldRelease,
    LegalHoldWrite,
    PrivacyRequestOut,
    PrivacyRequestUpdate,
    PrivacyRequestWrite,
)
from app.services import audit_service
from app.services.checklist_service import company_today
from app.services.settlement_common import next_number

# Statutory response period commonly applied to data-subject requests (DPDP Act rules are not
# final; companies can set any due date on the request). This is a default, not legal advice.
DEFAULT_DUE_DAYS = 30

# ------------------------------------------------------------------ classification

# Restricted: identity numbers, bank details, salary, health, biometric-like evidence.
# Confidential: personal contact details, performance, disciplinary and settlement data.
# Internal: organisational data visible to colleagues. Public: what the company publishes.
CLASSIFICATION: list[dict[str, Any]] = [
    {
        "area": "Employee",
        "field": "name, employee code, designation, department, work e-mail",
        "classification": "internal",
        "access": "employees:read:team / read:all; directory per plan",
    },
    {
        "area": "Employee",
        "field": "personal e-mail, phone, address, date of birth, emergency contacts",
        "classification": "confidential",
        "access": "employees:read:all, the employee (self)",
    },
    {
        "area": "Employee",
        "field": "compensation (CTC, salary structure)",
        "classification": "restricted",
        "access": "employees:read:compensation",
    },
    {
        "area": "Bank",
        "field": "bank account number",
        "classification": "restricted",
        "access": "masked by default; reveal is audited (payroll)",
    },
    {
        "area": "Statutory",
        "field": "PAN, Aadhaar, UAN, ESIC number",
        "classification": "restricted",
        "access": "masked; statutory permissions; never sent to AI",
    },
    {
        "area": "Payroll",
        "field": "payslips, payroll runs, tax declarations",
        "classification": "restricted",
        "access": "payroll permissions; the employee (own payslips)",
    },
    {
        "area": "Documents",
        "field": "documents in sensitive categories",
        "classification": "restricted",
        "access": "documents:read:sensitive",
    },
    {
        "area": "Documents",
        "field": "other employee documents",
        "classification": "confidential",
        "access": "documents:read",
    },
    {
        "area": "Attendance",
        "field": "verification selfies and precise location",
        "classification": "restricted",
        "access": "attendance verification review; erased after the retention period unless on legal hold",
    },
    {
        "area": "Attendance / leave",
        "field": "records, balances, requests",
        "classification": "confidential",
        "access": "attendance/leave read permissions, managers (team)",
    },
    {
        "area": "Performance",
        "field": "reviews, ratings, goals",
        "classification": "confidential",
        "access": "performance permissions, the reviewer chain",
    },
    {
        "area": "Settlement",
        "field": "loans, F&F, gratuity",
        "classification": "restricted",
        "access": "settlement and payroll permissions",
    },
    {
        "area": "Recruitment",
        "field": "candidate CVs, notes, salary expectations",
        "classification": "confidential",
        "access": "recruitment permissions; salary needs recruitment:salary",
    },
    {
        "area": "Surveys",
        "field": "survey answers",
        "classification": "confidential",
        "access": "aggregates only, minimum group size",
    },
    {
        "area": "Analytics",
        "field": "aggregate people analytics",
        "classification": "internal",
        "access": "analytics:read; small groups suppressed",
    },
    {
        "area": "Audit",
        "field": "audit trail (actions, actors, request ids)",
        "classification": "confidential",
        "access": "audit:read; sensitive metadata masked",
    },
    {"area": "Company", "field": "company name, logo, careers page", "classification": "public", "access": "anyone"},
]


def classification(ctx: AuthContext) -> list[ClassifiedField]:
    if not ctx.has_any(Perm.AUDIT_READ, Perm.PRIVACY_MANAGE):
        raise PermissionDeniedError("You cannot view the data classification")
    return [ClassifiedField(**row) for row in CLASSIFICATION]


# ------------------------------------------------------------------ access history


def access_history(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, *, page: int = 1, page_size: int = 50
) -> Page[AccessHistoryEntry]:
    """Audit entries about one employee: the employee row itself and records filed under it."""
    if not ctx.has(Perm.AUDIT_READ):
        raise PermissionDeniedError("You cannot view access history")
    if not db.scalar(select(Employee.id).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id)):
        raise NotFoundError("Employee not found")
    key = str(employee_id)
    condition = and_(
        AuditLog.tenant_id == ctx.tenant_id,
        or_(
            and_(AuditLog.resource_type == "employee", AuditLog.resource_id == key),
            AuditLog.meta["employee_id"].astext == key,
        ),
    )
    total = db.scalar(select(func.count()).select_from(AuditLog).where(condition)) or 0
    rows = db.execute(
        select(AuditLog.created_at, AuditLog.action, AuditLog.resource_type, User.email, AuditLog.request_id)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(condition)
        .order_by(AuditLog.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return Page.build(
        [AccessHistoryEntry(at=r[0], action=r[1], resource_type=r[2], actor_email=r[3], request_id=r[4]) for r in rows],
        total,
        page,
        page_size,
    )


# ------------------------------------------------------------------ legal holds


def _require_privacy(ctx: AuthContext) -> None:
    if not ctx.has(Perm.PRIVACY_MANAGE):
        raise PermissionDeniedError("You cannot manage privacy requests or legal holds")


def not_held(tenant_id: Any, employee_column: Any) -> ColumnElement[bool]:
    """SQL condition: the employee is not under an active legal hold (for retention jobs)."""
    held = select(LegalHold.employee_id).where(LegalHold.tenant_id == tenant_id, LegalHold.released_at.is_(None))
    return employee_column.not_in(held)


def is_held(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(
            select(LegalHold.id).where(
                LegalHold.tenant_id == tenant_id, LegalHold.employee_id == employee_id, LegalHold.released_at.is_(None)
            )
        )
    )


def _hold_out(h: LegalHold, first: str, last: str | None, email: str | None) -> LegalHoldOut:
    return LegalHoldOut(
        id=h.id,
        employee_id=h.employee_id,
        employee_name=f"{first} {last or ''}".strip(),
        matter=h.matter,
        reason=h.reason,
        placed_at=h.placed_at,
        placed_by_email=email,
        released_at=h.released_at,
        release_reason=h.release_reason,
    )


def _holds(db: Session, ctx: AuthContext, *conditions: Any) -> list[LegalHoldOut]:
    rows = db.execute(
        select(LegalHold, Employee.first_name, Employee.last_name, User.email)
        .join(Employee, Employee.id == LegalHold.employee_id)
        .outerjoin(User, User.id == LegalHold.placed_by)
        .where(LegalHold.tenant_id == ctx.tenant_id, *conditions)
        .order_by(LegalHold.placed_at.desc())
    ).all()
    return [_hold_out(*r) for r in rows]


def list_holds(db: Session, ctx: AuthContext, *, include_released: bool = False) -> list[LegalHoldOut]:
    _require_privacy(ctx)
    return _holds(db, ctx, *(() if include_released else (LegalHold.released_at.is_(None),)))


def place_hold(db: Session, ctx: AuthContext, data: LegalHoldWrite) -> LegalHoldOut:
    _require_privacy(ctx)
    if not db.scalar(select(Employee.id).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id)):
        raise NotFoundError("Employee not found")
    hold = LegalHold(
        tenant_id=ctx.tenant_id,
        employee_id=data.employee_id,
        matter=data.matter.strip(),
        reason=data.reason.strip(),
        placed_by=ctx.user_id,
    )
    db.add(hold)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="legal_hold.placed",
        resource_type="legal_hold",
        resource_id=hold.id,
        metadata={"employee_id": str(data.employee_id), "matter": hold.matter},
    )
    db.commit()
    return _holds(db, ctx, LegalHold.id == hold.id)[0]


def release_hold(db: Session, ctx: AuthContext, hold_id: uuid.UUID, data: LegalHoldRelease) -> LegalHoldOut:
    _require_privacy(ctx)
    hold = db.scalar(
        select(LegalHold).where(LegalHold.id == hold_id, LegalHold.tenant_id == ctx.tenant_id).with_for_update()
    )
    if hold is None:
        raise NotFoundError("Legal hold not found")
    if hold.released_at is not None:
        raise ConflictError("This hold was already released", code="already_released")
    hold.released_at, hold.released_by, hold.release_reason = datetime.now(UTC), ctx.user_id, data.reason.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="legal_hold.released",
        resource_type="legal_hold",
        resource_id=hold.id,
        metadata={"employee_id": str(hold.employee_id)},
    )
    db.commit()
    return _holds(db, ctx, LegalHold.id == hold.id)[0]


# ------------------------------------------------------------------ privacy requests


def _request_outs(
    db: Session, ctx: AuthContext, *conditions: Any, page: int = 1, page_size: int = 50
) -> tuple[list[PrivacyRequestOut], int]:
    today = company_today(db, ctx.tenant_id)
    where = [PrivacyRequest.tenant_id == ctx.tenant_id, *conditions]
    total = db.scalar(select(func.count()).select_from(PrivacyRequest).where(*where)) or 0
    held = select(LegalHold.employee_id).where(LegalHold.tenant_id == ctx.tenant_id, LegalHold.released_at.is_(None))
    rows = db.execute(
        select(
            PrivacyRequest,
            Employee.first_name,
            Employee.last_name,
            PrivacyRequest.employee_id.in_(held),
        )
        .outerjoin(Employee, Employee.id == PrivacyRequest.employee_id)
        .where(*where)
        .order_by(PrivacyRequest.due_on, PrivacyRequest.created_at)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    out = [
        PrivacyRequestOut(
            id=r.id,
            reference=r.reference,
            request_type=r.request_type,
            status=r.status,
            employee_id=r.employee_id,
            employee_name=f"{first} {last or ''}".strip() if first else None,
            requester_name=r.requester_name,
            received_on=r.received_on,
            due_on=r.due_on,
            overdue=r.status in ("received", "in_progress") and r.due_on < today,
            description=r.description,
            resolution=r.resolution,
            assigned_to=r.assigned_to,
            legal_hold=bool(held_flag),
            created_at=r.created_at,
            closed_at=r.closed_at,
        )
        for r, first, last, held_flag in rows
    ]
    return out, total


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None = None,
    open_only: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> Page[PrivacyRequestOut]:
    _require_privacy(ctx)
    conditions: list[Any] = []
    if status:
        conditions.append(PrivacyRequest.status == status)
    if open_only:
        conditions.append(PrivacyRequest.status.in_(("received", "in_progress")))
    items, total = _request_outs(db, ctx, *conditions, page=page, page_size=page_size)
    return Page.build(items, total, page, page_size)


def create_request(db: Session, ctx: AuthContext, data: PrivacyRequestWrite) -> PrivacyRequestOut:
    _require_privacy(ctx)
    if data.employee_id and not db.scalar(
        select(Employee.id).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id)
    ):
        raise NotFoundError("Employee not found")
    req = PrivacyRequest(
        tenant_id=ctx.tenant_id,
        reference=next_number(db, ctx.tenant_id, "privacy_request", "PRQ"),
        employee_id=data.employee_id,
        requester_name=(data.requester_name or "").strip() or None,
        request_type=data.request_type,
        received_on=data.received_on,
        due_on=data.due_on or data.received_on + timedelta(days=DEFAULT_DUE_DAYS),
        description=data.description,
        created_by=ctx.user_id,
    )
    db.add(req)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="privacy_request.created",
        resource_type="privacy_request",
        resource_id=req.id,
        metadata={
            "type": req.request_type,
            "reference": req.reference,
            **({"employee_id": str(req.employee_id)} if req.employee_id else {}),
        },
    )
    db.commit()
    return _request_outs(db, ctx, PrivacyRequest.id == req.id)[0][0]


_TRANSITIONS = {
    "received": {"in_progress", "completed", "rejected"},
    "in_progress": {"completed", "rejected"},
    "completed": set(),
    "rejected": set(),
}


def update_request(
    db: Session, ctx: AuthContext, request_id: uuid.UUID, data: PrivacyRequestUpdate
) -> PrivacyRequestOut:
    _require_privacy(ctx)
    req = db.scalar(
        select(PrivacyRequest)
        .where(PrivacyRequest.id == request_id, PrivacyRequest.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if req is None:
        raise NotFoundError("Privacy request not found")
    if data.status != req.status and data.status not in _TRANSITIONS[req.status]:
        raise ConflictError(f"A {req.status} request cannot become {data.status}", code="invalid_transition")
    if data.status in ("completed", "rejected") and not (data.resolution or "").strip():
        raise ConflictError("Record the outcome before closing the request", code="resolution_required")
    if (
        data.status == "completed"
        and req.request_type == "erasure"
        and req.employee_id
        and is_held(db, ctx.tenant_id, req.employee_id)
    ):
        raise ConflictError(
            "This employee is under a legal hold: erasure cannot be completed until the hold is released",
            code="legal_hold",
        )
    if data.assigned_to is not None and not db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.user_id == data.assigned_to
        )
    ):
        raise NotFoundError("User not found in this company")
    previous = req.status
    req.status = data.status
    if data.resolution is not None:
        req.resolution = data.resolution
    if data.assigned_to is not None:
        req.assigned_to = data.assigned_to
    if data.status in ("completed", "rejected") and req.closed_at is None:
        req.closed_at = datetime.now(UTC)
    audit_service.record(
        db,
        ctx=ctx,
        action="privacy_request.updated",
        resource_type="privacy_request",
        resource_id=req.id,
        metadata={
            "from": previous,
            "to": req.status,
            "reference": req.reference,
            **({"employee_id": str(req.employee_id)} if req.employee_id else {}),
        },
    )
    db.commit()
    return _request_outs(db, ctx, PrivacyRequest.id == req.id)[0][0]
