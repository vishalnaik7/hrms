"""Tenant resolution from the request host, and tenant status enforcement."""

import pytest
from sqlalchemy import update

from app.core.permissions import RoleCode
from app.models import Tenant, TenantDomain
from tests.conftest import APEX_HOST, PASSWORD, PLATFORM_HOST, auth_headers, tenant_host

LOGIN = "/api/v1/auth/login"


def login(client, host, email, password=PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password}, headers=host)


def test_host_endpoint_identifies_tenant_without_auth(client, acme):
    body = client.get("/api/v1/auth/host", headers=tenant_host(acme)).json()
    assert body == {
        "kind": "tenant_subdomain",
        "hostname": acme.host["Host"],
        "tenant_name": acme.org.name,
        "tenant_status": "active",
        # Phase 9: the company's own logo for the sign-in page (none uploaded here).
        "tenant_logo_url": None,
        # Phase 7: other sign-in methods the company offers (none configured here).
        "sso": False,
        "sso_name": None,
        "otp": False,
    }
    assert client.get("/api/v1/auth/host", headers=PLATFORM_HOST).json()["kind"] == "platform"
    assert client.get("/api/v1/auth/host", headers=APEX_HOST).json()["kind"] == "apex"


def test_host_header_port_and_case_are_normalised(client, acme):
    host = acme.host["Host"].upper() + ":5173"
    assert client.get("/api/v1/auth/host", headers={"Host": host}).json()["tenant_name"] == acme.org.name


@pytest.mark.parametrize(
    "host",
    [
        "nobody-registered-this.localhost",  # well-formed but unregistered subdomain
        "www.localhost",  # reserved name
        "a.b.localhost",  # nested subdomain
        "evil.example.com",  # foreign domain (custom domains disabled)
        "127.0.0.1",
        "bad_host.localhost",
    ],
)
def test_unknown_or_malformed_hosts_are_rejected(client, acme, host):
    r = client.get("/api/v1/auth/host", headers={"Host": host})
    assert r.status_code == 404 and r.json()["error"]["code"] == "unknown_tenant"
    assert login(client, {"Host": host}, acme.users[RoleCode.EMPLOYEE].email).status_code == 404


def test_unverified_domain_does_not_resolve(client, db, acme):
    db.add(TenantDomain(tenant_id=acme.org.id, hostname="pending-acme.localhost", is_verified=False))
    db.flush()
    assert client.get("/api/v1/auth/host", headers={"Host": "pending-acme.localhost"}).status_code == 404


def test_login_is_bound_to_the_host_tenant(client, acme, globex):
    acme_user = acme.users[RoleCode.EMPLOYEE]
    assert login(client, acme.host, acme_user.email).status_code == 200
    # Correct password, wrong company: the same generic failure as a bad password.
    wrong = login(client, globex.host, acme_user.email)
    assert wrong.status_code == 401 and wrong.json()["error"]["message"] == "Invalid email or password"


def test_login_on_apex_is_refused(client, acme):
    r = login(client, APEX_HOST, acme.users[RoleCode.EMPLOYEE].email)
    assert r.status_code == 404 and r.json()["error"]["code"] == "unknown_tenant"


def test_tenant_api_is_not_served_on_apex_or_platform_hosts(client, acme):
    user = acme.users[RoleCode.COMPANY_ADMIN]
    for host in (APEX_HOST, PLATFORM_HOST):
        r = client.get("/api/v1/employees", headers=auth_headers(user, host=host))
        assert r.status_code in (401, 404), host


def test_session_cookie_is_bound_to_the_tenant(client, acme, globex):
    login(client, acme.host, acme.users[RoleCode.EMPLOYEE].email)
    xhr = {"X-Requested-With": "XMLHttpRequest"}
    # The same refresh cookie presented on another tenant's host does not start a session there.
    assert client.post("/api/v1/auth/refresh", headers={**xhr, **globex.host}).status_code == 401


class TestInactiveTenant:
    def _deactivate(self, db, fx):
        db.execute(update(Tenant).where(Tenant.id == fx.org.id).values(status="inactive"))
        db.flush()

    def test_existing_tokens_stop_working(self, client, db, acme):
        h = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
        assert client.get("/api/v1/employees", headers=h).status_code == 200
        self._deactivate(db, acme)
        r = client.get("/api/v1/employees", headers=h)
        assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_inactive"
        assert client.get("/api/v1/auth/me", headers=h).status_code == 403

    def test_login_is_blocked(self, client, db, acme):
        self._deactivate(db, acme)
        r = login(client, acme.host, acme.users[RoleCode.EMPLOYEE].email)
        assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_inactive"
        assert client.get("/api/v1/auth/host", headers=acme.host).json()["tenant_status"] == "inactive"

    def test_other_tenants_are_unaffected(self, client, db, acme, globex):
        self._deactivate(db, acme)
        assert (
            client.get("/api/v1/employees", headers=auth_headers(globex.users[RoleCode.COMPANY_ADMIN])).status_code
            == 200
        )
