"""Platform-owner console: authentication, tenant management, statistics and auditing."""

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, PlatformMembership, RefreshToken, User
from app.scripts.create_platform_owner import create_platform_owner
from tests.conftest import PASSWORD, PLATFORM_HOST, auth_headers, platform_sign_in

XHR = {"X-Requested-With": "XMLHttpRequest"}


def platform_login(client, email, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}, headers=PLATFORM_HOST)


def test_owner_signs_in_on_the_platform_host(client, owner):
    # Phase 20: the password alone opens a two-step challenge and never issues tokens.
    first = platform_login(client, owner.email)
    assert first.status_code == 200
    body = first.json()
    assert body["mfa_required"] is True and body["kind"] == "verify"
    assert "access_token" not in body and "user" not in body
    r = platform_sign_in(client, owner)
    assert r.status_code == 200
    user = r.json()["user"]
    assert user["scope"] == "platform" and user["tenant"] is None and user["role"]["code"] == "platform_owner"
    assert set(user["permissions"]) == {
        "platform:tenants:read",
        "platform:tenants:manage",
        "platform:audit:read",
        "platform:plans:manage",
        "platform:subscriptions:manage",
        "platform:billing:read",
        "platform:operations:read",
        "platform:flags:manage",
        "platform:incidents:manage",
        "platform:security:manage",
    }


def test_owner_cannot_sign_in_on_a_tenant_host(client, acme, owner):
    r = client.post("/api/v1/auth/login", json={"email": owner.email, "password": PASSWORD}, headers=acme.host)
    assert r.status_code == 401


def test_company_users_cannot_sign_in_to_the_console(client, acme):
    for role in (RoleCode.COMPANY_ADMIN, RoleCode.EMPLOYEE):
        assert platform_login(client, acme.users[role].email).status_code == 401


@pytest.mark.parametrize("role", [RoleCode.COMPANY_ADMIN, RoleCode.HR_ADMIN, RoleCode.EMPLOYEE])
def test_tenant_users_cannot_call_platform_endpoints(client, acme, role):
    for host in (acme.host, PLATFORM_HOST):
        for path in ("/api/v1/platform/overview", "/api/v1/platform/tenants"):
            assert client.get(path, headers=auth_headers(acme.users[role], host=host)).status_code in (401, 404)


def test_overview_counts(client, acme, globex, owner):
    body = client.get("/api/v1/platform/overview", headers=auth_headers(owner)).json()
    assert body["tenants_total"] >= 2 and body["tenants_active"] >= 2
    assert body["users_total"] >= len(acme.users) + len(globex.users) + 1
    assert body["tenants_new_30d"] >= 2


def test_list_search_and_paginate_tenants(client, acme, globex, owner):
    h = auth_headers(owner)
    found = client.get("/api/v1/platform/tenants", params={"q": acme.org.slug}, headers=h).json()
    assert found["total"] == 1
    item = found["items"][0]
    assert item["slug"] == acme.org.slug and item["hostname"] == acme.host["Host"]
    assert item["user_count"] == len(acme.users) and item["status"] == "active"
    assert "employees" not in item and "annual_ctc" not in str(item)

    by_name = client.get("/api/v1/platform/tenants", params={"q": "GLOBEX"}, headers=h).json()
    assert globex.org.slug in {t["slug"] for t in by_name["items"]}
    page = client.get("/api/v1/platform/tenants", params={"page_size": 1}, headers=h).json()
    assert len(page["items"]) == 1 and page["pages"] == page["total"]


def test_tenant_detail_shows_configuration_not_people(client, acme, owner):
    body = client.get(f"/api/v1/platform/tenants/{acme.org.id}", headers=auth_headers(owner)).json()
    assert body["default_currency"] == "INR" and body["domains"][0]["hostname"] == acme.host["Host"]
    assert body["active_user_count"] == len(acme.users)
    text = str(body)
    for person in ("Esha", "Maya", "@example.com"):
        assert person not in text


def test_unknown_tenant_is_404(client, owner):
    assert (
        client.get("/api/v1/platform/tenants/00000000-0000-0000-0000-000000000000", headers=auth_headers(owner))
    ).status_code == 404


class TestDeactivation:
    def test_deactivate_blocks_users_and_is_audited(self, client, db, acme, owner):
        employee = acme.users[RoleCode.EMPLOYEE]
        client.post("/api/v1/auth/login", json={"email": employee.email, "password": PASSWORD}, headers=acme.host)
        tenant_headers = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])

        r = client.patch(
            f"/api/v1/platform/tenants/{acme.org.id}/status",
            json={"status": "inactive", "reason": "Requested by customer"},
            headers=auth_headers(owner),
        )
        assert r.status_code == 200 and r.json()["status"] == "inactive"

        # Existing access tokens and refresh cookies stop working; new logins are refused.
        assert client.get("/api/v1/employees", headers=tenant_headers).status_code == 403
        assert client.post("/api/v1/auth/refresh", headers={**XHR, **acme.host}).status_code == 403
        login = client.post(
            "/api/v1/auth/login", json={"email": employee.email, "password": PASSWORD}, headers=acme.host
        )
        assert login.status_code == 403
        assert all(t.revoked_at for t in db.scalars(select(RefreshToken).where(RefreshToken.tenant_id == acme.org.id)))

        log = db.scalar(select(AuditLog).where(AuditLog.action == "platform.tenant_deactivated"))
        assert log.tenant_id is None and log.actor_user_id == owner.id and log.resource_id == str(acme.org.id)
        assert log.meta["reason"] == "Requested by customer"
        events = client.get("/api/v1/platform/audit-logs", headers=auth_headers(owner)).json()
        assert "platform.tenant_deactivated" in {e["action"] for e in events["items"]}

    def test_reactivation_restores_access_and_keeps_data(self, client, acme, owner):
        h = auth_headers(owner)
        url = f"/api/v1/platform/tenants/{acme.org.id}/status"
        client.patch(url, json={"status": "inactive", "reason": "Test pause"}, headers=h)
        assert (
            client.patch(url, json={"status": "active", "reason": "Test resume"}, headers=h).json()["status"]
            == "active"
        )
        admin = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
        assert client.get("/api/v1/employees", headers=admin).json()["total"] == len(acme.employees) + 5

    def test_invalid_status(self, client, acme, owner):
        r = client.patch(
            f"/api/v1/platform/tenants/{acme.org.id}/status", json={"status": "deleted"}, headers=auth_headers(owner)
        )
        assert r.status_code == 422

    def test_tenant_audit_logs_do_not_show_platform_events(self, client, acme, owner):
        h = auth_headers(owner)
        url = f"/api/v1/platform/tenants/{acme.org.id}/status"
        client.patch(url, json={"status": "inactive", "reason": "Test pause"}, headers=h)
        client.patch(url, json={"status": "active", "reason": "Test resume"}, headers=h)
        logs = client.get("/api/v1/audit-logs", headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN])).json()
        assert not any(i["action"].startswith("platform.") for i in logs["items"])


def test_inactive_platform_membership_is_locked_out(client, db, owner):
    h = auth_headers(owner)
    owner.membership.status = "inactive"
    db.flush()
    assert client.get("/api/v1/platform/overview", headers=h).status_code == 401
    assert platform_login(client, owner.email).status_code == 401


def test_bootstrap_command_is_idempotent_and_reuses_existing_users(db, acme):
    user, created = create_platform_owner(db, email="Boss@Platform.test", full_name="Boss", password="Str0ngPassw0rd")
    assert created and user.normalized_email == "boss@platform.test" and user.email_verified_at
    again, created_again = create_platform_owner(db, email="boss@platform.test", full_name="Boss", password=None)
    assert again.id == user.id and not created_again
    membership = db.scalar(select(PlatformMembership).where(PlatformMembership.user_id == user.id))
    assert membership.role == "platform_owner"

    company_user = acme.users[RoleCode.EMPLOYEE]
    promoted, _ = create_platform_owner(db, email=company_user.email, full_name="x", password=None)
    assert promoted.id == company_user.id
    assert db.get(User, company_user.id).password_hash == company_user.password_hash
