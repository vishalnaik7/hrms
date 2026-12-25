"""SMS provider callbacks (Phase 9): Twilio delivery status updates for one-time codes.

Verified with ``X-Twilio-Signature`` against the configured ``TWILIO_STATUS_CALLBACK_URL`` (the
exact URL Twilio calls; the request URL may differ behind a proxy). Unverifiable requests get 403
with no detail. The update only records what Twilio reported; it never verifies a code.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response, status
from sqlalchemy import update

from app.api.deps import DB
from app.core.config import get_settings
from app.db import rls
from app.integrations.sms import verify_twilio_callback
from app.models import OtpChallenge

router = APIRouter(prefix="/webhooks/sms", tags=["webhooks"], include_in_schema=False)

# Twilio MessageStatus → what we store ("delivered" is the only proof of delivery).
STATUS = {
    "queued": "accepted",
    "accepted": "accepted",
    "sending": "accepted",
    "sent": "sent",
    "delivered": "delivered",
    "undelivered": "failed",
    "failed": "failed",
    "canceled": "failed",
}


@router.post("/twilio")
async def twilio_status(
    request: Request, db: DB, signature: Annotated[str, Header(alias="X-Twilio-Signature")] = ""
) -> Response:
    s = get_settings()
    if s.sms_backend != "twilio" or not s.twilio_status_callback_url:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if not verify_twilio_callback(s.twilio_status_callback_url, params, signature):
        return Response(status_code=status.HTTP_403_FORBIDDEN)
    sid, reported = params.get("MessageSid", ""), params.get("MessageStatus", "")
    if sid and reported in STATUS:
        rls.set_system(db, "twilio status callback")
        db.execute(
            update(OtpChallenge).where(OtpChallenge.provider_message_id == sid).values(delivery_status=STATUS[reported])
        )
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
