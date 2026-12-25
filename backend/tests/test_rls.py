"""Row-level security (Phase 9): the database itself keeps companies apart for the application
role, independently of the application's own filters.

All tests run as the restricted login role ``hrms_app`` (see conftest), never as the owner.
"""

import os
import uuid
from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session

from app.db import rls
from app.main import app
from app.models import (
    Asset,
    AssetCategory,
    CustomReport,
    DailyAttendance,
    DocumentCategory,
    EmployeeDocument,
    Poll,
    PollOption,
    StoredFile,
    Survey,
    Workflow,
)
from app.tenancy.resolver import get_resolved_host

# Tables whose cross-tenant isolation is asserted with real rows for the other company.
SEEDED = (
    "employees",
    "employee_documents",
    "stored_files",
    "daily_attendance_summaries",
    "assets",
    "surveys",
    "custom_reports",
    "workflows",
    "subscriptions",
    "departments",
)


def seed(db, fx, employee):
    """Rows for one company in several modules (inserted in system scope)."""
    t = fx.org.id
    f = StoredFile(
        tenant_id=t,
        purpose="employee_document",
        storage_key=f"rls/{uuid.uuid4()}",
        content_type="application/pdf",
        size_bytes=1,
        sha256="0" * 64,
    )
    cat = DocumentCategory(tenant_id=t, name=f"RLS {uuid.uuid4().hex[:6]}", code=f"RLS{uuid.uuid4().hex[:6]}")
    acat = AssetCategory(tenant_id=t, name=f"RLS {uuid.uuid4().hex[:6]}", code=f"R{uuid.uuid4().hex[:6]}")
    db.add_all([f, cat, acat])
    db.flush()
    db.add_all(
        [
            EmployeeDocument(tenant_id=t, employee_id=employee.id, category_id=cat.id, title="Contract", file_id=f.id),
            DailyAttendance(tenant_id=t, employee_id=employee.id, work_date=date(2026, 1, 5), status="present"),
            Asset(tenant_id=t, asset_tag=f"RLS-{uuid.uuid4().hex[:6]}", category_id=acat.id),
            Survey(tenant_id=t, kind="pulse", title="Pulse", anonymous=True),
            CustomReport(tenant_id=t, name="R", source="employees", definition={}),
            Workflow(tenant_id=t, name=f"W {uuid.uuid4().hex[:6]}", trigger="employee.created"),
        ]
    )
    db.flush()


@pytest.fixture
def two(db, acme, globex):
    seed(db, acme, acme.employees["me"])
    seed(db, globex, globex.employees["someone"])
    return acme, globex


def count(db, table, where="true", **params):
    return db.execute(text(f"select count(*) from {table} where {where}"), params).scalar_one()  # noqa: S608 - test constants


def test_application_role_is_restricted(db):
    row = db.execute(
        text("select current_user, r.rolsuper, r.rolbypassrls from pg_roles r where r.rolname = current_user")
    ).one()
    assert row == ("hrms_app", False, False)
    with pytest.raises(ProgrammingError), db.begin_nested():
        db.execute(text("select * from alembic_version"))


def test_every_tenant_table_has_row_level_security(db):
    missing = (
        db.execute(
            text(
                """select c.relname from pg_class c
               join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'public'
               where c.relkind = 'r'
                 and exists (select 1 from information_schema.columns k
                             where k.table_schema = 'public' and k.table_name = c.relname and k.column_name = 'tenant_id')
                 and not c.relrowsecurity"""
            )
        )
        .scalars()
        .all()
    )
    assert missing == []
    for child in ("invoice_lines", "subscription_items", "poll_options"):
        assert db.execute(text("select relrowsecurity from pg_class where relname = :t"), {"t": child}).scalar_one()


def test_tenant_scope_sees_and_changes_only_its_own_rows(db, two):
    acme, globex = two
    g = globex.org.id
    for table in SEEDED:
        assert count(db, table, "tenant_id = :g", g=g) > 0, table  # system scope sees both
    rls.set_tenant(db, acme.org.id)
    for table in SEEDED:
        assert count(db, table, "tenant_id = :g", g=g) == 0, table
        assert count(db, table) > 0, table
    # Every tenant-owned table, seeded or not: nothing of another company is visible.
    tables = (
        db.execute(
            text(
                "select table_name from information_schema.columns where table_schema = 'public' and column_name = 'tenant_id'"
            )
        )
        .scalars()
        .all()
    )
    for table in set(tables) - {"tenant_domains"}:  # hostnames: public read, tested below
        assert count(db, table, "tenant_id is not null and tenant_id <> :a", a=acme.org.id) == 0, table
    # Writes: updates and deletes of the other company's rows touch nothing.
    assert db.execute(text("update employees set first_name = 'x' where tenant_id = :g"), {"g": g}).rowcount == 0
    assert db.execute(text("delete from workflows where tenant_id = :g"), {"g": g}).rowcount == 0
    # Inserting a row for the other company is refused by the policy.
    with pytest.raises(DBAPIError, match="row-level security"), db.begin_nested():
        db.add(Workflow(tenant_id=g, name="Injected", trigger="employee.created"))
        db.flush()
    # Moving one's own row to the other company is refused too.
    with pytest.raises(DBAPIError, match="row-level security"), db.begin_nested():
        db.execute(text("update workflows set tenant_id = :g where tenant_id = :a"), {"g": g, "a": acme.org.id})
    rls.set_system(db, "test")
    assert count(db, "workflows", "tenant_id = :g", g=g) == 1


def test_no_scope_sees_nothing(db, two):
    rls.restore(db, (None, None))
    for table in SEEDED:
        assert count(db, table) == 0, table


def test_platform_scope_sees_billing_but_no_employee_data(db, two):
    rls.set_platform(db)
    assert count(db, "subscriptions") >= 2
    assert count(db, "tenant_domains") >= 2
    for table in (
        "employees",
        "employee_documents",
        "daily_attendance_summaries",
        "workflows",
        "custom_reports",
        "surveys",
    ):
        assert count(db, table) == 0, table
    assert count(db, "audit_logs", "tenant_id is not null") == 0


def test_child_tables_follow_their_parent(db, acme, globex):
    poll = Poll(tenant_id=globex.org.id, question="Q?")
    db.add(poll)
    db.flush()
    db.add(PollOption(poll_id=poll.id, label="Yes", position=1))
    db.flush()
    rls.set_tenant(db, acme.org.id)
    assert count(db, "poll_options", "poll_id = :p", p=poll.id) == 0
    with pytest.raises(DBAPIError, match="row-level security"), db.begin_nested():
        db.add(PollOption(poll_id=poll.id, label="No", position=2))
        db.flush()
    rls.set_tenant(db, globex.org.id)
    assert count(db, "poll_options", "poll_id = :p", p=poll.id) == 1


def test_builtin_roles_and_hosts_are_shared(db, acme, globex):
    rls.set_tenant(db, acme.org.id)
    assert count(db, "roles", "tenant_id is null") > 0
    assert count(db, "tenant_domains", "tenant_id = :g", g=globex.org.id) == 1  # host routing
    with pytest.raises(DBAPIError, match="row-level security"), db.begin_nested():
        db.execute(text("update tenant_domains set is_verified = false where tenant_id = :g"), {"g": globex.org.id})
        # An UPDATE that matches nothing raises nothing; force a visible attempt instead.
        db.execute(
            text(
                "insert into tenant_domains (id, tenant_id, hostname, is_primary, is_verified, created_at) "
                "values (:id, :g, :h, false, true, now())"
            ),
            {"id": uuid.uuid4(), "g": globex.org.id, "h": f"x{uuid.uuid4().hex[:6]}.localhost"},
        )


def test_worker_tenant_scope_restores_the_previous_scope(db, two):
    acme, globex = two
    with rls.tenant_scope(db, globex.org.id):
        assert count(db, "workflows", "tenant_id = :a", a=acme.org.id) == 0
    assert rls.scope_of(db) == (rls.SYSTEM, None)
    assert count(db, "workflows", "tenant_id = :a", a=acme.org.id) == 1


def test_pooled_connections_do_not_keep_the_tenant(acme):
    """The setting is transaction-local: after commit the same pooled connection, reused by a
    session without a scope, sees no tenant rows."""
    engine = create_engine(os.environ["APP_DATABASE_URL"], pool_size=1, max_overflow=0)
    try:
        with Session(engine) as s:
            rls.set_tenant(s, acme.org.id)
            pid = s.execute(text("select pg_backend_pid()")).scalar_one()
            assert s.execute(text("select current_setting('app.tenant_id', true)")).scalar_one() == str(acme.org.id)
            s.commit()
        with Session(engine) as s2:
            assert s2.execute(text("select pg_backend_pid()")).scalar_one() == pid  # same pooled connection
            assert s2.execute(text("select coalesce(current_setting('app.tenant_id', true), '')")).scalar_one() == ""
            assert s2.execute(text("select coalesce(current_setting('app.scope', true), '')")).scalar_one() == ""
            assert s2.execute(text("select count(*) from tenant_memberships")).scalar_one() == 0
    finally:
        engine.dispose()


# Routes that run without resolving the request host, and therefore without a tenant scope.
# Each was reviewed: no tenant data, or an explicit, named scope inside the endpoint.
HOSTLESS_ROUTES = {
    "/api/v1/health/live",
    "/api/v1/health/ready",
    "/api/v1/health/metrics",  # Phase 16: system scope, platform-wide aggregates behind METRICS_TOKEN
    "/api/v1/plans",  # global plan catalogue
    "/api/v1/auth/register-company",  # system scope: creates the tenant
    "/api/v1/auth/logout",  # system scope: revokes the presented token only
    "/api/v1/webhooks/billing/{provider}",  # system scope after signature check
    "/api/v1/integrations/esignature/webhooks/{provider}",  # system scope after signature check
    "/api/v1/webhooks/sms/twilio",  # system scope after signature check
    "/api/v1/tls/ask",  # system scope, read-only: is this host verified (edge proxy TLS)
}


def test_every_route_resolves_its_host_or_is_reviewed():
    def walk(routes, prefix=""):
        for r in routes:
            if hasattr(r, "dependant"):
                yield prefix + r.path, r
            for attr in ("router", "routes", "original_router"):
                sub = getattr(r, attr, None)
                inner = getattr(sub, "routes", sub if isinstance(sub, list) else None) if sub is not None else None
                if inner and sub is not r:
                    yield from walk(inner, prefix + getattr(r, "prefix", ""))
                    break

    def deps(d, seen):
        for sub in d.dependencies:
            seen.add(sub.call)
            deps(sub, seen)

    hostless = set()
    for path, route in walk(app.routes):
        seen: set = set()
        deps(route.dependant, seen)
        if get_resolved_host not in seen:
            hostless.add(path if path.startswith("/api") else "/api/v1" + path)
    assert {p.replace("/api/v1/api/v1", "/api/v1") for p in hostless} == HOSTLESS_ROUTES
