"""Test fixtures.

Tests run against a real PostgreSQL database (TEST_DATABASE_URL, default: the
``hrms_test`` database created by docker compose). The schema is rebuilt from the
Alembic migrations once per session, so migrations are exercised too. Each test
runs inside a transaction that is rolled back afterwards.

Tenants are resolved from the Host header exactly as in production: every tenant
fixture gets a verified ``<slug>.localhost`` domain, and ``auth_headers`` /
``tenant_host`` send the matching Host.
"""

import os
import tempfile

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://hrms:hrms@localhost:5433/hrms_test"
)
# The application (requests, services, fixtures) connects as the restricted role, exactly as in
# production, so every test also exercises row-level security. Only schema setup uses the owner.
# PostgreSQL roles are cluster-wide: the test database shares hrms_app (and its password) with the
# dev database on the same server, so the tests use the same password as the dev stack.
os.environ.setdefault("APP_DB_PASSWORD", "hrms_app_dev")
os.environ["APP_DATABASE_URL"] = os.environ["DATABASE_URL"].replace(
    "//hrms:hrms@", f"//hrms_app:{os.environ['APP_DB_PASSWORD']}@", 1
)
os.environ["REDIS_URL"] = ""  # in-memory rate limiting / caching, isolated per test
os.environ["ENVIRONMENT"] = "test"
# Request metrics are written by a background thread on its own connection; tests that need
# them call ops_service.write() inside the test transaction instead.
os.environ["API_METRICS_ENABLED"] = "false"
os.environ["EMAIL_BACKEND"] = "console"
os.environ["TENANT_BASE_DOMAINS"] = '["localhost"]'
os.environ["PLATFORM_HOSTS"] = '["admin.localhost"]'
os.environ["REQUIRE_EMAIL_VERIFICATION"] = "true"
os.environ["STORAGE_LOCAL_ROOT"] = tempfile.mkdtemp(prefix="hrms-test-storage-")

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, text
from sqlalchemy.orm import Session

from app.billing import usage
from app.billing.plans_service import purchasable_version
from app.billing.subscription_service import create_subscription
from app.core import secrets as secret_box
from app.core.permissions import RoleCode
from app.core.redis import memory_store
from app.core.security import create_access_token, hash_password
from app.db import rls
from app.db.session import engine, get_db
from app.integrations.email import ConsoleEmailSender, get_email_sender
from app.main import app
from app.models import (
    CompanyProfile,
    Department,
    Designation,
    Employee,
    Location,
    PlatformMembership,
    RefreshToken,
    Tenant,
    TenantDomain,
    TenantEntitlementOverride,
    TenantMembership,
    User,
)
from app.scripts.db_roles import set_password
from app.services import mfa_service
from app.services.role_service import system_role_id

APP_DB_PASSWORD = os.environ["APP_DB_PASSWORD"]
PASSWORD = "Sup3rSecret!pw"
_PASSWORD_HASH = hash_password(PASSWORD)
PLATFORM_HOST = {"Host": "admin.localhost"}
APEX_HOST = {"Host": "localhost"}


@pytest.fixture(scope="session", autouse=True)
def _schema():
    owner = create_engine(os.environ["DATABASE_URL"])
    with owner.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    owner.dispose()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.attributes["database_url"] = os.environ["DATABASE_URL"]
    command.upgrade(cfg, "head")
    set_password(os.environ["DATABASE_URL"], APP_DB_PASSWORD)
    engine.dispose()
    yield


@pytest.fixture
def db():
    connection = engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False
    )
    # Fixtures create several companies: system scope. Requests narrow it (see client()).
    rls.set_system(session, "test fixtures")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def client(db):
    memory_store.clear()

    def _request_db():
        # A request sets its own scope from the host; afterwards the test continues in the
        # scope it had (normally system).
        previous = rls.scope_of(db)
        try:
            yield db
        finally:
            rls.restore(db, previous)

    app.dependency_overrides[get_db] = _request_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def outbox() -> list:
    sender = get_email_sender()
    assert isinstance(sender, ConsoleEmailSender)
    sender.outbox.clear()
    return sender.outbox


@dataclass
class OrgFixture:
    org: Tenant
    host: dict[str, str]
    departments: dict[str, Department]
    designation: Designation
    location: Location
    users: dict[RoleCode, User] = field(default_factory=dict)
    employees: dict[str, Employee] = field(default_factory=dict)


class Factory:
    def __init__(self, db: Session):
        self.db = db
        self._n = 0

    def org(self, slug: str, *, status: str = "active", plan: str = "enterprise", trial: bool = False) -> OrgFixture:
        """A tenant with a domain, profile and subscription. Defaults to Enterprise (manual,
        unlimited, all HRMS features) so non-billing tests are not affected by plans."""
        slug = f"{slug}-{uuid.uuid4().hex[:6]}"
        org = Tenant(name=slug.split("-")[0].title(), slug=slug, status=status)
        self.db.add(org)
        self.db.flush()
        hostname = f"{slug}.localhost"
        self.db.add(TenantDomain(tenant_id=org.id, hostname=hostname, is_primary=True, is_verified=True))
        self.db.add(CompanyProfile(tenant_id=org.id, display_name=org.name))
        depts = {}
        for name, code in (("Engineering", "ENG"), ("Finance", "FIN")):
            depts[code] = Department(tenant_id=org.id, name=name, code=code)
            self.db.add(depts[code])
        desig = Designation(tenant_id=org.id, title="Engineer", level=1)
        location = Location(tenant_id=org.id, name="HQ", code="HQ", is_primary=True)
        self.db.add_all([desig, location])
        self.db.flush()
        create_subscription(
            self.db,
            org.id,
            purchasable_version(self.db, plan, public_only=False),
            trial=trial,
            billing_mode="provider" if trial or plan != "enterprise" else "manual",
            now=datetime.now(UTC),
            source="system",
        )
        self.db.flush()
        return OrgFixture(org=org, host={"Host": hostname}, departments=depts, designation=desig, location=location)

    def employee(self, fx: OrgFixture, *, first_name: str = "Test", last_name: str | None = None, **kw) -> Employee:
        self._n += 1
        values = dict(
            tenant_id=fx.org.id,
            employee_code=f"E{self._n:05d}",
            first_name=first_name,
            last_name=last_name or f"Person{self._n}",
            work_email=f"person{self._n}.{fx.org.slug}@example.com",
            date_of_joining=date(2024, 1, 15),
            employment_type="full_time",
            status="active",
            department_id=fx.departments["ENG"].id,
            designation_id=fx.designation.id,
            location_id=fx.location.id,
            annual_ctc=Decimal("1200000.00"),
        )
        values.update(kw)
        emp = Employee(**values)
        self.db.add(emp)
        self.db.flush()
        self.db.refresh(emp)
        # Fixtures insert directly, bypassing the service's usage counter; keep it accurate.
        usage.reconcile(self.db, fx.org.id)
        return emp

    def user(self, fx: OrgFixture, role: RoleCode, employee: Employee | None = None, **kw) -> User:
        employee = employee or self.employee(fx, first_name=role.value.replace("_", " ").title().replace(" ", ""))
        user = User(
            email=employee.work_email,
            normalized_email=employee.work_email.lower(),
            password_hash=_PASSWORD_HASH,
            full_name=employee.full_name,
            email_verified_at=datetime.now(UTC),
            **kw,
        )
        self.db.add(user)
        self.db.flush()
        membership = TenantMembership(
            tenant_id=fx.org.id,
            user_id=user.id,
            role_id=system_role_id(self.db, role),
            employee_id=employee.id,
            activated_at=datetime.now(UTC),
        )
        self.db.add(membership)
        self.db.flush()
        # Test-only attributes used by auth_headers().
        user.membership = membership
        user.test_host = fx.host
        fx.users[role] = user
        return user

    def platform_owner(self, email: str = "owner@platform.test", *, enrolled: bool = True) -> User:
        """A platform administrator. Phase 20: platform access needs a second factor, so by default
        the administrator is enrolled (``user.test_mfa_secret``) and has a session that passed it
        (``user.test_session_id``), which ``auth_headers`` uses. ``enrolled=False`` gives a member who
        has not enrolled yet and has no session (for sign-in tests)."""
        user = User(
            email=email,
            normalized_email=email,
            password_hash=_PASSWORD_HASH,
            full_name="Platform Owner",
            email_verified_at=datetime.now(UTC),
        )
        self.db.add(user)
        self.db.flush()
        membership = PlatformMembership(user_id=user.id, role_id=system_role_id(self.db, RoleCode.PLATFORM_OWNER))
        user.test_mfa_secret = None
        user.test_session_id = None
        if enrolled:
            secret = mfa_service.new_secret()
            membership.mfa_secret_encrypted = secret_box.encrypt(secret)
            membership.mfa_enabled_at = datetime.now(UTC)
            user.test_mfa_secret = secret
        self.db.add(membership)
        self.db.flush()
        if enrolled:
            session_id = uuid.uuid4()
            self.db.add(
                RefreshToken(
                    user_id=user.id,
                    tenant_id=None,
                    token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                    family_id=session_id,
                    expires_at=datetime.now(UTC) + timedelta(days=1),
                    mfa_at=datetime.now(UTC),
                )
            )
            self.db.flush()
            user.test_session_id = session_id
        user.membership = membership
        user.test_host = PLATFORM_HOST
        return user


@pytest.fixture
def factory(db) -> Factory:
    return Factory(db)


def auth_headers(user: User, host: dict[str, str] | None = None) -> dict[str, str]:
    """Bearer token for a fixture user, sent to that user's own host unless ``host`` is given."""
    membership = user.membership
    tenant_id = getattr(membership, "tenant_id", None)
    if tenant_id is None:
        # Platform console: a session that passed the second factor just now (Phase 20).
        token, _ = create_access_token(
            user_id=user.id,
            membership_id=membership.id,
            tenant_id=None,
            mfa_at=datetime.now(UTC),
            session_id=getattr(user, "test_session_id", None),
        )
    else:
        token, _ = create_access_token(user_id=user.id, membership_id=membership.id, tenant_id=tenant_id)
    return {"Authorization": f"Bearer {token}", **(host or user.test_host)}


def platform_sign_in(client, user: User, password: str = PASSWORD, *, step: int | None = None):
    """Sign in to the platform console the real way: password, then the second factor.

    Returns the final response: the password response when it did not open a
    challenge (a refusal), else the ``/auth/mfa/verify`` response.
    """
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": password}, headers=PLATFORM_HOST)
    if r.status_code != 200 or not r.json().get("mfa_required"):
        return r
    code = mfa_service.code_at(user.test_mfa_secret, step if step is not None else mfa_service.current_step())
    return client.post(
        "/api/v1/auth/mfa/verify",
        json={"challenge_token": r.json()["challenge_token"], "code": code},
        headers=PLATFORM_HOST,
    )


def tenant_host(fx: OrgFixture) -> dict[str, str]:
    return dict(fx.host)


@pytest.fixture
def acme(factory) -> OrgFixture:
    """A company with one user per tenant role and a small reporting line.

    manager (manager role)
      ├── report_a
      │     └── report_a1   (indirect report)
      └── employee (employee role)
    outsider: same company, outside the manager's line
    """
    fx = factory.org("acme")
    for role in (
        RoleCode.COMPANY_ADMIN,
        RoleCode.HR_ADMIN,
        RoleCode.HR_EXECUTIVE,
        RoleCode.PAYROLL_ADMIN,
        RoleCode.FINANCE,
    ):
        factory.user(fx, role)
    manager = factory.employee(fx, first_name="Maya", last_name="Manager")
    factory.user(fx, RoleCode.MANAGER, manager)
    report_a = factory.employee(fx, first_name="Ravi", last_name="Report", manager_id=manager.id)
    report_a1 = factory.employee(fx, first_name="Indira", last_name="Indirect", manager_id=report_a.id)
    me = factory.employee(
        fx, first_name="Esha", last_name="Employee", manager_id=manager.id, annual_ctc=Decimal("900000.00")
    )
    factory.user(fx, RoleCode.EMPLOYEE, me)
    outsider = factory.employee(fx, first_name="Omar", last_name="Outsider", department_id=fx.departments["FIN"].id)
    fx.employees.update(manager=manager, report_a=report_a, report_a1=report_a1, me=me, outsider=outsider)
    return fx


@pytest.fixture
def globex(factory) -> OrgFixture:
    fx = factory.org("globex")
    factory.user(fx, RoleCode.COMPANY_ADMIN)
    fx.employees["someone"] = factory.employee(fx, first_name="Gina", last_name="Globex")
    return fx


@pytest.fixture
def owner(factory) -> User:
    return factory.platform_owner()


@pytest.fixture
def limited_tenant():
    """A committed tenant one slot below a small employee limit, for real concurrency."""
    with rls.system_session("test") as db:
        slug = f"lim-{uuid.uuid4().hex[:8]}"
        tenant = Tenant(name="Limited", slug=slug)
        db.add(tenant)
        db.flush()
        db.add(TenantDomain(tenant_id=tenant.id, hostname=f"{slug}.localhost", is_primary=True, is_verified=True))
        db.add(CompanyProfile(tenant_id=tenant.id, display_name="Limited"))
        emp = Employee(
            tenant_id=tenant.id,
            employee_code="L0",
            first_name="Lia",
            last_name="Lim",
            work_email=f"lia@{slug}.example.com",
            date_of_joining=date(2024, 1, 1),
            employment_type="full_time",
            status="active",
        )
        db.add(emp)
        db.flush()
        user = User(
            email=emp.work_email,
            normalized_email=emp.work_email,
            password_hash=hash_password("x"),
            full_name="Lia Lim",
            email_verified_at=datetime.now(UTC),
        )
        db.add(user)
        db.flush()
        membership = TenantMembership(
            tenant_id=tenant.id,
            user_id=user.id,
            role_id=system_role_id(db, RoleCode.COMPANY_ADMIN),
            activated_at=datetime.now(UTC),
            employee_id=emp.id,
        )
        db.add(membership)
        create_subscription(
            db,
            tenant.id,
            purchasable_version(db, "foundation", public_only=False),
            trial=True,
            billing_mode="provider",
            now=datetime.now(UTC),
            source="system",
        )
        db.add(
            TenantEntitlementOverride(
                tenant_id=tenant.id, limit_key="employees", limit_value=3, reason="concurrency test"
            )
        )
        usage.reconcile(db, tenant.id)
        db.commit()
        user.membership = membership
        user.test_host = {"Host": f"{slug}.localhost"}
        tid, uid = tenant.id, user.id
    yield user
    with rls.system_session("test") as db:
        db.execute(delete(Tenant).where(Tenant.id == tid))
        db.execute(delete(User).where(User.id == uid))
        db.commit()
