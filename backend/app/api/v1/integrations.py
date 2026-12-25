"""Integration framework (Phase 11): connections through provider adapters, tests, delivery
logs and inbound signed webhooks. Managing needs ``integrations:manage``."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth
from app.core.errors import RateLimitedError
from app.core.redis import incr_window
from app.db import rls
from app.schemas.common import Page
from app.services import integration_service as svc
from app.services import platform_controls_service
from app.tenancy.resolver import TenantHost

router = APIRouter(prefix="/integrations", tags=["integrations"])
INBOUND_PER_MINUTE = 120  # per endpoint
FEED_PER_MINUTE = 30  # per feed: calendar apps poll every few hours


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(max_length=40)
    name: str = Field(min_length=2, max_length=80)
    config: dict[str, Any] = Field(default_factory=dict)
    # Only for providers whose secret is entered (e.g. a Slack incoming-webhook URL).
    secret: str | None = Field(default=None, max_length=500)


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=80)
    config: dict[str, Any] | None = None
    enabled: bool | None = None
    secret: str | None = Field(default=None, max_length=500)


@router.get("")
def overview(db: DB, ctx: Auth) -> dict:
    """Installation integrations (read-only status), providers, subscribable events and the
    company's connections. Secrets are never returned."""
    return svc.overview(db, ctx)


@router.post("/connections", status_code=status.HTTP_201_CREATED)
def create(body: ConnectionCreate, db: DB, ctx: Auth) -> dict:
    """A generated signing secret is in the response once; store it on the other side."""
    return svc.create(db, ctx, body.model_dump())


@router.patch("/connections/{cid}")
def update(cid: uuid.UUID, body: ConnectionUpdate, db: DB, ctx: Auth) -> dict:
    return svc.update(db, ctx, cid, body.model_dump(exclude_unset=True))


@router.post("/connections/{cid}/rotate-secret")
def rotate(cid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.rotate_secret(db, ctx, cid)


@router.post("/connections/{cid}/test")
def test(cid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    """Send a real test event now and report what the endpoint answered."""
    return svc.test(db, ctx, cid)


@router.delete("/connections/{cid}", status_code=status.HTTP_204_NO_CONTENT)
def delete(cid: uuid.UUID, db: DB, ctx: Auth) -> Response:
    svc.delete(db, ctx, cid)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/connections/{cid}/deliveries", response_model=Page[dict])
def deliveries(
    cid: uuid.UUID,
    db: DB,
    ctx: Auth,
    status_: Annotated[Literal["pending", "succeeded", "failed"] | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.deliveries(db, ctx, cid, status=status_, page=page, page_size=page_size)


@router.get("/deliveries", response_model=Page[dict])
def all_deliveries(
    db: DB,
    ctx: Auth,
    status_: Annotated[Literal["pending", "succeeded", "failed"] | None, Query(alias="status")] = None,
    direction: Literal["outbound", "inbound"] | None = None,
    connection_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Every delivery of the company's connections, newest first (Phase 15 delivery monitor)."""
    return svc.all_deliveries(
        db, ctx, status=status_, direction=direction, connection_id=connection_id, page=page, page_size=page_size
    )


@router.post("/deliveries/{delivery_id}/retry")
def retry(delivery_id: int, db: DB, ctx: Auth) -> dict:
    return svc.retry_delivery(db, ctx, delivery_id)


@router.post("/inbound/{cid}", include_in_schema=False)
async def inbound(cid: uuid.UUID, request: Request, db: DB, host: TenantHost) -> JSONResponse:
    """Signed events from an external sender (no user session). The company is the request
    host's; the body is limited by the global body-size limit."""
    count, retry_after = incr_window(f"inbound:{cid}", 60)
    if count > INBOUND_PER_MINUTE:
        raise RateLimitedError("Too many deliveries; slow down", retry_after=retry_after)
    if not platform_controls_service.enabled(db, "inbound_webhooks"):
        return JSONResponse(
            {"error": {"code": "temporarily_unavailable", "message": "Try again later"}},
            status_code=503,
            headers={"Retry-After": "300"},
        )
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    with rls.tenant_scope(db, host.tenant_id):  # type: ignore[arg-type]
        try:
            outcome = svc.receive_inbound(db, host.tenant_id, cid, headers, body)  # type: ignore[arg-type]
        except svc.InboundRejected:
            return JSONResponse({"error": {"code": "invalid_webhook", "message": "Rejected"}}, status_code=400)
    return JSONResponse({"status": outcome}, status_code=202)


@router.get("/calendar/{cid}.ics", include_in_schema=False)
def calendar_feed(cid: uuid.UUID, db: DB, host: TenantHost, token: Annotated[str, Query(max_length=100)] = ""):
    """A calendar feed (no user session: calendar apps cannot sign in). The token in the link is the
    connection's secret; a wrong token and an unknown feed both answer 404."""
    count, retry_after = incr_window(f"feed:{cid}", 60)
    if count > FEED_PER_MINUTE:
        raise RateLimitedError("Too many requests for this feed", retry_after=retry_after)
    with rls.tenant_scope(db, host.tenant_id):  # type: ignore[arg-type]
        try:
            body = svc.calendar_feed(db, host.tenant_id, cid, token)  # type: ignore[arg-type]
        except svc.InboundRejected:
            return JSONResponse({"error": {"code": "not_found", "message": "Not found"}}, status_code=404)
    return PlainTextResponse(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "private, max-age=900", "Content-Disposition": 'inline; filename="calendar.ics"'},
    )
