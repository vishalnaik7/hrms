"""SSO (OIDC) and mobile OTP (Phase 7), against a simulated identity provider with real RSA
signatures. Covers state/nonce/issuer/audience/expiry/signature validation, replay, tenant
binding, linking rules (no e-mail-domain access), OTP expiry, attempts, cooldown, generic
responses, and that password sign-in keeps working."""

import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.integrations import oidc
from app.integrations.sms import get_sms_sender
from app.models import AuditLog, OtpChallenge, SsoConfig, User
from tests.conftest import PASSWORD, auth_headers

R = RoleCode
ISSUER = "https://idp.example.test"
CLIENT_ID = "hrms-client"


class FakeIdP:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "k1"
        self.claims: dict = {}
        self.alg = "RS256"
        self.sign_with = self.key
        self.token_requests: list[dict] = []

    def jwks(self):
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        return {"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}]}

    def id_token(self, nonce):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "idp-user-1", "iat": now, "exp": now + 300, "nonce": nonce}
        claims.update(self.claims)
        if self.alg == "none":
            return jwt.encode(claims, None, algorithm="none")
        if self.alg == "HS256":
            return jwt.encode(
                claims, "shared-secret-guess-0123456789abcdef", algorithm="HS256", headers={"kid": self.kid}
            )
        return jwt.encode(claims, self.sign_with, algorithm=self.alg, headers={"kid": self.kid})

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks",
                },
            )
        if url == f"{ISSUER}/jwks":
            return httpx.Response(200, json=self.jwks())
        if url == f"{ISSUER}/token":
            form = dict(parse_qs(request.content.decode()))
            self.token_requests.append({k: v[0] for k, v in form.items()})
            return httpx.Response(200, json={"id_token": self.id_token(self.nonce), "access_token": "at"})
        return httpx.Response(404)


@pytest.fixture
def idp():
    fake = FakeIdP()
    oidc.set_transport(httpx.MockTransport(fake.handler))
    yield fake
    oidc.set_transport(None)


def configure(client, acme, **extra):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    body = {
        "display_name": "Acme Okta",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": "s3cr3t-value-123",
        **extra,
    }
    r = client.put("/api/v1/company/security/sso", json=body, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def follow(client, idp, start_response, host, **params):
    """Play the browser: read state/nonce from the authorisation URL, call our callback."""
    url = urlparse(start_response.json()["authorization_url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    idp.nonce = q["nonce"]
    return client.get(
        "/api/v1/auth/sso/oidc/callback",
        params={"code": "auth-code", "state": q["state"], **params},
        headers=host,
        follow_redirects=False,
    ), q


def activate(client, acme, idp):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    r, _ = follow(client, idp, client.post("/api/v1/company/security/sso/test", headers=admin), acme.host)
    assert r.headers["location"] == "/settings/security?sso_test=ok", r.headers["location"]
    r = client.put("/api/v1/company/security/sso/status", json={"status": "active"}, headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "active"


def link(client, acme, idp, role=R.EMPLOYEE):
    r, _ = follow(
        client, idp, client.post("/api/v1/me/sign-in/sso/link", headers=auth_headers(acme.users[role])), acme.host
    )
    assert r.headers["location"] == "/account?sso=linked", r.headers["location"]


def login(client, acme, idp, **params):
    start = client.post("/api/v1/auth/sso/oidc/start", headers=acme.host)
    assert start.status_code == 200, start.text
    return follow(client, idp, start, acme.host, **params)


def test_config_secret_handling_and_permissions(client, db, acme, idp):
    out = configure(client, acme)
    assert out["status"] == "draft" and out["client_secret_hint"] == "••••-123"
    assert "s3cr3t" not in str(out)
    row = db.scalar(select(SsoConfig))
    assert "s3cr3t" not in row.client_secret_encrypted
    assert out["redirect_uri"].endswith("/api/v1/auth/sso/oidc/callback") and acme.host["Host"] in out["redirect_uri"]
    assert not any("s3cr3t" in str(a.meta) for a in db.scalars(select(AuditLog)))
    # HR Admin does not manage sign-in security; activation needs a successful test.
    assert client.get("/api/v1/company/security/sso", headers=auth_headers(acme.users[R.HR_ADMIN])).status_code == 403
    r = client.put(
        "/api/v1/company/security/sso/status",
        json={"status": "active"},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    assert r.status_code == 409
    assert client.post("/api/v1/auth/sso/oidc/start", headers=acme.host).status_code == 404
    bad = {"display_name": "x x", "issuer": "http://evil.example.com", "client_id": "c", "client_secret": "y"}
    assert (
        client.put(
            "/api/v1/company/security/sso", json=bad, headers=auth_headers(acme.users[R.COMPANY_ADMIN])
        ).status_code
        == 422
    )


def test_full_login_with_pkce_and_refresh(client, db, acme, idp):
    configure(client, acme)
    activate(client, acme, idp)
    assert client.get("/api/v1/auth/login-methods", headers=acme.host).json() == {
        "password": True,
        "sso": True,
        "sso_name": "Acme Okta",
        "otp": False,
    }
    host = client.get("/api/v1/auth/host", headers=acme.host).json()
    assert host["sso"] is True and host["sso_name"] == "Acme Okta" and host["otp"] is False
    link(client, acme, idp)
    r, q = login(client, acme, idp)
    assert q["code_challenge_method"] == "S256" and q["redirect_uri"].endswith("/api/v1/auth/sso/oidc/callback")
    assert r.status_code == 303 and r.headers["location"] == "/sso/complete"
    sent = idp.token_requests[-1]
    assert sent["code_verifier"] and sent["client_secret"] == "s3cr3t-value-123"
    cookie = r.headers["set-cookie"].split(";")[0]
    me = client.post(
        "/api/v1/auth/refresh", headers={**acme.host, "Cookie": cookie, "X-Requested-With": "XMLHttpRequest"}
    )
    assert me.status_code == 200 and me.json()["user"]["email"] == acme.users[R.EMPLOYEE].email
    login_audit = db.scalar(
        select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.meta["method"].astext == "sso")
    )
    assert login_audit is not None


def test_state_is_single_use_and_bound_to_company(client, acme, globex, idp):
    configure(client, acme)
    activate(client, acme, idp)
    link(client, acme, idp)
    start = client.post("/api/v1/auth/sso/oidc/start", headers=acme.host)
    r, q = follow(client, idp, start, acme.host)
    assert r.headers["location"] == "/sso/complete"
    replay = client.get(
        "/api/v1/auth/sso/oidc/callback",
        params={"code": "c", "state": q["state"]},
        headers=acme.host,
        follow_redirects=False,
    )
    assert replay.headers["location"] == "/login?sso_error=invalid_state"
    start = client.post("/api/v1/auth/sso/oidc/start", headers=acme.host)
    r, _ = follow(client, idp, start, globex.host)  # state from Acme presented at Globex
    assert r.headers["location"] == "/login?sso_error=invalid_state"
    r = client.get(
        "/api/v1/auth/sso/oidc/callback",
        params={"code": "c", "state": "forged"},
        headers=acme.host,
        follow_redirects=False,
    )
    assert r.headers["location"] == "/login?sso_error=invalid_state"


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"claims": {"nonce": "other"}}, "nonce_mismatch"),
        ({"claims": {"aud": "someone-else"}}, "wrong_audience"),
        ({"claims": {"aud": [CLIENT_ID, "other"], "azp": "other"}}, "wrong_audience"),
        ({"claims": {"iss": "https://evil.example.test"}}, "wrong_issuer"),
        ({"claims": {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200}}, "token_expired"),
        ({"alg": "none"}, "invalid_token"),
        ({"alg": "HS256"}, "invalid_token"),
        ({"sign_with": "other"}, "invalid_signature"),
    ],
)
def test_id_token_validation(client, acme, idp, change, reason):
    configure(client, acme)
    activate(client, acme, idp)
    link(client, acme, idp)
    if "claims" in change:
        idp.claims = change["claims"]
    if "alg" in change:
        idp.alg = change["alg"]
    if change.get("sign_with") == "other":
        idp.sign_with = idp.other_key
    r, _ = login(client, acme, idp)
    assert r.headers["location"] == f"/login?sso_error={reason}"
    assert "set-cookie" not in r.headers


def test_email_alone_never_grants_access(client, acme, idp):
    emp = acme.users[R.EMPLOYEE]
    idp.claims = {"sub": "fresh-subject", "email": emp.email, "email_verified": True}
    configure(client, acme)
    activate(client, acme, idp)
    r, _ = login(client, acme, idp)
    assert r.headers["location"] == "/login?sso_error=not_linked"
    # Opt-in linking needs the provider to assert a verified e-mail of an existing member.
    configure(client, acme, link_by_verified_email=True)
    activate(client, acme, idp)
    idp.claims = {"sub": "fresh-subject", "email": emp.email, "email_verified": False}
    assert login(client, acme, idp)[0].headers["location"] == "/login?sso_error=not_linked"
    idp.claims = {"sub": "fresh-subject", "email": "stranger@acme-domain.example", "email_verified": True}
    assert login(client, acme, idp)[0].headers["location"] == "/login?sso_error=not_linked"
    idp.claims = {"sub": "fresh-subject", "email": emp.email, "email_verified": True}
    assert login(client, acme, idp)[0].headers["location"] == "/sso/complete"


def test_sso_is_tenant_only_and_password_login_still_works(client, acme, owner, idp):
    configure(client, acme)
    assert client.post("/api/v1/auth/sso/oidc/start", headers={"Host": "admin.localhost"}).status_code == 404
    r = client.post(
        "/api/v1/auth/login", json={"email": acme.users[R.EMPLOYEE].email, "password": PASSWORD}, headers=acme.host
    )
    assert r.status_code == 200


# --- Mobile OTP -------------------------------------------------------------------------


@pytest.fixture
def sms(monkeypatch):
    monkeypatch.setattr(get_settings(), "sms_backend", "console")
    sender = get_sms_sender()
    sender.outbox.clear()
    return sender.outbox


def code_from(outbox):
    return outbox[-1].text.split("code is ")[1][:6]


def verify_phone(client, user, sms, phone="+919876543210"):
    h = auth_headers(user)
    r = client.post("/api/v1/me/sign-in/phone/code", json={"phone": phone}, headers=h)
    assert r.status_code == 202, r.text
    r = client.post(
        "/api/v1/me/sign-in/phone/verify",
        json={"challenge_id": r.json()["challenge_id"], "code": code_from(sms)},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["verified"], r.text


def test_otp_unconfigured_state(client, acme):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    out = client.get("/api/v1/company/security/otp", headers=admin).json()
    assert out["sms_configured"] is False and out["otp_login_enabled"] is False
    r = client.put("/api/v1/company/security/otp", json={"otp_login_enabled": True}, headers=admin)
    assert r.status_code == 409 and r.json()["error"]["code"] == "sms_not_configured"
    r = client.post(
        "/api/v1/me/sign-in/phone/code", json={"phone": "+919876543210"}, headers=auth_headers(acme.users[R.EMPLOYEE])
    )
    assert r.status_code == 409


def test_phone_verification_and_otp_login(client, db, acme, sms):
    emp = acme.users[R.EMPLOYEE]
    verify_phone(client, emp, sms)
    assert db.scalar(select(OtpChallenge)).code_hash != code_from(sms)  # only a keyed hash is stored
    client.put(
        "/api/v1/company/security/otp",
        json={"otp_login_enabled": True},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    assert client.get("/api/v1/auth/login-methods", headers=acme.host).json()["otp"] is True
    r = client.post("/api/v1/auth/otp/request", json={"phone": "+91 98765 43210"}, headers=acme.host)
    assert r.status_code == 202
    r = client.post(
        "/api/v1/auth/otp/verify",
        json={"challenge_id": r.json()["challenge_id"], "code": code_from(sms)},
        headers=acme.host,
    )
    assert r.status_code == 200 and r.json()["user"]["email"] == emp.email and "set-cookie" in r.headers


def test_generic_response_for_unknown_numbers(client, acme, sms):
    client.put(
        "/api/v1/company/security/otp",
        json={"otp_login_enabled": True},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    before = len(sms)
    r = client.post("/api/v1/auth/otp/request", json={"phone": "+14155550100"}, headers=acme.host)
    assert r.status_code == 202 and r.json()["message"].startswith("If this number")
    assert len(sms) == before  # nothing sent
    bogus = client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": "123456"}, headers=acme.host
    )
    assert bogus.status_code == 401 and bogus.json()["error"]["message"] == "Invalid or expired code"


def test_attempts_expiry_and_cooldown(client, db, acme, sms):
    emp = acme.users[R.EMPLOYEE]
    verify_phone(client, emp, sms)
    client.put(
        "/api/v1/company/security/otp",
        json={"otp_login_enabled": True},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    r = client.post("/api/v1/auth/otp/request", json={"phone": "+919876543210"}, headers=acme.host)
    cid, code = r.json()["challenge_id"], code_from(sms)
    # Resend cooldown.
    again = client.post("/api/v1/auth/otp/request", json={"phone": "+919876543210"}, headers=acme.host)
    assert again.status_code == 429
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert (
            client.post(
                "/api/v1/auth/otp/verify", json={"challenge_id": cid, "code": wrong}, headers=acme.host
            ).status_code
            == 401
        )
    # Used up: even the right code fails now.
    assert (
        client.post("/api/v1/auth/otp/verify", json={"challenge_id": cid, "code": code}, headers=acme.host).status_code
        == 401
    )
    # Expired codes fail.
    from app.core.redis import memory_store

    memory_store.clear()
    r = client.post("/api/v1/auth/otp/request", json={"phone": "+919876543210"}, headers=acme.host)
    c = db.get(OtpChallenge, uuid.UUID(r.json()["challenge_id"]))
    c.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert (
        client.post(
            "/api/v1/auth/otp/verify", json={"challenge_id": str(c.id), "code": code_from(sms)}, headers=acme.host
        ).status_code
        == 401
    )


def test_rate_limit_per_number(client, acme, sms, monkeypatch):
    client.put(
        "/api/v1/company/security/otp",
        json={"otp_login_enabled": True},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    monkeypatch.setattr(get_settings(), "otp_resend_cooldown_seconds", 1)
    from app.core.redis import memory_store

    codes = []
    for _ in range(6):
        memory_store.delete(f"otp:cooldown:{acme.org.id}:login:+14155550100")
        codes.append(
            client.post("/api/v1/auth/otp/request", json={"phone": "+14155550100"}, headers=acme.host).status_code
        )
    assert codes[:5] == [202] * 5 and codes[5] == 429


def test_verified_number_is_unique(client, db, acme, sms):
    verify_phone(client, acme.users[R.EMPLOYEE], sms)
    from app.core.redis import memory_store

    memory_store.clear()
    other = acme.users[R.MANAGER]
    before = len(sms)
    r = client.post("/api/v1/me/sign-in/phone/code", json={"phone": "+919876543210"}, headers=auth_headers(other))
    assert r.status_code == 202 and len(sms) == before  # same answer, nothing sent
    assert db.get(User, other.id).phone_verified_at is None
