"""Employee documents: validation, categories, sensitive access, signed downloads, archive,
notifications, isolation and entitlements."""

import io
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, DocumentCategory, Notification
from app.services import document_service
from tests.conftest import auth_headers
from tests.test_company_admin import png_bytes

R = RoleCode
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


def categories(client, user):
    r = client.get("/api/v1/documents/categories", headers=auth_headers(user))
    assert r.status_code == 200
    return {c["code"]: c for c in r.json()}


def upload(client, user, employee_id, category_id, data=PDF, name="contract.pdf", title=None, ctype="application/pdf"):
    form = {"category_id": str(category_id)}
    if title:
        form["title"] = title
    return client.post(
        f"/api/v1/employees/{employee_id}/documents",
        files={"file": (name, data, ctype)},
        data=form,
        headers=auth_headers(user),
    )


@pytest.fixture
def cats(client, acme):
    return categories(client, acme.users[R.COMPANY_ADMIN])


class TestUpload:
    def test_default_categories_and_upload(self, client, db, acme, cats):
        assert {"identity_document", "employment_agreement", "other"} <= set(cats)
        assert cats["identity_document"]["is_sensitive"] and cats["employment_agreement"]["is_required"]
        emp = acme.employees["me"]
        r = upload(client, acme.users[R.HR_ADMIN], emp.id, cats["employment_agreement"]["id"])
        assert r.status_code == 201, r.text
        doc = r.json()
        assert doc["title"] == "contract" and doc["content_type"] == "application/pdf"
        assert doc["scan_status"] == "not_scanned" and doc["review_status"] == "submitted"
        assert "storage_key" not in r.text and "var/storage" not in r.text
        log = db.scalar(select(AuditLog).where(AuditLog.action == "document.uploaded"))
        assert log.meta["employee_id"] == str(emp.id) and "contract" not in str(log.meta)
        # The employee is told (generically).
        note = db.scalar(select(Notification).where(Notification.recipient_user_id == acme.users[R.EMPLOYEE].id))
        assert note.type == "document.uploaded" and "contract" not in note.title

    def test_office_and_image_files_accepted(self, client, acme, cats):
        emp = acme.employees["me"]
        hr = acme.users[R.HR_ADMIN]
        assert (
            upload(
                client, hr, emp.id, cats["other"]["id"], docx_bytes(), "cv.docx", ctype="application/msword"
            ).status_code
            == 201
        )
        assert (
            upload(client, hr, emp.id, cats["other"]["id"], png_bytes(), "scan.png", ctype="image/png").status_code
            == 201
        )

    @pytest.mark.parametrize(
        "data,name",
        [
            (b"MZ\x90\x00 executable", "invoice.pdf"),  # disguised executable
            (b"<html><script>alert(1)</script>", "page.pdf"),
            (b"PK\x03\x04not-a-zip", "broken.docx"),
            (b"", "empty.pdf"),
        ],
    )
    def test_rejects_unsupported_or_disguised_files(self, client, acme, cats, data, name):
        r = upload(client, acme.users[R.HR_ADMIN], acme.employees["me"].id, cats["other"]["id"], data, name)
        assert r.status_code == 422

    def test_size_limit(self, client, acme, cats, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "document_max_bytes", 100)
        r = upload(client, acme.users[R.HR_ADMIN], acme.employees["me"].id, cats["other"]["id"], PDF + b"x" * 200)
        assert r.status_code == 413

    def test_self_upload_and_permissions(self, client, acme, cats):
        employee = acme.users[R.EMPLOYEE]
        assert upload(client, employee, acme.employees["me"].id, cats["address_proof"]["id"]).status_code == 201
        assert upload(client, employee, acme.employees["outsider"].id, cats["other"]["id"]).status_code == 403
        assert upload(client, acme.users[R.FINANCE], acme.employees["me"].id, cats["other"]["id"]).status_code == 403

    def test_category_and_employee_from_other_tenant_refused(self, client, acme, globex):
        g_cats = categories(client, globex.users[R.COMPANY_ADMIN])
        a_cats = categories(client, acme.users[R.COMPANY_ADMIN])
        hr = acme.users[R.HR_ADMIN]
        assert upload(client, hr, acme.employees["me"].id, g_cats["other"]["id"]).status_code == 422
        assert upload(client, hr, globex.employees["someone"].id, a_cats["other"]["id"]).status_code == 404


class TestAccess:
    def test_sensitive_documents_need_extra_permission(self, client, acme, cats):
        emp = acme.employees["me"]
        hr = acme.users[R.HR_ADMIN]
        upload(client, hr, emp.id, cats["identity_document"]["id"], name="passport.pdf")
        upload(client, hr, emp.id, cats["offer_letter"]["id"], name="offer.pdf")

        def titles(u):
            return {
                d["title"] for d in client.get(f"/api/v1/employees/{emp.id}/documents", headers=auth_headers(u)).json()
            }

        assert titles(hr) == {"passport", "offer"}
        assert titles(acme.users[R.HR_EXECUTIVE]) == {"offer"}  # no documents:read:sensitive
        assert titles(acme.users[R.EMPLOYEE]) == {"passport", "offer"}  # their own

    def test_other_roles_and_tenants_cannot_read(self, client, acme, globex, cats):
        emp = acme.employees["me"]
        doc = upload(client, acme.users[R.HR_ADMIN], emp.id, cats["offer_letter"]["id"]).json()
        assert (
            client.get(f"/api/v1/documents/{doc['id']}", headers=auth_headers(acme.users[R.FINANCE])).status_code == 404
        )
        assert (
            client.get(
                f"/api/v1/documents/{doc['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN])
            ).status_code
            == 404
        )
        r = client.post(f"/api/v1/documents/{doc['id']}/download", headers=auth_headers(globex.users[R.COMPANY_ADMIN]))
        assert r.status_code == 404
        # A manager does not get documents just for managing the employee.
        assert (
            client.get(f"/api/v1/employees/{emp.id}/documents", headers=auth_headers(acme.users[R.MANAGER])).json()
            == []
        )


class TestDownload:
    def test_signed_link_downloads_once_issued(self, client, db, acme, cats):
        emp = acme.employees["me"]
        doc = upload(client, acme.users[R.HR_ADMIN], emp.id, cats["offer_letter"]["id"]).json()
        link = client.post(
            f"/api/v1/documents/{doc['id']}/download", headers=auth_headers(acme.users[R.EMPLOYEE])
        ).json()
        assert link["url"].startswith("/api/v1/documents/download/")
        r = client.get(link["url"], headers=acme.host)  # no bearer token: the signature authorises
        assert r.status_code == 200 and r.content == PDF
        assert r.headers["content-disposition"].startswith("attachment;")
        assert r.headers["cache-control"] == "no-store"
        assert db.scalar(select(AuditLog).where(AuditLog.action == "document.downloaded")) is not None

    def test_tampered_expired_and_cross_host_links_fail(self, client, acme, globex, cats, monkeypatch):
        doc = upload(client, acme.users[R.HR_ADMIN], acme.employees["me"].id, cats["offer_letter"]["id"]).json()
        url = client.post(
            f"/api/v1/documents/{doc['id']}/download", headers=auth_headers(acme.users[R.HR_ADMIN])
        ).json()["url"]
        assert client.get(url, headers=globex.host).status_code == 404
        assert client.get(url[:-3] + "AAA", headers=acme.host).status_code == 404
        later = datetime.now(UTC) + timedelta(minutes=10)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return later

        monkeypatch.setattr(document_service, "datetime", Clock)
        assert client.get(url, headers=acme.host).status_code == 404

    def test_link_dies_with_the_issuers_access(self, client, acme, cats):
        doc = upload(client, acme.users[R.HR_ADMIN], acme.employees["me"].id, cats["offer_letter"]["id"]).json()
        exec_ = acme.users[R.HR_EXECUTIVE]
        url = client.post(f"/api/v1/documents/{doc['id']}/download", headers=auth_headers(exec_)).json()["url"]
        client.post(
            f"/api/v1/company/users/{exec_.id}/deactivate", json={}, headers=auth_headers(acme.users[R.COMPANY_ADMIN])
        )
        assert client.get(url, headers=acme.host).status_code == 404


class TestManage:
    def test_rename_review_archive(self, client, db, acme, cats):
        emp = acme.employees["me"]
        hr = auth_headers(acme.users[R.HR_ADMIN])
        doc = upload(client, acme.users[R.HR_ADMIN], emp.id, cats["offer_letter"]["id"]).json()
        r = client.patch(
            f"/api/v1/documents/{doc['id']}", json={"title": "Offer 2026", "review_status": "verified"}, headers=hr
        )
        assert r.status_code == 200 and r.json()["title"] == "Offer 2026" and r.json()["review_status"] == "verified"
        r = client.post(f"/api/v1/documents/{doc['id']}/archive", headers=hr)
        assert r.json()["status"] == "archived"
        listed = client.get(f"/api/v1/employees/{emp.id}/documents", headers=hr).json()
        assert all(d["id"] != doc["id"] for d in listed)
        archived = client.get(
            f"/api/v1/employees/{emp.id}/documents", params={"include_archived": True}, headers=hr
        ).json()
        assert any(d["id"] == doc["id"] for d in archived)
        assert client.patch(f"/api/v1/documents/{doc['id']}", json={"title": "x2"}, headers=hr).status_code == 409
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == doc["id"])))
        assert {"document.uploaded", "document.updated", "document.archived"} <= actions

    def test_only_document_managers_change_documents(self, client, acme, cats):
        doc = upload(client, acme.users[R.HR_ADMIN], acme.employees["me"].id, cats["offer_letter"]["id"]).json()
        for role in (R.HR_EXECUTIVE, R.EMPLOYEE):
            h = auth_headers(acme.users[role])
            assert client.post(f"/api/v1/documents/{doc['id']}/archive", headers=h).status_code == 403

    def test_categories_are_configurable(self, client, db, acme, globex):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        r = client.post(
            "/api/v1/documents/categories", json={"name": "Visa", "code": "visa", "is_sensitive": True}, headers=hr
        )
        assert r.status_code == 201
        assert (
            client.post("/api/v1/documents/categories", json={"name": "Visa", "code": "visa2"}, headers=hr).status_code
            == 409
        )
        assert "visa" not in categories(client, globex.users[R.COMPANY_ADMIN])
        assert (
            client.post(
                "/api/v1/documents/categories",
                json={"name": "X", "code": "x"},
                headers=auth_headers(acme.users[R.HR_EXECUTIVE]),
            ).status_code
            == 403
        )
        assert db.scalar(
            select(DocumentCategory).where(DocumentCategory.code == "visa", DocumentCategory.tenant_id == acme.org.id)
        )


def test_feature_can_be_removed_by_plan_override(client, db, acme, cats):
    from tests.test_entitlements import override

    override(db, acme, feature="core.employee_documents", enabled=False)
    r = client.get(
        f"/api/v1/employees/{acme.employees['me'].id}/documents", headers=auth_headers(acme.users[R.HR_ADMIN])
    )
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "FEATURE_NOT_INCLUDED"
