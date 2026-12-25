from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.models import AuditLog, RefreshToken
from tests.conftest import PASSWORD, auth_headers

LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
XHR = {"X-Requested-With": "XMLHttpRequest"}


def login(client, fx, email, password=PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password}, headers=fx.host)


def test_login_returns_token_profile_and_httponly_cookie(client, acme):
    user = acme.users[RoleCode.HR_ADMIN]
    r = login(client, acme, user.email.upper())  # e-mail is case-insensitive
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"]["code"] == "hr_admin"
    assert "employees:read:compensation" in body["user"]["permissions"]
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/api/v1/auth" in cookie


def test_wrong_password_and_unknown_email_look_identical(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    wrong = login(client, acme, user.email, "nope")
    unknown = login(client, acme, "ghost@example.com", "nope")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.login_failed", AuditLog.actor_user_id == user.id))


def test_inactive_user_cannot_log_in_or_use_existing_token(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    headers = auth_headers(user)
    user.status = "disabled"
    db.flush()
    assert login(client, acme, user.email).status_code == 401
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_successful_logins_do_not_count_towards_the_limit(client, acme):
    email = acme.users[RoleCode.EMPLOYEE].email
    for _ in range(get_settings().login_rate_limit + 2):
        assert login(client, acme, email).status_code == 200


def test_login_is_rate_limited(client, acme):
    email = acme.users[RoleCode.EMPLOYEE].email
    limit = get_settings().login_rate_limit
    for _ in range(limit):
        assert login(client, acme, email, "wrong").status_code == 401
    r = login(client, acme, email, PASSWORD)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0


def test_invalid_expired_and_wrong_type_tokens_are_rejected(client, acme):
    user = acme.users[RoleCode.EMPLOYEE]
    settings = get_settings()
    expired = jwt.encode(
        {
            "sub": str(user.id),
            "mid": str(user.membership.id),
            "tid": str(acme.org.id),
            "scp": "tenant",
            "typ": "access",
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        settings.jwt_secret,
    )
    wrong_type = jwt.encode(
        {
            "sub": str(user.id),
            "mid": str(user.membership.id),
            "tid": str(acme.org.id),
            "scp": "tenant",
            "typ": "refresh",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        settings.jwt_secret,
    )
    forged = jwt.encode(
        {
            "sub": str(user.id),
            "mid": str(user.membership.id),
            "tid": str(acme.org.id),
            "scp": "tenant",
            "typ": "access",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "not-the-secret-not-the-secret-not-the-secret",
    )
    for token in (expired, wrong_type, forged, "garbage"):
        r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}", **acme.host})
        assert r.status_code == 401, token
    assert client.get("/api/v1/auth/me", headers=acme.host).status_code == 401


def test_refresh_rotates_and_reuse_revokes_the_session_family(client, acme, db):
    user = acme.users[RoleCode.EMPLOYEE]
    first = login(client, acme, user.email).cookies.get("hrms_refresh")

    r = client.post(REFRESH, headers={**XHR, **acme.host})
    assert r.status_code == 200 and r.json()["access_token"]
    second = client.cookies.get("hrms_refresh")
    assert second and second != first

    # Replaying the rotated token is treated as theft: the whole family is revoked. (The jar is
    # cleared first: otherwise it holds two hrms_refresh cookies and the valid one may be sent.)
    client.cookies.clear()
    client.cookies.set("hrms_refresh", first, path="/api/v1/auth")
    assert client.post(REFRESH, headers={**XHR, **acme.host}).status_code == 401
    client.cookies.clear()
    client.cookies.set("hrms_refresh", second, path="/api/v1/auth")
    assert client.post(REFRESH, headers={**XHR, **acme.host}).status_code == 401
    assert all(t.revoked_at for t in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)))


def test_refresh_requires_csrf_header(client, acme):
    login(client, acme, acme.users[RoleCode.EMPLOYEE].email)
    assert client.post(REFRESH, headers=acme.host).status_code == 401


def test_logout_revokes_refresh_token(client, acme):
    login(client, acme, acme.users[RoleCode.EMPLOYEE].email)
    token = client.cookies.get("hrms_refresh")
    assert client.post("/api/v1/auth/logout", headers={**XHR, **acme.host}).status_code == 204
    client.cookies.set("hrms_refresh", token, path="/api/v1/auth")
    assert client.post(REFRESH, headers={**XHR, **acme.host}).status_code == 401


def test_change_password(client, acme):
    user = acme.users[RoleCode.EMPLOYEE]
    login(client, acme, user.email)
    headers = auth_headers(user)
    weak = client.post(
        "/api/v1/auth/change-password", headers=headers, json={"current_password": PASSWORD, "new_password": "short"}
    )
    assert weak.status_code == 422
    wrong = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "wrong", "new_password": "An0ther-Strong-pw"},
    )
    assert wrong.status_code == 422
    ok = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": PASSWORD, "new_password": "An0ther-Strong-pw"},
    )
    assert ok.status_code == 204
    assert login(client, acme, user.email).status_code == 401
    assert login(client, acme, user.email, "An0ther-Strong-pw").status_code == 200


def test_me_includes_linked_employee(client, acme):
    r = client.get("/api/v1/auth/me", headers=auth_headers(acme.users[RoleCode.EMPLOYEE]))
    assert r.status_code == 200
    body = r.json()
    assert body["employee"]["full_name"] == "Esha Employee"
    assert body["permissions"] == sorted(
        [
            "employees:read:self",
            "employees:update:self",
            "org:read",
            "documents:upload:self",
            "attendance:punch",
            "leave:request",
            "overtime:request",
            "payslips:read:self",
            "expenses:submit",
            "profile:correction:request",
            "polls:vote",
            "recognition:create",
            # Strength plan self-service (Phase 7).
            "travel:request",
            "assets:read:self",
            "timeline:read:self",
            "surveys:respond",
            # Phase 10: the assistant (limited to the user's own permissions).
            "ai:assistant:use",
            # Phase 2 (statutory payroll): own tax declaration and investment proofs.
            "tax:declare:self",
            # Phase 3: apply for own loans and salary advances.
            "loans:request:self",
            "advances:request:self",
            # Phase 18 self-service.
            "timesheets:submit",
            "feedback:give",
            "one_on_ones:use",
            "grievances:submit",
        ]
    )
