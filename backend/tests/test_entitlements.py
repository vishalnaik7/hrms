"""Entitlement engine: features, overrides, states, permissions and concurrency-safe limits."""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from app.billing import entitlements as ent
from app.billing import usage
from app.core.permissions import RoleCode
from app.db import rls
from app.main import app
from app.models import (
    Employee,
    Feature,
    Subscription,
    Tenant,
    TenantEntitlementOverride,
    TenantMembership,
    UsageCounter,
)
from app.services.role_service import system_role_id
from tests.conftest import auth_headers

EMPLOYEES = "/api/v1/employees"


def employee_body(code: str) -> dict:
    return {
        "employee_code": code,
        "first_name": "New",
        "last_name": code,
        "work_email": f"{code.lower()}@example.com",
        "date_of_joining": "2026-01-05",
    }


@pytest.fixture
def bare_plan(client, owner):
    """A published HRMS plan that does not include the employee directory."""
    h = auth_headers(owner)
    plan = client.post(
        "/api/v1/platform/plans",
        json={
            "code": "bare",
            "name": "Bare",
            "category": "hrms",
            "billing_interval": "monthly",
            "currency": "INR",
            "price_minor": 100,
            "features": [{"feature_key": "core.org_structure"}],
        },
        headers=h,
    ).json()
    client.post(f"/api/v1/platform/plans/{plan['id']}/publish", headers=h)
    return plan


def override(
    db,
    fx,
    *,
    feature: str | None = None,
    enabled: bool | None = None,
    limit_key=None,
    limit_value=None,
    expires_at=None,
):
    feature_id = db.scalar(select(Feature.id).where(Feature.key == feature)) if feature else None
    db.add(
        TenantEntitlementOverride(
            tenant_id=fx.org.id,
            feature_id=feature_id,
            enabled=enabled,
            limit_key=limit_key,
            limit_value=limit_value,
            reason="test override",
            expires_at=expires_at,
            # Tests run in one transaction, where now() is constant; "latest override wins"
            # needs distinct times (separate requests always have them).
            created_at=datetime.now(UTC),
        )
    )
    db.flush()


def test_included_feature_is_allowed(client, acme):
    assert client.get(EMPLOYEES, headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN])).status_code == 200


def test_excluded_feature_is_denied_with_upgrade_guidance(client, factory, bare_plan):
    fx = factory.org("bareco", plan="bare", trial=False)
    admin = factory.user(fx, RoleCode.COMPANY_ADMIN)
    r = client.get(EMPLOYEES, headers=auth_headers(admin))
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "entitlement_denied" and err["message"] == "Your plan does not include this feature."
    assert err["details"]["reason"] == "FEATURE_NOT_INCLUDED"
    assert err["details"]["upgrade_plans"][:3] == ["foundation", "strength", "growth"]
    # A feature the plan does include still works.
    assert client.get("/api/v1/org/departments", headers=auth_headers(admin)).status_code == 200


def test_tenant_override_grants_and_removes_features(client, db, factory, bare_plan):
    fx = factory.org("ovco", plan="bare")
    h = auth_headers(factory.user(fx, RoleCode.COMPANY_ADMIN))
    override(db, fx, feature="core.employee_directory", enabled=True)
    assert client.get(EMPLOYEES, headers=h).status_code == 200
    override(db, fx, feature="core.org_structure", enabled=False)
    assert (
        client.get("/api/v1/org/departments", headers=h).json()["error"]["details"]["reason"] == "FEATURE_NOT_INCLUDED"
    )


def test_expired_override_is_ignored(client, db, factory, bare_plan):
    fx = factory.org("expco", plan="bare")
    h = auth_headers(factory.user(fx, RoleCode.COMPANY_ADMIN))
    override(
        db, fx, feature="core.employee_directory", enabled=True, expires_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    assert client.get(EMPLOYEES, headers=h).status_code == 403


def test_unimplemented_features_are_reported_as_coming_soon(client, acme):
    rows = {
        r["feature_key"]: r
        for r in client.get("/api/v1/company/entitlements", headers=auth_headers(acme.users[RoleCode.EMPLOYEE])).json()
    }
    # AI document processing is a catalogue entry only. (Statutory tax management shipped in
    # Phase 2; its calculations still need approved rule versions.)
    assert rows["ai.document_processing"]["included"] is True
    assert rows["ai.document_processing"]["allowed"] is False
    assert rows["ai.document_processing"]["reason"] == "FEATURE_NOT_IMPLEMENTED"
    assert rows["payroll.tax_management"]["allowed"] is True
    assert rows["payroll.payroll_processing"]["allowed"] is True
    assert rows["core.employee_directory"]["allowed"] is True
    assert rows["recruitment.candidate_management"]["reason"] == "FEATURE_NOT_INCLUDED"
    single = client.get(
        "/api/v1/company/entitlements/core.org_structure", headers=auth_headers(acme.users[RoleCode.EMPLOYEE])
    )
    assert single.json()["allowed"] is True
    assert (
        client.get("/api/v1/company/entitlements/nope", headers=auth_headers(acme.users[RoleCode.EMPLOYEE])).status_code
        == 404
    )


def test_decision_order_and_permission_step(db, acme):
    ents = ent.load(db, acme.org.id)
    assert ent.decide(db, ents, "core.employee_directory", permissions=[]).reason == "PERMISSION_DENIED"
    assert ent.decide(db, ents, "core.employee_directory", permissions=["employees:read:self"]).allowed
    db.execute(update(Tenant).where(Tenant.id == acme.org.id).values(status="inactive"))
    assert ent.check_entitlement(db, acme.org.id, "core.employee_directory").reason == "TENANT_INACTIVE"


def test_no_subscription_means_no_access(db, acme):
    db.execute(delete(Subscription).where(Subscription.tenant_id == acme.org.id))
    assert ent.check_entitlement(db, acme.org.id, "core.employee_directory").reason == "SUBSCRIPTION_INACTIVE"


def test_grace_period_is_read_only(client, db, acme):
    db.execute(update(Subscription).where(Subscription.tenant_id == acme.org.id).values(status="grace_period"))
    h = auth_headers(acme.users[RoleCode.HR_ADMIN])
    assert client.get(EMPLOYEES, headers=h).status_code == 200
    r = client.post(EMPLOYEES, json=employee_body("GR1"), headers=h)
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "SUBSCRIPTION_INACTIVE"


class TestEmployeeLimit:
    def test_limit_blocks_creation_and_archiving_frees_a_slot(self, client, db, acme):
        current = usage.current_quantity(db, acme.org.id)
        override(db, acme, limit_key="employees", limit_value=current + 1)
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        created = client.post(EMPLOYEES, json=employee_body("LIM1"), headers=h)
        assert created.status_code == 201
        r = client.post(EMPLOYEES, json=employee_body("LIM2"), headers=h)
        assert r.status_code == 403
        details = r.json()["error"]["details"]
        assert (
            details["reason"] == "USAGE_LIMIT_EXCEEDED"
            and details["limit"] == current + 1
            and details["usage"] == current + 1
        )
        assert client.delete(f"{EMPLOYEES}/{created.json()['id']}", headers=h).status_code == 204
        assert client.post(EMPLOYEES, json=employee_body("LIM3"), headers=h).status_code == 201

    def test_failed_insert_does_not_consume_a_slot(self, client, db, acme):
        before = usage.current_quantity(db, acme.org.id)
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        client.post(EMPLOYEES, json=employee_body("DUPX"), headers=h)
        dup = client.post(EMPLOYEES, json={**employee_body("DUPX"), "work_email": "other@example.com"}, headers=h)
        assert dup.status_code == 409
        assert usage.current_quantity(db, acme.org.id) == before + 1

    def test_counter_reconciles_against_employee_records(self, db, acme):
        db.execute(update(UsageCounter).where(UsageCounter.tenant_id == acme.org.id).values(quantity=999))
        corrections = usage.reconcile(db, acme.org.id)
        assert corrections and corrections[0]["was"] == 999
        assert (
            usage.current_quantity(db, acme.org.id)
            == db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        )


class TestMembershipLimits:
    def test_user_limit_blocks_new_invitations(self, client, db, acme):
        users = db.query(TenantMembership).filter(TenantMembership.tenant_id == acme.org.id).count()
        override(db, acme, limit_key="users", limit_value=users)
        r = client.post(
            "/api/v1/company/invitations",
            headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN]),
            json={
                "email": acme.employees["outsider"].work_email,
                "employee_id": str(acme.employees["outsider"].id),
                "role_id": system_role_id(db, RoleCode.EMPLOYEE),
            },
        )
        assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "USAGE_LIMIT_EXCEEDED"

    def test_admin_limit_blocks_promotion(self, client, db, acme):
        override(db, acme, limit_key="admins", limit_value=1)
        r = client.put(
            f"/api/v1/company/users/{acme.users[RoleCode.EMPLOYEE].id}/role",
            json={"role_id": system_role_id(db, RoleCode.COMPANY_ADMIN)},
            headers=auth_headers(acme.users[RoleCode.COMPANY_ADMIN]),
        )
        assert r.status_code == 403 and r.json()["error"]["details"]["limit"] == 1


def test_tenant_cannot_grant_itself_features(client, acme):
    h = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    assert (
        client.post("/api/v1/company/entitlements", json={"feature_key": "ai.hr_assistant"}, headers=h).status_code
        == 405
    )
    assert client.patch(
        "/api/v1/platform/plan-versions/00000000-0000-0000-0000-000000000000/features", json={"features": []}, headers=h
    ).status_code in (401, 404)
    assert client.post(
        f"/api/v1/platform/subscriptions/{uuid.uuid4()}/overrides",
        json={"feature_key": "ai.hr_assistant", "enabled": True, "reason": "please"},
        headers=h,
    ).status_code in (401, 404)
    # Extra fields in a change request are ignored, not applied.
    r = client.get("/api/v1/company/subscription", headers=h).json()
    assert r["plan"]["code"] == "enterprise"


def test_concurrent_creates_cannot_exceed_the_limit(limited_tenant):
    headers = auth_headers(limited_tenant)
    client = TestClient(app)
    n = 8
    barrier = threading.Barrier(n)
    results: list[int] = [0] * n

    def worker(i):
        barrier.wait()
        results[i] = client.post(
            EMPLOYEES, json=employee_body(f"C{i}{uuid.uuid4().hex[:4]}"), headers=headers
        ).status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # One employee existed and the limit is 3: exactly two of eight parallel creates succeed.
    assert sorted(results) == [201, 201] + [403] * (n - 2)
    with rls.system_session("test") as db:
        tid = limited_tenant.membership.tenant_id
        assert usage.current_quantity(db, tid) == 3
        assert usage.reconcile(db, tid) == []  # counter matches the records exactly
        db.commit()
