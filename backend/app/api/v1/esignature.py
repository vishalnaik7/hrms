"""E-signature (Strength plan: ``strength.esignature``): provider configuration, signature
requests and the provider webhook."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse

from app.api.deps import DB, Auth, require_feature
from app.billing.features import ESIGNATURE
from app.db import rls
from app.integrations.esignature import InvalidWebhook
from app.schemas.common import Page
from app.schemas.esignature import (
    ESignConfigOut,
    ESignConfigWrite,
    SignatureRequestDetail,
    SignatureRequestIn,
    SignatureRequestOut,
)
from app.services import audit_service
from app.services import esignature_service as svc

router = APIRouter(prefix="/esignature", tags=["e-signature"], dependencies=[Depends(require_feature(ESIGNATURE))])
write = [Depends(require_feature(ESIGNATURE, write=True))]
webhooks = APIRouter(prefix="/integrations/esignature", tags=["e-signature"])

Status = Literal["sent", "partially_signed", "completed", "declined", "expired", "cancelled", "failed"]


@router.get("/config", response_model=ESignConfigOut)
def get_config(db: DB, ctx: Auth):
    return svc.config_out(db, ctx)


@router.put("/config", response_model=ESignConfigOut, dependencies=write)
def save_config(body: ESignConfigWrite, db: DB, ctx: Auth):
    return svc.save_config(db, ctx, body)


@router.post("/config/test", response_model=ESignConfigOut, dependencies=write)
def test_config(db: DB, ctx: Auth):
    return svc.test_config(db, ctx)


@router.get("/requests", response_model=Page[SignatureRequestOut])
def list_requests(
    db: DB,
    ctx: Auth,
    mine: bool = False,
    status: Status | None = None,
    employee_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_requests(db, ctx, mine=mine, status=status, employee_id=employee_id, page=page, page_size=page_size)


@router.post(
    "/requests", response_model=SignatureRequestDetail, status_code=status.HTTP_201_CREATED, dependencies=write
)
def create_request(body: SignatureRequestIn, db: DB, ctx: Auth):
    return svc.create_request(db, ctx, body)


@router.get("/requests/{request_id}", response_model=SignatureRequestDetail)
def get_request(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_request(db, ctx, request_id)


@router.post("/requests/{request_id}/cancel", response_model=SignatureRequestDetail, dependencies=write)
def cancel(request_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.cancel(db, ctx, request_id)


@webhooks.post("/webhooks/{provider}", include_in_schema=False)
async def webhook(provider: str, request: Request, db: DB):
    """Signed provider callbacks. Unverifiable requests get 400 with no detail."""
    body = await request.body()
    if len(body) > 256 * 1024:
        return JSONResponse({"status": "rejected"}, status_code=413)
    headers = {k.lower(): v for k, v in request.headers.items()}
    # The tenant comes from the verified event, not the request: system scope.
    rls.set_system(db, "e-signature webhook")
    try:
        outcome = svc.handle_webhook(db, provider[:40], headers, body)
    except LookupError:
        return JSONResponse({"status": "unknown provider"}, status_code=404)
    except InvalidWebhook:
        db.rollback()
        audit_service.record(
            db, action="esignature.webhook_rejected", resource_type="webhook", metadata={"provider": provider[:40]}
        )
        db.commit()
        return JSONResponse({"status": "rejected"}, status_code=400)
    return {"status": outcome}
