"""Phase 15: audit trail (masking, categories, search, export permission, hash-chained seals,
insert-only table, retention purge), operations dashboard, platform operations / flags /
incidents, company notification settings, request metrics and job runs, the general rate limit.

Everything here runs against the real test database as the restricted application role; no
external service is involved."""

# ruff: noqa: F811
import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.core.config import get_settings
from app.core.errors import ValidationFailedError
from app.core.permissions import RoleCode as R
from app.core.redis import memory_store
from app.db import rls
from app.models import (
    ApiMetric,
    AuditLog,
    AuditPurge,
    AuditSeal,
    CompanySetting,
    Notification,
    PlatformFeatureFlag,
    Tenant,
    WorkerJobRun,
)
from app.services import audit_integrity_service as integrity
from app.services import audit_service, notification_service, ops_service
from tests.conftest import auth_headers


def h(fx, role=R.COMPANY_ADMIN):
    return auth_headers(fx.users[role])


def later(hours=2):
    return datetime.now(UTC) + timedelta(hours=hours)


# --- Audit trail ---------------------------------------------------------------------------------


def test_sensitive_metadata_is_masked_at_write_and_read(client, db, acme):
    audit_service.record(
        db,
        action="employee.updated",
        resource_type="employee",
        tenant_id=acme.org.id,
        metadata={
            "password": "hunter2",
            "nested": {"access_token": "abc", "pan_number": "ABCDE1234F", "ok": 1},
            "salary_structure_id": "kept",
            "client_secret": "s",
        },
    )
    db.commit()
    stored = db.scalar(select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "employee.updated"))
    md = stored.meta
    assert md["password"] == audit_service.MASK and md["client_secret"] == audit_service.MASK
    assert md["nested"]["access_token"] == audit_service.MASK and md["nested"]["pan_number"] == audit_service.MASK
    assert md["nested"]["ok"] == 1 and md["salary_structure_id"] == "kept"
    body = client.get("/api/v1/audit-logs?action=employee.updated", headers=h(acme)).text
    assert "hunter2" not in body and "ABCDE1234F" not in body


def test_categories_and_search_filter_the_trail(client, db, acme, globex):
    for action, tid in (
        ("auth.login", acme.org.id),
        ("payroll.run_approved", acme.org.id),
        ("report.exported", acme.org.id),
        ("payroll.run_approved", globex.org.id),
    ):
        audit_service.record(db, action=action, resource_type="x", tenant_id=tid)
    db.commit()
    got = lambda q: {i["action"] for i in client.get(f"/api/v1/audit-logs?{q}", headers=h(acme)).json()["items"]}  # noqa: E731
    assert got("category=payroll") == {"payroll.run_approved"}
    assert "report.exported" in got("category=exports") and "auth.login" not in got("category=exports")
    assert "auth.login" in got("category=authentication")
    assert got("q=run_appr") == {"payroll.run_approved"}
    # Only this company's rows, whatever the filter.
    rows = client.get("/api/v1/audit-logs?category=payroll", headers=h(acme)).json()
    assert rows["total"] == 1
    assert client.get("/api/v1/audit-logs?category=nonsense", headers=h(acme)).status_code == 422


def test_export_needs_export_permission_and_is_itself_audited(client, db, acme):
    audit_service.record(db, action="employee.created", resource_type="employee", tenant_id=acme.org.id)
    db.commit()
    for role in (R.HR_ADMIN, R.EMPLOYEE, R.MANAGER):
        assert client.get("/api/v1/audit-logs/export.csv", headers=h(acme, role)).status_code == 403
    r = client.get("/api/v1/audit-logs/export.csv?category=employees", headers=h(acme))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert lines[0].split(",")[:4] == ["id", "time", "actor", "action"]
    assert any("employee.created" in line for line in lines[1:])
    assert db.scalar(select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "audit.exported"))


def test_application_role_cannot_change_or_delete_audit_rows(db, acme):
    audit_service.record(db, action="employee.created", resource_type="employee", tenant_id=acme.org.id)
    db.flush()
    for stmt in (
        "UPDATE audit_logs SET action = 'x' WHERE tenant_id = :t",
        "DELETE FROM audit_logs WHERE tenant_id = :t",
        "UPDATE audit_seals SET digest = 'x'",
        "DELETE FROM audit_purges",
    ):
        nested = db.begin_nested()
        with pytest.raises((ProgrammingError, DBAPIError), match="permission denied"):
            db.execute(text(stmt), {"t": acme.org.id})
        nested.rollback()


def test_seals_chain_and_verification_detects_changes(client, db, acme, monkeypatch):
    for i in range(5):
        audit_service.record(db, action=f"employee.updated{i}", resource_type="employee", tenant_id=acme.org.id)
    db.commit()
    assert integrity.seal_scope(db, acme.org.id, now=later()) == 1
    audit_service.record(db, action="employee.updated9", resource_type="employee", tenant_id=acme.org.id)
    db.commit()
    assert integrity.seal_scope(db, acme.org.id, now=later()) == 1
    assert integrity.seal_scope(db, acme.org.id, now=later()) == 0  # nothing new
    seals = db.scalars(select(AuditSeal).where(AuditSeal.tenant_id == acme.org.id).order_by(AuditSeal.seq)).all()
    assert [s.seq for s in seals] == [1, 2] and seals[1].prev_digest == seals[0].digest
    assert seals[1].from_id == seals[0].to_id

    # Employees cannot verify; the company admin can, and the check is audited.
    assert client.post("/api/v1/audit/verify", headers=h(acme, R.EMPLOYEE)).status_code == 403
    r = client.post("/api/v1/audit/verify", headers=h(acme)).json()
    assert r["intact"] is True and r["seals"] == 2 and r["ranges_checked"] == 2

    # A changed row (simulated: the role cannot UPDATE, so we alter what the verifier reads) and a
    # forged seal are both reported.
    original = integrity._row_line

    def tampered(row):
        line = original(row)
        return line.replace(b"employee.updated2", b"employee.updatedX")

    monkeypatch.setattr(integrity, "_row_line", tampered)
    problems = integrity.verify(db, acme.org.id)["problems"]
    assert {"seq": 1, "problem": "rows_changed", "expected": seals[0].row_count, "found": seals[0].row_count} in (
        problems
    )
    monkeypatch.setattr(integrity, "_row_line", original)
    db.add(
        AuditSeal(
            tenant_id=acme.org.id,
            scope=str(acme.org.id),
            seq=3,
            from_id=seals[1].to_id,
            to_id=seals[1].to_id + 1,
            row_count=0,
            rows_digest="0" * 64,
            prev_digest="f" * 64,
            digest="e" * 64,
        )
    )
    db.commit()
    kinds = {p["problem"] for p in integrity.verify(db, acme.org.id)["problems"]}
    assert {"chain_broken", "seal_changed"} <= kinds


def test_seals_are_per_company(db, acme, globex):
    audit_service.record(db, action="a.b", resource_type="x", tenant_id=acme.org.id)
    audit_service.record(db, action="a.b", resource_type="x", tenant_id=globex.org.id)
    db.commit()
    integrity.seal_scope(db, acme.org.id, now=later())
    assert integrity.verify(db, globex.org.id)["seals"] == 0
    assert integrity.verify(db, acme.org.id)["seals"] == 1


def test_retention_settings_validation_and_permissions(client, db, acme):
    url = "/api/v1/audit/settings"
    assert client.put(url, json={"retention_days": 400}, headers=h(acme, R.HR_ADMIN)).status_code == 403
    assert client.put(url, json={"retention_days": 30}, headers=h(acme)).status_code == 422
    r = client.put(url, json={"retention_days": 400}, headers=h(acme))
    assert r.status_code == 200 and r.json()["retention_days"] == 400
    assert client.get(url, headers=h(acme)).json()["minimum_days"] == 365
    assert db.scalar(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "audit.retention_changed")
    )
    assert client.put(url, json={"retention_days": None}, headers=h(acme)).json()["retention_days"] is None


def _old_rows(db, tenant_id, n=3, days=500):
    old = datetime.now(UTC) - timedelta(days=days)
    for i in range(n):
        db.add(AuditLog(tenant_id=tenant_id, action=f"old.event{i}", resource_type="x", created_at=old))
    db.commit()


def test_retention_purges_only_whole_expired_sealed_ranges(db):
    # A bare company (no fixture audit rows) whose trail starts more than a year ago.
    tenant = Tenant(name="Purge Co", slug=f"purge-{uuid.uuid4().hex[:6]}")
    db.add(tenant)
    db.commit()
    _old_rows(db, tenant.id)
    assert integrity.seal_scope(db, tenant.id) == 1
    audit_service.record(db, action="new.event", resource_type="x", tenant_id=tenant.id)
    db.commit()
    # No retention set: nothing happens.
    assert integrity.apply_retention(db) == 0
    db.add(CompanySetting(tenant_id=tenant.id, key=integrity.RETENTION_KEY, value={"v": 365}))
    db.commit()
    assert integrity.apply_retention(db) == 3
    left = db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == tenant.id)).all()
    assert not any(a.startswith("old.") for a in left) and "new.event" in left
    assert "audit.retention_applied" in left
    purge = db.scalar(select(AuditPurge).where(AuditPurge.tenant_id == tenant.id))
    assert purge.row_count == 3 and purge.through_seq == 1
    result = integrity.verify(db, tenant.id)
    assert result["intact"] is True and result["ranges_purged"] == 1 and result["rows_purged"] == 3


def test_purge_function_refuses_recent_rows_other_companies_and_wrong_retention(db, acme, globex):
    audit_service.record(db, action="a.b", resource_type="x", tenant_id=acme.org.id)
    db.commit()
    integrity.seal_scope(db, acme.org.id, now=later())
    scope = str(acme.org.id)

    def purge(days, as_tenant):
        nested = db.begin_nested()
        try:
            with rls.tenant_scope(db, as_tenant):
                db.scalar(text("SELECT audit_purge(:s, 1, :d)"), {"s": scope, "d": days})
        finally:
            nested.rollback()

    with pytest.raises(DBAPIError, match="at least 365"):
        purge(30, acme.org.id)
    with pytest.raises(DBAPIError, match="not allowed in this scope"):
        purge(400, globex.org.id)  # another company cannot purge this trail
    with pytest.raises(DBAPIError, match="does not match"):
        purge(400, acme.org.id)  # no retention configured
    db.execute(
        text("INSERT INTO company_settings (tenant_id, key, value) VALUES (:t, 'audit_retention_days', :v)"),
        {"t": acme.org.id, "v": json.dumps({"v": 400})},
    )
    with pytest.raises(DBAPIError, match="inside the retention period"):
        purge(400, acme.org.id)


# --- Operations dashboard ------------------------------------------------------------------------


def test_operations_overview_permissions_and_shape(client, db, acme, globex):
    url = "/api/v1/operations/overview"
    assert client.get(url, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.get(url, headers=h(acme, R.MANAGER)).status_code == 403
    r = client.get(url, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    body = r.json()
    for key in ("workflows", "approvals", "integrations", "webhooks", "notifications", "background_jobs", "api"):
        assert key in body
    dept = acme.departments["ENG"].id
    assert client.get(f"{url}?department_id={dept}", headers=h(acme, R.HR_ADMIN)).json()["department_id"] == str(dept)
    assert client.get(f"{url}?date_from=2026-01-01&date_to=2026-12-31", headers=h(acme)).status_code == 422
    assert client.get(f"{url}?date_from=2026-05-02&date_to=2026-05-01", headers=h(acme)).status_code == 422
    # CSV export needs reports:export as well, and is audited.
    assert client.get(f"{url}.csv", headers=h(acme, R.EMPLOYEE)).status_code == 403
    csv = client.get(f"{url}.csv", headers=h(acme))
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert db.scalar(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "operations.exported")
    )


def test_operations_overview_counts_only_own_company(client, db, acme, globex):
    for fx, n in ((acme, 2), (globex, 5)):
        for i in range(n):
            db.add(
                Notification(
                    tenant_id=fx.org.id,
                    recipient_user_id=fx.users[R.COMPANY_ADMIN].id,
                    type="leave.approved",
                    title="t",
                    email_status="failed",
                    dedupe_key=f"ops-{i}",
                )
            )
    db.commit()
    body = client.get("/api/v1/operations/overview", headers=h(acme)).json()
    assert body["notifications"]["email"].get("failed") == 2


def test_api_metrics_are_aggregated_and_scoped(client, db, acme, globex):
    bucket = datetime.now(UTC).replace(second=0, microsecond=0)
    data = {
        (bucket, str(acme.org.id), acme.org.id, "GET", "/api/v1/employees", 2): [10, 500, 90],
        (bucket, str(acme.org.id), acme.org.id, "GET", "/api/v1/employees", 5): [1, 40, 40],
        (bucket, str(globex.org.id), globex.org.id, "GET", "/api/v1/employees", 5): [99, 99, 9],
    }
    ops_service.write(db, data)
    ops_service.write(db, {next(iter(data)): [5, 100, 120]})  # same minute: added, max kept
    db.commit()
    row = db.scalar(select(ApiMetric).where(ApiMetric.tenant_id == acme.org.id, ApiMetric.status_class == 2))
    assert (row.count, row.total_ms, row.max_ms) == (15, 600, 120)
    api = client.get("/api/v1/operations/overview", headers=h(acme)).json()["api"]
    assert api["requests"] == 16 and api["server_errors"] == 1


def test_metrics_switch_and_buffer(monkeypatch):
    ops_service.take()
    ops_service.observe(None, "GET", "/x", 200, 5)
    assert ops_service.take() == {}  # disabled in tests
    monkeypatch.setattr(get_settings(), "api_metrics_enabled", True)
    monkeypatch.setattr(ops_service, "FLUSH_SECONDS", 10**9)
    ops_service.observe(None, "GET", "/x", 200, 5)
    ops_service.observe(None, "GET", "/x", 201, 9)
    (counts,) = ops_service.take().values()
    assert counts == [2, 14, 9]


def test_job_runs_record_failures_and_work_done():
    assert ops_service.count_of({"sent": 2, "failed": 1, "paused": 1}) == 3
    assert ops_service.count_of((1, 2, {"a": 3})) == 6 and ops_service.count_of(None) == 0
    name = f"t-{uuid.uuid4().hex[:8]}"
    with pytest.raises(ValueError), ops_service.job(name):
        raise ValueError("secret detail must not be stored")
    with ops_service.job(name) as run:
        run.processed = 4
    with ops_service.job(name):
        pass  # nothing processed: not recorded
    with rls.system_session("test") as s:
        rows = s.scalars(select(WorkerJobRun).where(WorkerJobRun.job == name).order_by(WorkerJobRun.id)).all()
        try:
            assert [(r.ok, r.processed, r.error) for r in rows] == [(False, 0, "ValueError"), (True, 4, None)]
        finally:
            s.execute(delete(WorkerJobRun).where(WorkerJobRun.job == name))
            s.commit()


# --- General rate limit --------------------------------------------------------------------------


def test_general_rate_limit_answers_429_with_retry_after(client, acme, monkeypatch):
    monkeypatch.setattr(get_settings(), "api_rate_limit_per_minute", 3)
    memory_store.clear()
    headers = h(acme)
    codes = [client.get("/api/v1/notifications/unread-count", headers=headers).status_code for _ in range(4)]
    assert codes[:3] != [429, 429, 429] and codes[3] == 429
    r = client.get("/api/v1/notifications/unread-count", headers=headers)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert r.json()["error"]["code"] == "rate_limited"
    # Health checks are never limited; another user has their own budget.
    assert client.get("/api/v1/health/live").status_code != 429
    assert client.get("/api/v1/notifications/unread-count", headers=h(acme, R.EMPLOYEE)).status_code != 429


# --- Platform console ----------------------------------------------------------------------------


def test_tenant_users_cannot_use_platform_operations(client, acme):
    for method, url in (
        ("get", "/api/v1/platform/operations"),
        ("get", "/api/v1/platform/flags"),
        ("put", "/api/v1/platform/flags/ai_generation"),
        ("get", "/api/v1/platform/incidents"),
        ("post", "/api/v1/platform/incidents"),
        ("post", "/api/v1/platform/audit/verify"),
    ):
        kw = {} if method == "get" else {"json": {}}
        r = getattr(client, method)(url, headers=h(acme), **kw)
        assert r.status_code in (401, 403, 404), (url, r.status_code)


def test_platform_operations_has_counts_but_no_employee_data(client, db, owner, acme):
    r = client.get("/api/v1/platform/operations?days=7", headers=auth_headers(owner))
    assert r.status_code == 200, r.text
    body = r.json()
    me = next(t for t in body["tenants"] if t["tenant_id"] == str(acme.org.id))
    assert me["employees"] >= 6 and me["health"] in ("ok", "warnings", "attention", "inactive")
    for private in ("Esha", "Maya", "@example.com", "annual_ctc"):
        assert private not in r.text
    assert "stale" in body["worker"]


def test_feature_flags_pause_delivery_and_are_audited(client, db, owner):
    hdr = auth_headers(owner)
    flags = {f["key"]: f for f in client.get("/api/v1/platform/flags", headers=hdr).json()}
    assert flags["email_delivery"]["enabled"] is True
    assert (
        client.put(
            "/api/v1/platform/flags/email_delivery", json={"enabled": False, "reason": "x"}, headers=hdr
        ).status_code
        == 422
    )
    assert client.put(
        "/api/v1/platform/flags/nope", json={"enabled": False, "reason": "testing it"}, headers=hdr
    ).status_code in (404, 422)
    r = client.put(
        "/api/v1/platform/flags/email_delivery", json={"enabled": False, "reason": "mail provider outage"}, headers=hdr
    )
    assert r.status_code == 200
    assert notification_service.send_pending_emails(db)["paused"] == 1
    assert db.scalar(select(AuditLog).where(AuditLog.action == "platform.flag_changed", AuditLog.tenant_id.is_(None)))
    db.execute(delete(PlatformFeatureFlag))
    db.commit()
    assert "paused" not in notification_service.send_pending_emails(db)


def test_incidents_lifecycle_and_public_notice(client, db, owner, acme):
    hdr = auth_headers(owner)
    body = {
        "title": "Slow payroll runs",
        "severity": "major",
        "components": ["payroll"],
        "public_message": "Payroll runs are slower than usual.",
    }
    assert (
        client.post("/api/v1/platform/incidents", json={**body, "components": ["kitchen"]}, headers=hdr).status_code
        == 422
    )
    r = client.post("/api/v1/platform/incidents", json=body, headers=hdr)
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    active = client.get("/api/v1/incidents/active", headers=h(acme, R.EMPLOYEE)).json()
    assert [i["title"] for i in active] == ["Slow payroll runs"]
    assert "created_by" not in active[0]
    r = client.post(
        f"/api/v1/platform/incidents/{iid}/updates",
        json={"status": "resolved", "message": "Fixed the index."},
        headers=hdr,
    )
    assert r.status_code == 200 and r.json()["resolved_at"]
    again = client.post(
        f"/api/v1/platform/incidents/{iid}/updates", json={"status": "monitoring", "message": "Reopen?"}, headers=hdr
    )
    assert again.status_code in (409, 422)
    # Recently resolved incidents stay visible for a day.
    assert client.get("/api/v1/incidents/active", headers=h(acme)).json()[0]["status"] == "resolved"


def test_platform_audit_verify(client, owner):
    r = client.post("/api/v1/platform/audit/verify", headers=auth_headers(owner))
    assert r.status_code == 200 and "intact" in r.json()


# --- Company notification settings ---------------------------------------------------------------


def test_company_notification_settings_validation_and_permissions(client, db, acme):
    url = "/api/v1/notifications/company-settings"
    assert client.get(url, headers=h(acme, R.EMPLOYEE)).status_code == 403
    rows = client.get(url, headers=h(acme, R.HR_ADMIN)).json()
    assert {r["category"] for r in rows} >= {"leave", "payroll", "other"}
    bad = (
        {"category": "nope"},
        {"category": "leave", "email_subject": "Hi {employee_name}"},
        {"category": "leave", "email_subject": "Line\nbreak"},
    )
    for item in bad:
        assert client.put(url, json={"items": [item]}, headers=h(acme, R.HR_ADMIN)).status_code == 422, item
    r = client.put(
        url,
        json={"items": [{"category": "leave", "email_enabled": False, "email_subject": "{company}: leave update"}]},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200
    leave = next(x for x in r.json() if x["category"] == "leave")
    assert leave["email_enabled"] is False and leave["push_enabled"] is True
    assert db.scalar(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "notification_settings.updated")
    )


def test_company_switch_stops_email_but_keeps_in_app(client, db, acme):
    me = acme.users[R.EMPLOYEE].id

    def send(key):
        notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[me], type="leave.approved", title="t", dedupe_key=key, force_email=True
        )
        db.commit()
        return db.scalar(select(Notification).where(Notification.dedupe_key == key))

    assert send("n1").email_status == "pending"
    client.put(
        "/api/v1/notifications/company-settings",
        json={"items": [{"category": "leave", "email_enabled": False}]},
        headers=h(acme),
    )
    n = send("n2")
    assert n is not None and n.in_app is True and n.email_status is None


def test_company_wording_never_puts_the_title_in_the_subject(client, db, acme, outbox):
    client.put(
        "/api/v1/notifications/company-settings",
        json={"items": [{"category": "leave", "email_subject": "{company} leave", "email_intro": "Hello from HR."}]},
        headers=h(acme),
    )
    notification_service.notify(
        db,
        tenant_id=acme.org.id,
        user_ids=[acme.users[R.EMPLOYEE].id],
        type="leave.approved",
        title="Your leave for Grandma's surgery was approved",
        dedupe_key="w1",
        force_email=True,
    )
    db.commit()
    notification_service.send_pending_emails(db)
    (msg,) = [m for m in outbox if m.to == acme.users[R.EMPLOYEE].email]
    assert msg.subject == f"{acme.org.name} leave" and "Grandma" not in msg.subject
    assert "Hello from HR." in msg.text


def test_dates_default_and_window_limit():
    start, end = ops_service._range(None, None)
    assert (end - start).days == 30
    with pytest.raises(ValidationFailedError):
        ops_service._range(date(2026, 1, 1), date(2026, 12, 31))
