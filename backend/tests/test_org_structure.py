"""Organisation structure: departments (hierarchy, heads, deactivation), locations, teams,
designations, reporting lines and assignment history."""

import uuid

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, EmployeeOrgAssignment, TeamMembership
from tests.conftest import auth_headers

R = RoleCode


@pytest.fixture
def admin(acme):
    return auth_headers(acme.users[R.COMPANY_ADMIN])


def create_dept(client, h, name, code, **kw):
    r = client.post("/api/v1/org/departments", json={"name": name, "code": code, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


class TestDepartments:
    def test_create_with_parent_and_head_and_list_tree(self, client, db, acme, admin):
        eng = acme.departments["ENG"]
        head = acme.employees["manager"]
        platform = create_dept(
            client,
            admin,
            "Platform",
            "PLT",
            parent_department_id=str(eng.id),
            head_employee_id=str(head.id),
            description="Core platform",
        )
        assert platform["parent"]["name"] == "Engineering" and platform["head"]["full_name"] == "Maya Manager"
        roots = client.get("/api/v1/org/departments", params={"roots": True}, headers=admin).json()
        assert {d["code"] for d in roots} == {"ENG", "FIN"}
        eng_row = next(d for d in roots if d["code"] == "ENG")
        assert eng_row["child_count"] == 1 and eng_row["employee_count"] >= 1
        children = client.get("/api/v1/org/departments", params={"parent_id": str(eng.id)}, headers=admin).json()
        assert [d["code"] for d in children] == ["PLT"]
        log = db.scalar(select(AuditLog).where(AuditLog.action == "department.created"))
        assert log.meta["name"] == {"from": None, "to": "Platform"}

    def test_duplicate_name_or_code_conflicts(self, client, admin):
        r = client.post("/api/v1/org/departments", json={"name": "Engineering", "code": "ENG2"}, headers=admin)
        assert r.status_code == 409
        r = client.post("/api/v1/org/departments", json={"name": "Other", "code": "ENG"}, headers=admin)
        assert r.status_code == 409

    def test_cycles_are_refused(self, client, acme, admin):
        a = create_dept(client, admin, "A", "A")
        b = create_dept(client, admin, "B", "B", parent_department_id=a["id"])
        c = create_dept(client, admin, "C", "C", parent_department_id=b["id"])
        for parent in (c["id"], b["id"], a["id"]):
            r = client.patch(f"/api/v1/org/departments/{a['id']}", json={"parent_department_id": parent}, headers=admin)
            assert r.status_code == 422, parent
        # Moving to an unrelated branch is fine.
        r = client.patch(
            f"/api/v1/org/departments/{c['id']}",
            json={"parent_department_id": str(acme.departments["FIN"].id)},
            headers=admin,
        )
        assert r.status_code == 200 and r.json()["parent"]["name"] == "Finance"

    def test_parent_and_head_must_belong_to_the_company(self, client, admin, globex):
        r = client.post(
            "/api/v1/org/departments",
            json={"name": "X", "code": "X", "parent_department_id": str(globex.departments["ENG"].id)},
            headers=admin,
        )
        assert r.status_code == 422
        r = client.post(
            "/api/v1/org/departments",
            json={"name": "Y", "code": "Y", "head_employee_id": str(globex.employees["someone"].id)},
            headers=admin,
        )
        assert r.status_code == 422

    def test_deactivation_rules(self, client, acme, admin):
        eng = acme.departments["ENG"]
        r = client.patch(f"/api/v1/org/departments/{eng.id}", json={"status": "inactive"}, headers=admin)
        assert r.status_code == 409 and r.json()["error"]["code"] == "department_in_use"
        empty = create_dept(client, admin, "Empty", "EMP")
        child = create_dept(client, admin, "Child", "CHD", parent_department_id=empty["id"])
        r = client.patch(f"/api/v1/org/departments/{empty['id']}", json={"status": "inactive"}, headers=admin)
        assert r.status_code == 409  # has an active sub-department
        assert (
            client.patch(
                f"/api/v1/org/departments/{child['id']}", json={"status": "inactive"}, headers=admin
            ).status_code
            == 200
        )
        r = client.patch(f"/api/v1/org/departments/{empty['id']}", json={"status": "inactive"}, headers=admin)
        assert r.status_code == 200 and r.json()["status"] == "inactive"
        # A child cannot be reactivated under an inactive parent.
        r = client.patch(f"/api/v1/org/departments/{child['id']}", json={"status": "active"}, headers=admin)
        assert r.status_code == 409

    def test_inactive_department_cannot_receive_new_employees(self, client, acme, admin):
        empty = create_dept(client, admin, "Closed", "CLS")
        client.patch(f"/api/v1/org/departments/{empty['id']}", json={"status": "inactive"}, headers=admin)
        emp = acme.employees["outsider"]
        r = client.patch(
            f"/api/v1/employees/{emp.id}", json={"version": emp.version, "department_id": empty["id"]}, headers=admin
        )
        assert r.status_code == 422

    @pytest.mark.parametrize("role,expected", [(R.HR_ADMIN, 201), (R.HR_EXECUTIVE, 403), (R.MANAGER, 403)])
    def test_permission(self, client, acme, role, expected):
        r = client.post(
            "/api/v1/org/departments", json={"name": "Ops", "code": "OPS"}, headers=auth_headers(acme.users[role])
        )
        assert r.status_code == expected

    def test_every_member_can_read(self, client, acme):
        r = client.get("/api/v1/org/departments", headers=auth_headers(acme.users[R.EMPLOYEE]))
        assert r.status_code == 200 and len(r.json()) == 2


class TestLocations:
    def test_create_and_switch_primary(self, client, db, acme, admin):
        r = client.post(
            "/api/v1/org/locations",
            json={
                "name": "Pune",
                "code": "PUN",
                "city": "Pune",
                "region": "Maharashtra",
                "postal_code": "411001",
                "timezone": "Asia/Kolkata",
                "is_primary": True,
            },
            headers=admin,
        )
        assert r.status_code == 201 and r.json()["is_primary"] is True
        rows = client.get("/api/v1/org/locations", headers=admin).json()
        assert [x["code"] for x in rows if x["is_primary"]] == ["PUN"]
        hq = next(x for x in rows if x["code"] == "HQ")
        assert hq["employee_count"] == len(acme.employees) + len(acme.users) - 2  # fixture users with own records

    def test_invalid_timezone(self, client, admin):
        r = client.post(
            "/api/v1/org/locations", json={"name": "X", "code": "X", "timezone": "Mars/Base"}, headers=admin
        )
        assert r.status_code == 422

    def test_cannot_deactivate_primary_or_occupied(self, client, acme, admin):
        hq = acme.location
        r = client.patch(f"/api/v1/org/locations/{hq.id}", json={"status": "inactive"}, headers=admin)
        assert r.status_code == 409
        spare = client.post("/api/v1/org/locations", json={"name": "Spare", "code": "SPR"}, headers=admin).json()
        r = client.patch(f"/api/v1/org/locations/{spare['id']}", json={"status": "inactive"}, headers=admin)
        assert r.status_code == 200 and r.json()["status"] == "inactive"
        r = client.patch(f"/api/v1/org/locations/{spare['id']}", json={"is_primary": True}, headers=admin)
        assert r.status_code == 409

    def test_requires_locations_permission(self, client, acme):
        r = client.post(
            "/api/v1/org/locations", json={"name": "X", "code": "X"}, headers=auth_headers(acme.users[R.HR_EXECUTIVE])
        )
        assert r.status_code == 403


class TestTeams:
    def test_team_lifecycle(self, client, db, acme, admin):
        lead = acme.employees["manager"]
        r = client.post(
            "/api/v1/org/teams",
            json={
                "name": "Payments",
                "department_id": str(acme.departments["ENG"].id),
                "lead_employee_id": str(lead.id),
            },
            headers=admin,
        )
        assert r.status_code == 201
        team = r.json()
        assert team["lead"]["id"] == str(lead.id) and team["member_count"] == 1  # the lead joins
        members = [acme.employees["me"].id, acme.employees["report_a"].id]
        r = client.post(
            f"/api/v1/org/teams/{team['id']}/members", json={"employee_ids": [str(m) for m in members]}, headers=admin
        )
        assert r.status_code == 200 and r.json()["member_count"] == 3
        # Adding again is idempotent.
        r = client.post(
            f"/api/v1/org/teams/{team['id']}/members", json={"employee_ids": [str(members[0])]}, headers=admin
        )
        assert r.json()["member_count"] == 3
        listed = client.get(f"/api/v1/org/teams/{team['id']}/members", headers=admin).json()
        assert {m["employee"]["id"] for m in listed} == {str(lead.id), *(str(m) for m in members)}
        r = client.delete(f"/api/v1/org/teams/{team['id']}/members/{members[0]}", headers=admin)
        assert r.status_code == 204
        ended = db.scalar(select(TeamMembership).where(TeamMembership.employee_id == members[0]))
        assert ended.ended_at is not None  # history kept
        # Re-joining creates a new open membership next to the ended one.
        client.post(f"/api/v1/org/teams/{team['id']}/members", json={"employee_ids": [str(members[0])]}, headers=admin)
        assert len(db.scalars(select(TeamMembership).where(TeamMembership.employee_id == members[0])).all()) == 2

    def test_members_must_belong_to_the_company(self, client, acme, admin, globex):
        team = client.post("/api/v1/org/teams", json={"name": "Ops"}, headers=admin).json()
        r = client.post(
            f"/api/v1/org/teams/{team['id']}/members",
            json={"employee_ids": [str(globex.employees["someone"].id)]},
            headers=admin,
        )
        assert r.status_code == 422

    def test_inactive_team_refuses_members(self, client, acme, admin):
        team = client.post("/api/v1/org/teams", json={"name": "Old"}, headers=admin).json()
        client.patch(f"/api/v1/org/teams/{team['id']}", json={"status": "inactive"}, headers=admin)
        r = client.post(
            f"/api/v1/org/teams/{team['id']}/members",
            json={"employee_ids": [str(acme.employees["me"].id)]},
            headers=admin,
        )
        assert r.status_code == 409

    def test_archiving_an_employee_ends_team_memberships(self, client, db, acme, admin):
        team = client.post("/api/v1/org/teams", json={"name": "Temp"}, headers=admin).json()
        outsider = acme.employees["outsider"]
        client.post(f"/api/v1/org/teams/{team['id']}/members", json={"employee_ids": [str(outsider.id)]}, headers=admin)
        assert client.delete(f"/api/v1/employees/{outsider.id}", headers=admin).status_code == 204
        membership = db.scalar(select(TeamMembership).where(TeamMembership.employee_id == outsider.id))
        assert membership.ended_at is not None


class TestReportingAndHistory:
    def test_org_chart_levels(self, client, acme, admin):
        top = client.get("/api/v1/org/chart", headers=admin).json()
        manager = next(n for n in top if n["employee"]["id"] == str(acme.employees["manager"].id))
        assert manager["direct_report_count"] == 2
        reports = client.get(
            "/api/v1/org/chart", params={"manager_id": str(acme.employees["manager"].id)}, headers=admin
        ).json()
        assert {n["employee"]["id"] for n in reports} == {
            str(acme.employees["me"].id),
            str(acme.employees["report_a"].id),
        }

    def test_org_chart_requires_directory_access(self, client, acme):
        assert client.get("/api/v1/org/chart", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403

    def test_assignment_history_records_changes(self, client, db, acme, admin):
        emp = acme.employees["outsider"]
        r = client.patch(
            f"/api/v1/employees/{emp.id}",
            json={"version": emp.version, "manager_id": str(acme.employees["manager"].id)},
            headers=admin,
        )
        assert r.status_code == 200
        history = client.get(f"/api/v1/org/employees/{emp.id}/assignments", headers=admin).json()
        assert history[0]["manager"]["id"] == str(acme.employees["manager"].id) and history[0]["effective_to"] is None
        rows = db.scalars(select(EmployeeOrgAssignment).where(EmployeeOrgAssignment.employee_id == emp.id)).all()
        assert sum(1 for r in rows if r.effective_to is None) == 1

    def test_reporting_cycles_are_refused(self, client, acme, admin):
        manager = acme.employees["manager"]
        r = client.patch(
            f"/api/v1/employees/{manager.id}",
            json={"version": manager.version, "manager_id": str(acme.employees["report_a1"].id)},
            headers=admin,
        )
        assert r.status_code == 422

    def test_history_of_other_tenant_employee_is_not_found(self, client, admin, globex):
        r = client.get(f"/api/v1/org/employees/{globex.employees['someone'].id}/assignments", headers=admin)
        assert r.status_code == 404
        r = client.get(f"/api/v1/org/employees/{uuid.uuid4()}/assignments", headers=admin)
        assert r.status_code == 404


class TestDesignations:
    def test_update_designation(self, client, acme, admin):
        r = client.patch(
            f"/api/v1/org/designations/{acme.designation.id}",
            json={"title": "Software Engineer", "level": 2},
            headers=admin,
        )
        assert r.status_code == 200 and r.json()["title"] == "Software Engineer"
