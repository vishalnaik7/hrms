"""Invitations: create, resend, revoke, expiry, acceptance (new and existing accounts),
token security, seat limits and tenant isolation."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.core.security import hash_token
from app.models import AuditLog, Employee, TenantMembership, User, UserInvitation
from app.services import invitation_service
from app.services.role_service import system_role_id
from tests.conftest import PASSWORD, auth_headers

R = RoleCode
NEW_PASSWORD = "N3w-Strong-Passw0rd"


def token_from(outbox) -> str:
    match = re.search(r"accept-invitation\?token=([\w-]+)", outbox[-1].text)
    assert match, outbox[-1].text
    return match.group(1)


def invite(client, actor, email, role_id, **extra):
    return client.post(
        "/api/v1/company/invitations", json={"email": email, "role_id": role_id, **extra}, headers=auth_headers(actor)
    )


@pytest.fixture
def admin(acme):
    return acme.users[R.COMPANY_ADMIN]


class TestInvite:
    def test_invite_with_new_employee_and_accept(self, client, db, acme, admin, outbox):
        r = invite(
            client,
            admin,
            "Nina.New@Example.com",
            system_role_id(db, R.MANAGER),
            new_employee={
                "first_name": "Nina",
                "last_name": "New",
                "department_id": str(acme.departments["FIN"].id),
                "location_id": str(acme.location.id),
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["status"] == "pending" and body["role"]["code"] == "manager"
        assert body["employee"]["full_name"] == "Nina New" and body["employee"]["employee_code"].startswith("EMP")
        assert "token" not in r.text
        # Only the hash is stored.
        token = token_from(outbox)
        inv = db.get(UserInvitation, body["id"])
        assert inv.token_hash == hash_token(token) and token not in inv.token_hash
        assert acme.host["Host"] in outbox[-1].text

        # The invitee cannot sign in before accepting.
        login = client.post(
            "/api/v1/auth/login", json={"email": "nina.new@example.com", "password": NEW_PASSWORD}, headers=acme.host
        )
        assert login.status_code == 401

        info = client.post("/api/v1/auth/invitation/lookup", json={"token": token}, headers=acme.host)
        assert info.status_code == 200
        assert info.json()["existing_account"] is False and info.json()["role"] == "Manager"

        r = client.post(
            "/api/v1/auth/invitation/accept",
            json={"token": token, "password": NEW_PASSWORD, "full_name": "Nina N."},
            headers=acme.host,
        )
        assert r.status_code == 200 and r.json()["access_token"]
        assert r.json()["user"]["full_name"] == "Nina N."
        db.expire_all()
        assert db.get(UserInvitation, body["id"]).status == "accepted"
        user = db.scalar(select(User).where(User.normalized_email == "nina.new@example.com"))
        assert user.email_verified_at is not None
        # Single use.
        again = client.post(
            "/api/v1/auth/invitation/accept", json={"token": token, "password": NEW_PASSWORD}, headers=acme.host
        )
        assert again.status_code == 404
        login = client.post(
            "/api/v1/auth/login", json={"email": "nina.new@example.com", "password": NEW_PASSWORD}, headers=acme.host
        )
        assert login.status_code == 200
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == str(user.id))))
        assert {"user.invited", "user.invitation_accepted"} <= actions

    def test_existing_account_confirms_with_its_password(self, client, db, acme, globex, outbox):
        # Globex's admin also joins Acme with their existing ConnectHiveCRM identity.
        person = globex.users[R.COMPANY_ADMIN]
        r = invite(client, acme.users[R.COMPANY_ADMIN], person.email, system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 201
        token = token_from(outbox)
        info = client.post("/api/v1/auth/invitation/lookup", json={"token": token}, headers=acme.host).json()
        assert info["existing_account"] is True
        wrong = client.post(
            "/api/v1/auth/invitation/accept", json={"token": token, "password": "Wrong-passw0rd"}, headers=acme.host
        )
        assert wrong.status_code == 401
        ok = client.post(
            "/api/v1/auth/invitation/accept", json={"token": token, "password": PASSWORD}, headers=acme.host
        )
        assert ok.status_code == 200
        # Password unchanged and both memberships work.
        for host in (acme.host, globex.host):
            r = client.post("/api/v1/auth/login", json={"email": person.email, "password": PASSWORD}, headers=host)
            assert r.status_code == 200

    def test_link_existing_employee(self, client, db, acme, admin, outbox):
        outsider = acme.employees["outsider"]
        r = invite(client, admin, outsider.work_email, system_role_id(db, R.EMPLOYEE), employee_id=str(outsider.id))
        assert r.status_code == 201 and r.json()["employee"]["id"] == str(outsider.id)

    def test_duplicate_and_existing_members(self, client, db, acme, admin, outbox):
        role = system_role_id(db, R.EMPLOYEE)
        assert invite(client, admin, "dup@example.com", role).status_code == 201
        r = invite(client, admin, "DUP@example.com", role)
        assert r.status_code == 409 and r.json()["error"]["code"] == "already_invited"
        r = invite(client, admin, acme.users[R.FINANCE].email, role)
        assert r.status_code == 409 and r.json()["error"]["code"] == "already_member"

    def test_deactivated_user_must_be_reactivated_not_reinvited(self, client, db, acme, admin):
        target = acme.users[R.FINANCE]
        client.post(f"/api/v1/company/users/{target.id}/deactivate", json={}, headers=auth_headers(admin))
        r = invite(client, admin, target.email, system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 409 and r.json()["error"]["code"] == "user_deactivated"

    def test_new_employee_requires_employee_create_permission(self, client, db, acme, factory):
        # A custom role that can invite but not create employee records.
        admin = acme.users[R.COMPANY_ADMIN]
        role = client.post(
            "/api/v1/company/roles",
            json={"name": "Inviter", "permissions": ["users:read", "users:invite", "employees:read:self"]},
            headers=auth_headers(admin),
        ).json()
        inviter = acme.users[R.HR_EXECUTIVE]
        client.put(
            f"/api/v1/company/users/{inviter.id}/role", json={"role_id": role["id"]}, headers=auth_headers(admin)
        )
        r = invite(
            client,
            inviter,
            "x@example.com",
            role["id"],
            new_employee={"first_name": "X", "last_name": "Y"},
        )
        assert r.status_code == 403

    def test_cannot_invite_with_role_beyond_own_permissions(self, client, db, acme):
        r = invite(client, acme.users[R.HR_ADMIN], "boss@example.com", system_role_id(db, R.COMPANY_ADMIN))
        assert r.status_code == 403

    def test_requires_users_invite(self, client, db, acme):
        r = invite(client, acme.users[R.HR_EXECUTIVE], "x@example.com", system_role_id(db, R.EMPLOYEE))
        assert r.status_code == 403

    def test_invitation_takes_a_seat(self, client, db, acme, admin):
        from tests.test_entitlements import override

        users = db.query(TenantMembership).filter(TenantMembership.tenant_id == acme.org.id).count()
        override(db, acme, limit_key="users", limit_value=users + 1)
        role = system_role_id(db, R.EMPLOYEE)
        assert invite(client, admin, "one@example.com", role).status_code == 201
        r = invite(client, admin, "two@example.com", role)
        assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "USAGE_LIMIT_EXCEEDED"

    def test_employee_limit_applies_to_new_employee(self, client, db, acme, admin):
        from tests.test_entitlements import override

        live = db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        override(db, acme, limit_key="employees", limit_value=live)
        r = invite(
            client,
            admin,
            "z@example.com",
            system_role_id(db, R.EMPLOYEE),
            new_employee={"first_name": "Z", "last_name": "Z"},
        )
        assert r.status_code == 403
        assert db.scalar(select(User).where(User.normalized_email == "z@example.com")) is None


class TestResendRevokeExpire:
    def test_resend_rotates_token_and_respects_cooldown(self, client, db, acme, admin, outbox, monkeypatch):
        r = invite(client, admin, "re@example.com", system_role_id(db, R.EMPLOYEE))
        inv_id = r.json()["id"]
        first = token_from(outbox)
        r = client.post(f"/api/v1/company/invitations/{inv_id}/resend", headers=auth_headers(admin))
        assert r.status_code == 429  # cooldown
        inv = db.get(UserInvitation, inv_id)
        inv.last_sent_at = datetime.now(UTC) - timedelta(minutes=5)
        db.flush()
        r = client.post(f"/api/v1/company/invitations/{inv_id}/resend", headers=auth_headers(admin))
        assert r.status_code == 200 and r.json()["send_count"] == 2
        second = token_from(outbox)
        assert second != first
        assert (
            client.post("/api/v1/auth/invitation/lookup", json={"token": first}, headers=acme.host).status_code == 404
        )
        assert (
            client.post("/api/v1/auth/invitation/lookup", json={"token": second}, headers=acme.host).status_code == 200
        )

    def test_revoke(self, client, db, acme, admin, outbox):
        r = invite(client, admin, "rev@example.com", system_role_id(db, R.EMPLOYEE))
        token = token_from(outbox)
        assert (
            client.post(f"/api/v1/company/invitations/{r.json()['id']}/revoke", headers=auth_headers(admin)).status_code
            == 204
        )
        assert (
            client.post("/api/v1/auth/invitation/lookup", json={"token": token}, headers=acme.host).status_code == 404
        )
        listed = client.get(
            "/api/v1/company/invitations", params={"status": "revoked"}, headers=auth_headers(admin)
        ).json()
        assert [i["email"] for i in listed["items"]] == ["rev@example.com"]
        # A revoked, never-accepted address can be invited again.
        assert invite(client, admin, "rev@example.com", system_role_id(db, R.EMPLOYEE)).status_code == 201

    def test_expiry(self, client, db, acme, admin, outbox):
        r = invite(client, admin, "old@example.com", system_role_id(db, R.EMPLOYEE))
        token = token_from(outbox)
        inv = db.get(UserInvitation, r.json()["id"])
        inv.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.flush()
        assert (
            client.post("/api/v1/auth/invitation/lookup", json={"token": token}, headers=acme.host).status_code == 404
        )
        listed = client.get(
            "/api/v1/company/invitations", params={"status": "expired"}, headers=auth_headers(admin)
        ).json()
        assert listed["total"] == 1
        # The job frees the seat; resending re-opens the invitation.
        assert invitation_service.expire_invitations(db) == 1
        membership = db.get(TenantMembership, inv.membership_id)
        assert membership.status == "deactivated" and membership.activated_at is None
        inv.last_sent_at = datetime.now(UTC) - timedelta(minutes=5)
        db.flush()
        r = client.post(f"/api/v1/company/invitations/{inv.id}/resend", headers=auth_headers(admin))
        assert r.status_code == 200 and r.json()["status"] == "pending"
        db.refresh(membership)
        assert membership.status == "invited"


class TestTokenSecurity:
    def test_token_only_works_on_the_inviting_company_host(self, client, db, acme, globex, admin, outbox):
        invite(client, admin, "cross@example.com", system_role_id(db, R.EMPLOYEE))
        token = token_from(outbox)
        for host in (globex.host, {"Host": "admin.localhost"}):
            r = client.post("/api/v1/auth/invitation/lookup", json={"token": token}, headers=host)
            assert r.status_code in (404,), host
        r = client.post(
            "/api/v1/auth/invitation/accept", json={"token": token, "password": NEW_PASSWORD}, headers=globex.host
        )
        assert r.status_code == 404

    def test_unknown_token_and_weak_password(self, client, db, acme, admin, outbox):
        r = client.post("/api/v1/auth/invitation/lookup", json={"token": "x" * 43}, headers=acme.host)
        assert r.status_code == 404 and r.json()["error"]["code"] == "invalid_invitation"
        invite(client, admin, "weak@example.com", system_role_id(db, R.EMPLOYEE))
        token = token_from(outbox)
        r = client.post("/api/v1/auth/invitation/accept", json={"token": token, "password": "short"}, headers=acme.host)
        assert r.status_code == 422
        # A failed attempt does not consume the invitation.
        r = client.post(
            "/api/v1/auth/invitation/accept", json={"token": token, "password": NEW_PASSWORD}, headers=acme.host
        )
        assert r.status_code == 200

    def test_listing_never_exposes_tokens(self, client, db, acme, admin, outbox):
        invite(client, admin, "list@example.com", system_role_id(db, R.EMPLOYEE))
        token = token_from(outbox)
        r = client.get("/api/v1/company/invitations", headers=auth_headers(admin))
        assert token not in r.text and "token_hash" not in r.text
        logs = db.scalars(select(AuditLog.meta).where(AuditLog.action == "user.invited")).all()
        assert all(token not in str(m) for m in logs)

    def test_other_tenant_cannot_manage_invitation(self, client, db, acme, globex, admin):
        r = invite(client, admin, "iso@example.com", system_role_id(db, R.EMPLOYEE))
        inv_id = r.json()["id"]
        h = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.post(f"/api/v1/company/invitations/{inv_id}/revoke", headers=h).status_code == 404
        assert client.post(f"/api/v1/company/invitations/{inv_id}/resend", headers=h).status_code == 404
        assert client.get("/api/v1/company/invitations", headers=h).json()["total"] == 0


def test_concurrent_invitations_cannot_exceed_the_user_limit(limited_tenant):
    """8 parallel invitations with 2 seats left: exactly 2 succeed (seats are reserved by
    pending invitations under a row lock on the subscription)."""
    import threading
    import uuid as uuid_mod

    from fastapi.testclient import TestClient
    from sqlalchemy import delete

    from app.db import rls
    from app.main import app
    from app.models import TenantEntitlementOverride

    tid = limited_tenant.membership.tenant_id
    with rls.system_session("test") as s:
        s.add(TenantEntitlementOverride(tenant_id=tid, limit_key="users", limit_value=3, reason="race test"))
        role_id = system_role_id(s, R.EMPLOYEE)
        s.commit()
    headers = auth_headers(limited_tenant)
    client = TestClient(app)
    n = 8
    tag = uuid_mod.uuid4().hex[:6]
    barrier = threading.Barrier(n)
    results = [0] * n

    def worker(i):
        barrier.wait()
        results[i] = client.post(
            "/api/v1/company/invitations",
            json={"email": f"race{i}.{tag}@example.com", "role_id": role_id},
            headers=headers,
        ).status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        assert sorted(results) == [201, 201] + [403] * (n - 2)
        with rls.system_session("test") as s:
            count = s.query(TenantMembership).filter(TenantMembership.tenant_id == tid).count()
            assert count == 3
    finally:
        with rls.system_session("test") as s:
            s.execute(delete(User).where(User.normalized_email.like(f"race%.{tag}@example.com")))
            s.commit()
