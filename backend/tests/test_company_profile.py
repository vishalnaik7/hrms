"""Company profile: who can read and change it, validation, mirroring onto the tenant, auditing."""

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog
from tests.conftest import auth_headers

R = RoleCode


def test_defaults_are_readable_by_every_role(client, acme):
    for user in acme.users.values():
        r = client.get("/api/v1/company/profile", headers=auth_headers(user))
        assert r.status_code == 200
    body = r.json()
    assert body["timezone"] == "Asia/Kolkata"
    assert body["default_currency"] == "INR"
    assert body["fiscal_year_start_month"] == 4
    assert body["work_week"] == [1, 2, 3, 4, 5]


def test_me_includes_company_identity(client, acme):
    tenant = client.get("/api/v1/auth/me", headers=auth_headers(acme.users[R.EMPLOYEE])).json()["tenant"]
    assert tenant["timezone"] == "Asia/Kolkata" and tenant["default_currency"] == "INR"
    assert tenant["slug"] == acme.org.slug and tenant["hostname"] == acme.host["Host"]


def test_company_admin_updates_profile_with_audit(client, db, acme):
    r = client.patch(
        "/api/v1/company/profile",
        json={"timezone": "Asia/Dubai", "default_currency": "AED", "country": "AE", "work_week": [7, 1, 2, 3, 4]},
        headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["timezone"] == "Asia/Dubai"
    assert body["work_week"] == [1, 2, 3, 4, 7]
    log = db.scalar(select(AuditLog).where(AuditLog.action == "company.updated"))
    assert log.meta["timezone"] == {"from": "Asia/Kolkata", "to": "Asia/Dubai"}
    assert set(log.meta) == {"timezone", "default_currency", "country", "work_week"}
    # Mirrored onto the tenant row used by platform listings.
    db.refresh(acme.org)
    assert (acme.org.timezone, acme.org.country) == ("Asia/Dubai", "AE")


def test_unchanged_values_are_not_audited(client, db, acme):
    r = client.patch(
        "/api/v1/company/profile", json={"timezone": "Asia/Kolkata"}, headers=auth_headers(acme.users[R.COMPANY_ADMIN])
    )
    assert r.status_code == 200
    assert db.scalar(select(AuditLog).where(AuditLog.action == "company.updated")) is None


@pytest.mark.parametrize("role", [R.HR_ADMIN, R.HR_EXECUTIVE, R.PAYROLL_ADMIN, R.MANAGER, R.FINANCE, R.EMPLOYEE])
def test_only_company_admin_can_change_profile(client, acme, role):
    r = client.patch("/api/v1/company/profile", json={"display_name": "Hijack"}, headers=auth_headers(acme.users[role]))
    assert r.status_code == 403


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"timezone": "Mars/Olympus"}, "timezone"),
        ({"default_currency": "rupees"}, "default_currency"),
        ({"country": "IND"}, "country"),
        ({"business_email": "not-an-email"}, "business_email"),
        ({"fiscal_year_start_month": 13}, "fiscal_year_start_month"),
        ({"work_week": [0, 1]}, "work_week"),
        ({"work_week": [1, 1]}, "work_week"),
        ({"work_week": []}, "work_week"),
        ({"display_name": ""}, "display_name"),
    ],
)
def test_validation(client, acme, payload, field):
    r = client.patch("/api/v1/company/profile", json=payload, headers=auth_headers(acme.users[R.COMPANY_ADMIN]))
    assert r.status_code == 422
    assert field in {d["field"] for d in r.json()["error"]["details"]}


def test_required_settings_cannot_be_nulled(client, acme):
    r = client.patch(
        "/api/v1/company/profile", json={"timezone": None}, headers=auth_headers(acme.users[R.COMPANY_ADMIN])
    )
    assert r.status_code == 422


def test_legal_name_can_be_cleared(client, acme):
    h = auth_headers(acme.users[R.COMPANY_ADMIN])
    client.patch("/api/v1/company/profile", json={"legal_name": "Acme Pvt Ltd"}, headers=h)
    r = client.patch("/api/v1/company/profile", json={"legal_name": None}, headers=h)
    assert r.status_code == 200 and r.json()["legal_name"] is None


def test_display_name_rename_updates_tenant_name(client, db, acme):
    h = auth_headers(acme.users[R.COMPANY_ADMIN])
    assert client.patch("/api/v1/company/profile", json={"display_name": "Acme Global"}, headers=h).status_code == 200
    db.refresh(acme.org)
    assert acme.org.name == "Acme Global"


def test_subdomain_cannot_be_changed(client, acme):
    h = auth_headers(acme.users[R.COMPANY_ADMIN])
    r = client.patch("/api/v1/company/profile", json={"slug": "hijack"}, headers=h)
    assert r.status_code == 200 and r.json()["slug"] == acme.org.slug


def test_settings_are_tenant_scoped(client, acme, globex):
    client.patch(
        "/api/v1/company/profile",
        json={"timezone": "Europe/London"},
        headers=auth_headers(globex.users[R.COMPANY_ADMIN]),
    )
    acme_tz = client.get("/api/v1/company/profile", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json()[
        "timezone"
    ]
    assert acme_tz == "Asia/Kolkata"
