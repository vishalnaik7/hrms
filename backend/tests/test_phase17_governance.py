"""Phase 17 data governance, tenant administration, usage warnings and workflow intelligence."""

import json
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.billing.usage import UsageLine
from app.core.permissions import RoleCode
from app.models import ApiMetric, AuditLog, LegalHold
from app.services import governance_service
from tests.conftest import auth_headers
from tests.test_workflows import create, drain, new_employee

R = RoleCode
REQ = "/api/v1/privacy/requests"
HOLDS = "/api/v1/privacy/legal-holds"


def hr(acme):
    return auth_headers(acme.users[R.HR_ADMIN])


# ------------------------------------------------------------------ privacy and legal hold


def test_privacy_request_lifecycle_and_legal_hold(client, db, acme):
    emp = acme.employees["me"]
    r = client.post(
        REQ,
        json={"request_type": "erasure", "employee_id": str(emp.id), "received_on": date.today().isoformat()},
        headers=hr(acme),
    )
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["reference"].startswith("PRQ-") and req["status"] == "received"
    assert req["due_on"] == (date.today() + timedelta(days=30)).isoformat() and req["overdue"] is False

    hold = client.post(
        HOLDS, json={"employee_id": str(emp.id), "matter": "Case 12", "reason": "Litigation"}, headers=hr(acme)
    )
    assert hold.status_code == 201
    assert governance_service.is_held(db, acme.org.id, emp.id)
    listed = client.get(REQ, headers=hr(acme)).json()["items"][0]
    assert listed["legal_hold"] is True

    url = f"{REQ}/{req['id']}"
    # An outcome is required to close; erasure cannot complete under a hold.
    assert client.patch(url, json={"status": "completed"}, headers=hr(acme)).status_code == 409
    r = client.patch(url, json={"status": "completed", "resolution": "Erased"}, headers=hr(acme))
    assert r.status_code == 409 and r.json()["error"]["code"] == "legal_hold"

    released = client.post(f"{HOLDS}/{hold.json()['id']}/release", json={"reason": "Case closed"}, headers=hr(acme))
    assert released.status_code == 200 and released.json()["released_at"]
    assert (
        client.post(f"{HOLDS}/{hold.json()['id']}/release", json={"reason": "Again"}, headers=hr(acme)).status_code
        == 409
    )
    r = client.patch(url, json={"status": "completed", "resolution": "Records erased in HR modules"}, headers=hr(acme))
    assert r.status_code == 200 and r.json()["closed_at"]
    # Closed requests are final.
    assert client.patch(url, json={"status": "in_progress"}, headers=hr(acme)).status_code == 409
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"privacy_request.created", "privacy_request.updated", "legal_hold.placed", "legal_hold.released"} <= actions


def test_privacy_rbac_validation_and_isolation(client, acme, globex):
    body = {"request_type": "access", "requester_name": "Former employee", "received_on": "2026-12-01"}
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE, R.PAYROLL_ADMIN, R.FINANCE):
        h = auth_headers(acme.users[role])
        assert client.post(REQ, json=body, headers=h).status_code == 403
        assert client.get(HOLDS, headers=h).status_code == 403
    # Either an employee or a name; due date not before the received date.
    assert (
        client.post(REQ, json={"request_type": "access", "received_on": "2026-12-01"}, headers=hr(acme)).status_code
        == 422
    )
    bad = {**body, "due_on": "2026-11-01"}
    assert client.post(REQ, json=bad, headers=hr(acme)).status_code == 422
    assert client.post(REQ, json=body, headers=hr(acme)).status_code == 201
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(REQ, headers=g).json()["total"] == 0
    # A company cannot link or hold another company's employee.
    other = {**body, "employee_id": str(acme.employees["me"].id)}
    assert client.post(REQ, json=other, headers=g).status_code == 404
    hold = {"employee_id": str(acme.employees["me"].id), "matter": "Case 9", "reason": "Not mine"}
    assert client.post(HOLDS, json=hold, headers=g).status_code == 404


def test_legal_hold_excludes_employee_from_retention_sql(db, acme):
    """``not_held`` is the condition the retention jobs use."""
    from app.models import Employee

    emp = acme.employees["me"]
    db.add(LegalHold(tenant_id=acme.org.id, employee_id=emp.id, matter="M", reason="R"))
    db.flush()
    ids = set(
        db.scalars(
            select(Employee.id).where(
                Employee.tenant_id == acme.org.id, governance_service.not_held(acme.org.id, Employee.id)
            )
        )
    )
    assert emp.id not in ids and acme.employees["outsider"].id in ids


def test_access_history_and_classification(client, acme, globex):
    emp = acme.employees["outsider"]
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    current = client.get(f"/api/v1/employees/{emp.id}", headers=admin).json()
    r = client.patch(
        f"/api/v1/employees/{emp.id}", json={"phone": "+919800000000", "version": current["version"]}, headers=admin
    )
    assert r.status_code == 200, r.text
    url = f"/api/v1/privacy/employees/{emp.id}/access-history"
    hist = client.get(url, headers=hr(acme))
    assert hist.status_code == 200
    entry = hist.json()["items"][0]
    assert entry["action"] == "employee.updated" and entry["actor_email"] == acme.users[R.COMPANY_ADMIN].email
    assert "+919800000000" not in json.dumps(hist.json())  # actions and actors only, never values
    assert client.get(url, headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403
    assert client.get(url, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404

    cls = client.get("/api/v1/privacy/classification", headers=hr(acme))
    assert cls.status_code == 200
    restricted = {c["field"] for c in cls.json() if c["classification"] == "restricted"}
    assert any("bank" in f for f in restricted) and any("PAN" in f for f in restricted)
    assert client.get("/api/v1/privacy/classification", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403


# ------------------------------------------------------------------ tenant administration


def test_tenant_usage_is_counts_only_and_history_lists_platform_actions(client, db, acme, owner):
    db.add(
        ApiMetric(
            bucket=datetime.now(UTC).replace(second=0, microsecond=0),
            tenant_id=acme.org.id,
            scope=str(acme.org.id),
            method="GET",
            route="/api/v1/employees",
            status_class=5,
            count=3,
            total_ms=30,
            max_ms=20,
        )
    )
    db.flush()
    h = auth_headers(owner)
    r = client.get(f"/api/v1/platform/tenants/{acme.org.id}/usage", headers=h)
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["employees"] == len(acme.employees) + 5 and u["active_users"] == 7
    assert u["api"]["requests"] == 3 and u["api"]["server_error_rate_pct"] == 100.0
    indicators = {i["key"]: i["status"] for i in u["health"]["indicators"]}
    assert indicators["api_errors"] == "critical" and u["health"]["status"] == "critical"
    assert u["subscription"]["plan_code"] == "enterprise"
    text = json.dumps(u)
    for e in acme.employees.values():
        assert e.first_name not in text and e.work_email not in text

    assert (
        client.patch(
            f"/api/v1/platform/tenants/{acme.org.id}/status", json={"status": "inactive"}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/platform/tenants/{acme.org.id}/status", json={"status": "inactive", "reason": "  "}, headers=h
        ).status_code
        == 422
    )
    r = client.patch(
        f"/api/v1/platform/tenants/{acme.org.id}/status", json={"status": "inactive", "reason": "Unpaid"}, headers=h
    )
    assert r.status_code == 200
    hist = client.get(f"/api/v1/platform/tenants/{acme.org.id}/history", headers=h).json()
    assert hist["items"][0]["action"] == "platform.tenant_deactivated"

    # Company users cannot reach the platform endpoints.
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    assert client.get(f"/api/v1/platform/tenants/{acme.org.id}/usage", headers=admin).status_code in (401, 403, 404)


def test_usage_warning_levels():
    def line(used, limit):
        return UsageLine("employees", "", used, limit, True, False).warning

    assert [line(1, None), line(79, 100), line(80, 100), line(100, 100), line(101, 100)] == [
        "ok",
        "ok",
        "near",
        "at_limit",
        "over",
    ]


def test_company_usage_reports_warning_and_measured_api_usage(client, db, acme):
    db.add(
        ApiMetric(
            bucket=datetime.now(UTC).replace(second=0, microsecond=0),
            tenant_id=acme.org.id,
            scope=str(acme.org.id),
            method="GET",
            route="/api/v1/me",
            status_class=2,
            count=42,
            total_ms=420,
            max_ms=20,
        )
    )
    db.flush()
    r = client.get("/api/v1/company/subscription/usage", headers=auth_headers(acme.users[R.COMPANY_ADMIN]))
    assert r.status_code == 200
    usage = {u["key"]: u for u in r.json()}
    assert usage["api_requests_monthly"]["used"] == 42 and usage["api_requests_monthly"]["enforced"] is False
    assert all(u["warning"] in ("ok", "near", "at_limit", "over") for u in usage.values())


# ------------------------------------------------------------------ workflow intelligence


def test_workflow_insights_versions_and_compare(client, db, acme):
    hr_h = hr(acme)
    w = create(client, acme)
    new_employee(client, acme, "WI001")
    drain(db)
    r = client.get("/api/v1/workflows/insights", headers=hr_h)
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["workflows"] if x["workflow_id"] == w["id"])
    assert row["runs"] == 1 and row["succeeded"] == 1 and row["success_rate_pct"] == 100.0
    assert row["duration_p50_s"] is not None and row["failing_steps"] == []

    # A second version with an extra step.
    body = {
        "definition": {
            "conditions": [],
            "steps": [
                {
                    "type": "notify",
                    "recipient": {"kind": "user", "user_id": str(acme.users[R.HR_ADMIN].id)},
                    "title": "Welcome {employee}",
                },
                {"type": "audit", "note": "Recorded"},
            ],
        }
    }
    assert client.patch(f"/api/v1/workflows/{w['id']}", json=body, headers=hr_h).status_code == 200
    assert client.post(f"/api/v1/workflows/{w['id']}/publish", headers=hr_h).status_code == 200
    versions = client.get(f"/api/v1/workflows/{w['id']}/versions", headers=hr_h).json()
    assert [v["version"] for v in versions] == [2, 1] and versions[0]["current"] and versions[1]["runs"] == 1
    diff = client.get(f"/api/v1/workflows/{w['id']}/compare", params={"from": 1, "to": 2}, headers=hr_h).json()
    assert diff["identical"] is False and diff["steps"] == [
        {"step": 2, "change": "added", "type": "audit", "fields": []}
    ]
    assert (
        client.get(f"/api/v1/workflows/{w['id']}/compare", params={"from": 1, "to": 9}, headers=hr_h).status_code == 404
    )

    b = client.get("/api/v1/workflows/bottlenecks", headers=hr_h)
    assert b.status_code == 200 and "steps" in b.json()
    for role in (R.EMPLOYEE, R.MANAGER):
        assert client.get("/api/v1/workflows/insights", headers=auth_headers(acme.users[role])).status_code == 403


def test_error_grouping_merges_variable_parts():
    from app.services.workflow_insights_service import _error_group

    a = _error_group("HTTP 503 from https://hooks.example/1 for 'abc'")
    b = _error_group("HTTP 502 from https://hooks.example/2 for 'xyz'")
    assert a == b == "HTTP <n> from <url> for <value>"
