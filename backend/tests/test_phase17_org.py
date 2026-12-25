"""Phase 17 organisation administration: cost centres and dated (scheduled and bulk) org changes.
Covers validation, cycles across a batch, apply-on-date by the worker with re-validation,
cancellation, history, audit, RBAC and tenant isolation."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, EmployeeOrgAssignment, OrgChangeRequest
from app.services import org_admin_service
from tests.conftest import auth_headers

R = RoleCode
CHANGES = "/api/v1/org/changes"
CC = "/api/v1/org/cost-centers"


def hr(acme):
    return auth_headers(acme.users[R.HR_ADMIN])


def submit(client, acme, items, reason="Reorganisation", headers=None):
    return client.post(CHANGES, json={"reason": reason, "items": items}, headers=headers or hr(acme))


# ------------------------------------------------------------------------- cost centres


def test_cost_centres_crud_mapping_and_isolation(client, acme, globex):
    r = client.post(CC, json={"code": "cc-100", "name": "Engineering costs"}, headers=hr(acme))
    assert r.status_code == 201, r.text
    cc = r.json()
    assert cc["code"] == "CC-100" and cc["departments"] == []
    assert client.post(CC, json={"code": "CC-100", "name": "Again"}, headers=hr(acme)).status_code == 409

    eng = acme.departments["ENG"].id
    r = client.put(f"/api/v1/org/departments/{eng}/cost-center", json={"cost_center_id": cc["id"]}, headers=hr(acme))
    assert r.status_code == 200 and r.json()["departments"][0]["id"] == str(eng)

    # Every employee can read the list (org:read); only org:changes:manage can change it.
    assert client.get(CC, headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 200
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert (
            client.post(CC, json={"code": "X1", "name": "X"}, headers=auth_headers(acme.users[role])).status_code == 403
        )

    # Another company sees none of it and cannot use it.
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(CC, headers=g).json() == []
    gdept = globex.departments["ENG"].id
    r = client.put(f"/api/v1/org/departments/{gdept}/cost-center", json={"cost_center_id": cc["id"]}, headers=g)
    assert r.status_code == 404

    # Deactivated cost centres cannot receive new departments.
    client.patch(f"{CC}/{cc['id']}", json={"status": "inactive"}, headers=hr(acme))
    fin = acme.departments["FIN"].id
    r = client.put(f"/api/v1/org/departments/{fin}/cost-center", json={"cost_center_id": cc["id"]}, headers=hr(acme))
    assert r.status_code == 422


# ------------------------------------------------------------------------- dated changes


def test_change_dated_today_is_applied_with_history_and_audit(client, db, acme):
    emp = acme.employees["outsider"]
    today = date.today().isoformat()
    r = submit(
        client,
        acme,
        [{"employee_id": str(emp.id), "effective_date": today, "department_id": str(acme.departments["ENG"].id)}],
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["applied"], body["scheduled"]) == (1, 0)
    item = body["items"][0]
    assert item["status"] == "applied" and item["previous"] == {"department_id": str(acme.departments["FIN"].id)}
    db.refresh(emp)
    assert emp.department_id == acme.departments["ENG"].id
    open_row = db.scalar(
        select(EmployeeOrgAssignment).where(
            EmployeeOrgAssignment.employee_id == emp.id, EmployeeOrgAssignment.effective_to.is_(None)
        )
    )
    assert open_row.department_id == acme.departments["ENG"].id
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"org.change_applied", "org.changes_submitted"} <= actions


def test_future_change_is_scheduled_then_applied_by_the_worker(client, db, acme, monkeypatch):
    emp = acme.employees["outsider"]
    tomorrow = date.today() + timedelta(days=1)
    r = submit(
        client,
        acme,
        [
            {
                "employee_id": str(emp.id),
                "effective_date": tomorrow.isoformat(),
                "manager_id": str(acme.employees["manager"].id),
            }
        ],
    )
    assert r.status_code == 201 and r.json()["scheduled"] == 1
    db.refresh(emp)
    assert emp.manager_id is None

    # Not yet due today.
    assert org_admin_service.apply_due(db) == {"applied": 0, "failed": 0}
    monkeypatch.setattr(org_admin_service, "company_today", lambda _db, _t: tomorrow)
    assert org_admin_service.apply_due(db) == {"applied": 1, "failed": 0}
    db.refresh(emp)
    assert emp.manager_id == acme.employees["manager"].id
    history = client.get(CHANGES, params={"employee_id": str(emp.id)}, headers=hr(acme)).json()
    assert history["total"] == 1 and history["items"][0]["status"] == "applied"


def test_scheduled_change_that_became_invalid_fails_safely(client, db, acme, monkeypatch, factory):
    emp = acme.employees["outsider"]
    new_manager = factory.employee(acme, first_name="Temp")
    tomorrow = date.today() + timedelta(days=1)
    r = submit(
        client,
        acme,
        [{"employee_id": str(emp.id), "effective_date": tomorrow.isoformat(), "manager_id": str(new_manager.id)}],
    )
    assert r.status_code == 201
    # The new manager is archived before the change date.
    from datetime import UTC, datetime

    new_manager.archived_at = datetime.now(UTC)
    db.flush()
    monkeypatch.setattr(org_admin_service, "company_today", lambda _db, _t: tomorrow)
    assert org_admin_service.apply_due(db) == {"applied": 0, "failed": 1}
    req = db.scalar(select(OrgChangeRequest).where(OrgChangeRequest.employee_id == emp.id))
    assert req.status == "failed" and "Manager not found" in req.failure_reason
    db.refresh(emp)
    assert emp.manager_id is None


def test_batch_cycle_is_refused_even_when_each_item_alone_is_valid(client, db, acme):
    a, b = acme.employees["outsider"], acme.employees["report_a1"]
    today = date.today().isoformat()
    r = submit(
        client,
        acme,
        [
            {"employee_id": str(a.id), "effective_date": today, "manager_id": str(b.id)},
            {"employee_id": str(b.id), "effective_date": today, "manager_id": str(a.id)},
        ],
    )
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["error"]["details"]}
    assert {"items.0.manager_id", "items.1.manager_id"} <= fields
    assert db.scalar(select(OrgChangeRequest.id).where(OrgChangeRequest.tenant_id == acme.org.id)) is None


@pytest.mark.parametrize(
    "item, field",
    [
        (
            {"effective_date": (date.today() - timedelta(days=1)).isoformat(), "location_id": None},
            "items.0.effective_date",
        ),
        (
            {"effective_date": date.today().isoformat(), "department_id": "00000000-0000-0000-0000-000000000001"},
            "items.0.department_id",
        ),
    ],
)
def test_backdated_and_unknown_references_are_refused(client, acme, item, field):
    r = submit(client, acme, [{"employee_id": str(acme.employees["outsider"].id), **item}])
    assert r.status_code == 422
    assert field in {d["field"] for d in r.json()["error"]["details"]}


def test_duplicates_and_empty_changes_are_refused(client, acme):
    emp = str(acme.employees["outsider"].id)
    today = date.today().isoformat()
    r = submit(client, acme, [{"employee_id": emp, "effective_date": today, "location_id": None}] * 2)
    assert r.status_code == 422
    assert (
        client.post(
            CHANGES,
            json={"reason": "x y z", "items": [{"employee_id": emp, "effective_date": today}]},
            headers=hr(acme),
        ).status_code
        == 422
    )
    # Clearing the department is not allowed (an employee keeps one).
    r = submit(client, acme, [{"employee_id": emp, "effective_date": today, "department_id": None}])
    assert r.status_code == 422


def test_cancel_only_scheduled(client, acme):
    emp = str(acme.employees["outsider"].id)
    later = (date.today() + timedelta(days=10)).isoformat()
    item = submit(client, acme, [{"employee_id": emp, "effective_date": later, "location_id": None}]).json()["items"][0]
    r = client.post(f"{CHANGES}/{item['id']}/cancel", headers=hr(acme))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.post(f"{CHANGES}/{item['id']}/cancel", headers=hr(acme)).status_code == 409
    # A second change for the same date is possible after cancelling.
    assert submit(client, acme, [{"employee_id": emp, "effective_date": later, "location_id": None}]).status_code == 201
    assert submit(client, acme, [{"employee_id": emp, "effective_date": later, "location_id": None}]).status_code == 422


def test_rbac_and_tenant_isolation(client, acme, globex):
    emp = str(acme.employees["outsider"].id)
    item = [{"employee_id": emp, "effective_date": date.today().isoformat(), "location_id": None}]
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE, R.PAYROLL_ADMIN):
        h = auth_headers(acme.users[role])
        assert submit(client, acme, item, headers=h).status_code == 403
        assert client.get(CHANGES, headers=h).status_code == 403
    # Another company cannot move this company's employee, nor see its history.
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    r = submit(client, acme, item, headers=g)
    assert r.status_code == 422 and r.json()["error"]["details"][0]["message"] == "Employee not found"
    submit(client, acme, item)
    assert client.get(CHANGES, headers=g).json()["total"] == 0
