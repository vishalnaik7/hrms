"""Public company registration."""

import re

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, CompanyProfile, PlatformMembership, Tenant, TenantDomain, TenantMembership, User
from tests.conftest import APEX_HOST

URL = "/api/v1/auth/register-company"
PASSWORD = "Str0ngPassw0rd"


def payload(subdomain="newco", email="founder@newco.example.com", **overrides):
    body = {
        "company": {
            "name": "NewCo Labs",
            "subdomain": subdomain,
            "business_email": "hello@newco.example.com",
            "country": "in",
            "timezone": "Asia/Kolkata",
        },
        "admin": {
            "full_name": "Nia Founder",
            "email": email,
            "password": PASSWORD,
            "confirm_password": PASSWORD,
        },
    }
    for path, value in overrides.items():
        section, key = path.split(".")
        body[section][key] = value
    return body


def register(client, body):
    return client.post(URL, json=body, headers=APEX_HOST)


def token_from(message) -> str:
    return re.search(r"token=([\w-]+)", message.text).group(1)


def test_successful_registration_creates_everything(client, db, outbox):
    r = register(client, payload())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["slug"] == "newco" and body["hostname"] == "newco.localhost"
    assert body["email_verification_required"] is True
    assert body["login_url"] == "http://newco.localhost:5173/login"

    tenant = db.scalar(select(Tenant).where(Tenant.slug == "newco"))
    assert (tenant.name, tenant.status, tenant.country, tenant.timezone) == (
        "NewCo Labs",
        "active",
        "IN",
        "Asia/Kolkata",
    )
    domain = db.scalar(select(TenantDomain).where(TenantDomain.tenant_id == tenant.id))
    assert (domain.hostname, domain.is_primary, domain.is_verified) == ("newco.localhost", True, True)
    assert db.scalar(select(CompanyProfile.business_email).where(CompanyProfile.tenant_id == tenant.id)) == (
        "hello@newco.example.com"
    )
    user = db.scalar(select(User).where(User.normalized_email == "founder@newco.example.com"))
    assert user.password_hash.startswith("$argon2id$") and PASSWORD not in user.password_hash
    assert user.email_verified_at is None
    membership = db.scalar(select(TenantMembership).where(TenantMembership.user_id == user.id))
    assert (membership.tenant_id, membership.role) == (tenant.id, "company_admin")
    assert db.scalar(select(AuditLog).where(AuditLog.action == "tenant.registered")).tenant_id == tenant.id
    assert [m.kind for m in outbox] == ["verify_email"]
    assert "http://newco.localhost:5173/verify-email?token=" in outbox[0].text


def test_admin_must_verify_email_before_signing_in(client, outbox):
    register(client, payload())
    newco = {"Host": "newco.localhost"}
    creds = {"email": "founder@newco.example.com", "password": PASSWORD}
    r = client.post("/api/v1/auth/login", json=creds, headers=newco)
    assert r.status_code == 403 and r.json()["error"]["code"] == "email_not_verified"

    assert (
        client.post("/api/v1/auth/verify-email", json={"token": token_from(outbox[0])}, headers=newco).status_code
        == 200
    )
    r = client.post("/api/v1/auth/login", json=creds, headers=newco)
    assert r.status_code == 200
    user = r.json()["user"]
    assert (user["scope"], user["role"]["code"], user["tenant"]["slug"]) == ("tenant", "company_admin", "newco")
    assert "org:settings:manage" in user["permissions"]
    assert not any(p.startswith("platform:") for p in user["permissions"])


def test_public_registration_cannot_create_platform_owner(client, db):
    body = payload()
    body["admin"]["role"] = "platform_owner"
    body["role"] = "platform_owner"
    assert register(client, body).status_code == 201
    user = db.scalar(select(User).where(User.normalized_email == "founder@newco.example.com"))
    assert db.scalar(select(PlatformMembership).where(PlatformMembership.user_id == user.id)) is None
    membership = db.scalar(select(TenantMembership).where(TenantMembership.user_id == user.id))
    assert membership.role == "company_admin" and membership.activated_at is not None


def test_duplicate_email_is_case_insensitive(client, acme):
    taken = acme.users[next(iter(acme.users))].email
    r = register(client, payload(email=taken.upper()))
    assert r.status_code == 409
    assert r.json()["error"]["details"][0]["field"] == "admin.email"


def test_duplicate_subdomain_is_case_insensitive(client):
    assert register(client, payload()).status_code == 201
    r = register(client, payload(subdomain="NewCo", email="other@example.com"))
    assert r.status_code == 409
    assert r.json()["error"]["details"][0]["field"] == "company.subdomain"


@pytest.mark.parametrize(
    "subdomain",
    ["ab", "-newco", "new--co", "new_co", "new.co", "https://newco", "www", "admin", "platform", "x" * 41, ""],
)
def test_invalid_or_reserved_subdomain(client, subdomain):
    r = register(client, payload(subdomain=subdomain))
    assert r.status_code == 422
    assert "company.subdomain" in {d["field"] for d in r.json()["error"]["details"]}


@pytest.mark.parametrize(
    "path,value,field",
    [
        ("admin.confirm_password", "Different1Pass", "admin"),
        ("admin.password", "weakpass", "admin.password"),
        ("admin.email", "not-an-email", "admin.email"),
        ("company.business_email", "nope", "company.business_email"),
        ("company.country", "IND", "company.country"),
        ("company.timezone", "Mars/Olympus", "company.timezone"),
        ("company.name", " ", "company.name"),
    ],
)
def test_field_validation(client, path, value, field):
    body = payload(**{path: value})
    if path == "admin.password":
        body["admin"]["confirm_password"] = value
    r = register(client, body)
    assert r.status_code == 422
    assert field in {d["field"] for d in r.json()["error"]["details"]}


def test_failure_mid_transaction_leaves_nothing_behind(client, db, monkeypatch):
    from app.services import registration_service

    def boom(*args, **kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(registration_service.audit_service, "record", boom)
    with pytest.raises(RuntimeError):
        register(client, payload())
    assert db.scalar(select(func.count()).select_from(Tenant).where(Tenant.slug == "newco")) == 0
    assert db.scalar(select(func.count()).select_from(User).where(User.normalized_email.like("founder@newco%"))) == 0


def test_registration_is_rate_limited_per_network(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "registration_rate_limit", 2)
    assert register(client, payload("firstco", "a@firstco.example.com")).status_code == 201
    assert register(client, payload("secondco", "b@secondco.example.com")).status_code == 201
    r = register(client, payload("thirdco", "c@thirdco.example.com"))
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
