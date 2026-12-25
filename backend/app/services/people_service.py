"""Employee personal records (Phase 9). See ``app.models.people`` for the data rules.

Access: an employee manages their own emergency contacts and bank account and their own tax
declaration; HR reads contacts (``employees:read:all``) and edits them (``employees:update``);
payroll sees bank accounts masked (``payroll:read``) and may reveal the full number or verify it
(``payroll:process``, both audited); payroll configures declaration items and windows
(``payroll:configure``) and reviews declarations (``payroll:process``). Policies are managed with
``documents:manage``; every member with an employee record acknowledges them. Managers get none
of this data.
"""

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import secrets as secret_store
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    BankAccount,
    CompanyPolicy,
    EmergencyContact,
    Employee,
    MembershipStatus,
    PolicyAcknowledgement,
    PolicyVersion,
    TaxDeclaration,
    TaxDeclarationItem,
    TaxDeclarationLine,
    TaxDeclarationWindow,
    TenantMembership,
    User,
)
from app.services import audit_service, notification_service

MAX_CONTACTS = 5
ACCOUNT_RE = re.compile(r"^[A-Z0-9]{4,34}$")
ROUTING_RE = re.compile(r"^[A-Z0-9]{4,20}$")


def _now() -> datetime:
    return datetime.now(UTC)


def _employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


def _self_or(ctx: AuthContext, employee_id: uuid.UUID, *perms: Perm) -> bool:
    """True when acting on oneself; otherwise requires one of ``perms`` (raises if missing)."""
    if ctx.employee_id is not None and ctx.employee_id == employee_id:
        return True
    if not any(ctx.has(p) for p in perms):
        raise NotFoundError("Employee not found")  # do not reveal records of other people
    return False


def _user_of(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.employee_id == employee_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


# --- Emergency contacts --------------------------------------------------------------------


def _contact_out(c: EmergencyContact) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "relationship": c.relationship,
        "phone": c.phone,
        "alternate_phone": c.alternate_phone,
        "email": c.email,
        "is_primary": c.is_primary,
    }


def list_contacts(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> list[dict]:
    _self_or(ctx, employee_id, Perm.EMPLOYEES_READ_ALL)
    _employee(db, ctx, employee_id)
    rows = db.scalars(
        select(EmergencyContact)
        .where(EmergencyContact.tenant_id == ctx.tenant_id, EmergencyContact.employee_id == employee_id)
        .order_by(EmergencyContact.is_primary.desc(), EmergencyContact.created_at)
    ).all()
    return [_contact_out(c) for c in rows]


def save_contacts(db: Session, ctx: AuthContext, employee_id: uuid.UUID, items: list[dict]) -> list[dict]:
    """Replace the list (at most five; exactly one primary when any)."""
    own = _self_or(ctx, employee_id, Perm.EMPLOYEES_UPDATE)
    if own and not ctx.has(Perm.EMPLOYEES_UPDATE_SELF):
        raise PermissionDeniedError("You cannot change your own records")
    _employee(db, ctx, employee_id)
    if len(items) > MAX_CONTACTS:
        raise ValidationFailedError(f"Add at most {MAX_CONTACTS} emergency contacts")
    if items and sum(1 for i in items if i.get("is_primary")) != 1:
        raise ValidationFailedError("Mark exactly one contact as primary")
    existing = db.scalars(
        select(EmergencyContact).where(
            EmergencyContact.tenant_id == ctx.tenant_id, EmergencyContact.employee_id == employee_id
        )
    ).all()
    for c in existing:
        db.delete(c)
    db.flush()
    for i in items:
        db.add(EmergencyContact(tenant_id=ctx.tenant_id, employee_id=employee_id, **i))
    audit_service.record(
        db,
        ctx=ctx,
        action="employee.emergency_contacts_updated",
        resource_type="employee",
        resource_id=employee_id,
        metadata={"count": len(items), "by_self": own},
    )
    db.commit()
    return list_contacts(db, ctx, employee_id)


# --- Bank account ----------------------------------------------------------------------------


def _bank_out(a: BankAccount | None, *, reveal: str | None = None) -> dict | None:
    if a is None:
        return None
    return {
        "account_holder": a.account_holder,
        "bank_name": a.bank_name,
        "routing_code": a.routing_code,
        "account_number_masked": f"••••{a.account_last4}",
        "account_number": reveal,
        "status": a.status,
        "verified_at": a.verified_at,
        "rejection_reason": a.rejection_reason,
        "updated_at": a.updated_at,
    }


def _account(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, *, lock: bool = False) -> BankAccount | None:
    stmt = select(BankAccount).where(BankAccount.tenant_id == tenant_id, BankAccount.employee_id == employee_id)
    return db.scalar(stmt.with_for_update() if lock else stmt)


def get_bank(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> dict | None:
    _self_or(ctx, employee_id, Perm.PAYROLL_READ)
    _employee(db, ctx, employee_id)
    return _bank_out(_account(db, ctx.tenant_id, employee_id))


def save_bank(db: Session, ctx: AuthContext, employee_id: uuid.UUID, data: dict) -> dict | None:
    """Employees change their own account (``payroll:process`` may correct it). Every change goes
    back to "pending verification" and the employee is told, so an unexpected change is noticed."""
    own = _self_or(ctx, employee_id, Perm.PAYROLL_PROCESS)
    if own and not ctx.has(Perm.EMPLOYEES_UPDATE_SELF):
        raise PermissionDeniedError("You cannot change your own records")
    _employee(db, ctx, employee_id)
    number = re.sub(r"[\s-]", "", data["account_number"]).upper()
    routing = re.sub(r"[\s-]", "", data["routing_code"]).upper()
    if not ACCOUNT_RE.match(number):
        raise ValidationFailedError(
            "Enter the account number (4–34 letters or digits)",
            details=[{"field": "account_number", "message": "4–34 letters or digits"}],
        )
    if not ROUTING_RE.match(routing):
        raise ValidationFailedError(
            "Enter the bank's branch or routing code",
            details=[{"field": "routing_code", "message": "4–20 letters or digits"}],
        )
    a = _account(db, ctx.tenant_id, employee_id, lock=True)
    if a is None:
        a = BankAccount(tenant_id=ctx.tenant_id, employee_id=employee_id)
        db.add(a)
    a.account_holder = data["account_holder"].strip()
    a.bank_name = data["bank_name"].strip()
    a.routing_code = routing
    a.account_number_encrypted = secret_store.encrypt(number)
    a.account_last4 = number[-4:]
    a.status, a.verified_by, a.verified_at, a.rejection_reason = "pending_verification", None, None, None
    a.updated_by = ctx.user_id
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="employee.bank_account_changed",
        resource_type="employee",
        resource_id=employee_id,
        metadata={"last4": a.account_last4, "by_self": own},  # never the full number
    )
    owner = _user_of(db, ctx.tenant_id, employee_id)
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[owner],
        type="employee.bank_account_changed",
        title=f"Your salary bank account was changed (ending {a.account_last4})",
        body="If you did not make this change, contact HR or payroll immediately.",
        link="/profile?tab=personal",
        force_email=True,
    )
    db.commit()
    db.refresh(a)
    return _bank_out(a)


def reveal_bank(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> dict | None:
    if not ctx.has(Perm.PAYROLL_PROCESS):
        raise PermissionDeniedError("Only payroll processors can see full account numbers")
    _employee(db, ctx, employee_id)
    a = _account(db, ctx.tenant_id, employee_id)
    if a is None:
        raise NotFoundError("No bank account")
    audit_service.record(
        db, ctx=ctx, action="employee.bank_account_revealed", resource_type="employee", resource_id=employee_id
    )
    db.commit()
    return _bank_out(a, reveal=secret_store.decrypt(a.account_number_encrypted))


def verify_bank(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, approve: bool, reason: str | None
) -> dict | None:
    if not ctx.has(Perm.PAYROLL_PROCESS):
        raise PermissionDeniedError("Only payroll processors can verify bank accounts")
    if ctx.employee_id == employee_id:
        raise PermissionDeniedError("You cannot verify your own bank account", code="self_approval")
    a = _account(db, ctx.tenant_id, employee_id, lock=True)
    if a is None:
        raise NotFoundError("No bank account")
    if not approve and not (reason and reason.strip()):
        raise ValidationFailedError("Give a reason")
    a.status = "verified" if approve else "rejected"
    a.verified_by, a.verified_at = ctx.user_id, _now()
    a.rejection_reason = None if approve else (reason or "").strip()[:300]
    audit_service.record(
        db,
        ctx=ctx,
        action=f"employee.bank_account_{a.status}",
        resource_type="employee",
        resource_id=employee_id,
    )
    db.commit()
    return _bank_out(a)


def bank_overview(db: Session, ctx: AuthContext) -> list[dict]:
    """Payroll's list: who has an account and its status (masked)."""
    if not ctx.has(Perm.PAYROLL_READ):
        raise PermissionDeniedError("You cannot view bank accounts")
    rows = db.execute(
        select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name, BankAccount)
        .outerjoin(BankAccount, (BankAccount.employee_id == Employee.id) & (BankAccount.tenant_id == ctx.tenant_id))
        .where(Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None))
        .order_by(Employee.employee_code)
    ).all()
    return [
        {"employee_id": eid, "employee_code": code, "name": f"{fn} {ln}", "account": _bank_out(acc)}
        for eid, code, fn, ln, acc in rows
    ]


# --- Tax declarations ----------------------------------------------------------------------


def _require(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You cannot do this")


def list_items(db: Session, ctx: AuthContext, *, include_inactive: bool = False) -> list[dict]:
    stmt = select(TaxDeclarationItem).where(TaxDeclarationItem.tenant_id == ctx.tenant_id)
    if not include_inactive:
        stmt = stmt.where(TaxDeclarationItem.active.is_(True))
    return [
        {
            "id": i.id,
            "code": i.code,
            "label": i.label,
            "description": i.description,
            "max_amount": i.max_amount,
            "active": i.active,
            "section": i.section,
            "proof_required": i.proof_required,
        }
        for i in db.scalars(stmt.order_by(TaxDeclarationItem.position, TaxDeclarationItem.label))
    ]


def save_item(db: Session, ctx: AuthContext, data: dict, item_id: uuid.UUID | None = None) -> dict:
    _require(ctx, Perm.PAYROLL_CONFIGURE)
    if item_id:
        item = db.scalar(
            select(TaxDeclarationItem).where(
                TaxDeclarationItem.id == item_id, TaxDeclarationItem.tenant_id == ctx.tenant_id
            )
        )
        if item is None:
            raise NotFoundError("Item not found")
    else:
        item = TaxDeclarationItem(tenant_id=ctx.tenant_id)
        db.add(item)
    for k, v in data.items():
        setattr(item, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("An item with this code exists", code="duplicate_code") from None
    audit_service.record(
        db, ctx=ctx, action="tax_declaration.item_saved", resource_type="tax_declaration_item", resource_id=item.id
    )
    db.commit()
    return next(i for i in list_items(db, ctx, include_inactive=True) if i["id"] == item.id)


def windows(db: Session, ctx: AuthContext) -> list[dict]:
    rows = db.scalars(
        select(TaxDeclarationWindow)
        .where(TaxDeclarationWindow.tenant_id == ctx.tenant_id)
        .order_by(TaxDeclarationWindow.opens_on.desc())
    )
    return [{"financial_year": w.financial_year, "opens_on": w.opens_on, "closes_on": w.closes_on} for w in rows]


def save_window(db: Session, ctx: AuthContext, financial_year: str, opens_on: date, closes_on: date) -> list[dict]:
    _require(ctx, Perm.PAYROLL_CONFIGURE)
    if closes_on < opens_on:
        raise ValidationFailedError("The window must close after it opens")
    w = db.scalar(
        select(TaxDeclarationWindow).where(
            TaxDeclarationWindow.tenant_id == ctx.tenant_id, TaxDeclarationWindow.financial_year == financial_year
        )
    )
    if w is None:
        w = TaxDeclarationWindow(tenant_id=ctx.tenant_id, financial_year=financial_year)
        db.add(w)
    w.opens_on, w.closes_on = opens_on, closes_on
    audit_service.record(
        db,
        ctx=ctx,
        action="tax_declaration.window_saved",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"financial_year": financial_year, "opens_on": str(opens_on), "closes_on": str(closes_on)},
    )
    db.commit()
    return windows(db, ctx)


def _mask_rent(rent: list[dict] | None) -> list[dict]:
    return [
        {k: v for k, v in r.items() if k != "landlord_pan_encrypted"}
        | {"landlord_pan": f"••••{r['landlord_pan_last4']}" if r.get("landlord_pan_last4") else None}
        for r in rent or []
    ]


def _declaration_out(db: Session, d: TaxDeclaration) -> dict:
    lines = db.execute(
        select(TaxDeclarationLine, TaxDeclarationItem)
        .join(TaxDeclarationItem, TaxDeclarationItem.id == TaxDeclarationLine.item_id)
        .where(TaxDeclarationLine.declaration_id == d.id)
        .order_by(TaxDeclarationItem.position, TaxDeclarationItem.label)
    ).all()
    return {
        "id": d.id,
        "employee_id": d.employee_id,
        "financial_year": d.financial_year,
        "status": d.status,
        "submitted_at": d.submitted_at,
        "reviewed_at": d.reviewed_at,
        "review_comment": d.review_comment,
        "lines": [
            {
                "item_id": item.id,
                "label": item.label,
                "amount": line.amount,
                "note": line.note,
                "section": item.section,
                "proof_required": item.proof_required,
                "approved_amount": line.approved_amount,
            }
            for line, item in lines
        ],
        "total": sum((line.amount for line, _ in lines), Decimal("0")),
        "approved_total": sum((line.approved_amount or Decimal("0") for line, _ in lines), Decimal("0")),
        "regime": d.regime,
        "rent": _mask_rent(d.rent),
        "home_loan": d.home_loan,
        "previous_employer": d.previous_employer,
        "employee_name": emp.full_name if (emp := db.get(Employee, d.employee_id)) else None,
    }


def _window_open(db: Session, tenant_id: uuid.UUID, financial_year: str, today: date) -> bool:
    w = db.scalar(
        select(TaxDeclarationWindow).where(
            TaxDeclarationWindow.tenant_id == tenant_id, TaxDeclarationWindow.financial_year == financial_year
        )
    )
    return w is not None and w.opens_on <= today <= w.closes_on


def my_declaration(db: Session, ctx: AuthContext, financial_year: str) -> dict | None:
    if ctx.employee_id is None:
        raise NotFoundError("No employee record")
    d = db.scalar(
        select(TaxDeclaration).where(
            TaxDeclaration.tenant_id == ctx.tenant_id,
            TaxDeclaration.employee_id == ctx.employee_id,
            TaxDeclaration.financial_year == financial_year,
        )
    )
    return _declaration_out(db, d) if d else None


def _details(data: dict | None, current: TaxDeclaration | None) -> dict:
    """Validated Phase 2 details (regime, rent, home loan, previous employer). Landlord PAN is
    encrypted; only its last four characters are kept in clear."""
    if not data:
        return {}
    out: dict = {}
    if data.get("regime") is not None:
        out["regime"] = data["regime"]
    if data.get("rent") is not None:
        old = {(r.get("from"), r.get("to")): r for r in (current.rent if current else []) or []}
        rent = []
        for n, r in enumerate(data["rent"]):
            if r["to"] < r["from"]:
                raise ValidationFailedError("Rent period ends before it starts", details=[{"field": f"rent.{n}.to"}])
            entry = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in r.items() if k != "landlord_pan"}
            pan = (r.get("landlord_pan") or "").strip().upper()
            if pan:
                if not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", pan):
                    raise ValidationFailedError(
                        "Landlord PAN is not valid", details=[{"field": f"rent.{n}.landlord_pan"}]
                    )
                entry["landlord_pan_encrypted"], entry["landlord_pan_last4"] = secret_store.encrypt(pan), pan[-4:]
            elif (r["from"], r["to"]) in old and old[(r["from"], r["to"])].get("landlord_pan_encrypted"):
                prev = old[(r["from"], r["to"])]
                entry["landlord_pan_encrypted"] = prev["landlord_pan_encrypted"]
                entry["landlord_pan_last4"] = prev.get("landlord_pan_last4")
            rent.append(entry)
        out["rent"] = rent
    for key in ("home_loan", "previous_employer"):
        if key in data and data[key] is not None:
            out[key] = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in data[key].items()}
    return out


def save_my_declaration(
    db: Session,
    ctx: AuthContext,
    financial_year: str,
    lines: list[dict],
    *,
    submit: bool,
    today: date,
    details: dict | None = None,
) -> dict:
    if ctx.employee_id is None:
        raise NotFoundError("No employee record")
    if not _window_open(db, ctx.tenant_id, financial_year, today):
        raise ConflictError("Declarations for this year are not open", code="window_closed")
    items = {
        i.id: i
        for i in db.scalars(
            select(TaxDeclarationItem).where(
                TaxDeclarationItem.tenant_id == ctx.tenant_id, TaxDeclarationItem.active.is_(True)
            )
        )
    }
    seen = set()
    for n, line in enumerate(lines):
        item = items.get(line["item_id"])
        if item is None:
            raise ValidationFailedError("Unknown item", details=[{"field": f"lines.{n}.item_id", "message": "Unknown"}])
        if line["item_id"] in seen:
            raise ValidationFailedError("An item appears twice")
        seen.add(line["item_id"])
        if item.max_amount is not None and line["amount"] > item.max_amount:
            raise ValidationFailedError(
                f"{item.label}: more than the company's limit of {item.max_amount}",
                details=[{"field": f"lines.{n}.amount", "message": "Above the limit set by your company"}],
            )
    d = db.scalar(
        select(TaxDeclaration)
        .where(
            TaxDeclaration.tenant_id == ctx.tenant_id,
            TaxDeclaration.employee_id == ctx.employee_id,
            TaxDeclaration.financial_year == financial_year,
        )
        .with_for_update()
    )
    if d is None:
        d = TaxDeclaration(tenant_id=ctx.tenant_id, employee_id=ctx.employee_id, financial_year=financial_year)
        db.add(d)
        db.flush()
    elif d.status in ("submitted", "under_review", "approved"):
        raise ConflictError("This declaration was already submitted", code="already_submitted")
    for k, v in _details(details, d).items():
        setattr(d, k, v)
    for old in db.scalars(select(TaxDeclarationLine).where(TaxDeclarationLine.declaration_id == d.id)).all():
        db.delete(old)
    db.flush()
    for line in lines:
        db.add(
            TaxDeclarationLine(
                tenant_id=ctx.tenant_id,
                declaration_id=d.id,
                item_id=line["item_id"],
                amount=line["amount"],
                note=line.get("note"),
            )
        )
    if submit:
        d.status, d.submitted_at = "submitted", _now()
        audit_service.record(
            db, ctx=ctx, action="tax_declaration.submitted", resource_type="tax_declaration", resource_id=d.id
        )
    else:
        d.status = "draft"
    db.commit()
    return _declaration_out(db, d)


def list_declarations(db: Session, ctx: AuthContext, financial_year: str, status: str | None) -> list[dict]:
    if not (ctx.has(Perm.PAYROLL_READ) or ctx.has(Perm.TAX_REVIEW)):
        raise PermissionDeniedError("You cannot do this")
    stmt = select(TaxDeclaration).where(
        TaxDeclaration.tenant_id == ctx.tenant_id, TaxDeclaration.financial_year == financial_year
    )
    if status:
        stmt = stmt.where(TaxDeclaration.status == status)
    return [_declaration_out(db, d) for d in db.scalars(stmt.order_by(TaxDeclaration.submitted_at))]


def review_declaration(
    db: Session, ctx: AuthContext, declaration_id: uuid.UUID, approve: bool, comment: str | None
) -> dict:
    """Phase 9 contract: approve (every line accepted as declared, or as limited by approved proofs
    where the item needs proof) or reject. Phase 2 adds ``decide_declaration``."""
    return decide_declaration(db, ctx, declaration_id, "approve" if approve else "reject", comment, None)


def decide_declaration(
    db: Session,
    ctx: AuthContext,
    declaration_id: uuid.UUID,
    action: str,
    comment: str | None,
    approved_amounts: dict[uuid.UUID, Decimal] | None,
) -> dict:
    """start_review | approve | reject | request_resubmission. On approval each line gets the
    accepted amount: the reviewer's figure, else (items needing proof) the approved proofs up to
    the declared amount, else the declared amount. Proofs are never approved here."""
    if not (ctx.has(Perm.TAX_REVIEW) or ctx.has(Perm.PAYROLL_PROCESS)):
        raise PermissionDeniedError("You cannot do this")
    d = db.scalar(
        select(TaxDeclaration)
        .where(TaxDeclaration.id == declaration_id, TaxDeclaration.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if d is None:
        raise NotFoundError("Declaration not found")
    if d.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot review your own declaration", code="self_approval")
    if action == "start_review":
        if d.status != "submitted":
            raise ConflictError("Only submitted declarations can be taken into review", code="not_submitted")
        d.status = "under_review"
        audit_service.record(
            db, ctx=ctx, action="tax_declaration.under_review", resource_type="tax_declaration", resource_id=d.id
        )
        db.commit()
        return _declaration_out(db, d)
    if d.status not in ("submitted", "under_review"):
        raise ConflictError("Only submitted declarations can be reviewed", code="not_submitted")
    if action != "approve" and not (comment and comment.strip()):
        raise ValidationFailedError("Give a reason")
    if action == "approve":
        _accept_lines(db, d, approved_amounts or {})
    d.status = {"approve": "approved", "reject": "rejected", "request_resubmission": "resubmission_required"}[action]
    d.reviewed_by, d.reviewed_at, d.review_comment = ctx.user_id, _now(), (comment or None)
    audit_service.record(
        db, ctx=ctx, action=f"tax_declaration.{d.status}", resource_type="tax_declaration", resource_id=d.id
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[_user_of(db, ctx.tenant_id, d.employee_id)],
        type=f"tax_declaration.{d.status}",
        title=f"Your declaration for {d.financial_year}: "
        + {"approved": "approved", "rejected": "rejected", "resubmission_required": "please correct and resubmit"}[
            d.status
        ],
        link="/declarations",
    )
    db.commit()
    return _declaration_out(db, d)


def _accept_lines(db: Session, d: TaxDeclaration, approved_amounts: dict[uuid.UUID, Decimal]) -> None:
    from app.models import TaxProof  # noqa: PLC0415

    proofs: dict[uuid.UUID, Decimal] = {}
    for item_id, amount in db.execute(
        select(TaxProof.item_id, func.sum(TaxProof.amount))
        .where(TaxProof.declaration_id == d.id, TaxProof.status == "approved")
        .group_by(TaxProof.item_id)
    ).all():
        proofs[item_id] = Decimal(amount)
    for line, item in db.execute(
        select(TaxDeclarationLine, TaxDeclarationItem)
        .join(TaxDeclarationItem, TaxDeclarationItem.id == TaxDeclarationLine.item_id)
        .where(TaxDeclarationLine.declaration_id == d.id)
    ).all():
        if item.id in approved_amounts:
            value = approved_amounts[item.id]
            if value < 0 or value > line.amount:
                raise ValidationFailedError(
                    f"{item.label}: the accepted amount must be between 0 and the declared amount"
                )
        elif item.proof_required:
            value = min(line.amount, proofs.get(item.id, Decimal("0")))
        else:
            value = line.amount
        line.approved_amount = value


# --- Policies and acknowledgements -----------------------------------------------------------


def _policy_out(db: Session, ctx: AuthContext, p: CompanyPolicy, *, with_stats: bool) -> dict:
    version = (
        db.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == p.id, PolicyVersion.version == p.current_version)
        )
        if p.current_version
        else None
    )
    acked = None
    if version is not None:
        acked = db.scalar(
            select(PolicyAcknowledgement.acknowledged_at).where(
                PolicyAcknowledgement.version_id == version.id, PolicyAcknowledgement.user_id == ctx.user_id
            )
        )
    out = {
        "id": p.id,
        "title": p.title,
        "status": p.status,
        "current_version": p.current_version or None,
        "body": version.body if version else None,
        "published_at": version.published_at if version else None,
        "my_acknowledged_at": acked,
    }
    if with_stats:
        out["draft_body"] = p.draft_body
        out["acknowledged"] = (
            db.scalar(select(func.count()).where(PolicyAcknowledgement.version_id == version.id)) if version else 0
        )
        out["expected"] = _active_employee_users(db, ctx.tenant_id)
    return out


def _active_employee_users(db: Session, tenant_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count()).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
                TenantMembership.employee_id.is_not(None),
            )
        )
        or 0
    )


def list_policies(db: Session, ctx: AuthContext) -> list[dict]:
    manage = ctx.has(Perm.DOCUMENTS_MANAGE)
    stmt = select(CompanyPolicy).where(CompanyPolicy.tenant_id == ctx.tenant_id)
    if not manage:
        stmt = stmt.where(CompanyPolicy.status == "published")
    return [_policy_out(db, ctx, p, with_stats=manage) for p in db.scalars(stmt.order_by(CompanyPolicy.title))]


def _policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID, *, lock: bool = False) -> CompanyPolicy:
    stmt = select(CompanyPolicy).where(CompanyPolicy.id == policy_id, CompanyPolicy.tenant_id == ctx.tenant_id)
    p = db.scalar(stmt.with_for_update() if lock else stmt)
    if p is None or (p.status != "published" and not ctx.has(Perm.DOCUMENTS_MANAGE)):
        raise NotFoundError("Policy not found")
    return p


def save_policy(db: Session, ctx: AuthContext, title: str, body: str, policy_id: uuid.UUID | None = None) -> dict:
    _require(ctx, Perm.DOCUMENTS_MANAGE)
    if policy_id:
        p = _policy(db, ctx, policy_id, lock=True)
    else:
        p = CompanyPolicy(tenant_id=ctx.tenant_id, created_by=ctx.user_id, status="draft")
        db.add(p)
    p.title, p.draft_body = title.strip(), body
    db.flush()
    audit_service.record(db, ctx=ctx, action="policy.saved", resource_type="company_policy", resource_id=p.id)
    db.commit()
    return _policy_out(db, ctx, p, with_stats=True)


def publish_policy(db: Session, ctx: AuthContext, policy_id: uuid.UUID) -> dict:
    """Publish the draft as a new immutable version; everyone must acknowledge it again."""
    _require(ctx, Perm.DOCUMENTS_MANAGE)
    p = _policy(db, ctx, policy_id, lock=True)
    if not p.draft_body.strip():
        raise ValidationFailedError("Write the policy text first")
    p.current_version += 1
    p.status = "published"
    db.add(
        PolicyVersion(
            tenant_id=ctx.tenant_id,
            policy_id=p.id,
            version=p.current_version,
            body=p.draft_body,
            published_by=ctx.user_id,
        )
    )
    db.flush()
    users = db.scalars(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
            TenantMembership.employee_id.is_not(None),
        )
    ).all()
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=list(users),
        type="policy.published",
        title=f"Please read and acknowledge: {p.title}",
        link="/policies",
        dedupe_key=f"policy:{p.id}:{p.current_version}",
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="policy.published",
        resource_type="company_policy",
        resource_id=p.id,
        metadata={"version": p.current_version},
    )
    db.commit()
    return _policy_out(db, ctx, p, with_stats=True)


def acknowledge(db: Session, ctx: AuthContext, policy_id: uuid.UUID, version: int, ip: str | None) -> dict:
    """Acknowledge the version the person read; a newer published version must be read first."""
    p = _policy(db, ctx, policy_id)
    if p.status != "published":
        raise ConflictError("This policy is not published", code="not_published")
    if version != p.current_version:
        raise ConflictError("A newer version was published; read it first", code="stale_version")
    v = db.scalar(select(PolicyVersion).where(PolicyVersion.policy_id == p.id, PolicyVersion.version == version))
    assert v is not None
    try:
        with db.begin_nested():
            db.add(
                PolicyAcknowledgement(
                    tenant_id=ctx.tenant_id,
                    version_id=v.id,
                    policy_id=p.id,
                    user_id=ctx.user_id,
                    employee_id=ctx.employee_id,
                    ip_address=ip,
                )
            )
            db.flush()
    except IntegrityError:
        pass  # already acknowledged: idempotent
    db.commit()
    return _policy_out(db, ctx, p, with_stats=False)


def acknowledgement_report(db: Session, ctx: AuthContext, policy_id: uuid.UUID) -> list[dict]:
    """Who has and has not acknowledged the current version."""
    _require(ctx, Perm.DOCUMENTS_MANAGE)
    p = _policy(db, ctx, policy_id)
    v = db.scalar(
        select(PolicyVersion).where(PolicyVersion.policy_id == p.id, PolicyVersion.version == p.current_version)
    )
    rows = db.execute(
        select(User.id, User.email, Employee.first_name, Employee.last_name, Employee.employee_code)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .join(Employee, Employee.id == TenantMembership.employee_id)
        .where(TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.status == MembershipStatus.ACTIVE)
        .order_by(Employee.employee_code)
    ).all()
    acked: dict[uuid.UUID, datetime] = {}
    if v is not None:
        for uid, at in db.execute(
            select(PolicyAcknowledgement.user_id, PolicyAcknowledgement.acknowledged_at).where(
                PolicyAcknowledgement.version_id == v.id
            )
        ).all():
            acked[uid] = at
    return [
        {"employee_code": code, "name": f"{fn} {ln}", "email": email, "acknowledged_at": acked.get(uid)}
        for uid, email, fn, ln, code in rows
    ]
