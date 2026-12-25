"""User administration: listing, details, role changes, deactivation, unlock and the role catalogue."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import ROLE_PERMISSIONS, TENANT_PERMISSIONS, TENANT_ROLES, Perm, RoleCode
from app.models import AuditLog, RefreshToken
from app.services.role_service import system_role_id
from tests.conftest import PASSWORD, auth_headers

R = RoleCode


def login(client, user):
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD}, headers=user.test_host)
    assert r.status_code == 200
    return r


class TestListUsers:
    def test_lists_only_own_organisation(self, client, acme, globex):
        body = client.get("/api/v1/company/users", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json()
        assert body["total"] == len(acme.users)
        assert {u["email"] for u in body["items"]} == {u.email for u in acme.users.values()}
        assert all(u["employee"]["full_name"] for u in body["items"])
        assert all(u["status"] == "active" for u in body["items"])

    def test_search_filter_and_pagination(self, client, db, acme):
        h = auth_headers(acme.users[R.COMPANY_ADMIN])
        by_name = client.get("/api/v1/company/users", params={"q": "maya"}, headers=h).json()
        assert [u["role"]["code"] for u in by_name["items"]] == ["manager"]
        finance = system_role_id(db, R.FINANCE)
        by_role = client.get("/api/v1/company/users", params={"role_id": finance}, headers=h).json()
        assert by_role["total"] == 1 and by_role["items"][0]["role"]["name"] == "Finance / Accounts"
        page = client.get("/api/v1/company/users", params={"page_size": 2, "page": 2}, headers=h).json()
        assert len(page["items"]) == 2 and page["pages"] == 4

    def test_filter_by_status_and_department(self, client, db, acme):
        h = auth_headers(acme.users[R.COMPANY_ADMIN])
        target = acme.users[R.FINANCE]
        client.post(f"/api/v1/company/users/{target.id}/deactivate", json={}, headers=h)
        deactivated = client.get("/api/v1/company/users", params={"status": "deactivated"}, headers=h).json()
        assert [u["id"] for u in deactivated["items"]] == [str(target.id)]
        active = client.get("/api/v1/company/users", params={"status": "active"}, headers=h).json()
        assert active["total"] == len(acme.users) - 1
        dept = acme.departments["ENG"]
        by_dept = client.get("/api/v1/company/users", params={"department_id": str(dept.id)}, headers=h).json()
        assert by_dept["total"] >= 1 and all(u["department"]["id"] == str(dept.id) for u in by_dept["items"])

    def test_sorting(self, client, acme):
        h = auth_headers(acme.users[R.COMPANY_ADMIN])
        asc = client.get("/api/v1/company/users", params={"sort": "email", "page_size": 100}, headers=h).json()
        desc = client.get(
            "/api/v1/company/users", params={"sort": "email", "order": "desc", "page_size": 100}, headers=h
        ).json()
        emails = [u["email"] for u in asc["items"]]
        assert emails == sorted(emails) and [u["email"] for u in desc["items"]] == emails[::-1]

    def test_search_treats_wildcards_literally(self, client, acme):
        h = auth_headers(acme.users[R.COMPANY_ADMIN])
        assert client.get("/api/v1/company/users", params={"q": "%"}, headers=h).json()["total"] == 0

    def test_can_manage_flag_follows_delegation(self, client, acme):
        hr = acme.users[R.HR_ADMIN]
        items = client.get("/api/v1/company/users", params={"page_size": 100}, headers=auth_headers(hr)).json()["items"]
        flags = {u["role"]["code"]: u["can_manage"] for u in items}
        assert flags["company_admin"] is False  # has permissions HR Admin lacks
        assert flags["finance"] is False  # billing:read, which HR Admin does not hold
        assert flags["hr_admin"] is False  # the caller themself
        assert flags["employee"] is flags["manager"] is flags["hr_executive"] is True
        # Separation of duties: HR Admin holds no payroll permissions, so cannot manage Payroll Admins.
        assert flags["payroll_admin"] is False

    @pytest.mark.parametrize("role", [R.HR_EXECUTIVE, R.PAYROLL_ADMIN, R.MANAGER, R.FINANCE, R.EMPLOYEE])
    def test_requires_users_read(self, client, acme, role):
        assert client.get("/api/v1/company/users", headers=auth_headers(acme.users[role])).status_code == 403

    def test_list_never_exposes_secrets(self, client, acme):
        r = client.get("/api/v1/company/users", headers=auth_headers(acme.users[R.COMPANY_ADMIN]))
        assert "password" not in r.text and "token" not in r.text


class TestUserDetail:
    def test_detail_with_employee_teams_and_activity(self, client, db, acme):
        admin = auth_headers(acme.users[R.COMPANY_ADMIN])
        target = acme.users[R.EMPLOYEE]
        client.put(
            f"/api/v1/company/users/{target.id}/role",
            json={"role_id": system_role_id(db, R.MANAGER)},
            headers=admin,
        )
        body = client.get(f"/api/v1/company/users/{target.id}", headers=admin).json()
        assert body["role"]["code"] == "manager" and body["employee"]["id"] == str(acme.employees["me"].id)
        assert body["department"] is not None and body["location"]["name"] == "HQ"
        assert body["activity"][0]["action"] == "user.role_changed"
        assert "password" not in str(body)

    def test_other_tenant_user_is_not_found(self, client, acme, globex):
        r = client.get(
            f"/api/v1/company/users/{globex.users[R.COMPANY_ADMIN].id}",
            headers=auth_headers(acme.users[R.COMPANY_ADMIN]),
        )
        assert r.status_code == 404


class TestChangeRole:
    def put_role(self, client, actor, target, role_id):
        return client.put(
            f"/api/v1/company/users/{target.id}/role", json={"role_id": role_id}, headers=auth_headers(actor)
        )

    def test_company_admin_changes_role_and_it_is_audited(self, client, db, acme):
        target = acme.users[R.EMPLOYEE]
        r = self.put_role(client, acme.users[R.COMPANY_ADMIN], target, system_role_id(db, R.MANAGER))
        assert r.status_code == 200 and r.json()["role"]["code"] == "manager"
        log = db.scalar(select(AuditLog).where(AuditLog.action == "user.role_changed"))
        assert log.resource_id == str(target.id)
        assert log.meta == {"role": {"from": "employee", "to": "manager"}}

    def test_new_permissions_apply_to_existing_access_token(self, client, db, acme):
        target = acme.users[R.EMPLOYEE]
        h = auth_headers(target)
        assert client.get("/api/v1/employees", headers=h).status_code == 403
        self.put_role(client, acme.users[R.COMPANY_ADMIN], target, system_role_id(db, R.HR_ADMIN))
        assert client.get("/api/v1/employees", headers=h).status_code == 200

    def test_role_change_revokes_refresh_tokens(self, client, db, acme):
        target = acme.users[R.MANAGER]
        login(client, target)
        self.put_role(client, acme.users[R.HR_ADMIN], target, system_role_id(db, R.EMPLOYEE))
        tokens = db.scalars(select(RefreshToken).where(RefreshToken.user_id == target.id)).all()
        assert tokens and all(t.revoked_at is not None for t in tokens)

    def test_hr_admin_cannot_promote_to_company_admin(self, client, db, acme):
        r = self.put_role(client, acme.users[R.HR_ADMIN], acme.users[R.EMPLOYEE], system_role_id(db, R.COMPANY_ADMIN))
        assert r.status_code == 403

    def test_hr_admin_cannot_modify_company_admin(self, client, db, acme):
        r = self.put_role(client, acme.users[R.HR_ADMIN], acme.users[R.COMPANY_ADMIN], system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 403
        r = client.post(
            f"/api/v1/company/users/{acme.users[R.COMPANY_ADMIN].id}/deactivate",
            json={},
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        assert r.status_code == 403

    def test_cannot_change_own_account(self, client, db, acme):
        admin = acme.users[R.COMPANY_ADMIN]
        assert self.put_role(client, admin, admin, system_role_id(db, R.EMPLOYEE)).status_code == 403
        r = client.post(f"/api/v1/company/users/{admin.id}/deactivate", json={}, headers=auth_headers(admin))
        assert r.status_code == 403

    def test_unknown_or_platform_role_is_rejected(self, client, db, acme):
        admin, target = acme.users[R.COMPANY_ADMIN], acme.users[R.EMPLOYEE]
        assert self.put_role(client, admin, target, 999_999).status_code == 404
        assert self.put_role(client, admin, target, system_role_id(db, R.PLATFORM_OWNER)).status_code == 404

    def test_no_op_change_writes_no_audit_entry(self, client, db, acme):
        target = acme.users[R.EMPLOYEE]
        r = self.put_role(client, acme.users[R.COMPANY_ADMIN], target, system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 200
        assert db.scalar(select(AuditLog).where(AuditLog.resource_type == "user")) is None

    def test_last_company_admin_is_protected(self, client, db, acme):
        first = acme.users[R.COMPANY_ADMIN]
        # A custom role with every company permission may manage admins...
        r = client.post(
            "/api/v1/company/roles",
            json={"name": "Owner deputy", "permissions": sorted(p.value for p in TENANT_PERMISSIONS)},
            headers=auth_headers(first),
        )
        assert r.status_code == 201
        deputy = acme.users[R.HR_ADMIN]
        assert self.put_role(client, first, deputy, r.json()["id"]).status_code == 200
        # ...but cannot remove the company's last active Company Admin.
        r = client.post(f"/api/v1/company/users/{first.id}/deactivate", json={}, headers=auth_headers(deputy))
        assert r.status_code == 409 and r.json()["error"]["code"] == "last_admin"
        r = self.put_role(client, deputy, first, system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 409


class TestDeactivate:
    def test_deactivated_user_is_locked_out_immediately(self, client, db, acme):
        target = acme.users[R.EMPLOYEE]
        login(client, target)
        h = auth_headers(target)
        r = client.post(
            f"/api/v1/company/users/{target.id}/deactivate",
            json={"reason": "Left the company"},
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        assert r.status_code == 200 and r.json()["status"] == "deactivated"
        assert client.get("/api/v1/auth/me", headers=h).status_code == 401
        xhr = {"X-Requested-With": "XMLHttpRequest", **target.test_host}
        assert client.post("/api/v1/auth/refresh", headers=xhr).status_code == 401
        log = db.scalar(select(AuditLog).where(AuditLog.action == "user.deactivated"))
        assert log.meta == {"status": {"from": "active", "to": "deactivated"}, "reason": "Left the company"}

    def test_reactivation(self, client, acme):
        target = acme.users[R.EMPLOYEE]
        h = auth_headers(acme.users[R.HR_ADMIN])
        client.post(f"/api/v1/company/users/{target.id}/deactivate", json={}, headers=h)
        r = client.post(f"/api/v1/company/users/{target.id}/reactivate", headers=h)
        assert r.status_code == 200 and r.json()["status"] == "active"
        assert client.get("/api/v1/auth/me", headers=auth_headers(target)).status_code == 200

    def test_cannot_reactivate_user_of_archived_employee(self, client, acme):
        h = auth_headers(acme.users[R.HR_ADMIN])
        me = acme.employees["me"]
        assert client.delete(f"/api/v1/employees/{me.id}", headers=h).status_code == 204
        r = client.post(f"/api/v1/company/users/{acme.users[R.EMPLOYEE].id}/reactivate", headers=h)
        assert r.status_code == 409

    @pytest.mark.parametrize("role", [R.HR_EXECUTIVE, R.MANAGER, R.EMPLOYEE])
    def test_requires_users_deactivate(self, client, acme, role):
        r = client.post(
            f"/api/v1/company/users/{acme.users[R.FINANCE].id}/deactivate",
            json={},
            headers=auth_headers(acme.users[role]),
        )
        assert r.status_code == 403


class TestLockout:
    def test_repeated_failures_lock_the_account_and_admin_unlocks(self, client, db, acme, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "account_lock_threshold", 3)
        target = acme.users[R.EMPLOYEE]
        for _ in range(3):
            r = client.post(
                "/api/v1/auth/login",
                json={"email": target.email, "password": "wrong-Passw0rd"},
                headers=target.test_host,
            )
            assert r.status_code == 401
        db.refresh(target)
        assert target.locked_until is not None
        # The lock is only revealed to someone who knows the password.
        r = client.post(
            "/api/v1/auth/login", json={"email": target.email, "password": PASSWORD}, headers=target.test_host
        )
        assert r.status_code == 423 and r.json()["error"]["code"] == "account_locked"
        admin = auth_headers(acme.users[R.COMPANY_ADMIN])
        listed = client.get("/api/v1/company/users", params={"status": "locked"}, headers=admin).json()
        assert [u["id"] for u in listed["items"]] == [str(target.id)]
        r = client.post(f"/api/v1/company/users/{target.id}/unlock", headers=admin)
        assert r.status_code == 200 and r.json()["status"] == "active"
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "user.locked")) is not None
        login(client, target)

    def test_lock_expires(self, client, db, acme):
        target = acme.users[R.EMPLOYEE]
        target.locked_until = datetime.now(UTC) - timedelta(seconds=1)
        db.flush()
        login(client, target)


class TestRoleCatalogue:
    def test_lists_system_roles_with_permissions(self, client, acme):
        roles = client.get("/api/v1/company/roles", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
        assert [r["code"] for r in roles] == [r.value for r in TENANT_ROLES]
        assert all(r["is_system"] for r in roles)
        for r in roles:
            detail = client.get(f"/api/v1/company/roles/{r['id']}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
            assert set(detail["permissions"]) == {p.value for p in ROLE_PERMISSIONS[RoleCode(r["code"])]}

    def test_permission_catalogue_grouped_by_module(self, client, acme):
        modules = client.get("/api/v1/company/permissions", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json()
        codes = {p["code"] for m in modules for p in m["permissions"]}
        assert codes == {p.value for p in TENANT_PERMISSIONS}
        assert all(p["description"] and p["module"] == m["module"] for m in modules for p in m["permissions"])

    def test_requires_roles_read(self, client, acme):
        assert client.get("/api/v1/company/roles", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403

    def test_least_privilege_for_sensitive_permissions(self):
        """Salary, settings, users, roles and audit stay with the roles that need them."""
        holders = lambda perm: {r for r, perms in ROLE_PERMISSIONS.items() if perm in perms}  # noqa: E731
        assert holders(Perm.ORG_SETTINGS_MANAGE) == {R.COMPANY_ADMIN}
        assert holders(Perm.ROLES_MANAGE) == {R.COMPANY_ADMIN}
        for perm in (Perm.PLATFORM_TENANTS_READ, Perm.PLATFORM_TENANTS_MANAGE, Perm.PLATFORM_AUDIT_READ):
            assert holders(perm) == {R.PLATFORM_OWNER}
        # The platform role holds no tenant permission at all.
        assert not ROLE_PERMISSIONS[R.PLATFORM_OWNER] & TENANT_PERMISSIONS
        assert holders(Perm.EMPLOYEES_READ_COMPENSATION) == {R.COMPANY_ADMIN, R.HR_ADMIN, R.PAYROLL_ADMIN}
        for perm in (Perm.USERS_INVITE, Perm.USERS_UPDATE, Perm.USERS_DEACTIVATE):
            assert holders(perm) == {R.COMPANY_ADMIN, R.HR_ADMIN}
        assert holders(Perm.AUDIT_READ) == {R.COMPANY_ADMIN, R.HR_ADMIN}
        assert holders(Perm.BILLING_MANAGE) == {R.COMPANY_ADMIN}
