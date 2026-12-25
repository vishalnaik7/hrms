"""Phase 4 employee records: new profile fields, photo, activity history and CSV export."""

import csv
import io

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, Employee
from tests.conftest import auth_headers
from tests.test_company_admin import png_bytes

R = RoleCode


def body(code: str, email: str, **extra):
    return {
        "employee_code": code,
        "first_name": "Priya",
        "middle_name": "K",
        "last_name": "Sharma",
        "display_name": "Priya S.",
        "work_email": email,
        "work_phone": "+91 22 4000 1234",
        "preferred_language": "en-IN",
        "date_of_joining": "2026-01-05",
        **extra,
    }


class TestProfileFields:
    def test_create_with_new_fields_records_creator(self, client, db, acme):
        admin = acme.users[R.HR_ADMIN]
        r = client.post("/api/v1/employees", json=body("P0001", "priya@acme.example.com"), headers=auth_headers(admin))
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["middle_name"] == "K" and data["display_name"] == "Priya S." and data["full_name"] == "Priya S."
        assert data["work_phone"] == "+91 22 4000 1234" and data["preferred_language"] == "en-IN"
        emp = db.get(Employee, data["id"])
        assert emp.created_by == admin.id and emp.updated_by == admin.id

    def test_update_tracks_updater_and_audits_fields(self, client, db, acme):
        emp = acme.employees["outsider"]
        exec_ = acme.users[R.HR_EXECUTIVE]
        r = client.patch(
            f"/api/v1/employees/{emp.id}",
            json={"version": emp.version, "display_name": "Omar O.", "work_phone": "+91 99999 00000"},
            headers=auth_headers(exec_),
        )
        assert r.status_code == 200
        db.refresh(emp)
        assert emp.updated_by == exec_.id
        log = db.scalar(
            select(AuditLog).where(AuditLog.action == "employee.updated", AuditLog.resource_id == str(emp.id))
        )
        assert set(log.meta) >= {"display_name", "work_phone"}

    @pytest.mark.parametrize("field,value", [("preferred_language", "english"), ("work_phone", "call me")])
    def test_validation(self, client, acme, field, value):
        r = client.post(
            "/api/v1/employees",
            json=body("P0002", "p2@acme.example.com", **{field: value}),
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        assert r.status_code == 422

    def test_directory_list_never_contains_sensitive_fields(self, client, acme):
        r = client.get("/api/v1/employees", headers=auth_headers(acme.users[R.HR_EXECUTIVE]))
        text = r.text
        for field in ("annual_ctc", "date_of_birth", "personal_email", "address", "gender"):
            assert field not in text

    def test_user_id_shown_only_to_account_readers(self, client, acme):
        me = acme.employees["me"]
        hr = client.get(f"/api/v1/employees/{me.id}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
        assert hr["user_id"] == str(acme.users[R.EMPLOYEE].id)
        exec_ = client.get(f"/api/v1/employees/{me.id}", headers=auth_headers(acme.users[R.HR_EXECUTIVE])).json()
        assert exec_["user_id"] is None


class TestPhoto:
    def test_upload_view_remove(self, client, acme):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[R.HR_ADMIN])
        r = client.post(
            f"/api/v1/employees/{emp.id}/photo", files={"file": ("p.png", png_bytes(), "image/png")}, headers=h
        )
        assert r.status_code == 200 and r.json()["has_photo"] is True
        photo = client.get(f"/api/v1/employees/{emp.id}/photo", headers=h)
        assert photo.status_code == 200 and photo.headers["content-type"] == "image/png"
        assert photo.headers["x-content-type-options"] == "nosniff"
        assert client.delete(f"/api/v1/employees/{emp.id}/photo", headers=h).json()["has_photo"] is False

    def test_employee_may_set_own_photo_only(self, client, acme):
        employee = acme.users[R.EMPLOYEE]
        own = acme.employees["me"]
        r = client.post(
            f"/api/v1/employees/{own.id}/photo",
            files={"file": ("p.png", png_bytes(), "image/png")},
            headers=auth_headers(employee),
        )
        assert r.status_code == 200
        other = acme.employees["outsider"]
        r = client.post(
            f"/api/v1/employees/{other.id}/photo",
            files={"file": ("p.png", png_bytes(), "image/png")},
            headers=auth_headers(employee),
        )
        assert r.status_code == 403

    def test_rejects_non_images_and_respects_visibility(self, client, acme, globex):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[R.HR_ADMIN])
        r = client.post(
            f"/api/v1/employees/{emp.id}/photo", files={"file": ("x.svg", b"<svg/>", "image/svg+xml")}, headers=h
        )
        assert r.status_code == 422
        client.post(f"/api/v1/employees/{emp.id}/photo", files={"file": ("p.png", png_bytes(), "image/png")}, headers=h)
        # The manager does not see the outsider; another tenant never does.
        assert (
            client.get(f"/api/v1/employees/{emp.id}/photo", headers=auth_headers(acme.users[R.MANAGER])).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/employees/{emp.id}/photo", headers=auth_headers(globex.users[R.COMPANY_ADMIN])
            ).status_code
            == 404
        )


class TestActivity:
    def test_lists_changes_with_field_names(self, client, acme):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[R.HR_ADMIN])
        client.patch(
            f"/api/v1/employees/{emp.id}", json={"version": emp.version, "work_phone": "+91 11111 22222"}, headers=h
        )
        r = client.get(f"/api/v1/employees/{emp.id}/activity", headers=h)
        assert r.status_code == 200
        first = r.json()[0]
        assert first["action"] == "employee.updated" and "work_phone" in first["fields"]

    def test_activity_access(self, client, acme):
        me = acme.employees["me"]
        assert (
            client.get(f"/api/v1/employees/{me.id}/activity", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code
            == 200
        )
        other = acme.employees["outsider"]
        assert (
            client.get(
                f"/api/v1/employees/{other.id}/activity", headers=auth_headers(acme.users[R.EMPLOYEE])
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/employees/{other.id}/activity", headers=auth_headers(acme.users[R.MANAGER])
            ).status_code
            == 403
        )


class TestExport:
    def test_export_streams_directory_fields_only(self, client, db, acme):
        acme.employees["outsider"].first_name = "=HYPERLINK(1)"
        db.flush()
        r = client.get("/api/v1/employees/export.csv", headers=auth_headers(acme.users[R.HR_ADMIN]))
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(r.text)))
        assert rows[0][0] == "Employee code" and "Annual CTC" not in rows[0] and "Date of birth" not in rows[0]
        live = db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        assert len(rows) - 1 == live
        assert any(cell == "'=HYPERLINK(1)" for row in rows for cell in row)
        log = db.scalar(select(AuditLog).where(AuditLog.action == "employee.exported"))
        assert log.meta["rows"] == live

    def test_export_applies_filters(self, client, acme):
        dept = acme.departments["FIN"]
        r = client.get(
            "/api/v1/employees/export.csv",
            params={"department_id": str(dept.id)},
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        rows = list(csv.reader(io.StringIO(r.text)))[1:]
        assert rows and all(row[6] == "Finance" for row in rows)

    @pytest.mark.parametrize("role", [R.MANAGER, R.EMPLOYEE, R.FINANCE, R.PAYROLL_ADMIN])
    def test_export_requires_permission(self, client, acme, role):
        assert client.get("/api/v1/employees/export.csv", headers=auth_headers(acme.users[role])).status_code == 403

    def test_export_is_tenant_scoped(self, client, acme, globex):
        r = client.get("/api/v1/employees/export.csv", headers=auth_headers(globex.users[R.COMPANY_ADMIN]))
        assert acme.employees["outsider"].work_email not in r.text
