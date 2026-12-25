"""Resolve the request host to the platform console, the public apex, or a tenant.

The Host header is the only tenant input, and it is used for *selection*, never for
*authorisation*: authenticated requests must also hold an active membership in the
resolved tenant (see ``app.api.deps``). Unknown, malformed and unverified hosts are
rejected with 404 before any tenant data is read.

Behind a reverse proxy the Host header must be the original one (nginx: ``proxy_set_header
Host $host``); X-Forwarded-Host is deliberately ignored.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import TenantInactiveError, UnknownTenantError
from app.db import rls
from app.db.session import get_db
from app.models import Tenant, TenantDomain, TenantStatus
from app.tenancy.hostnames import HostKind, classify_host


@dataclass(frozen=True)
class ResolvedHost:
    kind: HostKind
    hostname: str
    tenant_id: uuid.UUID | None = None
    tenant_slug: str | None = None
    tenant_name: str | None = None
    tenant_status: str | None = None

    @property
    def is_tenant(self) -> bool:
        return self.tenant_id is not None


def resolve_host(db: Session, raw_host: str) -> ResolvedHost:
    settings = get_settings()
    match = classify_host(
        raw_host,
        base_domains=tuple(settings.tenant_base_domains),
        platform_hosts=tuple(settings.platform_hosts),
        allow_custom_domains=settings.allow_custom_domains,
    )
    if match is None:
        raise UnknownTenantError("Unknown host")
    if match.kind in (HostKind.APEX, HostKind.PLATFORM):
        return ResolvedHost(match.kind, match.hostname)

    row = db.execute(
        select(Tenant.id, Tenant.slug, Tenant.name, Tenant.status)
        .join(TenantDomain, TenantDomain.tenant_id == Tenant.id)
        .where(TenantDomain.hostname == match.hostname, TenantDomain.is_verified.is_(True))
    ).first()
    if row is None:
        # Never create or guess a tenant from an unregistered subdomain.
        raise UnknownTenantError("No company is registered at this address")
    return ResolvedHost(match.kind, match.hostname, row.id, row.slug, row.name, row.status)


def get_resolved_host(request: Request, db: Annotated[Session, Depends(get_db)]) -> ResolvedHost:
    # Cached per request: several dependencies may ask for the host.
    cached = getattr(request.state, "resolved_host", None)
    if cached is None:
        cached = resolve_host(db, request.headers.get("host", ""))
        request.state.resolved_host = cached
    # Row-level security scope for the rest of the request (see app.db.rls): a company host sees
    # only that company; the platform console only catalogue/billing tables; the public apex
    # (company registration, pricing) runs as system because it creates new tenants.
    if cached.tenant_id is not None:
        rls.set_tenant(db, cached.tenant_id)
    elif cached.kind == HostKind.PLATFORM:
        rls.set_platform(db)
    else:
        rls.set_system(db, "apex host")
    return cached


AnyHost = Annotated[ResolvedHost, Depends(get_resolved_host)]


def get_tenant_host(host: AnyHost) -> ResolvedHost:
    """The request must be on an active tenant's host."""
    if not host.is_tenant:
        raise UnknownTenantError("This endpoint is only available on a company address")
    if host.tenant_status != TenantStatus.ACTIVE:
        raise TenantInactiveError("This company account is not active")
    return host


def get_platform_host(host: AnyHost) -> ResolvedHost:
    if host.kind != HostKind.PLATFORM:
        raise UnknownTenantError("This endpoint is only available on the platform console")
    return host


TenantHost = Annotated[ResolvedHost, Depends(get_tenant_host)]
PlatformHost = Annotated[ResolvedHost, Depends(get_platform_host)]
