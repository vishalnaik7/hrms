"""Role-based access control, enforced by the API regardless of the UI."""

import pytest

from app.core.permissions import TENANT_ROLES, RoleCode
from app.services.role_service import system_role_id
from tests.conftest import auth_headers

R = RoleCode
ALL_ROLES = list(TENANT_ROLES)


def new_employee_payload(code="NEW001", **extra):
    return {
        "employee_code": code,
        "first_name": "New",
        "last_name": "Hire",
        "work_email": f"{code.lower()}@example.com",
        "date_of_joining": "2026-01-05",
        **extra,
    }


@pytest.mark.parametrize(
    "role,expected",
    [
        (R.COMPANY_ADMIN, 200),
        (R.HR_ADMIN, 200),
        (R.HR_EXECUTIVE, 200),
        (R.PAYROLL_ADMIN, 200),
        (R.MANAGER, 200),
        (R.FINANCE, 403),
        (R.EMPLOYEE, 403),
    ],
)
def test_directory_access(client, acme, role, expected):
    assert client.get("/api/v1/employees", headers=auth_headers(acme.users[role])).status_code == expected


@pytest.mark.parametrize(
    "role,expected",
    [
        (R.COMPANY_ADMIN, 201),
        (R.HR_ADMIN, 201),
        (R.HR_EXECUTIVE, 201),
        (R.PAYROLL_ADMIN, 403),
        (R.MANAGER, 403),
        (R.FINANCE, 403),
        (R.EMPLOYEE, 403),
    ],
)
def test_create_employee_access(client, acme, role, expected):
    r = client.post("/api/v1/employees", json=new_employee_payload(), headers=auth_headers(acme.users[role]))
    assert r.status_code == expected


@pytest.mark.parametrize(
    "role,expected",
    [
        (R.COMPANY_ADMIN, 200),
        (R.HR_ADMIN, 200),
        (R.HR_EXECUTIVE, 200),
        (R.PAYROLL_ADMIN, 403),
        (R.MANAGER, 403),
        (R.FINANCE, 403),
        (R.EMPLOYEE, 403),
    ],
)
def test_update_employee_access(client, acme, role, expected):
    emp = acme.employees["outsider"]
    r = client.patch(
        f"/api/v1/employees/{emp.id}",
        json={"version": emp.version, "phone": "+91 98765 43210"},
        headers=auth_headers(acme.users[role]),
    )
    assert r.status_code == expected


@pytest.mark.parametrize(
    "role,expected",
    [
        (R.COMPANY_ADMIN, 204),
        (R.HR_ADMIN, 204),
        (R.HR_EXECUTIVE, 403),
        (R.PAYROLL_ADMIN, 403),
        (R.MANAGER, 403),
        (R.FINANCE, 403),
        (R.EMPLOYEE, 403),
    ],
)
def test_archive_employee_access(client, acme, role, expected):
    r = client.delete(f"/api/v1/employees/{acme.employees['outsider'].id}", headers=auth_headers(acme.users[role]))
    assert r.status_code == expected


@pytest.mark.parametrize(
    "role,org_dash,team_dash,audit",
    [
        (R.COMPANY_ADMIN, 200, 200, 200),
        (R.HR_ADMIN, 200, 200, 200),
        (R.HR_EXECUTIVE, 200, 403, 403),
        (R.PAYROLL_ADMIN, 200, 403, 403),
        (R.MANAGER, 403, 200, 403),
        (R.FINANCE, 403, 403, 403),
        (R.EMPLOYEE, 403, 403, 403),
    ],
)
def test_dashboard_and_audit_access(client, acme, role, org_dash, team_dash, audit):
    h = auth_headers(acme.users[role])
    assert client.get("/api/v1/dashboard/company", headers=h).status_code == org_dash
    assert client.get("/api/v1/dashboard/team", headers=h).status_code == team_dash
    assert client.get("/api/v1/audit-logs", headers=h).status_code == audit
    assert client.get("/api/v1/dashboard/me", headers=h).status_code == 200


@pytest.mark.parametrize(
    "role,expected",
    [(R.COMPANY_ADMIN, 201), (R.HR_ADMIN, 201), (R.HR_EXECUTIVE, 403), (R.FINANCE, 403), (R.EMPLOYEE, 403)],
)
def test_org_structure_management(client, acme, role, expected):
    h = auth_headers(acme.users[role])
    assert client.get("/api/v1/org/departments", headers=h).status_code == 200
    r = client.post("/api/v1/org/departments", json={"name": "Legal", "code": "LEG"}, headers=h)
    assert r.status_code == expected


class TestRowLevelScope:
    def test_manager_sees_direct_and_indirect_reports_only(self, client, acme):
        h = auth_headers(acme.users[R.MANAGER])
        names = {e["full_name"] for e in client.get("/api/v1/employees", headers=h).json()["items"]}
        assert names == {"Maya Manager", "Ravi Report", "Indira Indirect", "Esha Employee"}
        assert client.get(f"/api/v1/employees/{acme.employees['report_a1'].id}", headers=h).status_code == 200
        assert client.get(f"/api/v1/employees/{acme.employees['outsider'].id}", headers=h).status_code == 404

    def test_manager_cannot_widen_scope_with_filters(self, client, acme):
        h = auth_headers(acme.users[R.MANAGER])
        r = client.get("/api/v1/employees", params={"department_id": str(acme.departments["FIN"].id)}, headers=h)
        assert r.json()["total"] == 0

    def test_employee_sees_only_self(self, client, acme):
        h = auth_headers(acme.users[R.EMPLOYEE])
        assert client.get(f"/api/v1/employees/{acme.employees['me'].id}", headers=h).status_code == 200
        assert client.get(f"/api/v1/employees/{acme.employees['manager'].id}", headers=h).status_code == 404
        assert client.get("/api/v1/employees/me", headers=h).json()["full_name"] == "Esha Employee"


class TestCompensation:
    def _ctc(self, client, user, emp):
        body = client.get(f"/api/v1/employees/{emp.id}", headers=auth_headers(user)).json()
        return body["annual_ctc"], body["compensation_visible"]

    @pytest.mark.parametrize("role", [R.COMPANY_ADMIN, R.HR_ADMIN, R.PAYROLL_ADMIN])
    def test_visible_to_privileged_roles(self, client, acme, role):
        assert self._ctc(client, acme.users[role], acme.employees["outsider"]) == ("1200000.00", True)

    @pytest.mark.parametrize("role", [R.HR_EXECUTIVE, R.MANAGER])
    def test_hidden_from_other_roles(self, client, acme, role):
        assert self._ctc(client, acme.users[role], acme.employees["report_a"]) == (None, False)

    def test_employee_sees_own_salary(self, client, acme):
        assert self._ctc(client, acme.users[R.EMPLOYEE], acme.employees["me"]) == ("900000.00", True)

    def test_hr_executive_cannot_set_or_change_salary(self, client, acme):
        h = auth_headers(acme.users[R.HR_EXECUTIVE])
        r = client.post("/api/v1/employees", json=new_employee_payload(annual_ctc="500000"), headers=h)
        assert r.status_code == 403
        emp = acme.employees["outsider"]
        r = client.patch(f"/api/v1/employees/{emp.id}", json={"version": emp.version, "annual_ctc": "1"}, headers=h)
        assert r.status_code == 403


class TestSelfService:
    def test_employee_can_update_own_contact_details(self, client, acme):
        me = acme.employees["me"]
        r = client.patch(
            "/api/v1/employees/me",
            headers=auth_headers(acme.users[R.EMPLOYEE]),
            json={"version": me.version, "phone": "+91 99999 11111", "address": "12 MG Road"},
        )
        assert r.status_code == 200
        assert r.json()["phone"] == "+91 99999 11111"

    @pytest.mark.parametrize(
        "field,value",
        [("first_name", "Hacker"), ("annual_ctc", "99999999"), ("status", "active"), ("manager_id", None)],
    )
    def test_employee_cannot_update_protected_fields(self, client, acme, field, value):
        me = acme.employees["me"]
        r = client.patch(
            "/api/v1/employees/me",
            headers=auth_headers(acme.users[R.EMPLOYEE]),
            json={"version": me.version, field: value},
        )
        assert r.status_code == 422


class TestGrantingAccess:
    """Inviting users: nobody can grant a role with permissions they do not hold."""

    def invite(self, client, actor, email, role_id, **extra):
        return client.post(
            "/api/v1/company/invitations",
            headers=auth_headers(actor),
            json={"email": email, "role_id": role_id, **extra},
        )

    def test_hr_admin_cannot_invite_company_admin(self, client, db, acme):
        target = acme.employees["outsider"]
        hr = acme.users[R.HR_ADMIN]
        r = self.invite(client, hr, target.work_email, system_role_id(db, R.COMPANY_ADMIN), employee_id=str(target.id))
        assert r.status_code == 403
        r = self.invite(client, hr, target.work_email, system_role_id(db, R.EMPLOYEE), employee_id=str(target.id))
        assert r.status_code == 201 and r.json()["email"] == target.work_email

    def test_assignable_roles_follow_delegation(self, client, acme):
        def codes(user):
            r = client.get("/api/v1/company/users/assignable-roles", headers=auth_headers(user))
            return {x["code"] for x in r.json()}

        hr, admin = codes(acme.users[R.HR_ADMIN]), codes(acme.users[R.COMPANY_ADMIN])
        assert "company_admin" not in hr and "finance" not in hr and "manager" in hr
        assert admin == {r.value for r in TENANT_ROLES}
        assert "platform_owner" not in admin

    def test_cannot_invite_second_user_for_employee(self, client, db, acme):
        me = acme.employees["me"]
        r = self.invite(
            client,
            acme.users[R.COMPANY_ADMIN],
            "other@acme.example.com",
            system_role_id(db, R.EMPLOYEE),
            employee_id=str(me.id),
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "employee_has_user"

    def test_platform_role_cannot_be_granted_inside_a_company(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        platform = system_role_id(db, R.PLATFORM_OWNER)
        assert self.invite(client, admin, "x@acme.example.com", platform).status_code == 404
        r = client.put(
            f"/api/v1/company/users/{acme.users[R.EMPLOYEE].id}/role",
            json={"role_id": platform},
            headers=auth_headers(admin),
        )
        assert r.status_code == 404
