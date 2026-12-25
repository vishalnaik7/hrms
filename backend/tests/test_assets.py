"""Asset tracking (Phase 7): create/search, assign/return/transfer history, duplicate assignment
prevention (including real parallel requests), status rules, employee views, offboarding
tasks, export, permissions and isolation."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.core.permissions import RoleCode
from app.db import rls
from app.main import app
from app.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetEvent,
    AuditLog,
    Employee,
    Feature,
    TenantEntitlementOverride,
)
from tests.conftest import auth_headers
from tests.test_time_concurrency import parallel

R = RoleCode


def category_id(client, user, name="Laptop"):
    cats = client.get("/api/v1/assets/categories", headers=auth_headers(user)).json()
    return next(c["id"] for c in cats if c["name"] == name)


def new_asset(client, acme, tag="LAP-001", **extra):
    hr = acme.users[R.HR_ADMIN]
    body = {
        "asset_tag": tag,
        "category_id": category_id(client, hr),
        "make": "Dell",
        "model": "Latitude 7440",
        "serial_number": f"SN-{tag}",
        **extra,
    }
    r = client.post("/api/v1/assets", json=body, headers=auth_headers(hr))
    assert r.status_code == 201, r.text
    return r.json()


def test_default_categories_and_unique_tag(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    names = {c["name"] for c in client.get("/api/v1/assets/categories", headers=hr).json()}
    assert {"Laptop", "Desktop", "Mobile phone", "Monitor", "Accessories", "Security device", "Other"} <= names
    new_asset(client, acme)
    dup = client.post(
        "/api/v1/assets",
        json={"asset_tag": "lap-001", "category_id": category_id(client, acme.users[R.HR_ADMIN])},
        headers=hr,
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate_asset"
    found = client.get("/api/v1/assets", params={"q": "latitude"}, headers=hr).json()
    assert found["total"] == 1


def test_assign_return_transfer_history(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    a = new_asset(client, acme)
    me, other = acme.employees["me"], acme.employees["outsider"]
    due = (date.today() + timedelta(days=30)).isoformat()
    r = client.post(
        f"/api/v1/assets/{a['id']}/assign",
        json={"employee_id": str(me.id), "expected_return_date": due, "condition": "new"},
        headers=hr,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "assigned" and r.json()["holder"]["id"] == str(me.id)
    # Second assignment refused while assigned.
    again = client.post(f"/api/v1/assets/{a['id']}/assign", json={"employee_id": str(other.id)}, headers=hr)
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_available"
    # Transfer to another employee closes the first assignment.
    r = client.post(
        f"/api/v1/assets/{a['id']}/transfer",
        json={"employee_id": str(other.id), "return_condition": "good"},
        headers=hr,
    )
    assert r.json()["holder"]["id"] == str(other.id)
    r = client.post(f"/api/v1/assets/{a['id']}/return", json={"condition": "fair", "notes": "Scratched"}, headers=hr)
    detail = r.json()
    assert detail["status"] == "available" and detail["condition"] == "fair" and detail["holder"] is None
    reasons = [x["end_reason"] for x in detail["assignments"]]
    assert reasons == ["returned", "transferred"]  # newest first; nothing deleted
    events = [e["event"] for e in client.get(f"/api/v1/assets/{a['id']}/history", headers=hr).json()]
    assert events == ["returned", "transferred", "assigned", "created"]
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.resource_type == "asset")) == 4


def test_status_rules(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    a = new_asset(client, acme)
    client.post(f"/api/v1/assets/{a['id']}/assign", json={"employee_id": str(acme.employees["me"].id)}, headers=hr)
    cur = client.get(f"/api/v1/assets/{a['id']}", headers=hr).json()
    r = client.post(
        f"/api/v1/assets/{a['id']}/status", json={"status": "retired", "version": cur["version"]}, headers=hr
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "assigned"
    r = client.post(
        f"/api/v1/assets/{a['id']}/status",
        json={"status": "lost", "note": "Stolen", "version": cur["version"]},
        headers=hr,
    )
    assert r.json()["status"] == "lost" and r.json()["assignments"][0]["end_reason"] == "lost"
    r = client.post(
        f"/api/v1/assets/{a['id']}/status", json={"status": "retired", "version": r.json()["version"]}, headers=hr
    )
    assert r.json()["status"] == "retired"
    r = client.post(
        f"/api/v1/assets/{a['id']}/status", json={"status": "available", "version": r.json()["version"]}, headers=hr
    )
    assert r.status_code == 409


def test_employee_views_and_permissions(client, acme, globex):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    a = new_asset(client, acme)
    client.post(f"/api/v1/assets/{a['id']}/assign", json={"employee_id": str(acme.employees["me"].id)}, headers=hr)
    emp = auth_headers(acme.users[R.EMPLOYEE])
    mine = client.get("/api/v1/assets/mine", headers=emp).json()
    assert [x["asset_tag"] for x in mine] == ["LAP-001"]
    # Employees cannot list all assets, see someone else's or change anything.
    assert client.get("/api/v1/assets", headers=emp).status_code == 403
    assert client.get(f"/api/v1/assets/employees/{acme.employees['outsider'].id}", headers=emp).status_code == 403
    assert client.post(f"/api/v1/assets/{a['id']}/return", json={"condition": "good"}, headers=emp).status_code == 403
    # Managers have no asset permissions by default.
    assert client.get("/api/v1/assets", headers=auth_headers(acme.users[R.MANAGER])).status_code == 403
    # Another company sees nothing.
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"/api/v1/assets/{a['id']}", headers=g).status_code == 404
    assert client.get("/api/v1/assets", headers=g).json()["total"] == 0
    r = client.post(
        f"/api/v1/assets/{a['id']}/assign", json={"employee_id": str(globex.employees["someone"].id)}, headers=g
    )
    assert r.status_code == 404
    # Assigning to an employee of another company is refused.
    b = new_asset(client, acme, tag="LAP-002")
    r = client.post(
        f"/api/v1/assets/{b['id']}/assign", json={"employee_id": str(globex.employees["someone"].id)}, headers=hr
    )
    assert r.status_code == 404


def test_offboarding_tasks_completed_on_return(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    a = new_asset(client, acme)
    me = acme.employees["me"]
    client.post(f"/api/v1/assets/{a['id']}/assign", json={"employee_id": str(me.id)}, headers=hr)
    rec = client.post(
        "/api/v1/offboarding",
        json={"employee_id": str(me.id), "exit_date": (date.today() + timedelta(days=20)).isoformat()},
        headers=hr,
    ).json()
    for _ in range(2):  # idempotent
        r = client.post(f"/api/v1/assets/offboarding/{rec['id']}/tasks", headers=hr)
        assert r.status_code == 200
    assert r.json() == {"created": 0, "open_assignments": 1}
    tasks = client.get(f"/api/v1/offboarding/{rec['id']}", headers=hr).json()["tasks"]
    task = next(t for t in tasks if "LAP-001" in t["title"])
    assert task["status"] == "pending"
    client.post(f"/api/v1/assets/{a['id']}/return", json={"condition": "good"}, headers=hr)
    tasks = client.get(f"/api/v1/offboarding/{rec['id']}", headers=hr).json()["tasks"]
    assert next(t for t in tasks if "LAP-001" in t["title"])["status"] == "completed"


def test_summary_and_export(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    a = new_asset(client, acme, tag="LAP-9", model="=CMD()")
    new_asset(client, acme, tag="MON-1", serial_number=None)
    client.post(
        f"/api/v1/assets/{a['id']}/assign",
        json={"employee_id": str(acme.employees["me"].id)},
        headers=hr,
    )
    s = client.get("/api/v1/assets/summary", headers=hr).json()
    assert s["by_status"]["assigned"] == 1 and s["by_status"]["available"] == 1 and s["assigned_employees"] == 1
    csv = client.get("/api/v1/assets/export.csv", headers=hr)
    assert csv.status_code == 200 and "'=CMD()" in csv.text  # formula-safe


def test_parallel_assignments_create_one(limited_tenant):
    """Six simultaneous assignments of one asset to different employees: exactly one wins."""
    user = limited_tenant
    tenant_id = user.membership.tenant_id
    with rls.system_session("test") as db:
        feature = db.scalar(select(Feature).where(Feature.key == "strength.asset_tracking"))
        db.add(TenantEntitlementOverride(tenant_id=tenant_id, feature_id=feature.id, enabled=True, reason="test"))
        cat = AssetCategory(tenant_id=tenant_id, name="Laptop", code="laptop")
        db.add(cat)
        db.flush()
        asset = Asset(tenant_id=tenant_id, asset_tag="PAR-1", category_id=cat.id)
        db.add(asset)
        emps = [
            Employee(
                tenant_id=tenant_id,
                employee_code=f"P{i}",
                first_name="Par",
                last_name=f"Allel{i}",
                work_email=f"p{i}@{tenant_id}.example.com",
                date_of_joining=date(2024, 1, 1),
                employment_type="full_time",
                status="active",
            )
            for i in range(6)
        ]
        db.add_all(emps)
        db.commit()
        asset_id, emp_ids = asset.id, [e.id for e in emps]
    client = TestClient(app)
    headers = auth_headers(user)
    ids = iter(emp_ids)
    lock = __import__("threading").Lock()

    def call():
        with lock:
            eid = next(ids)
        return client.post(f"/api/v1/assets/{asset_id}/assign", json={"employee_id": str(eid)}, headers=headers)

    try:
        assert parallel(6, call) == [200] + [409] * 5
        with rls.system_session("test") as db:
            assert (
                db.scalar(select(func.count()).select_from(AssetAssignment).where(AssetAssignment.asset_id == asset_id))
                == 1
            )
    finally:
        with rls.system_session("test") as db:
            db.execute(delete(AssetEvent).where(AssetEvent.tenant_id == tenant_id))
            db.execute(delete(AssetAssignment).where(AssetAssignment.tenant_id == tenant_id))
            db.commit()
