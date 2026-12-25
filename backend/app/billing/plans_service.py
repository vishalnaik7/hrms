"""Plan catalogue management.

Versioning rules:
- A plan has numbered versions. At most one is a *draft* (editable); published versions
  are immutable. ``plans.current_version_id`` is the published version new subscriptions get.
- Editing commercial terms or features of a published plan creates (or updates) its draft;
  nothing changes for customers until the draft is published.
- Publishing a draft supersedes the previous published version for *new* subscriptions only.
  Existing subscriptions, items and invoices keep pointing at the version they agreed to.
- Archiving hides a plan and blocks new subscriptions; nothing is deleted.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing.features import FEATURES, FEATURES_BY_KEY
from app.core.context import PlatformContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models import (
    Feature,
    Plan,
    PlanFeature,
    PlanVersion,
    Subscription,
    SubscriptionItem,
    TenantEntitlementOverride,
)
from app.schemas.billing import (
    FeatureMatrixRow,
    FeatureOut,
    PlanCreate,
    PlanDetail,
    PlanFeatureIn,
    PlanFeatureOut,
    PlanSummary,
    PlanUpdate,
    PlanVersionOut,
    PublicPlan,
)
from app.services import audit_service

TERM_FIELDS = (
    "billing_interval",
    "currency",
    "price_minor",
    "trial_days",
    "employee_limit",
    "admin_limit",
    "user_limit",
    "storage_limit_mb",
    "api_requests_monthly",
)


def sync_features(db: Session) -> None:
    """Upsert the code registry into ``features`` (names, categories, implemented flags)."""
    existing = {f.key: f for f in db.scalars(select(Feature))}
    for spec in FEATURES:
        row = existing.get(spec.key)
        if row is None:
            db.add(
                Feature(
                    key=spec.key,
                    name=spec.name,
                    category=spec.category,
                    description=spec.description,
                    implemented=spec.implemented,
                )
            )
        else:
            row.name, row.category, row.description, row.implemented = (
                spec.name,
                spec.category,
                spec.description,
                spec.implemented,
            )
            row.status = "active"
    for key, row in existing.items():
        if key not in FEATURES_BY_KEY:
            row.status = "deprecated"
            row.implemented = False


# --- reading ------------------------------------------------------------------------------


def _feature_out(f: Feature) -> FeatureOut:
    return FeatureOut(key=f.key, name=f.name, category=f.category, description=f.description, implemented=f.implemented)


def _version_features(db: Session, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[PlanFeatureOut]]:
    out: dict[uuid.UUID, list[PlanFeatureOut]] = {vid: [] for vid in version_ids}
    if not version_ids:
        return out
    rows = db.execute(
        select(PlanFeature.plan_version_id, PlanFeature.limit_value, Feature)
        .join(Feature, Feature.id == PlanFeature.feature_id)
        .where(PlanFeature.plan_version_id.in_(version_ids))
        .order_by(Feature.category, Feature.key)
    ).all()
    for vid, limit, f in rows:
        out[vid].append(PlanFeatureOut(**_feature_out(f).model_dump(), limit_value=limit))
    return out


def _subscriber_counts(db: Session, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not version_ids:
        return {}
    rows = db.execute(
        select(SubscriptionItem.plan_version_id, func.count())
        .where(SubscriptionItem.plan_version_id.in_(version_ids), SubscriptionItem.ended_at.is_(None))
        .group_by(SubscriptionItem.plan_version_id)
    ).all()
    return {vid: n for vid, n in rows}


def _version_out(v: PlanVersion, features: list[PlanFeatureOut], subscribers: int) -> PlanVersionOut:
    return PlanVersionOut(
        id=v.id,
        version=v.version,
        status=v.status,
        **{f: getattr(v, f) for f in TERM_FIELDS},
        created_at=v.created_at,
        published_at=v.published_at,
        features=features,
        subscriber_count=subscribers,
    )


def _summaries(db: Session, plans: list[Plan], *, all_versions: bool = False) -> list[PlanDetail]:
    plan_ids = [p.id for p in plans]
    versions = (
        list(
            db.scalars(
                select(PlanVersion).where(PlanVersion.plan_id.in_(plan_ids)).order_by(PlanVersion.version.desc())
            )
        )
        if plan_ids
        else []
    )
    vids = [v.id for v in versions]
    feats, subs = _version_features(db, vids), _subscriber_counts(db, vids)
    by_plan: dict[uuid.UUID, list[PlanVersion]] = {}
    for v in versions:
        by_plan.setdefault(v.plan_id, []).append(v)
    out = []
    for p in plans:
        pv = by_plan.get(p.id, [])
        outs = [_version_out(v, feats[v.id], subs.get(v.id, 0)) for v in pv]
        current = next((o for o in outs if o.id == p.current_version_id), None)
        out.append(
            PlanDetail(
                id=p.id,
                code=p.code,
                name=p.name,
                description=p.description,
                category=p.category,
                status=p.status,
                is_public=p.is_public,
                display_order=p.display_order,
                current_version=current,
                has_draft=any(v.status == "draft" for v in pv),
                subscriber_count=sum(o.subscriber_count for o in outs),
                versions=outs if all_versions else [],
                created_at=p.created_at,
                updated_at=p.updated_at,
            )
        )
    return out


def list_plans(db: Session, *, status: str | None = None, category: str | None = None) -> list[PlanSummary]:
    stmt = select(Plan).order_by(Plan.display_order, Plan.code)
    if status:
        stmt = stmt.where(Plan.status == status)
    if category:
        stmt = stmt.where(Plan.category == category)
    return [
        PlanSummary(**d.model_dump(exclude={"versions", "created_at", "updated_at"}))
        for d in _summaries(db, list(db.scalars(stmt)))
    ]


def get_plan(db: Session, plan_id: uuid.UUID) -> PlanDetail:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise NotFoundError("Plan not found")
    return _summaries(db, [plan], all_versions=True)[0]


def public_catalog(db: Session) -> list[PublicPlan]:
    """Plans anyone may buy: active, public, with a published version."""
    rows = db.execute(
        select(Plan, PlanVersion)
        .join(PlanVersion, PlanVersion.id == Plan.current_version_id)
        .where(Plan.status == "active", Plan.is_public.is_(True), PlanVersion.status == "published")
        .order_by(Plan.display_order, Plan.code)
    ).all()
    feats = _version_features(db, [v.id for _, v in rows])
    return [
        PublicPlan(
            code=p.code,
            name=p.name,
            description=p.description,
            category=p.category,
            billing_interval=v.billing_interval,
            currency=v.currency,
            price_minor=v.price_minor,
            trial_days=v.trial_days,
            employee_limit=v.employee_limit,
            admin_limit=v.admin_limit,
            user_limit=v.user_limit,
            storage_limit_mb=v.storage_limit_mb,
            features=[FeatureOut(**f.model_dump(exclude={"limit_value"})) for f in feats[v.id]],
        )
        for p, v in rows
    ]


def feature_matrix(db: Session) -> list[FeatureMatrixRow]:
    included: dict[str, list[str]] = {}
    for key, code in db.execute(
        select(Feature.key, Plan.code)
        .join(PlanFeature, PlanFeature.feature_id == Feature.id)
        .join(Plan, Plan.current_version_id == PlanFeature.plan_version_id)
        .where(Plan.status != "archived")
        .order_by(Plan.display_order)
    ):
        included.setdefault(key, []).append(code)
    overrides: dict[uuid.UUID | None, int] = {
        feature_id: n
        for feature_id, n in db.execute(
            select(TenantEntitlementOverride.feature_id, func.count())
            .where(TenantEntitlementOverride.revoked_at.is_(None), TenantEntitlementOverride.feature_id.is_not(None))
            .group_by(TenantEntitlementOverride.feature_id)
        )
    }
    return [
        FeatureMatrixRow(
            **_feature_out(f).model_dump(),
            status=f.status,
            included_in=included.get(f.key, []),
            active_overrides=overrides.get(f.id, 0),
        )
        for f in db.scalars(select(Feature).order_by(Feature.category, Feature.key))
    ]


# --- writing ------------------------------------------------------------------------------


def _features_by_key(db: Session, items: list[PlanFeatureIn]) -> dict[str, Feature]:
    keys = [i.feature_key for i in items]
    found = {f.key: f for f in db.scalars(select(Feature).where(Feature.key.in_(keys)))} if keys else {}
    unknown = [k for k in keys if k not in found or found[k].status != "active"]
    if unknown:
        raise ValidationFailedError(
            "Unknown or deprecated features",
            details=[{"field": "features", "message": f"Unknown feature: {k}"} for k in unknown],
        )
    return found


def _set_features(db: Session, version: PlanVersion, items: list[PlanFeatureIn]) -> None:
    found = _features_by_key(db, items)
    db.query(PlanFeature).filter(PlanFeature.plan_version_id == version.id).delete()
    db.flush()
    for item in items:
        db.add(
            PlanFeature(plan_version_id=version.id, feature_id=found[item.feature_key].id, limit_value=item.limit_value)
        )


def _draft_for(db: Session, plan: Plan) -> PlanVersion:
    """The plan's draft version, cloning the published one if there is no draft yet."""
    draft = db.scalar(select(PlanVersion).where(PlanVersion.plan_id == plan.id, PlanVersion.status == "draft"))
    if draft:
        return draft
    source = db.get(PlanVersion, plan.current_version_id) if plan.current_version_id else None
    if source is None:
        raise ConflictError("This plan has no version to edit")
    next_number = (db.scalar(select(func.max(PlanVersion.version)).where(PlanVersion.plan_id == plan.id)) or 0) + 1
    draft = PlanVersion(
        plan_id=plan.id, version=next_number, status="draft", **{f: getattr(source, f) for f in TERM_FIELDS}
    )
    db.add(draft)
    db.flush()
    for pf in db.scalars(select(PlanFeature).where(PlanFeature.plan_version_id == source.id)):
        db.add(PlanFeature(plan_version_id=draft.id, feature_id=pf.feature_id, limit_value=pf.limit_value))
    return draft


def _validate_terms(values: dict[str, Any]) -> None:
    admins, users = values.get("admin_limit"), values.get("user_limit")
    if admins is not None and users is not None and admins > users:
        raise ValidationFailedError(
            "Invalid limits", details=[{"field": "admin_limit", "message": "Cannot exceed the user limit"}]
        )
    if values.get("billing_interval") == "one_time" and values.get("trial_days"):
        raise ValidationFailedError(
            "Invalid terms", details=[{"field": "trial_days", "message": "One-time plans cannot have a trial"}]
        )


def create_plan(db: Session, ctx: PlatformContext, data: PlanCreate) -> PlanDetail:
    plan = Plan(
        code=data.code,
        name=data.name,
        description=data.description,
        category=data.category,
        status="draft",
        is_public=data.is_public,
        display_order=data.display_order,
    )
    taken = ConflictError(
        "A plan with this code already exists", details=[{"field": "code", "message": "Already in use"}]
    )
    if db.scalar(select(Plan.id).where(Plan.code == data.code)):
        raise taken
    try:
        # Savepoint: a concurrent duplicate only undoes this insert, not the whole session.
        with db.begin_nested():
            db.add(plan)
            db.flush()
    except IntegrityError:
        raise taken from None
    version = PlanVersion(plan_id=plan.id, version=1, status="draft", **data.model_dump(include=set(TERM_FIELDS)))
    db.add(version)
    db.flush()
    _set_features(db, version, data.features)
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.plan_created",
        resource_type="plan",
        resource_id=plan.id,
        metadata={"code": plan.code, **data.model_dump(include=set(TERM_FIELDS))},
    )
    db.commit()
    return get_plan(db, plan.id)


def update_plan(db: Session, ctx: PlatformContext, plan_id: uuid.UUID, data: PlanUpdate) -> PlanDetail:
    plan = db.get(Plan, plan_id, with_for_update=True)
    if plan is None:
        raise NotFoundError("Plan not found")
    if plan.status == "archived":
        raise ConflictError("Archived plans cannot be edited")
    values = data.model_dump(exclude_unset=True)
    catalogue = {k: v for k, v in values.items() if k in PlanUpdate.CATALOGUE_FIELDS}
    terms = {k: v for k, v in values.items() if k in TERM_FIELDS}
    changes: dict[str, Any] = audit_service.diff({k: getattr(plan, k) for k in catalogue}, catalogue)
    for k, v in catalogue.items():
        setattr(plan, k, v)

    if terms or data.features is not None:
        draft = _draft_for(db, plan)
        merged = {f: getattr(draft, f) for f in TERM_FIELDS} | terms
        _validate_terms(merged)
        term_changes = audit_service.diff({k: getattr(draft, k) for k in terms}, terms)
        for k, v in terms.items():
            setattr(draft, k, v)
        if data.features is not None:
            _set_features(db, draft, data.features)
            term_changes["features"] = sorted(f.feature_key for f in data.features)
        if term_changes:
            changes[f"draft_v{draft.version}"] = term_changes
    if changes:
        audit_service.record(
            db, ctx=ctx, action="platform.plan_updated", resource_type="plan", resource_id=plan.id, metadata=changes
        )
    db.commit()
    return get_plan(db, plan.id)


def set_version_features(
    db: Session, ctx: PlatformContext, version_id: uuid.UUID, items: list[PlanFeatureIn]
) -> PlanDetail:
    version = db.scalar(select(PlanVersion).where(PlanVersion.id == version_id).with_for_update(of=PlanVersion))
    if version is None:
        raise NotFoundError("Plan version not found")
    if version.status != "draft":
        raise ConflictError(
            "Published versions cannot change. Edit the plan to create a new draft version.", code="version_immutable"
        )
    _set_features(db, version, items)
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.plan_features_set",
        resource_type="plan_version",
        resource_id=version.id,
        metadata={"features": sorted(i.feature_key for i in items)},
    )
    db.commit()
    return get_plan(db, version.plan_id)


def publish_plan(db: Session, ctx: PlatformContext, plan_id: uuid.UUID) -> PlanDetail:
    plan = db.get(Plan, plan_id, with_for_update=True)
    if plan is None:
        raise NotFoundError("Plan not found")
    if plan.status == "archived":
        raise ConflictError("Archived plans cannot be published")
    draft = db.scalar(select(PlanVersion).where(PlanVersion.plan_id == plan.id, PlanVersion.status == "draft"))
    if draft is None:
        raise ConflictError("There is no draft version to publish")
    if not db.scalar(select(func.count()).select_from(PlanFeature).where(PlanFeature.plan_version_id == draft.id)):
        raise ValidationFailedError(
            "A plan must include at least one feature", details=[{"field": "features", "message": "Add a feature"}]
        )
    _validate_terms({f: getattr(draft, f) for f in TERM_FIELDS})
    previous = db.get(PlanVersion, plan.current_version_id) if plan.current_version_id else None
    now = datetime.now(UTC)
    if previous:
        previous.status = "superseded"
    draft.status = "published"
    draft.published_at = now
    plan.current_version_id = draft.id
    plan.status = "active"
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.plan_published",
        resource_type="plan",
        resource_id=plan.id,
        metadata={
            "version": draft.version,
            "price": {
                "from": previous.price_minor if previous else None,
                "to": draft.price_minor,
                "currency": draft.currency,
            },
        },
    )
    db.commit()
    return get_plan(db, plan.id)


def archive_plan(db: Session, ctx: PlatformContext, plan_id: uuid.UUID) -> PlanDetail:
    plan = db.get(Plan, plan_id, with_for_update=True)
    if plan is None:
        raise NotFoundError("Plan not found")
    if plan.status != "archived":
        subscribers = db.scalar(
            select(func.count())
            .select_from(SubscriptionItem)
            .join(PlanVersion, PlanVersion.id == SubscriptionItem.plan_version_id)
            .where(PlanVersion.plan_id == plan.id, SubscriptionItem.ended_at.is_(None))
        )
        plan.status = "archived"
        plan.is_public = False
        audit_service.record(
            db,
            ctx=ctx,
            action="platform.plan_archived",
            resource_type="plan",
            resource_id=plan.id,
            metadata={"code": plan.code, "existing_subscribers_kept": subscribers},
        )
        db.commit()
    return get_plan(db, plan.id)


def purchasable_version(db: Session, plan_code: str, *, public_only: bool) -> PlanVersion:
    """The published version of an active plan, for new subscriptions or changes."""
    stmt = (
        select(PlanVersion)
        .join(Plan, Plan.current_version_id == PlanVersion.id)
        .where(Plan.code == plan_code, Plan.status == "active", PlanVersion.status == "published")
    )
    if public_only:
        stmt = stmt.where(Plan.is_public.is_(True))
    version = db.scalar(stmt)
    if version is None:
        raise NotFoundError("Plan not available")
    return version


def assert_assignable(db: Session, version: PlanVersion) -> None:
    """Platform owners may assign the published version of any active plan (public or not)."""
    if version.status != "published" or version.plan.status != "active":
        raise ConflictError("Only published versions of active plans can be assigned")


def tenants_on_plan(db: Session, plan_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count(func.distinct(Subscription.tenant_id)))
            .join(SubscriptionItem, SubscriptionItem.subscription_id == Subscription.id)
            .join(PlanVersion, PlanVersion.id == SubscriptionItem.plan_version_id)
            .where(PlanVersion.plan_id == plan_id, SubscriptionItem.ended_at.is_(None))
        )
        or 0
    )
