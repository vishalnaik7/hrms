"""Password reset, e-mail verification and password hashing."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.permissions import RoleCode
from app.core.security import hash_password, hash_token, verify_password
from app.models import AuditLog, EmailVerificationToken, PasswordResetToken, RefreshToken
from tests.conftest import PASSWORD, auth_headers

NEW_PASSWORD = "Brand-new-Passw0rd"
GENERIC = "If an account exists for that address, we have sent a link to reset the password."


def token_from(message) -> str:
    return re.search(r"token=([\w-]+)", message.text).group(1)


def forgot(client, fx, email):
    return client.post("/api/v1/auth/forgot-password", json={"email": email}, headers=fx.host)


def reset(client, fx, token, password=NEW_PASSWORD):
    return client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": password}, headers=fx.host)


def login(client, fx, email, password):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}, headers=fx.host)


def test_passwords_are_hashed_with_argon2id():
    h = hash_password(PASSWORD)
    assert h.startswith("$argon2id$") and PASSWORD not in h
    assert verify_password(PASSWORD, h) and not verify_password("wrong", h)
    assert not verify_password(PASSWORD, None)


class TestPasswordReset:
    def test_known_and_unknown_addresses_get_the_same_response(self, client, acme, outbox):
        known = forgot(client, acme, acme.users[RoleCode.EMPLOYEE].email.upper())
        unknown = forgot(client, acme, "ghost@example.com")
        assert known.status_code == unknown.status_code == 202
        assert known.json() == unknown.json() == {"message": GENERIC}
        assert len(outbox) == 1 and outbox[0].kind == "reset_password"
        assert f"http://{acme.host['Host']}:5173/reset-password?token=" in outbox[0].text

    def test_reset_changes_password_revokes_sessions_and_is_single_use(self, client, db, acme, outbox):
        user = acme.users[RoleCode.EMPLOYEE]
        login(client, acme, user.email, PASSWORD)
        forgot(client, acme, user.email)
        token = token_from(outbox[0])

        r = reset(client, acme, token)
        assert r.status_code == 200
        assert all(t.revoked_at for t in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)))
        assert login(client, acme, user.email, PASSWORD).status_code == 401
        assert login(client, acme, user.email, NEW_PASSWORD).status_code == 200
        assert outbox[-1].kind == "password_changed"
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.password_reset"))

        again = reset(client, acme, token, "Yet-another-Passw0rd")
        assert again.status_code == 422 and again.json()["error"]["details"][0]["field"] == "token"

    def test_expired_token_is_rejected(self, client, db, acme, outbox):
        forgot(client, acme, acme.users[RoleCode.EMPLOYEE].email)
        token = token_from(outbox[0])
        db.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.token_hash == hash_token(token))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        assert reset(client, acme, token).status_code == 422

    def test_only_the_newest_link_works(self, client, acme, outbox):
        email = acme.users[RoleCode.EMPLOYEE].email
        forgot(client, acme, email)
        forgot(client, acme, email)
        first, second = token_from(outbox[0]), token_from(outbox[1])
        assert reset(client, acme, first).status_code == 422
        assert reset(client, acme, second).status_code == 200

    def test_raw_token_is_never_stored(self, client, db, acme, outbox):
        forgot(client, acme, acme.users[RoleCode.EMPLOYEE].email)
        token = token_from(outbox[0])
        stored = db.scalar(select(PasswordResetToken.token_hash))
        assert stored == hash_token(token) and stored != token

    def test_reset_requires_membership_in_the_host_company(self, client, acme, globex, outbox):
        r = forgot(client, globex, acme.users[RoleCode.EMPLOYEE].email)
        assert r.status_code == 202 and outbox == []

    def test_weak_new_password_is_rejected(self, client, acme, outbox):
        forgot(client, acme, acme.users[RoleCode.EMPLOYEE].email)
        assert reset(client, acme, token_from(outbox[0]), "short").status_code == 422

    def test_per_address_limit_is_silent(self, client, acme, outbox, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "forgot_password_rate_limit", 2)
        email = acme.users[RoleCode.EMPLOYEE].email
        for _ in range(4):
            assert forgot(client, acme, email).status_code == 202
        assert len(outbox) == 2


class TestEmailVerification:
    def _unverified(self, db, user):
        user.email_verified_at = None
        db.flush()

    def test_unverified_user_cannot_sign_in_but_learns_why(self, client, db, acme):
        user = acme.users[RoleCode.EMPLOYEE]
        self._unverified(db, user)
        r = login(client, acme, user.email, PASSWORD)
        assert r.status_code == 403 and r.json()["error"]["code"] == "email_not_verified"
        # A wrong password still gets the generic error, so verification status is not exposed.
        assert login(client, acme, user.email, "wrong").status_code == 401

    def test_resend_then_verify(self, client, db, acme, outbox):
        user = acme.users[RoleCode.EMPLOYEE]
        self._unverified(db, user)
        r = client.post("/api/v1/auth/resend-verification", json={"email": user.email}, headers=acme.host)
        assert r.status_code == 202 and [m.kind for m in outbox] == ["verify_email"]
        token = token_from(outbox[0])
        assert client.post("/api/v1/auth/verify-email", json={"token": token}, headers=acme.host).status_code == 200
        assert login(client, acme, user.email, PASSWORD).status_code == 200
        # Single use.
        assert client.post("/api/v1/auth/verify-email", json={"token": token}, headers=acme.host).status_code == 422

    def test_resend_is_generic_for_verified_and_unknown_addresses(self, client, acme, outbox):
        for email in (acme.users[RoleCode.EMPLOYEE].email, "ghost@example.com"):
            r = client.post("/api/v1/auth/resend-verification", json={"email": email}, headers=acme.host)
            assert r.status_code == 202
        assert outbox == []

    def test_expired_verification_token(self, client, db, acme, outbox):
        user = acme.users[RoleCode.EMPLOYEE]
        self._unverified(db, user)
        client.post("/api/v1/auth/resend-verification", json={"email": user.email}, headers=acme.host)
        token = token_from(outbox[0])
        db.execute(update(EmailVerificationToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        assert client.post("/api/v1/auth/verify-email", json={"token": token}, headers=acme.host).status_code == 422

    def test_garbage_token(self, client, acme):
        r = client.post("/api/v1/auth/verify-email", json={"token": "x" * 43}, headers=acme.host)
        assert r.status_code == 422


def test_disabled_user_cannot_use_protected_endpoints(client, db, acme):
    user = acme.users[RoleCode.COMPANY_ADMIN]
    h = auth_headers(user)
    user.status = "disabled"
    db.flush()
    for path in ("/api/v1/auth/me", "/api/v1/company/profile", "/api/v1/employees"):
        assert client.get(path, headers=h).status_code == 401, path


def test_change_password_sends_notification(client, acme, outbox):
    user = acme.users[RoleCode.EMPLOYEE]
    r = client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(user),
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert r.status_code == 204 and [m.kind for m in outbox] == ["password_changed"]
