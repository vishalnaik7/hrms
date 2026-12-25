"""Billing access control and tenant isolation."""

from urllib.parse import parse_qs, urlparse

import pytest

from app.core.permissions import RoleCode
from tests.conftest import PLATFORM_HOST, auth_headers

SUB = "/api/v1/company/subscription"


def test_company_admin_sees_only_its_own_subscription(client, db, acme, globex):
    acme_sub = client.get(SUB, headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN])).json()
    globex_sub = client.get(SUB, headers=auth_headers(globex.users[RoleCode.COMPANY_ADMIN])).json()
    assert acme_sub["tenant_id"] == str(acme.org.id) and globex_sub["tenant_id"] == str(globex.org.id)
    # An Acme token on Globex's host is rejected outright.
    assert (
        client.get(SUB, headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN], host=globex.host)).status_code == 401
    )


@pytest.mark.parametrize("role", [RoleCode.EMPLOYEE, RoleCode.HR_ADMIN, RoleCode.MANAGER, RoleCode.PAYROLL_ADMIN])
def test_non_billing_roles_cannot_see_or_change_billing(client, acme, role):
    h = auth_headers(acme.users[role])
    assert client.get(SUB, headers=h).status_code == 403
    assert client.get(f"{SUB}/invoices", headers=h).status_code == 403
    assert client.post(f"{SUB}/change-plan", json={"plan_code": "growth"}, headers=h).status_code == 403
    assert client.post(f"{SUB}/cancel", json={}, headers=h).status_code == 403


def test_finance_can_read_billing_but_not_change_it(client, acme):
    h = auth_headers(acme.users[RoleCode.FINANCE])
    assert client.get(SUB, headers=h).status_code == 200
    assert client.get(f"{SUB}/invoices", headers=h).status_code == 200
    assert client.post(f"{SUB}/checkout", json={"plan_code": "growth"}, headers=h).status_code == 403


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/v1/platform/subscriptions"),
        ("get", "/api/v1/platform/billing/overview"),
        ("post", "/api/v1/platform/plans"),
        ("get", "/api/v1/platform/features"),
    ],
)
def test_company_admin_cannot_use_platform_billing(client, acme, method, path):
    admin = acme.users[RoleCode.COMPANY_ADMIN]
    for host in (acme.host, PLATFORM_HOST):
        r = getattr(client, method)(
            path, headers=auth_headers(admin, host=host), **({"json": {}} if method == "post" else {})
        )
        assert r.status_code in (401, 404), (path, host)


def test_simulated_checkout_cannot_settle_another_companys_payment(client, factory, globex):
    fx = factory.org("victim", plan="foundation", trial=True)
    victim_admin = factory.user(fx, RoleCode.COMPANY_ADMIN)
    url = client.post(f"{SUB}/checkout", json={"plan_code": "foundation"}, headers=auth_headers(victim_admin)).json()[
        "checkout_url"
    ]
    ref = parse_qs(urlparse(url).query)["ref"][0]
    attacker = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    assert (
        client.post(f"{SUB}/simulated-checkout/{ref}", json={"outcome": "succeeded"}, headers=attacker).status_code
        == 404
    )


def test_simulator_is_disabled_without_the_mock_provider(client, factory, monkeypatch):
    from app.core.config import get_settings

    fx = factory.org("nomock", plan="foundation", trial=True)
    admin = auth_headers(factory.user(fx, RoleCode.COMPANY_ADMIN))
    monkeypatch.setattr(get_settings(), "billing_provider", "")
    r = client.post(f"{SUB}/checkout", json={"plan_code": "foundation"}, headers=admin)
    assert r.status_code == 409 and r.json()["error"]["code"] == "payments_unavailable"
    assert (
        client.post(f"{SUB}/simulated-checkout/pay_x", json={"outcome": "succeeded"}, headers=admin).status_code == 404
    )


def test_deactivated_tenant_is_blocked_from_billing_too(client, db, acme):
    from sqlalchemy import update

    from app.models import Tenant

    db.execute(update(Tenant).where(Tenant.id == acme.org.id).values(status="inactive"))
    r = client.get(SUB, headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_inactive"
