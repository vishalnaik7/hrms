"""Shared rules for Phase 5 self-service and approvals (attendance corrections, leave,
overtime, expenses).

Reach of a reviewer:
- ``all_perm`` (e.g. ``leave:read:all``) together with the approval permission: any
  employee of the company;
- the approval permission alone: employees in the reviewer's reporting line (direct and
  indirect reports).

Nobody approves their own request: the reviewer's employee record must differ from the
request's employee. The decision, actor and comment are written to ``approval_records``
(insert-only) and the audit log.
"""

import hashlib
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, false, or_, select, text, true
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.models import ApprovalRecord, Employee, MembershipStatus, TenantMembership
from app.repositories.employee_repository import reporting_line_ids


def in_reporting_line(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> bool:
    if ctx.employee_id is None:
        return False
    found = db.scalar(
        select(Employee.id).where(
            Employee.tenant_id == ctx.tenant_id,
            Employee.id == employee_id,
            Employee.id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)),
        )
    )
    return found is not None


def visibility(
    ctx: AuthContext,
    column: Any,
    *,
    all_perms: Iterable[Perm],
    team_perms: Iterable[Perm],
    self_perms: Iterable[Perm],
) -> ColumnElement[bool]:
    """Row filter on an ``employee_id`` column for list endpoints."""
    if ctx.has_any(*all_perms):
        return true()
    conditions: list[ColumnElement[bool]] = []
    if ctx.employee_id and ctx.has_any(*team_perms):
        conditions.append(column.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    if ctx.employee_id and ctx.has_any(*self_perms, *team_perms):
        conditions.append(column == ctx.employee_id)
    return or_(*conditions) if conditions else false()


def can_view(
    db: Session,
    ctx: AuthContext,
    employee_id: uuid.UUID,
    *,
    all_perms: Iterable[Perm],
    team_perms: Iterable[Perm],
    self_perms: Iterable[Perm],
) -> bool:
    if ctx.has_any(*all_perms):
        return True
    if ctx.employee_id == employee_id and ctx.has_any(*self_perms, *team_perms):
        return True
    return ctx.has_any(*team_perms) and in_reporting_line(db, ctx, employee_id)


def check_reviewer(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, *, approve_perm: Perm, all_perm: Perm, label: str
) -> None:
    """Raise unless the caller may approve or reject ``label`` for ``employee_id``."""
    if not ctx.has(approve_perm) and not ctx.has(all_perm):
        raise PermissionDeniedError(f"You cannot review {label}")
    if ctx.employee_id is not None and ctx.employee_id == employee_id:
        raise PermissionDeniedError(f"You cannot approve or reject your own {label}", code="self_approval")
    if ctx.has(approve_perm) and ctx.has(all_perm):
        return
    if ctx.has(approve_perm) and in_reporting_line(db, ctx, employee_id):
        return
    # Not revealing whether the request exists outside the reviewer's reach.
    raise NotFoundError(f"{label.capitalize()} not found")


def record(
    db: Session,
    ctx: AuthContext | None,
    *,
    tenant_id: uuid.UUID,
    subject_type: str,
    subject_id: uuid.UUID,
    action: str,
    comment: str | None = None,
    data: dict[str, Any] | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    db.add(
        ApprovalRecord(
            tenant_id=tenant_id,
            subject_type=subject_type,
            subject_id=subject_id,
            action=action,
            actor_user_id=actor_user_id or (ctx.user_id if ctx else None),
            comment=comment,
            data=data,
        )
    )


def history(db: Session, tenant_id: uuid.UUID, subject_type: str, subject_id: uuid.UUID) -> list[ApprovalRecord]:
    return list(
        db.scalars(
            select(ApprovalRecord)
            .where(
                ApprovalRecord.tenant_id == tenant_id,
                ApprovalRecord.subject_type == subject_type,
                ApprovalRecord.subject_id == subject_id,
            )
            .order_by(ApprovalRecord.created_at, ApprovalRecord.id)
        )
    )


def user_for_employee(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.employee_id == employee_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )


def manager_user(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
    manager_id = db.scalar(
        select(Employee.manager_id).where(Employee.tenant_id == tenant_id, Employee.id == employee_id)
    )
    return user_for_employee(db, tenant_id, manager_id) if manager_id else None


def lock(db: Session, *parts: object) -> None:
    """Transaction-scoped advisory lock on a key derived from ``parts`` (serialises
    concurrent approvals, punches and payroll processing on the same subject)."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


def employee_or_404(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.tenant_id == tenant_id, Employee.id == employee_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


def claim_daily_run(db: Session, tenant_id: uuid.UUID, job: str, day: object) -> bool:
    """True the first time ``job`` is claimed for ``day`` in this tenant (atomic), so
    once-a-day jobs can be called from every worker pass without repeating work."""
    ordinal = day.toordinal()  # type: ignore[attr-defined]
    claimed = db.execute(
        text(
            "INSERT INTO tenant_sequences (tenant_id, name, value) VALUES (:t, :n, :v) "
            "ON CONFLICT (tenant_id, name) DO UPDATE SET value = EXCLUDED.value "
            "WHERE tenant_sequences.value < EXCLUDED.value RETURNING value"
        ),
        {"t": tenant_id, "n": f"job:{job}"[:40], "v": ordinal},
    ).first()
    db.commit()
    return claimed is not None


def release_daily_run(db: Session, tenant_id: uuid.UUID, job: str, day: object) -> None:
    """Undo ``claim_daily_run`` after a failure so the next pass retries the job."""
    db.rollback()
    db.execute(
        text("UPDATE tenant_sequences SET value = :v WHERE tenant_id = :t AND name = :n AND value = :c"),
        {"t": tenant_id, "n": f"job:{job}"[:40], "v": day.toordinal() - 1, "c": day.toordinal()},  # type: ignore[attr-defined]
    )
    db.commit()
