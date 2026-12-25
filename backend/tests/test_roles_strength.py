"""Custom roles with Phase 7 permissions: membership view, delegation limits on the new
sensitive permissions, no platform permissions, and roles never bypass plan entitlements."""

from app.core.permissions import RoleCode
from tests.conftest import auth_headers

R = RoleCode


def create_role(client, user, name, permissions):
    return client.post(
        "/api/v1/company/roles",
        json={"name": name, "description": "", "permissions": permissions},
        headers=auth_headers(user),
    )


def test_role_members_listing(client, acme):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    roles = {r["code"]: r["id"] for r in client.get("/api/v1/company/roles", headers=admin).json()}
    r = client.get(f"/api/v1/company/roles/{roles['manager']}/members", headers=admin)
    assert r.status_code == 200
    assert [m["full_name"] for m in r.json()["items"]] == [acme.users[R.MANAGER].full_name]
    # roles:read without users:read cannot list people.
    custom = create_role(client, acme.users[R.COMPANY_ADMIN], "Role reader", ["roles:read"]).json()
    user = acme.users[R.HR_EXECUTIVE]
    resp = client.put(f"/api/v1/company/users/{user.id}/role", json={"role_id": custom["id"]}, headers=admin)
    assert resp.status_code == 200, resp.text
    r = client.get(f"/api/v1/company/roles/{roles['manager']}/members", headers=auth_headers(user))
    assert r.status_code == 403


def test_role_managers_cannot_grant_phase7_permissions_they_lack(client, acme):
    """A delegated role administrator (roles:manage, but without the sensitive Phase 7
    permissions) cannot put those permissions into a role."""
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    held = ["roles:read", "roles:manage", "users:read", "assets:read", "assets:manage", "travel:read:all"]
    role = create_role(client, acme.users[R.COMPANY_ADMIN], "Role administrator", held).json()
    user = acme.users[R.HR_EXECUTIVE]
    assert (
        client.put(f"/api/v1/company/users/{user.id}/role", json={"role_id": role["id"]}, headers=admin).status_code
        == 200
    )
    for perm in ("security:manage", "esignature:configure", "surveys:responses:read", "analytics:read"):
        r = create_role(client, user, f"Escalate {perm}", ["assets:read", perm])
        assert r.status_code == 403, perm
        assert perm in r.json()["error"]["details"]["permissions"]
    ok = create_role(client, user, "Asset desk", ["assets:read", "assets:manage", "travel:read:all"])
    assert ok.status_code == 201, ok.text
    # Nobody edits the role they hold (would let them add permissions to themselves).
    r = client.patch(
        f"/api/v1/company/roles/{role['id']}",
        json={"permissions": [*held, "security:manage"]},
        headers=auth_headers(user),
    )
    assert r.status_code == 403


def test_platform_permissions_never_in_company_roles(client, acme):
    r = create_role(client, acme.users[R.COMPANY_ADMIN], "Sneaky", ["platform:tenants:manage"])
    assert r.status_code == 422


def test_role_does_not_bypass_plan(client, factory):
    fx = factory.org("small", plan="foundation")
    admin = factory.user(fx, R.COMPANY_ADMIN)
    # Company Admin holds travel/asset permissions, but the plan does not include the modules.
    for path in ("/api/v1/travel-requests", "/api/v1/assets", "/api/v1/people-analytics", "/api/v1/surveys"):
        r = client.get(path, headers=auth_headers(admin))
        assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied", path
