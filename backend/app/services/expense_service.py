"""Expense categories, claims, receipts, approvals and reimbursement records.

Lifecycle::

    draft ──submit──▶ submitted ──start review──▶ under_review ──approve──▶ approved
      │                  │  └───────────────approve / reject─────────┘        │
      └──cancel──▶ cancelled ◀──cancel (owner, before review)                ▼
                                                     reimbursement_processing ──▶ reimbursed

Rules:
- Employees create and edit their own drafts; only drafts can change. Submitting checks
  category limits and receipt requirements.
- Receipts are PDF, PNG, JPEG or WebP (checked by content), at most ``receipt_max_bytes``,
  stored privately; only the owner, reviewers who can see the claim and finance can read them.
- Reviewers need ``expenses:approve`` (their reporting line) or ``expenses:approve`` +
  ``expenses:read:all`` (anyone). Nobody reviews their own claim.
- A claim is ``reimbursed`` only when a payment is recorded: manually with a reference by a
  user holding ``expenses:reimburse``, or when the payroll run that carries it is recorded
  paid. Approval alone never marks a claim reimbursed.
"""

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.integrations.files import detect_image
from app.integrations.storage import get_storage, new_key
from app.models import (
    CompanyProfile,
    Employee,
    ExpenseCategory,
    ExpenseClaim,
    ExpenseItem,
    StoredFile,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.expense import (
    CategoryOut,
    CategoryUpdate,
    CategoryWrite,
    ClaimCreate,
    ClaimDecision,
    ClaimOut,
    ClaimUpdate,
    ItemOut,
    ItemWrite,
    Reimbursement,
)
from app.services import approval_service, audit_service, file_service, notification_service, workflow_service
from app.services.schedule_service import local_today

RECEIPT_PURPOSE = "expense_receipt"
ALL = (Perm.EXPENSES_READ_ALL,)
TEAM = (Perm.EXPENSES_APPROVE,)
SELF = (Perm.EXPENSES_SUBMIT,)


def _now() -> datetime:
    return datetime.now(UTC)


# --- Categories -------------------------------------------------------------------------


def list_categories(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[CategoryOut]:
    stmt = select(ExpenseCategory).where(ExpenseCategory.tenant_id == ctx.tenant_id)
    if not include_inactive:
        stmt = stmt.where(ExpenseCategory.status == "active")
    return [CategoryOut.model_validate(c) for c in db.scalars(stmt.order_by(ExpenseCategory.name))]


def create_category(db: Session, ctx: AuthContext, data: CategoryWrite) -> CategoryOut:
    if db.scalar(
        select(ExpenseCategory.id).where(
            ExpenseCategory.tenant_id == ctx.tenant_id,
            or_(
                func.lower(ExpenseCategory.code) == data.code.lower(),
                func.lower(ExpenseCategory.name) == data.name.lower(),
            ),
        )
    ):
        raise ConflictError("A category with this name or code already exists")
    c = ExpenseCategory(tenant_id=ctx.tenant_id, **data.model_dump())
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise ConflictError("A category with this name or code already exists") from None
    audit_service.record(
        db,
        action="expense_category.created",
        resource_type="expense_category",
        resource_id=c.id,
        ctx=ctx,
        metadata={"name": c.name, "code": c.code},
    )
    db.commit()
    return CategoryOut.model_validate(c)


def update_category(db: Session, ctx: AuthContext, category_id: uuid.UUID, data: CategoryUpdate) -> CategoryOut:
    c = db.scalar(
        select(ExpenseCategory).where(ExpenseCategory.tenant_id == ctx.tenant_id, ExpenseCategory.id == category_id)
    )
    if c is None:
        raise NotFoundError("Category not found")
    values = data.model_dump(exclude_unset=True)
    before = {k: getattr(c, k) for k in values}
    for k, v in values.items():
        setattr(c, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A category with this name already exists") from None
    audit_service.record(
        db,
        action="expense_category.updated",
        resource_type="expense_category",
        resource_id=c.id,
        ctx=ctx,
        metadata={
            "changes": audit_service.diff(
                {k: str(v) if isinstance(v, Decimal) else v for k, v in before.items()},
                {k: str(v) if isinstance(v, Decimal) else v for k, v in values.items()},
            )
        },
    )
    db.commit()
    return CategoryOut.model_validate(c)


# --- Claims -----------------------------------------------------------------------------


def _items(db: Session, claim_id: uuid.UUID) -> list[ItemOut]:
    rows = db.execute(
        select(ExpenseItem, ExpenseCategory.name, StoredFile.original_name)
        .join(ExpenseCategory, ExpenseCategory.id == ExpenseItem.category_id)
        .outerjoin(StoredFile, StoredFile.id == ExpenseItem.receipt_file_id)
        .where(ExpenseItem.claim_id == claim_id)
        .order_by(ExpenseItem.expense_date, ExpenseItem.created_at)
    ).all()
    out = []
    for item, cat_name, receipt_name in rows:
        o = ItemOut.model_validate(item)
        o.category_name, o.has_receipt, o.receipt_name = cat_name, item.receipt_file_id is not None, receipt_name
        out.append(o)
    return out


def _problems(db: Session, claim: ExpenseClaim) -> list[str]:
    problems = []
    rows = db.execute(
        select(ExpenseItem, ExpenseCategory)
        .join(ExpenseCategory, ExpenseCategory.id == ExpenseItem.category_id)
        .where(ExpenseItem.claim_id == claim.id)
    ).all()
    if not rows:
        problems.append("Add at least one expense")
    for item, cat in rows:
        if cat.status != "active":
            problems.append(f"Category {cat.name} is no longer available")
        if cat.max_amount is not None and item.amount > cat.max_amount:
            problems.append(f"“{item.description}” exceeds the {cat.name} limit of {cat.max_amount}")
        if (
            cat.receipt_required_above is not None
            and item.amount > cat.receipt_required_above
            and item.receipt_file_id is None
        ):
            problems.append(f"“{item.description}” needs a receipt")
    # Phase 19: mileage trips over the company's evidence threshold need evidence attached.
    from app.services import mileage_service  # noqa: PLC0415

    problems.extend(mileage_service.claim_problems(db, claim))
    return problems


def _claim_out(db: Session, claim: ExpenseClaim, *, detail: bool = False) -> ClaimOut:
    out = ClaimOut.model_validate(claim)
    emp = db.get(Employee, claim.employee_id)
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    if detail:
        out.items = _items(db, claim.id)
        out.problems = _problems(db, claim) if claim.status == "draft" else []
    return out


def _next_number(db: Session, tenant_id: uuid.UUID) -> str:
    value = db.execute(
        text(
            "INSERT INTO tenant_sequences (tenant_id, name, value) VALUES (:t, 'expense_claim', 1) "
            "ON CONFLICT (tenant_id, name) DO UPDATE SET value = tenant_sequences.value + 1 RETURNING value"
        ),
        {"t": tenant_id},
    ).scalar_one()
    return f"EXP-{value:06d}"


def _can_view(db: Session, ctx: AuthContext, claim: ExpenseClaim) -> bool:
    if ctx.has(Perm.EXPENSES_REIMBURSE):
        return True
    return approval_service.can_view(db, ctx, claim.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF)


def _claim(db: Session, ctx: AuthContext, claim_id: uuid.UUID, *, own: bool = False) -> ExpenseClaim:
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == ctx.tenant_id, ExpenseClaim.id == claim_id))
    if claim is None or (own and claim.employee_id != ctx.employee_id) or not _can_view(db, ctx, claim):
        raise NotFoundError("Expense claim not found")
    return claim


def _draft(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> ExpenseClaim:
    claim = _claim(db, ctx, claim_id, own=True)
    if claim.status != "draft":
        raise ConflictError("Only draft claims can be changed", code="claim_not_draft")
    return claim


def create_claim(db: Session, ctx: AuthContext, data: ClaimCreate) -> ClaimOut:
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    currency = db.scalar(select(CompanyProfile.default_currency).where(CompanyProfile.tenant_id == ctx.tenant_id))
    claim = ExpenseClaim(
        tenant_id=ctx.tenant_id,
        number=_next_number(db, ctx.tenant_id),
        employee_id=ctx.employee_id,
        title=data.title,
        currency=currency or "INR",
        created_by=ctx.user_id,
    )
    db.add(claim)
    db.flush()
    audit_service.record(
        db,
        action="expense.claim_created",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"employee_id": str(ctx.employee_id), "number": claim.number},
    )
    db.commit()
    return _claim_out(db, claim, detail=True)


def update_claim(db: Session, ctx: AuthContext, claim_id: uuid.UUID, data: ClaimUpdate) -> ClaimOut:
    claim = _draft(db, ctx, claim_id)
    claim.title = data.title
    db.commit()
    return _claim_out(db, claim, detail=True)


def _recompute_total(db: Session, claim: ExpenseClaim) -> None:
    claim.total_amount = Decimal(
        db.scalar(select(func.coalesce(func.sum(ExpenseItem.amount), 0)).where(ExpenseItem.claim_id == claim.id)) or 0
    )


def add_item(db: Session, ctx: AuthContext, claim_id: uuid.UUID, data: ItemWrite) -> ClaimOut:
    claim = _draft(db, ctx, claim_id)
    cat = db.scalar(
        select(ExpenseCategory).where(
            ExpenseCategory.tenant_id == ctx.tenant_id, ExpenseCategory.id == data.category_id
        )
    )
    if cat is None or cat.status != "active":
        raise ValidationFailedError("Choose an active expense category")
    if data.expense_date > local_today(db, ctx.tenant_id):
        raise ValidationFailedError("Expenses cannot be dated in the future")
    db.add(ExpenseItem(tenant_id=ctx.tenant_id, claim_id=claim.id, **data.model_dump()))
    db.flush()
    _recompute_total(db, claim)
    db.commit()
    return _claim_out(db, claim, detail=True)


def _item(db: Session, claim: ExpenseClaim, item_id: uuid.UUID) -> ExpenseItem:
    item = db.scalar(select(ExpenseItem).where(ExpenseItem.claim_id == claim.id, ExpenseItem.id == item_id))
    if item is None:
        raise NotFoundError("Expense not found")
    return item


def remove_item(db: Session, ctx: AuthContext, claim_id: uuid.UUID, item_id: uuid.UUID) -> ClaimOut:
    claim = _draft(db, ctx, claim_id)
    db.delete(_item(db, claim, item_id))
    db.flush()
    _recompute_total(db, claim)
    db.commit()
    return _claim_out(db, claim, detail=True)


def attach_receipt(
    db: Session, ctx: AuthContext, claim_id: uuid.UUID, item_id: uuid.UUID, *, data: bytes, filename: str | None
) -> ClaimOut:
    claim = _draft(db, ctx, claim_id)
    item = _item(db, claim, item_id)
    stored = store_receipt(db, ctx, data, filename)
    item.receipt_file_id = stored.id
    audit_service.record(
        db,
        action="expense.receipt_attached",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"item_id": str(item.id), "size_bytes": len(data)},
    )
    db.commit()
    return _claim_out(db, claim, detail=True)


def store_receipt(db: Session, ctx: AuthContext, data: bytes, filename: str | None) -> StoredFile:
    """Check, malware-scan and store a receipt (PDF or image). Shared by receipt scans and
    mileage evidence (Phase 19)."""
    limit = get_settings().receipt_max_bytes
    if len(data) > limit:
        raise PayloadTooLargeError(f"The receipt must be at most {limit // (1024 * 1024)} MB")
    file_type = ("application/pdf", "pdf") if data.startswith(b"%PDF-") else None
    if file_type is None and (img := detect_image(data)):
        file_type = (img.content_type, img.extension)
    if file_type is None:
        raise ValidationFailedError("Upload the receipt as a PDF, PNG, JPEG or WebP file", code="unsupported_file_type")
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=RECEIPT_PURPOSE, actor=ctx.user_id)
    key = new_key(ctx.tenant_id, RECEIPT_PURPOSE, file_type[1])
    get_storage().put(key, data, file_type[0])
    stored = StoredFile(
        tenant_id=ctx.tenant_id,
        purpose=RECEIPT_PURPOSE,
        storage_key=key,
        content_type=file_type[0],
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        original_name=(filename or "")[:255] or None,
        uploaded_by=ctx.user_id,
        **scan,
    )
    db.add(stored)
    db.flush()
    return stored


def read_receipt(db: Session, ctx: AuthContext, claim_id: uuid.UUID, item_id: uuid.UUID) -> tuple[bytes, str, str]:
    claim = _claim(db, ctx, claim_id)
    item = _item(db, claim, item_id)
    stored = db.get(StoredFile, item.receipt_file_id) if item.receipt_file_id else None
    if stored is not None:
        file_service.ensure_servable(stored)
    content = get_storage().get(stored.storage_key) if stored else None
    if stored is None or content is None:
        raise NotFoundError("Receipt not found")
    if claim.employee_id != ctx.employee_id:
        audit_service.record(
            db,
            action="expense.receipt_viewed",
            resource_type="expense_claim",
            resource_id=claim.id,
            ctx=ctx,
            metadata={"item_id": str(item.id)},
        )
        db.commit()
    return content, stored.content_type, f"receipt-{claim.number}.{stored.storage_key.rsplit('.', 1)[-1]}"


def submit(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> ClaimOut:
    claim = _draft(db, ctx, claim_id)
    problems = _problems(db, claim)
    if problems:
        raise ValidationFailedError(problems[0], code="claim_incomplete", details={"problems": problems})
    claim.status, claim.submitted_at = "submitted", _now()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="expense_claim",
        subject_id=claim.id,
        action="submitted",
        data={"total": str(claim.total_amount)},
    )
    audit_service.record(
        db,
        action="expense.claim_submitted",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"employee_id": str(claim.employee_id), "total": str(claim.total_amount)},
    )
    workflow_service.emit(
        db,
        tenant_id=ctx.tenant_id,
        event_type="expense.submitted",
        subject_type="expense_claim",
        subject_id=claim.id,
        employee_id=claim.employee_id,
        extra={"total_amount": float(claim.total_amount), "currency": claim.currency},
        actor_user_id=ctx.user_id,
    )
    emp = db.get(Employee, claim.employee_id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.manager_user(db, ctx.tenant_id, claim.employee_id)],
        type="expense.submitted",
        title=f"Expense claim from {emp.full_name if emp else 'an employee'}",
        body=f"{claim.number}: {claim.title} ({claim.currency} {claim.total_amount})",
        resource_type="expense_claim",
        resource_id=claim.id,
        link="/expenses/approvals",
        exclude_user=ctx.user_id,
    )
    _commit(db)
    return _claim_out(db, claim, detail=True)


def cancel(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> ClaimOut:
    claim = _claim(db, ctx, claim_id, own=True)
    if claim.status not in ("draft", "submitted"):
        raise ConflictError(
            "Only draft or submitted claims that are not yet under review can be cancelled", code="not_cancellable"
        )
    claim.status = "cancelled"
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type="expense_claim", subject_id=claim.id, action="cancelled"
    )
    audit_service.record(
        db,
        action="expense.claim_cancelled",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"employee_id": str(claim.employee_id)},
    )
    _commit(db)
    return _claim_out(db, claim, detail=True)


def _commit(db: Session) -> None:
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise ConflictError(
            "This claim was changed by someone else. Reload and try again.", code="stale_version"
        ) from None


def decide(db: Session, ctx: AuthContext, claim_id: uuid.UUID, data: ClaimDecision) -> ClaimOut:
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == ctx.tenant_id, ExpenseClaim.id == claim_id))
    if claim is None:
        raise NotFoundError("Expense claim not found")
    approval_service.check_reviewer(
        db,
        ctx,
        claim.employee_id,
        approve_perm=Perm.EXPENSES_APPROVE,
        all_perm=Perm.EXPENSES_READ_ALL,
        label="expense claim",
    )
    approval_service.lock(db, ctx.tenant_id, claim.id, "expense")
    db.refresh(claim, with_for_update=True)
    allowed = {
        "start_review": ("submitted",),
        "approve": ("submitted", "under_review"),
        "reject": ("submitted", "under_review"),
    }
    if claim.status not in allowed[data.action]:
        raise ConflictError("This claim has already been decided", code="already_reviewed")
    now = _now()
    if data.action == "start_review":
        claim.status = "under_review"
    else:
        claim.status = "approved" if data.action == "approve" else "rejected"
        claim.reviewed_by, claim.reviewed_at, claim.review_comment = ctx.user_id, now, data.comment
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="expense_claim",
        subject_id=claim.id,
        action=claim.status,
        comment=data.comment,
    )
    audit_service.record(
        db,
        action=f"expense.claim_{claim.status}",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"employee_id": str(claim.employee_id), "total": str(claim.total_amount)},
    )
    if claim.status == "approved":
        workflow_service.emit(
            db,
            tenant_id=ctx.tenant_id,
            event_type="expense.approved",
            subject_type="expense_claim",
            subject_id=claim.id,
            employee_id=claim.employee_id,
            extra={"total_amount": float(claim.total_amount), "currency": claim.currency},
            actor_user_id=ctx.user_id,
        )
    if claim.status in ("approved", "rejected"):
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, claim.employee_id)],
            type=f"expense.{claim.status}",
            title=f"Expense claim {claim.number} {claim.status}",
            body=data.comment,
            resource_type="expense_claim",
            resource_id=claim.id,
            link="/expenses",
            exclude_user=ctx.user_id,
        )
    _commit(db)
    return _claim_out(db, claim, detail=True)


def reimburse(db: Session, ctx: AuthContext, claim_id: uuid.UUID, data: Reimbursement) -> ClaimOut:
    from app.services import payroll_service

    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == ctx.tenant_id, ExpenseClaim.id == claim_id))
    if claim is None:
        raise NotFoundError("Expense claim not found")
    if claim.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot record reimbursement of your own claim", code="self_approval")
    approval_service.lock(db, ctx.tenant_id, claim.id, "expense")
    db.refresh(claim, with_for_update=True)
    now = _now()
    if data.method == "payroll":
        if claim.status != "approved":
            raise ConflictError("Only approved claims can be scheduled for reimbursement", code="claim_not_approved")
        if claim.reimburse_via_payroll:
            raise ConflictError("This claim is already scheduled through payroll", code="already_scheduled")
        payroll_service.add_expense_adjustment(db, ctx, claim, data.period_id)  # type: ignore[arg-type]
        claim.reimburse_via_payroll = True
        action = "scheduled_in_payroll"
    else:
        if claim.reimburse_via_payroll:
            raise ConflictError(
                "This claim is reimbursed through payroll; record the payroll payment instead", code="via_payroll"
            )
        if data.status == "processing":
            if claim.status != "approved":
                raise ConflictError("Only approved claims can move to reimbursement", code="claim_not_approved")
            claim.status = "reimbursement_processing"
        else:
            if claim.status not in ("approved", "reimbursement_processing"):
                raise ConflictError("Only approved claims can be marked reimbursed", code="claim_not_approved")
            claim.status, claim.reimbursed_at, claim.reimbursed_by = "reimbursed", now, ctx.user_id
            claim.reimbursement_reference = data.reference
        action = claim.status
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="expense_claim",
        subject_id=claim.id,
        action=action,
        data={
            "method": data.method,
            "reference": data.reference,
            "period_id": str(data.period_id) if data.period_id else None,
        },
    )
    audit_service.record(
        db,
        action=f"expense.{action}",
        resource_type="expense_claim",
        resource_id=claim.id,
        ctx=ctx,
        metadata={"employee_id": str(claim.employee_id), "method": data.method},
    )
    if claim.status == "reimbursed":
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, claim.employee_id)],
            type="expense.reimbursed",
            title=f"Expense claim {claim.number} reimbursed",
            body=f"Reference: {claim.reimbursement_reference}",
            resource_type="expense_claim",
            resource_id=claim.id,
            link="/expenses",
            exclude_user=ctx.user_id,
        )
    _commit(db)
    return _claim_out(db, claim, detail=True)


def get_claim(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> ClaimOut:
    return _claim_out(db, _claim(db, ctx, claim_id), detail=True)


def history(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> list[Any]:
    _claim(db, ctx, claim_id)
    return approval_service.history(db, ctx.tenant_id, "expense_claim", claim_id)


def list_claims(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool = False,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Page[ClaimOut]:
    if mine:
        if ctx.employee_id is None:
            return Page.build([], 0, page, page_size)
        vis = ExpenseClaim.employee_id == ctx.employee_id
    elif ctx.has(Perm.EXPENSES_REIMBURSE):
        vis = ExpenseClaim.status != "draft"
    else:
        vis = approval_service.visibility(
            ctx, ExpenseClaim.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=SELF
        )
    stmt = select(ExpenseClaim).where(ExpenseClaim.tenant_id == ctx.tenant_id, vis)
    if not mine:
        # Other people's drafts are private to their owner.
        stmt = stmt.where(or_(ExpenseClaim.status != "draft", ExpenseClaim.employee_id == ctx.employee_id))
    if status:
        stmt = stmt.where(ExpenseClaim.status == status)
    if employee_id:
        stmt = stmt.where(ExpenseClaim.employee_id == employee_id)
    if start:
        stmt = stmt.where(func.date(ExpenseClaim.created_at) >= start)
    if end:
        stmt = stmt.where(func.date(ExpenseClaim.created_at) <= end)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(ExpenseClaim.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return Page.build([_claim_out(db, c) for c in rows], total, page, page_size)


def export_rows(db: Session, ctx: AuthContext, start: date, end: date) -> Iterator[list[Any]]:
    yield [
        "Claim",
        "Employee code",
        "Employee",
        "Title",
        "Status",
        "Currency",
        "Total",
        "Submitted",
        "Reimbursed",
        "Reference",
    ]
    vis = approval_service.visibility(ctx, ExpenseClaim.employee_id, all_perms=ALL, team_perms=TEAM, self_perms=())
    if ctx.has(Perm.EXPENSES_REIMBURSE):
        vis = ExpenseClaim.tenant_id == ctx.tenant_id
    stmt = (
        select(ExpenseClaim, Employee)
        .join(Employee, Employee.id == ExpenseClaim.employee_id)
        .where(
            ExpenseClaim.tenant_id == ctx.tenant_id,
            vis,
            ExpenseClaim.status != "draft",
            func.date(ExpenseClaim.submitted_at).between(start, end),
        )
        .order_by(ExpenseClaim.submitted_at)
        .execution_options(yield_per=1000)
    )
    for c, e in db.execute(stmt):
        yield [
            c.number,
            e.employee_code,
            e.full_name,
            c.title,
            c.status,
            c.currency,
            str(c.total_amount),
            c.submitted_at.isoformat() if c.submitted_at else "",
            c.reimbursed_at.isoformat() if c.reimbursed_at else "",
            c.reimbursement_reference or "",
        ]
