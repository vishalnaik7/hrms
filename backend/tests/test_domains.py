"""Custom domains (Phase 9): claim → DNS TXT verification → routing; uniqueness across companies,
daily re-checks that stop routing, expiry of unverified claims, and the TLS ask hook. DNS answers
are stubbed (no real domain was available); routing is checked through the real host resolver."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.models import AuditLog, TenantDomain
from app.services import domain_service
from tests.conftest import auth_headers

HOST = "hr.acme-corp.com"


@pytest.fixture
def dns(monkeypatch):
    records: dict[str, list[str] | Exception] = {}

    def lookup(name):
        value = records.get(name, [])
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(domain_service, "lookup_txt", lookup)
    monkeypatch.setattr(get_settings(), "allow_custom_domains", True)
    return records


def admin(fx):
    return auth_headers(fx.users[R.COMPANY_ADMIN])


def claim(client, fx, host=HOST):
    return client.post("/api/v1/company/domains", json={"hostname": host}, headers=admin(fx))


def allow_recheck(db, domain_id):
    d = db.get(TenantDomain, domain_id)
    d.last_checked_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()


def test_disabled_installation(client, acme):
    r = claim(client, acme)
    assert r.status_code == 409 and r.json()["error"]["code"] == "custom_domains_unavailable"
    assert client.get("/api/v1/company/domains", headers=admin(acme)).json()["available"] is False


@pytest.mark.parametrize(
    "host",
    ["globex.localhost", "admin.localhost", "localhost", "10.0.0.1", "nodot", "hr.corp.internal", "a..b.com", "x.test"],
)
def test_platform_internal_and_malformed_hosts_refused(client, acme, dns, host):
    assert claim(client, acme, host).status_code == 422


def test_claim_verify_and_route(client, db, acme, dns):
    r = claim(client, acme, "HR.Acme-Corp.com.")
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["hostname"] == HOST and d["status"] == "pending" and d["routing"] is False
    assert d["txt_name"] == f"_chcrm-challenge.{HOST}" and d["txt_value"].startswith("chcrm-domain-verification=")
    # Not routed while pending.
    assert client.get("/api/v1/auth/login-methods", headers={"Host": HOST}).status_code == 404
    url = f"/api/v1/company/domains/{d['id']}/verify"
    r = client.post(url, headers=admin(acme))
    assert r.json()["status"] == "pending" and r.json()["last_check_result"] == "txt_not_found"
    assert client.post(url, headers=admin(acme)).status_code == 429  # manual checks are rate limited
    allow_recheck(db, d["id"])
    dns[d["txt_name"]] = ["chcrm-domain-verification=someone-elses-token"]
    assert client.post(url, headers=admin(acme)).json()["last_check_result"] == "txt_mismatch"
    allow_recheck(db, d["id"])
    dns[d["txt_name"]] = ["v=spf1 -all", d["txt_value"]]
    r = client.post(url, headers=admin(acme))
    assert r.json()["status"] == "verified" and r.json()["routing"] is True
    # Now the custom host resolves to Acme through the real resolver.
    routed = client.get("/api/v1/auth/login-methods", headers={"Host": HOST})
    assert routed.status_code == 200
    assert db.scalar(select(AuditLog).where(AuditLog.action == "domain.verified")) is not None


def test_dns_failure_is_not_verification(client, db, acme, dns):
    d = claim(client, acme).json()
    dns[d["txt_name"]] = LookupError("dns_error")
    r = client.post(f"/api/v1/company/domains/{d['id']}/verify", headers=admin(acme))
    assert r.json()["status"] == "pending" and r.json()["last_check_result"] == "dns_error"


def test_one_company_per_hostname_and_isolation(client, db, acme, globex, dns):
    d = claim(client, acme).json()
    r = claim(client, globex)
    assert r.status_code == 409 and r.json()["error"]["code"] == "domain_in_use"
    # Globex cannot see, verify or remove Acme's claim.
    assert all(
        i["hostname"] != HOST for i in client.get("/api/v1/company/domains", headers=admin(globex)).json()["items"]
    )
    assert client.post(f"/api/v1/company/domains/{d['id']}/verify", headers=admin(globex)).status_code == 404
    assert client.delete(f"/api/v1/company/domains/{d['id']}", headers=admin(globex)).status_code == 404


def test_permissions(client, acme, dns):
    assert claim(client, acme).status_code == 201
    employee = auth_headers(acme.users[R.EMPLOYEE])
    assert client.get("/api/v1/company/domains", headers=employee).status_code == 403
    assert (
        client.post("/api/v1/company/domains", json={"hostname": "x.acme-corp.com"}, headers=employee).status_code
        == 403
    )


def verified(client, db, fx, dns, host=HOST):
    d = claim(client, fx, host).json()
    dns[d["txt_name"]] = [d["txt_value"]]
    assert client.post(f"/api/v1/company/domains/{d['id']}/verify", headers=admin(fx)).json()["routing"] is True
    return d


def primary_host(db, fx):
    return db.scalar(
        select(TenantDomain.hostname).where(TenantDomain.tenant_id == fx.org.id, TenantDomain.is_primary.is_(True))
    )


def test_primary_and_removal(client, db, acme, dns):
    pending = claim(client, acme, "pending.acme-corp.com").json()
    r = client.post(f"/api/v1/company/domains/{pending['id']}/primary", headers=admin(acme))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_verified"
    d = verified(client, db, acme, dns)
    original = primary_host(db, acme)
    assert client.post(f"/api/v1/company/domains/{d['id']}/primary", headers=admin(acme)).status_code == 200
    assert primary_host(db, acme) == HOST
    assert client.delete(f"/api/v1/company/domains/{d['id']}", headers=admin(acme)).status_code == 200
    assert primary_host(db, acme) == original  # the platform address is primary again
    sub = db.scalar(select(TenantDomain).where(TenantDomain.tenant_id == acme.org.id, TenantDomain.kind == "subdomain"))
    r = client.delete(f"/api/v1/company/domains/{sub.id}", headers=admin(acme))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_custom"


def test_daily_recheck_stops_routing_after_repeated_failures(client, db, acme, dns):
    d = verified(client, db, acme, dns)
    client.post(f"/api/v1/company/domains/{d['id']}/primary", headers=admin(acme))
    dns[d["txt_name"]] = []  # record removed
    now = datetime.now(UTC)
    for day in range(1, 3):
        report = domain_service.run_checks(db, now=now + timedelta(hours=25 * day))
        assert report["rechecked"] == 1 and report["disabled"] == 0
        assert client.get("/api/v1/auth/login-methods", headers={"Host": HOST}).status_code == 200  # still routing
    assert domain_service.run_checks(db, now=now + timedelta(hours=75))["disabled"] == 1
    assert client.get("/api/v1/auth/login-methods", headers={"Host": HOST}).status_code == 404
    row = db.get(TenantDomain, d["id"])
    db.refresh(row)
    assert row.status == "failed" and row.is_primary is False
    assert primary_host(db, acme).endswith(".localhost")


def test_recheck_success_resets_failures(client, db, acme, dns):
    d = verified(client, db, acme, dns)
    now = datetime.now(UTC)
    dns[d["txt_name"]] = LookupError("dns_error")
    domain_service.run_checks(db, now=now + timedelta(hours=25))
    dns[d["txt_name"]] = [d["txt_value"]]
    domain_service.run_checks(db, now=now + timedelta(hours=50))
    row = db.get(TenantDomain, d["id"])
    db.refresh(row)
    assert row.check_failures == 0 and row.status == "verified"


def test_unverified_claims_expire(client, db, acme, globex, dns):
    d = claim(client, acme).json()
    assert domain_service.run_checks(db, now=datetime.now(UTC) + timedelta(days=8))["expired"] == 1
    assert db.get(TenantDomain, d["id"]) is None
    assert claim(client, globex).status_code == 201  # released for whoever controls the DNS


def test_tls_ask_only_for_verified_hosts(client, db, acme, dns):
    pending = claim(client, acme, "pending.acme-corp.com").json()
    verified(client, db, acme, dns)
    assert client.get("/api/v1/tls/ask", params={"domain": HOST}).status_code == 200
    assert client.get("/api/v1/tls/ask", params={"domain": pending["hostname"]}).status_code == 404
    assert client.get("/api/v1/tls/ask", params={"domain": "evil.example.org"}).status_code == 404
    assert client.get("/api/v1/tls/ask", params={"domain": acme.host["Host"]}).status_code == 200


def test_domain_limit(client, acme, dns):
    for i in range(domain_service.MAX_CUSTOM_DOMAINS):
        assert claim(client, acme, f"d{i}.acme-corp.com").status_code == 201
    r = claim(client, acme, "extra.acme-corp.com")
    assert r.status_code == 409 and r.json()["error"]["code"] == "domain_limit"
