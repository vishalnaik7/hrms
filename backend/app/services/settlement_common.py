"""Shared helpers for the Phase 3 services: numbering, the company's date, contractual monthly
salary by wage-base tag, open payroll periods and idempotent payroll adjustments."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.models import (
    Employee,
    MembershipStatus,
    PayComponent,
    PayrollAdjustment,
    PayrollPeriod,
    PayrollRun,
    Permission,
    SalaryComponentLine,
    SalaryConfiguration,
    TenantMembership,
    User,
    role_permissions,
)
from app.models.payroll import RunStatus
from app.services import approval_service
from app.services.checklist_service import company_today  # noqa: F401  (re-exported)
from app.services.payroll_engine import ComponentLine, monthly_amounts

ZERO = Decimal("0")
LOCKED = (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING, RunStatus.PAID)
PHASE3_SOURCES = ("arrears", "settlement", "leave_encashment", "loan")


def next_number(db: Session, tenant_id: uuid.UUID, name: str, prefix: str) -> str:
    value = db.execute(
        text(
            "INSERT INTO tenant_sequences (tenant_id, name, value) VALUES (:t, :n, 1) "
            "ON CONFLICT (tenant_id, name) DO UPDATE SET value = tenant_sequences.value + 1 RETURNING value"
        ),
        {"t": tenant_id, "n": name},
    ).scalar_one()
    return f"{prefix}-{value:06d}"


def employee_brief(emp: Employee) -> dict[str, Any]:
    return {"id": emp.id, "name": emp.full_name, "code": emp.employee_code}


def employee(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.tenant_id == tenant_id, Employee.id == employee_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


@dataclass
class Contract:
    """The salary configuration in force on a day, as full-month amounts."""

    configuration_id: uuid.UUID | None
    effective_from: date | None
    gross: Decimal = ZERO
    deductions: Decimal = ZERO
    by_tag: dict[str, Decimal] = field(default_factory=dict)
    components: list[dict[str, Any]] = field(default_factory=list)

    def wage(self, tags: list[str]) -> Decimal:
        """Monthly wage made of the earning components carrying any of ``tags`` (counted once)."""
        return sum(
            (Decimal(c["amount"]) for c in self.components if c["kind"] == "earning" and set(c["tags"]) & set(tags)),
            ZERO,
        )


def contract_on(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, day: date) -> Contract:
    cfg = db.scalar(
        select(SalaryConfiguration)
        .where(
            SalaryConfiguration.tenant_id == tenant_id,
            SalaryConfiguration.employee_id == employee_id,
            SalaryConfiguration.effective_from <= day,
        )
        .order_by(SalaryConfiguration.effective_from.desc())
        .limit(1)
    )
    if cfg is None:
        return Contract(None, None)
    rows = db.execute(
        select(SalaryComponentLine, PayComponent)
        .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
        .where(SalaryComponentLine.salary_configuration_id == cfg.id)
    ).all()
    lines = tuple(
        ComponentLine(
            code=c.code,
            name=c.name,
            kind=c.kind,
            calculation=c.calculation,
            amount=ln.amount,
            percent=ln.percent,
            prorated=c.prorated,
            is_basic=c.is_basic,
            is_statutory=c.is_statutory,
            order=c.display_order,
        )
        for ln, c in rows
    )
    meta = {c.code: c for _, c in rows}
    monthly, _ = monthly_amounts(lines)
    out = Contract(cfg.id, cfg.effective_from)
    for code, amount in monthly.items():
        comp = meta[code]
        if comp.kind == "earning":
            out.gross += amount
            for tag in comp.statutory_bases or []:
                out.by_tag[tag] = out.by_tag.get(tag, ZERO) + amount
        else:
            out.deductions += amount
        out.components.append(
            {
                "code": code,
                "name": comp.name,
                "kind": comp.kind,
                "amount": str(amount),
                "tags": list(comp.statutory_bases or []),
            }
        )
    return out


def period(db: Session, tenant_id: uuid.UUID, period_id: uuid.UUID) -> PayrollPeriod:
    p = db.scalar(select(PayrollPeriod).where(PayrollPeriod.tenant_id == tenant_id, PayrollPeriod.id == period_id))
    if p is None:
        raise NotFoundError("Payroll period not found")
    return p


def is_locked(db: Session, period_id: uuid.UUID) -> bool:
    return (
        db.scalar(select(PayrollRun.id).where(PayrollRun.period_id == period_id, PayrollRun.status.in_(LOCKED)))
        is not None
    )


def open_period(db: Session, tenant_id: uuid.UUID, period_id: uuid.UUID) -> PayrollPeriod:
    p = period(db, tenant_id, period_id)
    if p.status != "open" or is_locked(db, p.id):
        raise ConflictError(
            "Payroll for this period is approved or closed. Choose a later period.", code="period_locked"
        )
    return p


def last_locked_end(db: Session, tenant_id: uuid.UUID) -> date | None:
    return db.scalar(
        select(PayrollPeriod.end_date)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .where(PayrollPeriod.tenant_id == tenant_id, PayrollRun.status.in_(LOCKED))
        .order_by(PayrollPeriod.end_date.desc())
        .limit(1)
    )


def add_adjustment(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    period_id: uuid.UUID,
    kind: str,
    source: str,
    source_id: uuid.UUID,
    source_key: str,
    label: str,
    amount: Decimal,
    reason: str,
    statutory_bases: list[str] | None = None,
    taxable: bool = True,
    created_by: uuid.UUID | None = None,
) -> PayrollAdjustment:
    """Create a pending adjustment once per ``source_key`` (a retry returns the existing one)."""
    existing = db.scalar(
        select(PayrollAdjustment).where(
            PayrollAdjustment.tenant_id == tenant_id,
            PayrollAdjustment.source_key == source_key,
            PayrollAdjustment.status != "cancelled",
        )
    )
    if existing is not None:
        return existing
    adj = PayrollAdjustment(
        tenant_id=tenant_id,
        employee_id=employee_id,
        period_id=period_id,
        kind=kind,
        source=source,
        source_id=source_id,
        source_key=source_key,
        label=label[:100],
        amount=amount,
        reason=reason[:1000],
        statutory_bases=sorted(set(statutory_bases or [])),
        taxable=taxable,
        created_by=created_by,
    )
    try:
        with db.begin_nested():
            db.add(adj)
            db.flush()
    except IntegrityError:
        raise ConflictError("This amount was just scheduled by someone else. Reload.", code="duplicate") from None
    return adj


def cancel_source_adjustments(db: Session, tenant_id: uuid.UUID, source: str, source_id: uuid.UUID) -> int:
    """Cancel the pending adjustments created from a source; refuses if one was already applied."""
    rows = db.scalars(
        select(PayrollAdjustment).where(
            PayrollAdjustment.tenant_id == tenant_id,
            PayrollAdjustment.source == source,
            PayrollAdjustment.source_id == source_id,
            PayrollAdjustment.status != "cancelled",
        )
    ).all()
    if any(a.status == "applied" for a in rows):
        raise ConflictError(
            "Payroll already paid part of this. Record a reversal or adjustment instead.", code="already_applied"
        )
    for a in rows:
        a.status = "cancelled"
    return len(rows)


def need(ctx: AuthContext, *perms: Perm) -> None:
    """Require any of ``perms``."""
    if not ctx.has_any(*perms):
        raise PermissionDeniedError("You do not have permission for this action")


def permission_holders(db: Session, tenant_id: uuid.UUID, perm: Perm, limit: int = 200) -> list[uuid.UUID]:
    """Active members of the tenant whose role grants ``perm`` (for notifications)."""
    roles = (
        select(role_permissions.c.role_id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(Permission.code == perm.value)
    )
    return list(
        db.scalars(
            select(TenantMembership.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.status == MembershipStatus.ACTIVE,
                TenantMembership.role_id.in_(roles),
            )
            .limit(limit)
        )
    )


def history(db: Session, tenant_id: uuid.UUID, subject_type: str, subject_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = approval_service.history(db, tenant_id, subject_type, subject_id)
    ids = {r.actor_user_id for r in rows if r.actor_user_id}
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    return [
        {
            "action": r.action,
            "actor": names.get(r.actor_user_id) if r.actor_user_id else None,
            "comment": r.comment,
            "data": r.data,
            "at": r.created_at,
        }
        for r in rows
    ]


def acting_context(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID | None, perm: Perm) -> AuthContext:
    """The *current* rights of the user who queued background work: if they lost access or the
    permission since, the work stops instead of acting on stale authority."""
    membership = db.scalar(
        select(TenantMembership).where(TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == user_id)
    )
    user = db.get(User, user_id) if user_id else None
    if membership is None or user is None or not membership.is_active or not user.is_active:
        raise PermissionDeniedError("The user who started this no longer has access")
    perms = frozenset(membership.role_ref.permission_codes)
    if perm not in perms:
        raise PermissionDeniedError("The user who started this no longer has permission")
    return AuthContext(
        user_id=user.id,
        email=user.email,
        role=membership.role,
        permissions=perms,
        ip_address=None,
        request_id=None,
        tenant_id=tenant_id,
        membership_id=membership.id,
        employee_id=membership.employee_id,
    )
