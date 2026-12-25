"""Usage counting and concurrency-safe limit enforcement.

Counting policy:
- **employees**: employee records with ``archived_at IS NULL``, whatever their status
  (probation, active, on notice, exited-but-not-archived). Archiving frees a slot.
- **admins**: active or invited memberships with the Company Admin system role.
- **users**: active or invited memberships of any role. A pending invitation holds its
  seat, so accepting it can never take a company over its limit; revoking or expiring
  the invitation frees the seat.
- **storage_mb**, **api_requests_monthly**: reported as 0 until the documents module and
  public API exist; their limits are stored but not enforced yet.

Employee limit enforcement (thousands of rows per tenant, so no re-count per request):
a per-tenant gauge in ``usage_counters`` is changed in the *same transaction* as the
insert/archive. Reserving a slot is one conditional statement::

    UPDATE usage_counters SET quantity = quantity + 1
    WHERE tenant_id = :t AND usage_key = 'employees' AND quantity < :limit
    RETURNING quantity

PostgreSQL row locking makes concurrent reservations queue on that row and re-check the
condition, so N parallel creates near the limit cannot overshoot it, and a rolled-back
insert also rolls back its reservation. ``reconcile`` recomputes gauges from the
authoritative tables (seed, migrations and the periodic billing job call it), correcting
any drift from writes that bypass the service layer.

Admin and user limits are small numbers, so they lock the tenant's subscription row
(serialising concurrent grants) and count memberships directly.
"""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.billing import entitlements as ent
from app.billing.features import LIMIT_KEYS
from app.core.errors import EntitlementDeniedError
from app.core.permissions import RoleCode
from app.db import rls
from app.models import (
    GAUGE_PERIOD,
    ApiMetric,
    Employee,
    MembershipStatus,
    Role,
    StoredFile,
    Subscription,
    TenantMembership,
    UsageCounter,
)

EMPLOYEES = "employees"
WARN_AT_PERCENT = 80


def _count_employees(db: Session, tenant_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Employee)
            .where(Employee.tenant_id == tenant_id, Employee.archived_at.is_(None))
        )
        or 0
    )


def _count_memberships(db: Session, tenant_id: uuid.UUID, *, admins_only: bool = False) -> int:
    stmt = (
        select(func.count())
        .select_from(TenantMembership)
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.status.in_([MembershipStatus.ACTIVE, MembershipStatus.INVITED]),
        )
    )
    if admins_only:
        stmt = stmt.join(Role, Role.id == TenantMembership.role_id).where(
            Role.code == RoleCode.COMPANY_ADMIN.value, Role.tenant_id.is_(None)
        )
    return db.scalar(stmt) or 0


def ensure_counter(db: Session, tenant_id: uuid.UUID, key: str = EMPLOYEES) -> None:
    """Create the tenant's gauge if missing, initialised from the authoritative count."""
    initial = _count_employees(db, tenant_id) if key == EMPLOYEES else 0
    db.execute(
        insert(UsageCounter)
        .values(id=uuid.uuid4(), tenant_id=tenant_id, usage_key=key, period_start=GAUGE_PERIOD, quantity=initial)
        .on_conflict_do_nothing(index_elements=["tenant_id", "usage_key", "period_start"])
    )


def _limit_error(limit_key: str, limit: int | None, usage: int | None) -> EntitlementDeniedError:
    decision = ent.Decision(
        False, f"limit.{limit_key}", ent.USAGE_LIMIT_EXCEEDED, ent.MESSAGES[ent.USAGE_LIMIT_EXCEEDED], limit, usage
    )
    noun = {"employees": "employee records", "admins": "Company Admins", "users": "users"}.get(limit_key, limit_key)
    return EntitlementDeniedError(
        f"Your plan allows {limit} {noun}. Upgrade your plan or free up capacity to add more.",
        details=decision.as_details(),
    )


def reserve_employee_slot(db: Session, tenant_id: uuid.UUID, *, now: datetime | None = None) -> int:
    """Count one more employee record, or raise USAGE_LIMIT_EXCEEDED. Call inside the insert's transaction."""
    limit = ent.load(db, tenant_id, now=now).limits.get(EMPLOYEES)
    ensure_counter(db, tenant_id)
    stmt = (
        update(UsageCounter)
        .where(
            UsageCounter.tenant_id == tenant_id,
            UsageCounter.usage_key == EMPLOYEES,
            UsageCounter.period_start == GAUGE_PERIOD,
        )
        .values(quantity=UsageCounter.quantity + 1)
        .returning(UsageCounter.quantity)
    )
    if limit is not None:
        stmt = stmt.where(UsageCounter.quantity < limit)
    new_quantity = db.scalar(stmt)
    if new_quantity is None:
        raise _limit_error(EMPLOYEES, limit, current_quantity(db, tenant_id))
    return new_quantity


def release_employee_slot(db: Session, tenant_id: uuid.UUID) -> None:
    db.execute(
        update(UsageCounter)
        .where(
            UsageCounter.tenant_id == tenant_id,
            UsageCounter.usage_key == EMPLOYEES,
            UsageCounter.period_start == GAUGE_PERIOD,
            UsageCounter.quantity > 0,
        )
        .values(quantity=UsageCounter.quantity - 1)
    )


def current_quantity(db: Session, tenant_id: uuid.UUID, key: str = EMPLOYEES) -> int:
    return (
        db.scalar(
            select(UsageCounter.quantity).where(
                UsageCounter.tenant_id == tenant_id,
                UsageCounter.usage_key == key,
                UsageCounter.period_start == GAUGE_PERIOD,
            )
        )
        or 0
    )


def check_membership_limits(
    db: Session, tenant_id: uuid.UUID, *, adding_user: bool, adding_admin: bool, now: datetime | None = None
) -> None:
    """Raise USAGE_LIMIT_EXCEEDED if granting one more login / Company Admin would pass the plan's limits."""
    # Serialise concurrent grants for this tenant on its subscription row.
    db.execute(select(Subscription.id).where(Subscription.tenant_id == tenant_id).with_for_update())
    limits = ent.load(db, tenant_id, now=now).limits
    if adding_user and limits.get("users") is not None:
        used = _count_memberships(db, tenant_id)
        if used >= limits["users"]:  # type: ignore[operator]
            raise _limit_error("users", limits["users"], used)
    if adding_admin and limits.get("admins") is not None:
        used = _count_memberships(db, tenant_id, admins_only=True)
        if used >= limits["admins"]:  # type: ignore[operator]
            raise _limit_error("admins", limits["admins"], used)


@dataclass(frozen=True)
class UsageLine:
    key: str
    description: str
    used: int
    limit: int | None
    enforced: bool
    overridden: bool

    @property
    def over_limit(self) -> bool:
        return self.limit is not None and self.used > self.limit

    @property
    def warning(self) -> str:
        """Phase 17: ``ok`` below 80 % of the limit, ``near`` from 80 %, ``at_limit`` at 100 % and
        ``over`` above it (possible after a downgrade or an override ends). ``ok`` without a limit."""
        if self.limit is None:
            return "ok"
        if self.used > self.limit:
            return "over"
        if self.used >= self.limit:
            return "at_limit"
        return "near" if self.used * 100 >= self.limit * WARN_AT_PERCENT else "ok"


def _storage_mb(db: Session, tenant_id: uuid.UUID) -> int:
    """Stored file bytes (documents, photos, imports, report files), rounded up to whole MiB.
    A single sum for one company: elevated so the platform console (which cannot read file rows)
    sees the same figure as the company."""
    with rls.elevated(db, "usage: stored file total"):
        total = db.scalar(
            select(func.coalesce(func.sum(StoredFile.size_bytes), 0)).where(StoredFile.tenant_id == tenant_id)
        )
    return int(math.ceil(int(total or 0) / (1024 * 1024)))


def _api_requests_30d(db: Session, tenant_id: uuid.UUID, now: datetime | None) -> int:
    """API requests in the last 30 days (the per-minute metrics are kept for 30 days)."""
    since = (now or datetime.now(UTC)) - timedelta(days=30)
    total = db.scalar(
        select(func.coalesce(func.sum(ApiMetric.count), 0)).where(
            ApiMetric.tenant_id == tenant_id, ApiMetric.bucket >= since
        )
    )
    return int(total or 0)


def report(db: Session, tenant_id: uuid.UUID, *, now: datetime | None = None) -> list[UsageLine]:
    ents = ent.load(db, tenant_id, now=now)
    used = {
        "employees": current_quantity(db, tenant_id),
        "admins": _count_memberships(db, tenant_id, admins_only=True),
        "users": _count_memberships(db, tenant_id),
        # Phase 17: measured instead of a fixed 0. Shown, not enforced (see ``enforced``).
        "storage_mb": _storage_mb(db, tenant_id),
        "api_requests_monthly": _api_requests_30d(db, tenant_id, now),
    }
    enforced = {"employees", "admins", "users"}
    return [
        UsageLine(key, desc, used[key], ents.limits.get(key), key in enforced, key in ents.limit_overrides)
        for key, desc in LIMIT_KEYS.items()
    ]


def usage_against(db: Session, tenant_id: uuid.UUID, limits: dict[str, int | None]) -> list[dict]:
    """Which current usage would exceed the given limits (used before downgrades)."""
    lines = report(db, tenant_id)
    return [
        {"key": line.key, "used": line.used, "limit": limits[line.key]}
        for line in lines
        if line.enforced and limits.get(line.key) is not None and line.used > limits[line.key]  # type: ignore[operator]
    ]


def reconcile(db: Session, tenant_id: uuid.UUID | None = None) -> list[dict]:
    """Recompute employee gauges from the employees table. Returns the corrections made."""
    tenants = [tenant_id] if tenant_id else list(db.scalars(text("SELECT id FROM tenants")))
    corrections = []
    for tid in tenants:
        ensure_counter(db, tid)
        counter = db.scalars(
            select(UsageCounter)
            .where(
                UsageCounter.tenant_id == tid,
                UsageCounter.usage_key == EMPLOYEES,
                UsageCounter.period_start == GAUGE_PERIOD,
            )
            .with_for_update()
        ).one()
        actual = _count_employees(db, tid)
        if counter.quantity != actual:
            corrections.append({"tenant_id": str(tid), "was": counter.quantity, "now": actual})
            counter.quantity = actual
        counter.reconciled_at = datetime.now(UTC)
    # Sessions do not autoflush; make the corrected values visible to later queries.
    db.flush()
    return corrections
