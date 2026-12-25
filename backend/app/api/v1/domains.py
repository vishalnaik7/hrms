"""Custom domains (Phase 9): claim, DNS verification, primary address, removal; and the edge
proxy's on-demand TLS check. See ``app.services.domain_service``."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import DB, require
from app.core.context import AuthContext
from app.core.permissions import Perm
from app.db import rls
from app.services import domain_service

router = APIRouter(prefix="/company/domains", tags=["company"])
tls = APIRouter(prefix="/tls", tags=["internal"], include_in_schema=False)
Manager = Annotated[AuthContext, Depends(require(Perm.ORG_SETTINGS_MANAGE))]


class DomainIn(BaseModel):
    hostname: str = Field(min_length=3, max_length=253)


class DomainOut(BaseModel):
    id: uuid.UUID
    hostname: str
    kind: str
    status: str
    is_primary: bool
    routing: bool
    txt_name: str | None
    txt_value: str | None
    cname_target: str | None
    last_checked_at: datetime | None
    last_check_result: str | None
    verified_at: datetime | None
    expires_at: datetime | None
    created_at: datetime


class DomainList(BaseModel):
    available: bool
    items: list[DomainOut]


@router.get("", response_model=DomainList)
def list_domains(db: DB, ctx: Manager):
    return domain_service.list_domains(db, ctx)


@router.post("", response_model=DomainOut, status_code=status.HTTP_201_CREATED)
def add_domain(body: DomainIn, db: DB, ctx: Manager):
    return domain_service.add_domain(db, ctx, body.hostname)


@router.post("/{domain_id}/verify", response_model=DomainOut)
def verify_domain(domain_id: uuid.UUID, db: DB, ctx: Manager):
    return domain_service.verify(db, ctx, domain_id)


@router.post("/{domain_id}/primary", response_model=DomainList)
def make_primary(domain_id: uuid.UUID, db: DB, ctx: Manager):
    return domain_service.make_primary(db, ctx, domain_id)


@router.delete("/{domain_id}", response_model=DomainList)
def remove_domain(domain_id: uuid.UUID, db: DB, ctx: Manager):
    return domain_service.remove(db, ctx, domain_id)


@tls.get("/ask")
def tls_ask(db: DB, domain: Annotated[str, Query(max_length=253)] = "") -> Response:
    """On-demand TLS "ask" hook (e.g. Caddy ``on_demand_tls.ask``): 200 only for a verified
    company host, so certificates are never requested for arbitrary names. Reveals no more than
    public DNS does. Keep it reachable from the proxy only."""
    rls.set_system(db, "tls ask")
    ok = domain_service.tls_allowed(db, domain)
    return Response(status_code=status.HTTP_200_OK if ok else status.HTTP_404_NOT_FOUND)
