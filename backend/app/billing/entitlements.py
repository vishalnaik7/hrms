"""Centralised entitlement decisions.

``check_entitlement`` answers "may this tenant (and user) use this feature now?" with a
structured decision. Conditions are evaluated in this order, and the first failure is
the denial reason:

1. TENANT_INACTIVE         – the company is deactivated (Phase 1 platform action)
2. SUBSCRIPTION_INACTIVE   – no subscription, or its status grants no access
                             (suspended), or only read access for a write (grace,
                             cancelled, expired)
3. FEATURE_NOT_INCLUDED    – no live plan/add-on item grants it and no override does,
                             or an override explicitly removes it
4. FEATURE_NOT_IMPLEMENTED – the module does not exist yet ("coming soon")
5. PERMISSION_DENIED       – the user's role lacks the feature's permissions
                             (only when a user context is supplied)

Usage limits are separate (``app.billing.usage``) because they apply to a specific write,
not to the feature as a whole; they use USAGE_LIMIT_EXCEEDED.

Everything comes from the database on each call (three small indexed queries), so plan,
subscription and override changes take effect immediately with no cache to invalidate.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.billing.features import FEATURE_PERMISSIONS, FEATURES_BY_KEY, IMPLEMENTED_FEATURES, LIMIT_KEYS
from app.billing.lifecycle import ACCESS_BY_STATUS, Access, Status
from app.models import (
    Feature,
    Plan,
    PlanFeature,
    PlanVersion,
    Subscription,
    SubscriptionItem,
    Tenant,
    TenantEntitlementOverride,
    TenantStatus,
)

TENANT_INACTIVE = "TENANT_INACTIVE"
SUBSCRIPTION_INACTIVE = "SUBSCRIPTION_INACTIVE"
FEATURE_NOT_INCLUDED = "FEATURE_NOT_INCLUDED"
FEATURE_NOT_IMPLEMENTED = "FEATURE_NOT_IMPLEMENTED"
USAGE_LIMIT_EXCEEDED = "USAGE_LIMIT_EXCEEDED"
PERMISSION_DENIED = "PERMISSION_DENIED"

# Safe, user-facing explanations (no internal details).
MESSAGES = {
    TENANT_INACTIVE: "This company account is not active.",
    SUBSCRIPTION_INACTIVE: "Your subscription does not currently allow this. Check the subscription page.",
    FEATURE_NOT_INCLUDED: "Your plan does not include this feature.",
    FEATURE_NOT_IMPLEMENTED: "This feature is coming soon.",
    USAGE_LIMIT_EXCEEDED: "Your plan's limit has been reached.",
    PERMISSION_DENIED: "Your role does not allow this.",
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    feature_key: str
    reason: str | None = None
    message: str | None = None
    limit: int | None = None
    usage: int | None = None
    # Public plan codes that would grant the feature (for upgrade prompts).
    upgrade_plans: tuple[str, ...] = ()
    # "full" | "read_only" | "none": what the subscription status allows.
    access: str | None = None

    def as_details(self) -> dict:
        return {
            "reason": self.reason,
            "feature_key": self.feature_key,
            "limit": self.limit,
            "usage": self.usage,
            "upgrade_plans": list(self.upgrade_plans),
        }


@dataclass
class TenantEntitlements:
    """Everything needed to answer entitlement questions for one tenant, loaded once."""

    tenant_active: bool
    subscription: Subscription | None
    status: Status | None
    access: Access
    # Feature keys granted by live plan items, before overrides.
    plan_features: set[str] = field(default_factory=set)
    granted_overrides: set[str] = field(default_factory=set)
    revoked_overrides: set[str] = field(default_factory=set)
    limits: dict[str, int | None] = field(default_factory=dict)
    limit_overrides: set[str] = field(default_factory=set)

    @property
    def features(self) -> set[str]:
        return (self.plan_features | self.granted_overrides) - self.revoked_overrides


def load(db: Session, tenant_id: uuid.UUID, *, now: datetime | None = None) -> TenantEntitlements:
    now = now or datetime.now(UTC)
    tenant_status = db.scalar(select(Tenant.status).where(Tenant.id == tenant_id))
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id))
    status = Status(sub.status) if sub else None
    access = ACCESS_BY_STATUS[status] if status else Access.NONE
    ents = TenantEntitlements(
        tenant_active=tenant_status == TenantStatus.ACTIVE, subscription=sub, status=status, access=access
    )
    if sub is None:
        return ents

    # Features from every live item (base plan + add-ons).
    ents.plan_features = set(
        db.scalars(
            select(Feature.key)
            .join(PlanFeature, PlanFeature.feature_id == Feature.id)
            .join(SubscriptionItem, SubscriptionItem.plan_version_id == PlanFeature.plan_version_id)
            .where(SubscriptionItem.subscription_id == sub.id, SubscriptionItem.ended_at.is_(None))
        )
    )
    # Limits come from the base plan version.
    base = sub.plan_version
    ents.limits = {key: base.limit(key) for key in LIMIT_KEYS}

    overrides = db.execute(
        select(TenantEntitlementOverride, Feature.key)
        .outerjoin(Feature, Feature.id == TenantEntitlementOverride.feature_id)
        .where(
            TenantEntitlementOverride.tenant_id == tenant_id,
            TenantEntitlementOverride.revoked_at.is_(None),
            or_(TenantEntitlementOverride.expires_at.is_(None), TenantEntitlementOverride.expires_at > now),
        )
        .order_by(TenantEntitlementOverride.created_at)
    ).all()
    for override, feature_key in overrides:
        if feature_key:
            (ents.granted_overrides if override.enabled else ents.revoked_overrides).add(feature_key)
            (ents.revoked_overrides if override.enabled else ents.granted_overrides).discard(feature_key)
        elif override.limit_key:
            ents.limits[override.limit_key] = override.limit_value
            ents.limit_overrides.add(override.limit_key)
    return ents


def _upgrade_plans(db: Session, feature_key: str) -> tuple[str, ...]:
    rows = db.scalars(
        select(Plan.code)
        .join(PlanVersion, PlanVersion.id == Plan.current_version_id)
        .join(PlanFeature, PlanFeature.plan_version_id == PlanVersion.id)
        .join(Feature, Feature.id == PlanFeature.feature_id)
        .where(Feature.key == feature_key, Plan.status == "active", Plan.is_public.is_(True))
        .order_by(Plan.display_order)
    )
    return tuple(rows)


def decide(
    db: Session,
    ents: TenantEntitlements,
    feature_key: str,
    *,
    write: bool = False,
    permissions: Iterable[str] | None = None,
) -> Decision:
    def deny(reason: str, **extra) -> Decision:
        return Decision(False, feature_key, reason, MESSAGES[reason], access=ents.access.value, **extra)

    if not ents.tenant_active:
        return deny(TENANT_INACTIVE)
    if ents.access == Access.NONE or (write and ents.access == Access.READ_ONLY):
        return deny(SUBSCRIPTION_INACTIVE)
    if feature_key not in FEATURES_BY_KEY or feature_key not in ents.features:
        return deny(FEATURE_NOT_INCLUDED, upgrade_plans=_upgrade_plans(db, feature_key))
    if feature_key not in IMPLEMENTED_FEATURES:
        return deny(FEATURE_NOT_IMPLEMENTED)
    if permissions is not None:
        needed = FEATURE_PERMISSIONS.get(feature_key, ())
        if needed and not set(needed) & set(permissions):
            return deny(PERMISSION_DENIED)
    return Decision(True, feature_key, access=ents.access.value)


def check_entitlement(
    db: Session,
    tenant_id: uuid.UUID,
    feature_key: str,
    *,
    write: bool = False,
    permissions: Iterable[str] | None = None,
    now: datetime | None = None,
) -> Decision:
    return decide(db, load(db, tenant_id, now=now), feature_key, write=write, permissions=permissions)


def ensure(db: Session, tenant_id: uuid.UUID, feature_key: str, *, write: bool = False) -> None:
    """Raise ``EntitlementDeniedError`` unless the company may use ``feature_key`` (for checks
    inside services, e.g. an optional part of a request that needs another feature)."""
    from app.core.errors import EntitlementDeniedError

    decision = check_entitlement(db, tenant_id, feature_key, write=write)
    if not decision.allowed:
        raise EntitlementDeniedError(decision.message or "Not available on your plan", details=decision.as_details())


def allowed(db: Session, tenant_id: uuid.UUID, feature_key: str) -> bool:
    return check_entitlement(db, tenant_id, feature_key).allowed


def allows(ents: TenantEntitlements, feature_key: str) -> bool:
    """Read access to ``feature_key`` from entitlements loaded once with ``load`` (no queries) —
    for views that check many features in one request."""
    return (
        ents.tenant_active
        and ents.access != Access.NONE
        and feature_key in ents.features
        and feature_key in IMPLEMENTED_FEATURES
    )
