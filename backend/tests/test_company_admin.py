"""Company profile, settings, logo upload and the administration overview."""

import struct
import zlib

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, StoredFile
from tests.conftest import PLATFORM_HOST, auth_headers

R = RoleCode


def png_bytes(size: int = 1) -> bytes:
    """A valid 1x1 PNG, optionally padded with an extra chunk to reach a size."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    body = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    )
    if size > len(body):
        body += chunk(b"tEXt", b"x" * (size - len(body) - 12))
    return body + chunk(b"IEND", b"")


@pytest.fixture
def admin(acme):
    return auth_headers(acme.users[R.COMPANY_ADMIN])


class TestProfile:
    def test_update_contact_and_address(self, client, db, admin):
        r = client.patch(
            "/api/v1/company/profile",
            json={
                "website": "https://acme.example.com",
                "phone": "+91 22 4000 1000",
                "address_line1": "1 Marine Drive",
                "city": "Mumbai",
                "region": "Maharashtra",
                "postal_code": "400001",
            },
            headers=admin,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["website"] == "https://acme.example.com" and body["city"] == "Mumbai"
        log = db.scalar(select(AuditLog).where(AuditLog.action == "company.updated"))
        assert log.meta["city"] == {"from": None, "to": "Mumbai"}

    @pytest.mark.parametrize(
        "field,value",
        [
            ("website", "javascript:alert(1)"),
            ("website", "ftp://x.example.com"),
            ("phone", "call me"),
            ("country", "India"),
        ],
    )
    def test_validation(self, client, admin, field, value):
        assert client.patch("/api/v1/company/profile", json={field: value}, headers=admin).status_code == 422

    def test_optional_fields_can_be_cleared(self, client, admin):
        client.patch("/api/v1/company/profile", json={"website": "https://a.example.com"}, headers=admin)
        r = client.patch("/api/v1/company/profile", json={"website": None}, headers=admin)
        assert r.status_code == 200 and r.json()["website"] is None

    def test_only_settings_managers_edit(self, client, acme):
        r = client.patch("/api/v1/company/profile", json={"city": "Pune"}, headers=auth_headers(acme.users[R.HR_ADMIN]))
        assert r.status_code == 403


class TestSettings:
    def test_defaults_and_update(self, client, db, acme, admin):
        r = client.get("/api/v1/company/settings", headers=auth_headers(acme.users[R.EMPLOYEE]))
        assert r.status_code == 200 and r.json()["date_format"] == "DD/MM/YYYY"
        r = client.patch(
            "/api/v1/company/settings", json={"date_format": "YYYY-MM-DD", "time_format": "12h"}, headers=admin
        )
        assert r.status_code == 200 and r.json()["date_format"] == "YYYY-MM-DD" and r.json()["time_format"] == "12h"
        log = db.scalar(select(AuditLog).where(AuditLog.action == "company.settings_updated"))
        assert log.meta["date_format"] == {"from": "DD/MM/YYYY", "to": "YYYY-MM-DD"}

    def test_unknown_keys_and_values_are_refused(self, client, admin):
        assert client.patch("/api/v1/company/settings", json={"theme": "dark"}, headers=admin).status_code == 422
        assert client.patch("/api/v1/company/settings", json={"date_format": "%Y"}, headers=admin).status_code == 422

    def test_employee_code_prefix_used_for_generated_codes(self, client, db, acme, admin):
        from app.services.role_service import system_role_id

        client.patch("/api/v1/company/settings", json={"employee_code_prefix": "ACM"}, headers=admin)
        r = client.post(
            "/api/v1/company/invitations",
            json={
                "email": "prefix@example.com",
                "role_id": system_role_id(db, R.EMPLOYEE),
                "new_employee": {"first_name": "Pre", "last_name": "Fix"},
            },
            headers=admin,
        )
        assert r.status_code == 201 and r.json()["employee"]["employee_code"].startswith("ACM")

    def test_settings_are_tenant_scoped(self, client, admin, globex):
        client.patch("/api/v1/company/settings", json={"time_format": "12h"}, headers=admin)
        r = client.get("/api/v1/company/settings", headers=auth_headers(globex.users[R.COMPANY_ADMIN]))
        assert r.json()["time_format"] == "24h"


class TestLogo:
    def test_upload_serve_replace_remove(self, client, db, acme, admin):
        r = client.post("/api/v1/company/logo", files={"file": ("logo.png", png_bytes(), "image/png")}, headers=admin)
        assert r.status_code == 200, r.text
        url = r.json()["logo_url"]
        assert url.startswith("/api/v1/company/logo?v=")
        # Public on the company's host (sign-in page), with safe headers.
        served = client.get(url, headers=acme.host)
        assert served.status_code == 200 and served.content == png_bytes()
        assert served.headers["content-type"] == "image/png"
        assert served.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in served.headers["content-security-policy"]
        # Replace: a new URL; the old file record is kept for the audit trail.
        r2 = client.post("/api/v1/company/logo", files={"file": ("l.png", png_bytes(200), "image/png")}, headers=admin)
        assert r2.json()["logo_url"] != url
        assert len(db.scalars(select(StoredFile).where(StoredFile.tenant_id == acme.org.id)).all()) == 2
        r3 = client.delete("/api/v1/company/logo", headers=admin)
        assert r3.json()["logo_url"] is None
        assert client.get("/api/v1/company/logo", headers=acme.host).status_code == 404
        actions = db.scalars(select(AuditLog.action).where(AuditLog.action.like("company.logo%"))).all()
        assert sorted(actions) == ["company.logo_removed", "company.logo_updated", "company.logo_updated"]

    def test_sign_in_page_gets_logo_only_when_servable(self, client, db, acme, admin):
        """Phase 9 branding: the public host info carries the company's own logo for the sign-in
        page and app shell, but never a file that has not passed its scan."""
        assert client.get("/api/v1/auth/host", headers=acme.host).json()["tenant_logo_url"] is None
        url = client.post(
            "/api/v1/company/logo", files={"file": ("logo.png", png_bytes(), "image/png")}, headers=admin
        ).json()["logo_url"]
        assert client.get("/api/v1/auth/host", headers=acme.host).json()["tenant_logo_url"] == url
        f = db.scalar(select(StoredFile).where(StoredFile.tenant_id == acme.org.id))
        f.scan_status = "pending_scan"
        db.commit()
        assert client.get("/api/v1/auth/host", headers=acme.host).json()["tenant_logo_url"] is None
        assert client.get("/api/v1/auth/host", headers=PLATFORM_HOST).json()["tenant_logo_url"] is None

    @pytest.mark.parametrize(
        "name,data,content_type",
        [
            ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/svg+xml"),
            ("logo.png", b"<html><script>alert(1)</script></html>", "image/png"),  # lying content type
            ("logo.gif", b"GIF89a\x01\x00\x01\x00", "image/gif"),
            ("empty.png", b"", "image/png"),
        ],
    )
    def test_rejects_non_raster_or_disguised_files(self, client, admin, name, data, content_type):
        r = client.post("/api/v1/company/logo", files={"file": (name, data, content_type)}, headers=admin)
        assert r.status_code == 422

    def test_rejects_oversized_logo(self, client, admin):
        r = client.post(
            "/api/v1/company/logo", files={"file": ("big.png", png_bytes(600 * 1024), "image/png")}, headers=admin
        )
        assert r.status_code == 413

    def test_logo_requires_settings_permission(self, client, acme):
        r = client.post(
            "/api/v1/company/logo",
            files={"file": ("logo.png", png_bytes(), "image/png")},
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        assert r.status_code == 403

    def test_logos_are_isolated_per_host(self, client, acme, admin, globex):
        client.post("/api/v1/company/logo", files={"file": ("logo.png", png_bytes(), "image/png")}, headers=admin)
        assert client.get("/api/v1/company/logo", headers=globex.host).status_code == 404


class TestOverview:
    def test_admin_sees_all_sections(self, client, acme, admin):
        r = client.get("/api/v1/company/overview", headers=admin)
        assert r.status_code == 200
        body = r.json()
        assert body["users_by_status"]["active"] == len(acme.users)
        assert body["departments"]["active"] == 2 and body["locations"]["active"] == 1
        assert body["employees_without_manager"] >= 1
        assert {u["key"] for u in body["usage"]} == {"employees", "admins", "users"}
        assert isinstance(body["recent_activity"], list)

    def test_sections_follow_permissions(self, client, acme, factory, db):
        # A custom role that manages departments only sees structure, not users, usage or audit.
        admin = acme.users[R.COMPANY_ADMIN]
        role = client.post(
            "/api/v1/company/roles",
            json={"name": "Structure", "permissions": ["org:read", "org:departments:manage"]},
            headers=auth_headers(admin),
        ).json()
        target = acme.users[R.HR_EXECUTIVE]
        client.put(f"/api/v1/company/users/{target.id}/role", json={"role_id": role["id"]}, headers=auth_headers(admin))
        body = client.get("/api/v1/company/overview", headers=auth_headers(target)).json()
        assert body["users_by_status"] is None and body["usage"] is None and body["recent_activity"] is None
        assert body["departments"]["active"] == 2

    def test_employee_cannot_see_overview(self, client, acme):
        assert client.get("/api/v1/company/overview", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403
