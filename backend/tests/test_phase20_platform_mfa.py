"""Phase 20, batch 1: two-step verification for the platform console."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.core import secrets as secret_box
from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.core.redis import incr_window
from app.core.security import create_access_token, hash_token
from app.models import (
    AuditLog,
    PlatformMembership,
    PlatformMfaChallenge,
    PlatformMfaRecoveryCode,
    RefreshToken,
    User,
)
from app.services import mfa_service, platform_mfa_service
from tests.conftest import PASSWORD, PLATFORM_HOST, auth_headers, platform_sign_in

LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/mfa/verify"
SETUP = "/api/v1/auth/mfa/setup"
SETUP_CONFIRM = "/api/v1/auth/mfa/setup/confirm"
REFRESH = "/api/v1/auth/refresh"
XHR = {"X-Requested-With": "XMLHttpRequest"}


def _code(secret: str, offset: int = 0) -> str:
    return mfa_service.code_at(secret, mfa_service.current_step() + offset)


def _wrong(secret: str) -> str:
    near = {_code(secret, o) for o in (-2, -1, 0, 1, 2)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444", "555555", "666666") if c not in near)


def _password_step(client, user, host=PLATFORM_HOST):
    return client.post(LOGIN, json={"email": user.email, "password": PASSWORD}, headers=host)


def _challenge(client, user) -> str:
    r = _password_step(client, user)
    assert r.status_code == 200, r.text
    assert r.json()["mfa_required"] is True
    return r.json()["challenge_token"]


def _headers(user, *, mfa_at: datetime | None, session_id=None) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        membership_id=user.membership.id,
        tenant_id=None,
        mfa_at=mfa_at,
        session_id=session_id if session_id is not None else user.test_session_id,
    )
    return {"Authorization": f"Bearer {token}", **PLATFORM_HOST}


def _audits(db, action: str, membership_id) -> list[AuditLog]:
    return list(
        db.scalars(select(AuditLog).where(AuditLog.action == action, AuditLog.resource_id == str(membership_id))).all()
    )


# --- sign-in ------------------------------------------------------------------------------------


def test_password_alone_never_gives_a_platform_session(client, db, owner):
    r = _password_step(client, owner)
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "mfa_required": True,
        "kind": "verify",
        "challenge_token": body["challenge_token"],
        "expires_in": 300,
    }
    assert get_settings().refresh_cookie_name not in r.cookies
    # The challenge token is stored hashed only.
    row = db.scalar(
        select(PlatformMfaChallenge).where(PlatformMfaChallenge.token_hash == hash_token(body["challenge_token"]))
    )
    assert row is not None and row.kind == "verify" and row.consumed_at is None
    assert not db.scalar(select(PlatformMfaChallenge).where(PlatformMfaChallenge.token_hash == body["challenge_token"]))


def test_enrolled_admin_verifies_and_gets_a_session_marked_with_the_factor(client, db, owner):
    r = platform_sign_in(client, owner)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["scope"] == "platform"
    access = r.json()["access_token"]
    me = client.get("/api/v1/platform/overview", headers={"Authorization": f"Bearer {access}", **PLATFORM_HOST})
    assert me.status_code == 200
    fresh = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == owner.id, RefreshToken.revoked_at.is_(None))
    ).all()
    assert any(t.mfa_at is not None for t in fresh)
    login = db.scalars(
        select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.actor_user_id == owner.id)
    ).all()
    assert login and login[-1].meta["console"] == "platform" and login[-1].meta["mfa"] == "totp"
    # The platform session also refreshes, keeping the factor time.
    again = client.post(REFRESH, headers={**XHR, **PLATFORM_HOST})
    assert again.status_code == 200 and again.json()["access_token"]


def test_a_code_cannot_be_replayed_and_a_challenge_is_single_use(client, db, owner):
    step = mfa_service.current_step()
    token = _challenge(client, owner)
    code = mfa_service.code_at(owner.test_mfa_secret, step)
    assert client.post(VERIFY, json={"challenge_token": token, "code": code}, headers=PLATFORM_HOST).status_code == 200
    # Same challenge again: consumed.
    assert client.post(VERIFY, json={"challenge_token": token, "code": code}, headers=PLATFORM_HOST).status_code == 401
    # Same code on a new challenge: the time step was used.
    token2 = _challenge(client, owner)
    r = client.post(VERIFY, json={"challenge_token": token2, "code": code}, headers=PLATFORM_HOST)
    assert r.status_code == 401


def test_first_sign_in_enrols_the_authenticator(client, db, factory):
    newbie = factory.platform_owner("new@platform.test", enrolled=False)
    r = _password_step(client, newbie)
    assert r.status_code == 200 and r.json()["kind"] == "setup"
    token = r.json()["challenge_token"]
    # A setup challenge cannot be used to verify.
    assert (
        client.post(VERIFY, json={"challenge_token": token, "code": "123456"}, headers=PLATFORM_HOST).status_code == 401
    )

    setup = client.post(SETUP, json={"challenge_token": token}, headers=PLATFORM_HOST)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/") and setup.json()["qr_svg"].startswith("<svg")

    bad = client.post(SETUP_CONFIRM, json={"challenge_token": token, "code": _wrong(secret)}, headers=PLATFORM_HOST)
    assert bad.status_code == 401
    ok = client.post(SETUP_CONFIRM, json={"challenge_token": token, "code": _code(secret)}, headers=PLATFORM_HOST)
    assert ok.status_code == 200, ok.text
    codes = ok.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    assert ok.json()["session"]["access_token"]

    db.expire_all()
    m = db.scalar(select(PlatformMembership).where(PlatformMembership.user_id == newbie.id))
    assert m.mfa_enabled_at is not None and m.mfa_pending_secret_encrypted is None
    assert secret not in m.mfa_secret_encrypted and secret_box.decrypt(m.mfa_secret_encrypted) == secret
    hashes = db.scalars(
        select(PlatformMfaRecoveryCode.code_hash).where(PlatformMfaRecoveryCode.membership_id == m.id)
    ).all()
    assert len(hashes) == 10 and not {c.replace("-", "") for c in codes} & set(hashes)
    assert _audits(db, "platform.mfa_enabled", m.id)
    # The company enrolment of the same person (if any) is untouched: platform state lives elsewhere.
    assert db.get(User, newbie.id).mfa_enabled_at is None


def test_recovery_code_works_once(client, db, owner, factory):
    # Give the owner recovery codes through the self-service API.
    h = auth_headers(owner)
    r = client.post(
        "/api/v1/platform/me/mfa/recovery-codes",
        json={"password": PASSWORD, "code": _code(owner.test_mfa_secret)},
        headers=h,
    )
    assert r.status_code == 200, r.text
    code = r.json()["recovery_codes"][0]

    token = _challenge(client, owner)
    ok = client.post(VERIFY, json={"challenge_token": token, "code": code}, headers=PLATFORM_HOST)
    assert ok.status_code == 200, ok.text
    used = _audits(db, "platform.mfa_recovery_code_used", owner.membership.id)
    assert used and used[-1].meta["remaining"] == 9

    token2 = _challenge(client, owner)
    again = client.post(VERIFY, json={"challenge_token": token2, "code": code}, headers=PLATFORM_HOST)
    assert again.status_code == 401
    assert platform_mfa_service.recovery_remaining(db, owner.membership.id) == 9


def test_a_challenge_allows_five_attempts(client, owner):
    token = _challenge(client, owner)
    wrong = _wrong(owner.test_mfa_secret)
    for _ in range(5):
        r = client.post(VERIFY, json={"challenge_token": token, "code": wrong}, headers=PLATFORM_HOST)
        assert r.status_code == 401
    # Even the right code is refused now: the challenge is spent.
    r = client.post(
        VERIFY, json={"challenge_token": token, "code": _code(owner.test_mfa_secret)}, headers=PLATFORM_HOST
    )
    assert r.status_code == 401


def test_failures_are_rate_limited_per_administrator(client, db, owner):
    wrong = _wrong(owner.test_mfa_secret)
    for _ in range(2):
        token = _challenge(client, owner)
        for _ in range(5):
            assert (
                client.post(VERIFY, json={"challenge_token": token, "code": wrong}, headers=PLATFORM_HOST).status_code
                == 401
            )
    token = _challenge(client, owner)
    r = client.post(
        VERIFY, json={"challenge_token": token, "code": _code(owner.test_mfa_secret)}, headers=PLATFORM_HOST
    )
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert len(_audits(db, "platform.mfa_failed", owner.membership.id)) == 10


def test_failures_are_rate_limited_per_address(client, db, owner):
    token = _challenge(client, owner)
    ip = db.scalar(select(PlatformMfaChallenge.ip_address).where(PlatformMfaChallenge.token_hash == hash_token(token)))
    for _ in range(platform_mfa_service.FAILURES_PER_IP):
        incr_window(platform_mfa_service._ip_key(ip), platform_mfa_service.IP_WINDOW_SECONDS)
    r = client.post(
        VERIFY, json={"challenge_token": token, "code": _code(owner.test_mfa_secret)}, headers=PLATFORM_HOST
    )
    assert r.status_code == 429


def test_successes_do_not_count_towards_the_limit(client, owner):
    for _ in range(3):
        token = _challenge(client, owner)
        r = client.post(
            VERIFY, json={"challenge_token": token, "code": _code(owner.test_mfa_secret)}, headers=PLATFORM_HOST
        )
        # Only one code per time step: the later sign-ins in the same step are refused as replays.
        assert r.status_code in (200, 401)
    assert platform_mfa_service.read_window(platform_mfa_service._member_key(owner.membership.id))[0] <= 2


def test_platform_and_company_challenges_do_not_cross_hosts(client, db, acme, owner):
    token = _challenge(client, owner)
    code = _code(owner.test_mfa_secret)
    r = client.post(VERIFY, json={"challenge_token": token, "code": code}, headers=acme.host)
    assert r.status_code == 401
    # A company user with two-step verification: the company challenge is not accepted on the console.
    user = acme.users[RoleCode.EMPLOYEE]
    h = auth_headers(user)
    secret = client.post("/api/v1/me/mfa/setup", headers=h).json()["secret"]
    assert client.post("/api/v1/me/mfa/enable", headers=h, json={"code": _code(secret)}).status_code == 200
    company = client.post(LOGIN, json={"email": user.email, "password": PASSWORD}, headers=acme.host).json()
    assert company["mfa_required"] is True
    cross = client.post(
        VERIFY, json={"challenge_token": company["challenge_token"], "code": _code(secret, 1)}, headers=PLATFORM_HOST
    )
    assert cross.status_code == 401
    # ...and still works on its own host (company two-step verification is unchanged).
    own = client.post(
        VERIFY, json={"challenge_token": company["challenge_token"], "code": _code(secret, 1)}, headers=acme.host
    )
    assert own.status_code == 200, own.text


def test_company_password_sign_in_is_unchanged(client, acme):
    user = acme.users[RoleCode.EMPLOYEE]
    r = client.post(LOGIN, json={"email": user.email, "password": PASSWORD}, headers=acme.host)
    assert r.status_code == 200 and r.json()["access_token"] and r.json()["user"]["tenant"]


# --- session checks ----------------------------------------------------------------------------


def test_tokens_without_the_factor_claim_are_refused(client, owner):
    legacy, _ = create_access_token(user_id=owner.id, membership_id=owner.membership.id, tenant_id=None)
    r = client.get("/api/v1/platform/overview", headers={"Authorization": f"Bearer {legacy}", **PLATFORM_HOST})
    assert r.status_code == 401
    # The factor claim alone is not enough: the token must name a live session.
    no_session = create_access_token(
        user_id=owner.id, membership_id=owner.membership.id, tenant_id=None, mfa_at=datetime.now(UTC)
    )[0]
    r = client.get("/api/v1/platform/overview", headers={"Authorization": f"Bearer {no_session}", **PLATFORM_HOST})
    assert r.status_code == 401
    unknown = _headers(owner, mfa_at=datetime.now(UTC), session_id=uuid.uuid4())
    assert client.get("/api/v1/platform/overview", headers=unknown).status_code == 401
    good = _headers(owner, mfa_at=datetime.now(UTC))
    assert client.get("/api/v1/platform/overview", headers=good).status_code == 200


def test_ending_the_session_stops_its_access_tokens_at_once(client, db, owner):
    h = auth_headers(owner)
    assert client.get("/api/v1/platform/overview", headers=h).status_code == 200
    for t in db.scalars(select(RefreshToken).where(RefreshToken.family_id == owner.test_session_id)):
        t.revoked_at = datetime.now(UTC)
    db.flush()
    assert client.get("/api/v1/platform/overview", headers=h).status_code == 401


def test_a_token_from_an_unenrolled_membership_is_refused(client, db, owner):
    h = auth_headers(owner)
    owner.membership.mfa_enabled_at = None
    db.flush()
    assert client.get("/api/v1/platform/overview", headers=h).status_code == 401


def test_platform_refresh_tokens_from_before_phase_20_are_ended(client, db, owner):
    raw = uuid.uuid4().hex + uuid.uuid4().hex
    family = uuid.uuid4()
    db.add(
        RefreshToken(
            user_id=owner.id,
            tenant_id=None,
            token_hash=hash_token(raw),
            family_id=family,
            expires_at=datetime.now(UTC) + timedelta(days=1),
            mfa_at=None,
        )
    )
    db.flush()
    client.cookies.set(get_settings().refresh_cookie_name, raw, path="/api/v1/auth")
    assert client.post(REFRESH, headers={**XHR, **PLATFORM_HOST}).status_code == 401
    db.expire_all()
    assert all(t.revoked_at for t in db.scalars(select(RefreshToken).where(RefreshToken.family_id == family)))


# --- step-up -----------------------------------------------------------------------------------


def test_sensitive_actions_need_a_recent_second_factor(client, db, acme, owner):
    stale = _headers(owner, mfa_at=datetime.now(UTC) - timedelta(minutes=30))
    body = {"status": "inactive", "reason": "Step-up check"}
    r = client.patch(f"/api/v1/platform/tenants/{acme.org.id}/status", json=body, headers=stale)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_step_up_required"
    # Reading still works with the older factor.
    assert client.get("/api/v1/platform/overview", headers=stale).status_code == 200

    # A wrong code does not step up.
    bad = client.post("/api/v1/platform/me/mfa/step-up", json={"code": _wrong(owner.test_mfa_secret)}, headers=stale)
    assert bad.status_code == 422
    up = client.post("/api/v1/platform/me/mfa/step-up", json={"code": _code(owner.test_mfa_secret)}, headers=stale)
    assert up.status_code == 200, up.text
    fresh = {"Authorization": f"Bearer {up.json()['access_token']}", **PLATFORM_HOST}
    r = client.patch(
        f"/api/v1/platform/tenants/{acme.org.id}/status",
        json={"status": "active", "reason": "Step-up check"},
        headers=fresh,
    )
    assert r.status_code == 200, r.text
    assert _audits(db, "platform.mfa_step_up", owner.membership.id)
    # The step-up continued the same session (same family); the older refresh token was retired.
    live = db.scalars(
        select(RefreshToken).where(RefreshToken.family_id == owner.test_session_id, RefreshToken.revoked_at.is_(None))
    ).all()
    assert len(live) == 1 and live[0].mfa_at is not None


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("put", "/api/v1/platform/flags/{flag}", None),
        ("post", "/api/v1/platform/security/mfa/{mid}/reset", {"reason": "Step-up check on reset"}),
    ],
)
def test_other_protected_routes_need_step_up(client, owner, method, path, body):
    stale = _headers(owner, mfa_at=datetime.now(UTC) - timedelta(minutes=30))
    url = path.format(flag="x", mid=uuid.uuid4())
    r = client.request(method.upper(), url, json=body or {"enabled": True}, headers=stale)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_step_up_required"


# --- self service --------------------------------------------------------------------------------


def test_status_never_returns_the_secret(client, owner, caplog):
    caplog.set_level(logging.DEBUG)
    r = client.get("/api/v1/platform/me/mfa", headers=auth_headers(owner))
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True and body["required"] is True
    assert owner.test_mfa_secret not in r.text and "secret" not in body
    assert owner.test_mfa_secret not in caplog.text


def test_moving_to_a_new_authenticator(client, db, owner, caplog):
    caplog.set_level(logging.DEBUG)
    h = auth_headers(owner)
    old = owner.test_mfa_secret
    wrong = client.post(
        "/api/v1/platform/me/mfa/replace", json={"password": "nope-nope", "code": _code(old)}, headers=h
    )
    assert wrong.status_code == 422
    start = client.post("/api/v1/platform/me/mfa/replace", json={"password": PASSWORD, "code": _code(old)}, headers=h)
    assert start.status_code == 200, start.text
    new = start.json()["secret"]
    # Until confirmed, the old factor still applies.
    db.expire_all()
    m = db.get(PlatformMembership, owner.membership.id)
    assert secret_box.decrypt(m.mfa_secret_encrypted) == old
    done = client.post("/api/v1/platform/me/mfa/replace/confirm", json={"code": _code(new)}, headers=h)
    assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
    db.expire_all()
    m = db.get(PlatformMembership, owner.membership.id)
    assert secret_box.decrypt(m.mfa_secret_encrypted) == new and m.mfa_pending_secret_encrypted is None
    # No secret reached the logs or the audit trail.
    assert new not in caplog.text and old not in caplog.text
    rows = db.scalars(select(AuditLog).where(AuditLog.resource_id == str(owner.membership.id))).all()
    assert rows and not any(new in str(a.meta) or old in str(a.meta) for a in rows)


def test_an_unreadable_secret_fails_closed(client, db, owner):
    owner.membership.mfa_secret_encrypted = "not-a-valid-token"
    db.flush()
    token = _challenge(client, owner)
    r = client.post(
        VERIFY, json={"challenge_token": token, "code": _code(owner.test_mfa_secret)}, headers=PLATFORM_HOST
    )
    assert r.status_code == 401


# --- administration -------------------------------------------------------------------------------


def test_admin_reset_rules_and_audit(client, db, owner, factory):
    other = factory.platform_owner("second@platform.test")
    other_h = auth_headers(other)
    h = auth_headers(owner)
    url = f"/api/v1/platform/security/mfa/{other.membership.id}/reset"

    listing = client.get("/api/v1/platform/security/mfa", headers=h)
    assert listing.status_code == 200
    rows = {row["email"]: row for row in listing.json()}
    assert rows[other.email]["enabled"] is True and rows[owner.email]["is_you"] is True
    assert other.test_mfa_secret not in listing.text

    assert client.post(url, json={"reason": "short"}, headers=h).status_code == 422
    own = client.post(
        f"/api/v1/platform/security/mfa/{owner.membership.id}/reset", json={"reason": "Lost my phone today"}, headers=h
    )
    assert own.status_code == 409 and own.json()["error"]["code"] == "mfa_self_reset"
    missing = client.post(
        f"/api/v1/platform/security/mfa/{uuid.uuid4()}/reset", json={"reason": "Lost phone, verified"}, headers=h
    )
    assert missing.status_code == 404

    ok = client.post(url, json={"reason": "Lost phone; identity confirmed by video"}, headers=h)
    assert ok.status_code == 204, ok.text
    db.expire_all()
    m = db.get(PlatformMembership, other.membership.id)
    assert m.mfa_enabled_at is None and m.mfa_secret_encrypted is None
    assert not db.scalars(select(PlatformMfaRecoveryCode).where(PlatformMfaRecoveryCode.membership_id == m.id)).all()
    assert all(
        t.revoked_at
        for t in db.scalars(
            select(RefreshToken).where(RefreshToken.user_id == other.id, RefreshToken.tenant_id.is_(None))
        )
    )
    # Their access tokens stop at once, and the next sign-in must enrol again (no password-only access).
    assert client.get("/api/v1/platform/overview", headers=other_h).status_code == 401
    assert _password_step(client, other).json()["kind"] == "setup"

    audit = _audits(db, "platform.mfa_reset", other.membership.id)
    assert len(audit) == 1
    a = audit[0]
    assert a.actor_user_id == owner.id and a.tenant_id is None
    assert (
        a.meta["by"] == "administrator" and a.meta["reason"].startswith("Lost phone") and a.meta["was_enabled"] is True
    )

    # The audit row cannot be changed or removed by the application.
    for stmt in ("UPDATE audit_logs SET action = 'x' WHERE id = :i", "DELETE FROM audit_logs WHERE id = :i"):
        nested = db.begin_nested()
        with pytest.raises((ProgrammingError, DBAPIError), match="permission denied"):
            db.execute(text(stmt), {"i": a.id})
        nested.rollback()


def test_reset_needs_the_security_permission(client, db, owner, factory):
    other = factory.platform_owner("second@platform.test")
    # Without platform:security:manage the listing and resets are refused. (Only the system
    # platform_owner role exists; the permission is taken from it inside this test's transaction.)
    from app.models import Role

    role = db.get(Role, other.membership.role_id)
    role.permissions = [p for p in role.permissions if p.code != "platform:security:manage"]
    db.flush()
    h = auth_headers(other)
    assert client.get("/api/v1/platform/security/mfa", headers=h).status_code == 403
    r = client.post(
        f"/api/v1/platform/security/mfa/{owner.membership.id}/reset",
        json={"reason": "Not allowed to do this"},
        headers=h,
    )
    assert r.status_code == 403


def test_break_glass_reset(db, owner):
    with pytest.raises(Exception, match="reason"):
        platform_mfa_service.break_glass_reset(db, email=owner.email, reason="short", operator="Ops")
    with pytest.raises(Exception, match="No platform administrator"):
        platform_mfa_service.break_glass_reset(db, email="nobody@x.test", reason="Lost everything here", operator="Ops")
    mid = platform_mfa_service.break_glass_reset(
        db, email=owner.email.upper(), reason="Lost phone and codes; verified", operator="A. Operator"
    )
    assert mid == owner.membership.id
    db.expire_all()
    assert db.get(PlatformMembership, mid).mfa_enabled_at is None
    a = _audits(db, "platform.mfa_reset", mid)
    assert len(a) == 1 and a[0].meta["by"] == "break_glass" and a[0].meta["operator"] == "A. Operator"
    assert a[0].actor_user_id is None
