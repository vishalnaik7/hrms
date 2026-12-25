"""Twilio SMS adapter (Phase 9). No Twilio credentials were available: the API is a mock HTTP
transport answering with documented shapes, and callback signatures are computed with the
algorithm of Twilio's official SDK. Proves our request, mapping and verification only."""

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import get_settings
from app.integrations import sms
from app.models import OtpChallenge

CALLBACK = "https://api.example.com/api/v1/webhooks/sms/twilio"


@pytest.fixture
def twilio(monkeypatch):
    s = get_settings()
    for k, v in {
        "sms_backend": "twilio",
        "twilio_account_sid": "ACtest",
        "twilio_auth_token": "tok_test",
        "twilio_messaging_service_sid": "MGtest",
        "twilio_status_callback_url": CALLBACK,
    }.items():
        monkeypatch.setattr(s, k, v)
    return s


def sender_with(reply: httpx.Response):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply

    return sms.TwilioSmsSender(
        client=httpx.Client(transport=httpx.MockTransport(handler), auth=("ACtest", "tok_test"))
    ), seen


def test_send_maps_twilio_answers(twilio):
    sender, seen = sender_with(httpx.Response(201, json={"sid": "SM123", "status": "accepted"}))
    result = sender.send(sms.SmsMessage(to="+919900000000", text="Your code is 123456"))
    assert result == sms.SmsResult("accepted", "SM123")  # accepted ≠ delivered
    req = seen[0]
    assert req.url.path == "/2010-04-01/Accounts/ACtest/Messages.json"
    form = parse_qs(req.content.decode())
    assert (
        form["To"] == ["+919900000000"]
        and form["MessagingServiceSid"] == ["MGtest"]
        and form["StatusCallback"] == [CALLBACK]
    )
    failed, _ = sender_with(httpx.Response(400, json={"code": 21211, "message": "Invalid 'To' Phone Number"}))
    assert failed.send(sms.SmsMessage(to="x", text="y")).status == "failed"


def test_signature_follows_documented_algorithm():
    # Twilio: URL + each POST parameter name+value sorted by name, HMAC-SHA1 with the auth token,
    # base64. Computed independently here; a live Twilio callback was not available.
    params = {"To": "+18005551212", "CallSid": "CA1234567890ABCDE", "Digits": "1234"}
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    payload = url + "CallSidCA1234567890ABCDE" + "Digits1234" + "To+18005551212"
    expected = base64.b64encode(hmac.new(b"12345", payload.encode(), hashlib.sha1).digest()).decode()
    assert sms.twilio_signature("12345", url, params) == expected
    assert sms.twilio_signature("12345", url + "x", params) != expected


def test_status_callback_is_verified_and_recorded(client, db, acme, twilio):
    ch = OtpChallenge(
        purpose="login",
        tenant_id=acme.org.id,
        user_id=acme.users[next(iter(acme.users))].id,
        phone_e164="+919900000000",
        code_hash="0" * 64,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        provider_message_id="SM999",
        delivery_status="accepted",
    )
    db.add(ch)
    db.flush()
    params = {"MessageSid": "SM999", "MessageStatus": "delivered", "AccountSid": "ACtest"}
    good = sms.twilio_signature("tok_test", CALLBACK, params)
    url = "/api/v1/webhooks/sms/twilio"
    assert client.post(url, data=params, headers={"X-Twilio-Signature": "bad"}).status_code == 403
    assert client.post(url, data=params).status_code == 403
    r = client.post(url, data=params, headers={"X-Twilio-Signature": good})
    assert r.status_code == 204
    db.refresh(ch)
    assert ch.delivery_status == "delivered"


def test_configuration_requires_credentials():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="TWILIO"):
        Settings(sms_backend="twilio", twilio_account_sid="", twilio_auth_token="")
