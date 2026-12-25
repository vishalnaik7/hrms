"""Platform-owner console: registered companies, their status, and platform statistics.

Platform owners see tenant configuration and counts, never employee records. Every
state change is audited as a platform event (no tenant).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import PlatformContext
from app.core.errors import NotFoundError
from app.db import rls
from app.models import CompanyProfile, MembershipStatus, Tenant, TenantDomain, TenantMembership, TenantStatus, User
from app.repositories.employee_repository import escape_like
from app.schemas.common import Page
from app.schemas.platform import (
    PlatformOverview,
    TenantDetail,
    TenantDomainOut,
    TenantListItem,
    TenantStatusUpdate,
)
from app.services import audit_service
from app.services.auth_service import revoke_tenant_sessions


def overview(db: Session) -> PlatformOverview:
    since = datetime.now(UTC) - timedelta(days=30)
    total, active, new = db.execute(
        select(
            func.count(),
            func.count().filter(Tenant.status == TenantStatus.ACTIVE),
            func.count().filter(Tenant.created_at >= since),
        ).select_from(Tenant)
    ).one()
    users = db.scalar(select(func.count()).select_from(User)) or 0
    # The platform scope cannot read memberships; only this aggregate is computed across them.
    with rls.elevated(db, "platform overview: membership count"):
        memberships = (
            db.scalar(
                select(func.count())
                .select_from(TenantMembership)
                .where(TenantMembership.status == MembershipStatus.ACTIVE)
            )
            or 0
        )
    return PlatformOverview(
        tenants_total=total,
        tenants_active=active,
        tenants_inactive=total - active,
        tenants_new_30d=new,
        users_total=users,
        memberships_active=memberships,
        generated_at=datetime.now(UTC),
    )


def _user_counts():
    return (
        select(
            TenantMembership.tenant_id,
            func.count().label("users"),
            func.count().filter(TenantMembership.status == MembershipStatus.ACTIVE).label("active_users"),
        )
        .group_by(TenantMembership.tenant_id)
        .subquery()
    )


def _primary_hosts():
    return select(TenantDomain.tenant_id, TenantDomain.hostname).where(TenantDomain.is_primary.is_(True)).subquery()


def list_tenants(db: Session, *, q: str | None, status: str | None, page: int, page_size: int) -> Page[TenantListItem]:
    counts, hosts = _user_counts(), _primary_hosts()
    conditions = []
    if q and (term := q.strip().lower()):
        pattern = f"%{escape_like(term)}%"
        conditions.append(
            or_(func.lower(Tenant.name).like(pattern, escape="\\"), Tenant.slug.like(pattern, escape="\\"))
        )
    if status:
        conditions.append(Tenant.status == status)
    total = db.scalar(select(func.count()).select_from(Tenant).where(*conditions)) or 0
    # One query for the page, with counts and hostnames joined in (no per-row lookups). Only
    # aggregate user counts are read from memberships, hence the named elevation.
    with rls.elevated(db, "platform tenant list: user counts"):
        rows = db.execute(
            select(Tenant, hosts.c.hostname, func.coalesce(counts.c.users, 0))
            .outerjoin(hosts, hosts.c.tenant_id == Tenant.id)
            .outerjoin(counts, counts.c.tenant_id == Tenant.id)
            .where(*conditions)
            .order_by(Tenant.created_at.desc(), Tenant.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    items = [
        TenantListItem(
            id=t.id,
            name=t.name,
            slug=t.slug,
            status=t.status,
            country=t.country,
            timezone=t.timezone,
            hostname=hostname,
            user_count=users,
            created_at=t.created_at,
        )
        for t, hostname, users in rows
    ]
    return Page.build(items, total, page, page_size)


def get_tenant(db: Session, tenant_id: uuid.UUID) -> TenantDetail:
    counts, hosts = _user_counts(), _primary_hosts()
    with rls.elevated(db, "platform tenant detail: user counts"):
        row = db.execute(
            select(
                Tenant,
                CompanyProfile,
                hosts.c.hostname,
                func.coalesce(counts.c.users, 0),
                func.coalesce(counts.c.active_users, 0),
            )
            .join(CompanyProfile, CompanyProfile.tenant_id == Tenant.id)
            .outerjoin(hosts, hosts.c.tenant_id == Tenant.id)
            .outerjoin(counts, counts.c.tenant_id == Tenant.id)
            .where(Tenant.id == tenant_id)
        ).first()
    if row is None:
        raise NotFoundError("Company not found")
    tenant, profile, hostname, users, active_users = row
    domains = db.scalars(
        select(TenantDomain)
        .where(TenantDomain.tenant_id == tenant_id)
        .order_by(case((TenantDomain.is_primary, 0), else_=1), TenantDomain.hostname)
    ).all()
    return TenantDetail(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        status=tenant.status,
        country=tenant.country,
        timezone=tenant.timezone,
        hostname=hostname,
        user_count=users,
        active_user_count=active_users,
        created_at=tenant.created_at,
        updated_at=tenant.updated_at,
        legal_name=profile.legal_name,
        business_email=profile.business_email,
        default_currency=profile.default_currency,
        fiscal_year_start_month=profile.fiscal_year_start_month,
        work_week=profile.work_week,
        domains=[
            TenantDomainOut(
                hostname=d.hostname, is_primary=d.is_primary, is_verified=d.is_verified, created_at=d.created_at
            )
            for d in domains
        ],
    )


def set_status(db: Session, ctx: PlatformContext, tenant_id: uuid.UUID, data: TenantStatusUpdate) -> TenantDetail:
    tenant = db.get(Tenant, tenant_id, with_for_update=True)
    if tenant is None:
        raise NotFoundError("Company not found")
    if tenant.status != data.status:
        old = tenant.status
        tenant.status = data.status
        if data.status == TenantStatus.INACTIVE:
            # Existing access tokens already fail (tenant status is checked per request);
            # revoking refresh tokens means nobody can resume a session after reactivation.
            revoke_tenant_sessions(db, tenant.id)
        audit_service.record(
            db,
            ctx=ctx,
            action="platform.tenant_activated" if data.status == TenantStatus.ACTIVE else "platform.tenant_deactivated",
            resource_type="tenant",
            resource_id=tenant.id,
            metadata={"status": {"from": old, "to": data.status}, "reason": data.reason, "slug": tenant.slug},
        )
        db.commit()
    return get_tenant(db, tenant_id)
