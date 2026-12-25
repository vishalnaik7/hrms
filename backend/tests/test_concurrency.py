"""Concurrent writers, run against committed data on separate connections.

These tests cannot use the rolled-back transaction fixture, so they create their own
tenant and delete it (cascading to every row) afterwards.
"""

import threading
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.billing.plans_service import purchasable_version
from app.billing.subscription_service import create_subscription
from app.core.permissions import RoleCode
from app.core.security import hash_password
from app.db import rls
from app.main import app
from app.models import CompanyProfile, Employee, Tenant, TenantDomain, TenantMembership, User
from app.services.role_service import system_role_id
from tests.conftest import auth_headers


@pytest.fixture
def committed_org():
    with rls.system_session("test") as db:
        slug = f"conc-{uuid.uuid4().hex[:8]}"
        org = Tenant(name="Concurrency", slug=slug)
        db.add(org)
        db.flush()
        db.add(TenantDomain(tenant_id=org.id, hostname=f"{slug}.localhost", is_primary=True, is_verified=True))
        db.add(CompanyProfile(tenant_id=org.id, display_name="Concurrency"))
        admin_emp = Employee(
            tenant_id=org.id,
            employee_code="C0",
            first_name="Ada",
            last_name="Admin",
            work_email=f"admin@{org.slug}.example.com",
            date_of_joining=date(2024, 1, 1),
            employment_type="full_time",
            status="active",
        )
        target = Employee(
            tenant_id=org.id,
            employee_code="C1",
            first_name="Tara",
            last_name="Target",
            work_email=f"target@{org.slug}.example.com",
            date_of_joining=date(2024, 1, 1),
            employment_type="full_time",
            status="active",
        )
        db.add_all([admin_emp, target])
        db.flush()
        admin = User(
            email=admin_emp.work_email,
            normalized_email=admin_emp.work_email,
            password_hash=hash_password("x"),
            full_name="Ada Admin",
        )
        db.add(admin)
        db.flush()
        membership = TenantMembership(
            tenant_id=org.id,
            user_id=admin.id,
            role_id=system_role_id(db, RoleCode.HR_ADMIN),
            employee_id=admin_emp.id,
        )
        db.add(membership)
        create_subscription(
            db,
            org.id,
            purchasable_version(db, "enterprise", public_only=False),
            trial=False,
            billing_mode="manual",
            now=datetime.now(UTC),
            source="system",
        )
        db.commit()
        admin.membership = membership
        admin.test_host = {"Host": f"{slug}.localhost"}
        org_id, ids = org.id, {"admin": admin, "target_id": target.id}
    yield ids
    with rls.system_session("test") as db:
        db.execute(delete(Tenant).where(Tenant.id == org_id))
        db.execute(delete(User).where(User.id == ids["admin"].id))
        db.commit()


def _run_concurrently(fn, n):
    barrier = threading.Barrier(n)
    results = [None] * n

    def worker(i):
        barrier.wait()
        results[i] = fn(i)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_updates_with_same_version_only_one_wins(committed_org):
    headers = auth_headers(committed_org["admin"])
    url = f"/api/v1/employees/{committed_org['target_id']}"
    client = TestClient(app)

    statuses = _run_concurrently(
        lambda i: client.patch(url, headers=headers, json={"version": 1, "phone": f"+91 90000 0000{i}"}).status_code,
        6,
    )
    assert sorted(statuses) == [200] + [409] * 5
    assert client.get(url, headers=headers).json()["version"] == 2


def test_concurrent_creates_with_same_code_only_one_wins(committed_org):
    headers = auth_headers(committed_org["admin"])
    client = TestClient(app)

    def create(i):
        return client.post(
            "/api/v1/employees",
            headers=headers,
            json={
                "employee_code": "DUP-1",
                "first_name": "Dup",
                "last_name": f"N{i}",
                "work_email": f"dup{i}@example.com",
                "date_of_joining": "2026-01-01",
            },
        ).status_code

    statuses = _run_concurrently(create, 6)
    assert sorted(statuses) == [201] + [409] * 5


def test_concurrent_duplicate_registrations_only_one_wins():
    slug = f"race-{uuid.uuid4().hex[:8]}"
    email = f"founder@{slug}.example.com"
    client = TestClient(app)

    def register(i):
        return client.post(
            "/api/v1/auth/register-company",
            headers={"Host": "localhost"},
            json={
                "company": {
                    "name": f"Race {i}",
                    "subdomain": slug,
                    "business_email": f"hello{i}@example.com",
                    "country": "IN",
                    "timezone": "Asia/Kolkata",
                },
                "admin": {
                    "full_name": f"Founder {i}",
                    "email": email if i % 2 else f"other{i}@{slug}.example.com",
                    "password": "Str0ngPassw0rd",
                    "confirm_password": "Str0ngPassw0rd",
                },
            },
        ).status_code

    try:
        statuses = _run_concurrently(register, 6)
        assert sorted(statuses) == [201] + [409] * 5
        with rls.system_session("test") as db:
            assert db.scalar(select(func.count()).select_from(Tenant).where(Tenant.slug == slug)) == 1
            # Losers left nothing behind: one user per successful registration.
            assert db.scalar(select(func.count()).select_from(User).where(User.normalized_email.like(f"%{slug}%"))) == 1
    finally:
        with rls.system_session("test") as db:
            db.execute(delete(Tenant).where(Tenant.slug == slug))
            db.execute(delete(User).where(User.normalized_email.like(f"%{slug}%")))
            db.commit()
