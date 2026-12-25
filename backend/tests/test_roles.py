"""Custom roles and privilege-escalation protection."""

import pytest
from sqlalchemy import select

from app.core.permissions import TENANT_PERMISSIONS, RoleCode, can_delegate
from app.models import AuditLog, Role
from app.services.role_service import system_role_id
from tests.conftest import auth_headers

R = RoleCode


def create_role(client, actor, name, permissions, **extra):
    return client.post(
        "/api/v1/company/roles", json={"name": name, "permissions": permissions, **extra}, headers=auth_headers(actor)
    )


class TestDelegationRule:
    def test_can_delegate(self):
        assert can_delegate({"org:read", "users:read"}, {"org:read"})
        assert not can_delegate({"org:read"}, {"org:read", "users:read"})
        # Platform permissions are never delegable inside a company.
        assert not can_delegate({"platform:tenants:read"}, {"platform:tenants:read"})


class TestCustomRoles:
    def test_create_edit_clone_deactivate(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        r = create_role(client, admin, "Recruiter", ["employees:read:all", "employees:create"], description="Hiring")
        assert r.status_code == 201
        role = r.json()
        assert role["is_system"] is False and role["code"].startswith("c_") and role["can_edit"] is True
        r = client.patch(
            f"/api/v1/company/roles/{role['id']}",
            json={"permissions": ["employees:read:all", "employees:create", "org:read"]},
            headers=auth_headers(admin),
        )
        assert r.status_code == 200 and "org:read" in r.json()["permissions"]
        log = db.scalar(select(AuditLog).where(AuditLog.action == "role.updated"))
        assert log.meta == {"permissions": {"added": ["org:read"], "removed": []}}

        clone = client.post(
            f"/api/v1/company/roles/{role['id']}/clone", json={"name": "Senior Recruiter"}, headers=auth_headers(admin)
        )
        assert clone.status_code == 201 and set(clone.json()["permissions"]) == set(r.json()["permissions"])

        r = client.put(
            f"/api/v1/company/roles/{role['id']}/status", json={"status": "inactive"}, headers=auth_headers(admin)
        )
        assert r.status_code == 200 and r.json()["status"] == "inactive"
        # Inactive roles cannot be assigned.
        r = client.put(
            f"/api/v1/company/users/{acme.users[R.EMPLOYEE].id}/role",
            json={"role_id": role["id"]},
            headers=auth_headers(admin),
        )
        assert r.status_code == 404

    def test_clone_a_system_role_to_customise_it(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        hr = system_role_id(db, R.HR_ADMIN)
        r = client.post(
            f"/api/v1/company/roles/{hr}/clone", json={"name": "HR without salaries"}, headers=auth_headers(admin)
        )
        assert r.status_code == 201
        role = r.json()
        perms = [p for p in role["permissions"] if "compensation" not in p]
        r = client.patch(
            f"/api/v1/company/roles/{role['id']}", json={"permissions": perms}, headers=auth_headers(admin)
        )
        assert r.status_code == 200 and not any("compensation" in p for p in r.json()["permissions"])

    def test_system_roles_cannot_be_changed(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        emp = system_role_id(db, R.EMPLOYEE)
        r = client.patch(f"/api/v1/company/roles/{emp}", json={"name": "Staff"}, headers=auth_headers(admin))
        assert r.status_code == 403
        r = client.put(f"/api/v1/company/roles/{emp}/status", json={"status": "inactive"}, headers=auth_headers(admin))
        assert r.status_code == 403

    def test_cannot_deactivate_an_assigned_role(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        role = create_role(client, admin, "Assigned", ["employees:read:self"]).json()
        client.put(
            f"/api/v1/company/users/{acme.users[R.EMPLOYEE].id}/role",
            json={"role_id": role["id"]},
            headers=auth_headers(admin),
        )
        r = client.put(
            f"/api/v1/company/roles/{role['id']}/status", json={"status": "inactive"}, headers=auth_headers(admin)
        )
        assert r.status_code == 409 and r.json()["error"]["details"]["members"] == 1

    def test_validation(self, client, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        assert create_role(client, admin, "Bad", ["no:such:permission"]).status_code == 422
        assert create_role(client, admin, "Platformish", ["platform:tenants:read"]).status_code == 422
        # Names are unique per company, including system role names.
        assert create_role(client, admin, "Manager", ["org:read"]).status_code == 409
        assert create_role(client, admin, "Dup", ["org:read"]).status_code == 201
        assert create_role(client, admin, "dup", ["org:read"]).status_code == 409

    def test_custom_role_grants_exactly_its_permissions(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        role = create_role(
            client, admin, "Directory viewer", ["employees:read:all", "employees:read:self", "org:read"]
        ).json()
        target = acme.users[R.EMPLOYEE]
        client.put(f"/api/v1/company/users/{target.id}/role", json={"role_id": role["id"]}, headers=auth_headers(admin))
        h = auth_headers(target)
        employees = client.get("/api/v1/employees", headers=h)
        assert employees.status_code == 200
        # Salary stays hidden without employees:read:compensation.
        detail = client.get(f"/api/v1/employees/{acme.employees['outsider'].id}", headers=h).json()
        assert detail["annual_ctc"] is None and detail["compensation_visible"] is False
        assert client.get("/api/v1/company/users", headers=h).status_code == 403
        assert client.get("/api/v1/auth/me", headers=h).json()["role"]["code"] == role["code"]

    def test_custom_roles_are_tenant_private(self, client, db, acme, globex):
        role = create_role(client, acme.users[R.COMPANY_ADMIN], "Acme only", ["org:read"]).json()
        h = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"/api/v1/company/roles/{role['id']}", headers=h).status_code == 404
        assert role["id"] not in {r["id"] for r in client.get("/api/v1/company/roles", headers=h).json()}
        r = client.put(
            f"/api/v1/company/users/{globex.users[R.COMPANY_ADMIN].id}/role", json={"role_id": role["id"]}, headers=h
        )
        assert r.status_code in (403, 404)
        r = client.post(
            "/api/v1/company/invitations", json={"email": "x@example.com", "role_id": role["id"]}, headers=h
        )
        assert r.status_code == 404
        r = client.patch(f"/api/v1/company/roles/{role['id']}", json={"name": "Hijack"}, headers=h)
        assert r.status_code == 404


class TestEscalation:
    """Nobody can obtain or hand out permissions they do not hold."""

    @pytest.fixture
    def hr(self, acme):
        return acme.users[R.HR_ADMIN]

    def test_hr_admin_cannot_manage_roles(self, client, hr):
        assert create_role(client, hr, "Mine", ["org:read"]).status_code == 403

    def test_role_manager_cannot_create_role_beyond_own_permissions(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        # A role manager without billing permissions.
        perms = sorted({p.value for p in TENANT_PERMISSIONS} - {"billing:manage", "billing:read"})
        mgr_role = create_role(client, admin, "Role manager", perms).json()
        target = acme.users[R.HR_ADMIN]
        client.put(
            f"/api/v1/company/users/{target.id}/role", json={"role_id": mgr_role["id"]}, headers=auth_headers(admin)
        )
        r = create_role(client, target, "Billing", ["billing:manage"])
        assert r.status_code == 403 and r.json()["error"]["details"]["permissions"] == ["billing:manage"]
        # Cannot widen an existing role either, nor edit their own role.
        low = create_role(client, admin, "Low", ["org:read"]).json()
        r = client.patch(
            f"/api/v1/company/roles/{low['id']}",
            json={"permissions": ["org:read", "billing:read"]},
            headers=auth_headers(target),
        )
        assert r.status_code == 403
        r = client.patch(
            f"/api/v1/company/roles/{mgr_role['id']}",
            json={"permissions": perms + ["billing:manage"]},
            headers=auth_headers(target),
        )
        assert r.status_code == 403
        # Cannot assign Company Admin (holds billing permissions).
        r = client.put(
            f"/api/v1/company/users/{acme.users[R.EMPLOYEE].id}/role",
            json={"role_id": system_role_id(db, R.COMPANY_ADMIN)},
            headers=auth_headers(target),
        )
        assert r.status_code == 403
        # And cannot edit a role that holds more than they do.
        r = client.patch(
            f"/api/v1/company/roles/{system_role_id(db, R.FINANCE)}",
            json={"name": "Finance x"},
            headers=auth_headers(target),
        )
        assert r.status_code == 403

    def test_user_with_users_update_cannot_change_own_role(self, client, db, hr):
        r = client.put(
            f"/api/v1/company/users/{hr.id}/role",
            json={"role_id": system_role_id(db, R.COMPANY_ADMIN)},
            headers=auth_headers(hr),
        )
        assert r.status_code == 403

    def test_cannot_change_role_of_more_privileged_user(self, client, db, acme, hr):
        r = client.put(
            f"/api/v1/company/users/{acme.users[R.FINANCE].id}/role",
            json={"role_id": system_role_id(db, R.EMPLOYEE)},
            headers=auth_headers(hr),
        )
        assert r.status_code == 403  # Finance holds billing:read, which HR Admin lacks

    def test_role_ids_from_request_body_cannot_reach_platform_roles(self, client, db, acme):
        platform = db.scalar(select(Role.id).where(Role.code == "platform_owner"))
        r = client.post(
            f"/api/v1/company/roles/{platform}/clone",
            json={"name": "Owner copy"},
            headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
        )
        assert r.status_code == 404
