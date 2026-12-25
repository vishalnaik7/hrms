"""Phase 19, batch 4: two-step verification (TOTP)."""

from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, MfaChallenge, RefreshToken, User, UserMfaRecoveryCode
from app.services import mfa_service
from tests.conftest import PASSWORD, auth_headers

LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/mfa/verify"


def _code(secret: str, offset: int = 0) -> str:
    return mfa_service.code_at(secret, mfa_service.current_step() + offset)


def _enrol(client, user) -> tuple[str, list[str], str]:
    """Turn MFA on for ``user`` through the API. Returns (secret, recovery codes, access token)."""
    h = auth_headers(user)
    setup = client.post("/api/v1/me/mfa/setup", headers=h)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/")
    assert setup.json()["qr_svg"].startswith("<svg")
    r = client.post("/api/v1/me/mfa/enable", headers=h, json={"code": _code(secret)})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"], r.json()["session"]["access_token"]


def _login(client, fx, user):
    return client.post(LOGIN, json={"email": user.email, "password": PASSWORD}, headers=fx.host)


def test_enrolment_stores_only_encrypted_secret_and_hashed_codes(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    h = auth_headers(user)
    secret = client.post("/api/v1/me/mfa/setup", headers=h).json()["secret"]
    # A wrong code does not turn it on.
    bad = client.post(
        "/api/v1/me/mfa/enable", headers=h, json={"code": "000000" if _code(secret) != "000000" else "111111"}
    )
    assert bad.status_code == 422
    r = client.post("/api/v1/me/mfa/enable", headers=h, json={"code": _code(secret)})
    assert r.status_code == 200, r.text
    codes = r.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10

    db.expire_all()
    row = db.get(User, user.id)
    assert row.mfa_enabled_at is not None and row.mfa_pending_secret_encrypted is None
    assert secret not in (row.mfa_secret_encrypted or "")
    stored = db.scalars(select(UserMfaRecoveryCode.code_hash).where(UserMfaRecoveryCode.user_id == user.id)).all()
    assert len(stored) == 10
    plain = {c.replace("-", "") for c in codes}
    assert not plain & set(stored) and all(len(h) == 64 for h in stored)
    # Turning it on ends every other session (only the fresh one issued with the response remains).
    live = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all()
    assert len(live) == 1
    status = client.get("/api/v1/me/mfa", headers=h).json()
    assert status["enabled"] and status["recovery_codes_remaining"] == 10
    # Already on: setup again is refused.
    assert client.post("/api/v1/me/mfa/setup", headers=h).status_code == 409
    assert db.scalar(select(AuditLog).where(AuditLog.action == "mfa.enabled", AuditLog.resource_id == str(user.id)))


def test_login_needs_second_factor_rejects_invalid_and_replayed_codes(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    secret, codes, _ = _enrol(client, user)
    client.cookies.clear()

    r = _login(client, acme, user)
    assert r.status_code == 200
    body = r.json()
    assert body["mfa_required"] is True and body["kind"] == "verify" and "access_token" not in body
    assert "set-cookie" not in r.headers  # no session before the second factor
    token = body["challenge_token"]

    assert client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": "12345x"}).status_code in (
        401,
        422,
    )
    wrong = "000000" if _code(secret, 1) != "000000" else "999999"
    assert client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": wrong}).status_code == 401
    ok = client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": _code(secret, 1)})
    assert ok.status_code == 200, ok.text
    assert ok.json()["access_token"] and "set-cookie" in ok.headers
    # The challenge is single use.
    assert (
        client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": _code(secret, 1)}).status_code
        == 401
    )

    # Replay: the same code (or an older one) is refused on a fresh challenge.
    token2 = _login(client, acme, user).json()["challenge_token"]
    for code in (_code(secret, 1), _code(secret, 0), _code(secret, -1)):
        assert client.post(VERIFY, headers=acme.host, json={"challenge_token": token2, "code": code}).status_code == 401

    # Recovery codes work once each.
    rec = client.post(VERIFY, headers=acme.host, json={"challenge_token": token2, "code": codes[0].upper()})
    assert rec.status_code == 200, rec.text
    token3 = _login(client, acme, user).json()["challenge_token"]
    assert client.post(VERIFY, headers=acme.host, json={"challenge_token": token3, "code": codes[0]}).status_code == 401
    assert client.get("/api/v1/me/mfa", headers=auth_headers(user)).json()["recovery_codes_remaining"] == 9
    assert db.scalar(select(AuditLog).where(AuditLog.action == "mfa.recovery_code_used"))
    assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.mfa_failed"))


def test_challenge_attempts_are_limited_and_bound_to_the_company(client, acme, globex, db):
    user = acme.users[RoleCode.EMPLOYEE]
    secret, _, _ = _enrol(client, user)
    token = _login(client, acme, user).json()["challenge_token"]
    # Another company's address cannot complete this company's challenge.
    assert (
        client.post(VERIFY, headers=globex.host, json={"challenge_token": token, "code": _code(secret, 1)}).status_code
        == 401
    )
    wrong = "000000" if _code(secret, 1) != "000000" else "999999"
    for _ in range(mfa_service.CHALLENGE_ATTEMPTS):
        client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": wrong})
    # Used up: even the right code is refused now.
    assert (
        client.post(VERIFY, headers=acme.host, json={"challenge_token": token, "code": _code(secret, 1)}).status_code
        == 401
    )
    c = db.scalar(select(MfaChallenge).where(MfaChallenge.user_id == user.id))
    assert c.consumed_at is not None and len(c.token_hash) == 64 and token not in c.token_hash
    # A guessed token is no use.
    assert (
        client.post(VERIFY, headers=acme.host, json={"challenge_token": "x" * 40, "code": "123456"}).status_code == 401
    )


def test_policy_forces_enrolment_at_sign_in_and_blocks_disabling(client, acme, db):
    admin = acme.users[RoleCode.COMPANY_ADMIN]
    employee = acme.users[RoleCode.EMPLOYEE]
    # Only security:manage may change the policy.
    assert (
        client.put(
            "/api/v1/company/security/mfa/policy", headers=auth_headers(employee), json={"policy": "all"}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/company/security/mfa", headers=auth_headers(employee)).status_code == 403

    r = client.put("/api/v1/company/security/mfa/policy", headers=auth_headers(admin), json={"policy": "privileged"})
    assert r.status_code == 200 and r.json()["policy"] == "privileged"
    # An ordinary employee is not covered by "privileged"; the administrator is.
    assert "access_token" in _login(client, acme, employee).json()
    pending = _login(client, acme, admin).json()
    assert pending["mfa_required"] and pending["kind"] == "setup"
    # A setup challenge cannot be used as a verify challenge.
    assert (
        client.post(
            VERIFY, headers=acme.host, json={"challenge_token": pending["challenge_token"], "code": "123456"}
        ).status_code
        == 401
    )
    setup = client.post(
        "/api/v1/auth/mfa/setup", headers=acme.host, json={"challenge_token": pending["challenge_token"]}
    )
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    done = client.post(
        "/api/v1/auth/mfa/setup/confirm",
        headers=acme.host,
        json={"challenge_token": pending["challenge_token"], "code": _code(secret)},
    )
    assert done.status_code == 200, done.text
    assert len(done.json()["recovery_codes"]) == 10 and done.json()["session"]["access_token"]

    # Required by policy: cannot be turned off.
    r = client.post(
        "/api/v1/me/mfa/disable", headers=auth_headers(admin), json={"password": PASSWORD, "code": _code(secret, 1)}
    )
    assert r.status_code == 409
    overview = client.get("/api/v1/company/security/mfa", headers=auth_headers(admin)).json()
    assert overview["enrolled"] == 1 and overview["policy"] == "privileged"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "mfa.policy_changed"))


def test_disable_and_regenerate_need_password_and_code(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    secret, codes, _ = _enrol(client, user)
    h = auth_headers(user)
    # Wrong password, wrong code.
    assert (
        client.post(
            "/api/v1/me/mfa/recovery-codes", headers=h, json={"password": "nope", "code": _code(secret, 1)}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/me/mfa/recovery-codes", headers=h, json={"password": PASSWORD, "code": "000000"}
        ).status_code
        == 422
    )
    r = client.post("/api/v1/me/mfa/recovery-codes", headers=h, json={"password": PASSWORD, "code": _code(secret, 1)})
    assert r.status_code == 200
    new_codes = r.json()["recovery_codes"]
    assert set(new_codes).isdisjoint(codes)
    # Old codes no longer work; a new one does (as the second factor for turning MFA off).
    assert (
        client.post("/api/v1/me/mfa/disable", headers=h, json={"password": PASSWORD, "code": codes[1]}).status_code
        == 422
    )
    r = client.post("/api/v1/me/mfa/disable", headers=h, json={"password": PASSWORD, "code": new_codes[0]})
    assert r.status_code == 200, r.text
    db.expire_all()
    row = db.get(User, user.id)
    assert row.mfa_enabled_at is None and row.mfa_secret_encrypted is None
    assert not db.scalars(select(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user.id)).all()
    assert "access_token" in _login(client, acme, user).json()


def test_admin_reset_rules(client, acme, globex, db):
    admin = acme.users[RoleCode.COMPANY_ADMIN]
    employee = acme.users[RoleCode.EMPLOYEE]
    _enrol(client, employee)
    url = f"/api/v1/company/security/mfa/users/{employee.id}/reset"
    # No permission, other company, no reason, own account.
    assert (
        client.post(url, headers=auth_headers(acme.users[RoleCode.MANAGER]), json={"reason": "Lost phone"}).status_code
        == 403
    )
    assert (
        client.post(
            url, headers=auth_headers(globex.users[RoleCode.COMPANY_ADMIN]), json={"reason": "Lost phone"}
        ).status_code
        == 404
    )
    assert client.post(url, headers=auth_headers(admin), json={"reason": "x"}).status_code == 422
    assert (
        client.post(
            f"/api/v1/company/security/mfa/users/{admin.id}/reset",
            headers=auth_headers(admin),
            json={"reason": "Lost phone"},
        ).status_code
        == 409
    )
    assert (
        client.post(url, headers=auth_headers(admin), json={"reason": "Lost phone, identity checked"}).status_code
        == 204
    )
    db.expire_all()
    assert db.get(User, employee.id).mfa_enabled_at is None
    assert not db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == employee.id, RefreshToken.revoked_at.is_(None))
    ).all()
    log = db.scalar(select(AuditLog).where(AuditLog.action == "mfa.admin_reset"))
    assert log and log.meta["reason"].startswith("Lost phone")
    assert "access_token" in _login(client, acme, employee).json()


def test_totp_matches_rfc6238_vector():
    # RFC 6238 appendix B, SHA-1, T = 59 s: 94287082 (8 digits) -> last 6 digits 287082.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890"
    assert mfa_service.code_at(secret, 59 // 30) == "287082"
