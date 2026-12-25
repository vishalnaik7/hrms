"""One company must never read, change or enumerate another company's data."""

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.core.security import create_access_token
from app.models import AuditLog
from app.services.role_service import system_role_id
from tests.conftest import PLATFORM_HOST, auth_headers


def test_directory_only_lists_own_organisation(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    body = client.get("/api/v1/employees", params={"page_size": 100}, headers=h).json()
    assert body["total"] == 2
    assert all(i["work_email"].endswith(f".{globex.org.slug}@example.com") for i in body["items"])


def test_search_does_not_leak_other_tenants(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    assert client.get("/api/v1/employees", params={"q": "Outsider"}, headers=h).json()["total"] == 0


def test_cannot_read_update_or_archive_other_tenant_employee(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    target = acme.employees["outsider"]
    assert client.get(f"/api/v1/employees/{target.id}", headers=h).status_code == 404
    r = client.patch(f"/api/v1/employees/{target.id}", json={"version": target.version, "first_name": "X"}, headers=h)
    assert r.status_code == 404
    assert client.delete(f"/api/v1/employees/{target.id}", headers=h).status_code == 404


def test_cannot_reference_other_tenant_department_or_manager(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    r = client.post(
        "/api/v1/employees",
        headers=h,
        json={
            "employee_code": "GX1",
            "first_name": "Cross",
            "last_name": "Tenant",
            "work_email": "cross@example.com",
            "date_of_joining": "2026-01-01",
            "department_id": str(acme.departments["ENG"].id),
            "manager_id": str(acme.employees["manager"].id),
        },
    )
    assert r.status_code == 422
    assert {d["field"] for d in r.json()["error"]["details"]} == {"department_id", "manager_id"}


def test_cannot_invite_other_tenant_employee(client, db, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    r = client.post(
        "/api/v1/company/invitations",
        headers=h,
        json={
            "email": acme.employees["outsider"].work_email,
            "employee_id": str(acme.employees["outsider"].id),
            "role_id": system_role_id(db, RoleCode.EMPLOYEE),
        },
    )
    assert r.status_code == 404


def test_org_structure_and_dashboards_are_tenant_scoped(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    dept_ids = {d["id"] for d in client.get("/api/v1/org/departments", headers=h).json()}
    assert dept_ids == {str(d.id) for d in globex.departments.values()}
    assert client.get("/api/v1/dashboard/company", headers=h).json()["headcount"] == 2


def test_audit_log_is_tenant_scoped(client, acme, globex):
    acme_admin = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    emp = acme.employees["outsider"]
    client.patch(
        f"/api/v1/employees/{emp.id}", json={"version": emp.version, "phone": "+91 11111 22222"}, headers=acme_admin
    )
    globex_logs = client.get("/api/v1/audit-logs", headers=auth_headers(globex.users[RoleCode.COMPANY_ADMIN])).json()
    # Globex sees only its own entries (its subscription being created), never Acme's change.
    assert globex_logs["total"] >= 1
    assert not any(i["action"] == "employee.updated" for i in globex_logs["items"])
    assert all(
        i["metadata"] is None or i["metadata"].get("tenant_id") in (None, str(globex.org.id))
        for i in globex_logs["items"]
    )


def test_token_with_forged_tenant_claim_is_rejected(client, acme, globex):
    """Claiming Globex's tenant id with an Acme membership gets nothing on Globex's host."""
    user = acme.users[RoleCode.COMPANY_ADMIN]
    token, _ = create_access_token(user_id=user.id, membership_id=user.membership.id, tenant_id=globex.org.id)
    r = client.get("/api/v1/employees", headers={"Authorization": f"Bearer {token}", **globex.host})
    assert r.status_code == 401


def test_acme_token_on_globex_host_is_rejected_and_logged(client, db, acme, globex):
    user = acme.users[RoleCode.COMPANY_ADMIN]
    r = client.get("/api/v1/employees", headers=auth_headers(user, host=globex.host))
    assert r.status_code == 401
    log = db.scalar(select(AuditLog).where(AuditLog.action == "auth.cross_tenant_rejected"))
    assert log.tenant_id == globex.org.id and log.actor_user_id == user.id
    assert log.meta is None  # nothing about the caller's own tenant is recorded


def test_tenant_comes_from_host_not_request_data(client, acme, globex):
    """Query parameters and body fields naming another tenant are ignored."""
    h = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    body = client.get("/api/v1/employees", params={"tenant_id": str(globex.org.id), "page_size": 100}, headers=h).json()
    assert globex.employees["someone"].first_name not in {i["first_name"] for i in body["items"]}
    r = client.patch("/api/v1/company/profile", json={"tenant_id": str(globex.org.id), "legal_name": "Mine"}, headers=h)
    assert r.status_code == 200 and r.json()["tenant_id"] == str(acme.org.id)


def test_company_admin_cannot_use_platform_endpoints(client, acme, owner):
    admin = acme.users[RoleCode.COMPANY_ADMIN]
    # On their own host the platform API does not exist.
    assert client.get("/api/v1/platform/tenants", headers=auth_headers(admin)).status_code == 404
    # On the platform host a tenant token is rejected.
    r = client.get("/api/v1/platform/tenants", headers=auth_headers(admin, host=PLATFORM_HOST))
    assert r.status_code == 401


def test_platform_owner_cannot_read_tenant_data(client, acme, owner):
    """A platform token is not valid on a tenant host: no employee data by default."""
    assert client.get("/api/v1/employees", headers=auth_headers(owner, host=acme.host)).status_code == 401


def test_cannot_list_or_modify_other_tenant_users(client, acme, globex):
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    emails = {u["email"] for u in client.get("/api/v1/company/users", headers=h).json()["items"]}
    assert emails == {globex.users[RoleCode.COMPANY_ADMIN].email}
    target = acme.users[RoleCode.EMPLOYEE]
    assert client.post(f"/api/v1/company/users/{target.id}/deactivate", json={}, headers=h).status_code == 404
    assert client.get(f"/api/v1/company/users/{target.id}", headers=h).status_code == 404
    assert client.get("/api/v1/auth/me", headers=auth_headers(target)).status_code == 200


def test_audit_filters_never_cross_tenants(client, acme, globex):
    acme_admin = acme.users[RoleCode.COMPANY_ADMIN]
    client.patch("/api/v1/company/profile", json={"legal_name": "Acme Ltd"}, headers=auth_headers(acme_admin))
    h = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    r = client.get("/api/v1/audit-logs", params={"actor_user_id": str(acme_admin.id)}, headers=h)
    assert r.json()["total"] == 0


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/company/users",
        "/api/v1/company/invitations",
        "/api/v1/company/roles",
        "/api/v1/company/imports",
        "/api/v1/company/overview",
        "/api/v1/org/teams",
        "/api/v1/org/chart",
    ],
)
def test_platform_owner_gets_no_company_administration(client, acme, owner, path):
    """Managing tenants does not grant access to a company's users or employee data:
    a platform token is refused on the company host and the platform host has no such routes."""
    assert client.get(path, headers=auth_headers(owner, acme.host)).status_code == 401
    assert client.get(path, headers=auth_headers(owner)).status_code in (401, 404)
