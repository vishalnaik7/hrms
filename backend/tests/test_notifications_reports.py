"""Notifications (inbox, read state, isolation), announcements (drafts, publishing, audience)
and HR reports (server-side counts, permissions, CSV export)."""

import csv
import io

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, Employee, EmployeeStatus
from app.services import notification_service
from tests.conftest import auth_headers

R = RoleCode


def seed_notes(db, fx, user, n=3):
    for i in range(n):
        notification_service.notify(db, tenant_id=fx.org.id, user_ids=[user.id], type="test", title=f"Note {i}")
    db.flush()


class TestNotifications:
    def test_inbox_read_and_read_all(self, client, db, acme):
        user = acme.users[R.EMPLOYEE]
        seed_notes(db, acme, user)
        h = auth_headers(user)
        assert client.get("/api/v1/notifications/unread-count", headers=h).json() == {"unread": 3}
        items = client.get("/api/v1/notifications", headers=h).json()["items"]
        assert [i["title"] for i in items] == ["Note 2", "Note 1", "Note 0"]
        r = client.post(f"/api/v1/notifications/{items[0]['id']}/read", headers=h)
        assert r.json()["read_at"] is not None
        unread = client.get("/api/v1/notifications", params={"unread_only": True}, headers=h).json()
        assert unread["total"] == 2
        client.post("/api/v1/notifications/read-all", headers=h)
        assert client.get("/api/v1/notifications/unread-count", headers=h).json() == {"unread": 0}

    def test_inbox_is_private_and_tenant_scoped(self, client, db, acme, globex):
        seed_notes(db, acme, acme.users[R.EMPLOYEE], 1)
        note_id = client.get("/api/v1/notifications", headers=auth_headers(acme.users[R.EMPLOYEE])).json()["items"][0][
            "id"
        ]
        for other in (acme.users[R.HR_ADMIN], globex.users[R.COMPANY_ADMIN]):
            h = auth_headers(other)
            assert client.get("/api/v1/notifications", headers=h).json()["total"] == 0
            assert client.post(f"/api/v1/notifications/{note_id}/read", headers=h).status_code == 404

    def test_only_active_members_receive_and_dedupe(self, db, acme, globex):
        created = notification_service.notify(
            db,
            tenant_id=acme.org.id,
            user_ids=[acme.users[R.EMPLOYEE].id, globex.users[R.COMPANY_ADMIN].id],
            type="x",
            title="Hello",
            dedupe_key="k1",
        )
        again = notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[acme.users[R.EMPLOYEE].id], type="x", title="Hello", dedupe_key="k1"
        )
        assert created == 1 and again == 0

    def test_invitation_acceptance_notifies_inviter(self, client, db, acme, outbox):
        import re

        from app.services.role_service import system_role_id

        admin = acme.users[R.COMPANY_ADMIN]
        client.post(
            "/api/v1/company/invitations",
            json={"email": "nn@example.com", "role_id": system_role_id(db, R.EMPLOYEE)},
            headers=auth_headers(admin),
        )
        token = re.search(r"token=([\w-]+)", outbox[-1].text).group(1)
        client.post(
            "/api/v1/auth/invitation/accept",
            json={"token": token, "password": "N3w-Strong-Passw0rd"},
            headers=acme.host,
        )
        items = client.get("/api/v1/notifications", headers=auth_headers(admin)).json()["items"]
        assert items[0]["type"] == "user.invitation_accepted"


class TestAnnouncements:
    def test_draft_publish_archive_and_audience(self, client, db, acme):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        eng = acme.departments["ENG"]
        a = client.post(
            "/api/v1/announcements",
            json={
                "title": "Engineering offsite",
                "body": "Friday.",
                "audience": {"all": False, "department_ids": [str(eng.id)]},
            },
            headers=hr,
        ).json()
        assert a["status"] == "draft"
        everyone = client.post(
            "/api/v1/announcements", json={"title": "Holiday list", "body": "Attached."}, headers=hr
        ).json()
        employee = auth_headers(acme.users[R.EMPLOYEE])  # in Engineering
        assert client.get("/api/v1/announcements", headers=employee).json()["total"] == 0  # drafts are invisible
        client.post(f"/api/v1/announcements/{a['id']}/publish", headers=hr)
        client.post(f"/api/v1/announcements/{everyone['id']}/publish", headers=hr)

        def titles(u):
            return {x["title"] for x in client.get("/api/v1/announcements", headers=auth_headers(u)).json()["items"]}

        assert titles(acme.users[R.EMPLOYEE]) == {"Engineering offsite", "Holiday list"}
        # The outsider is in Finance.
        outsider_user = acme.users[R.FINANCE]
        db.get(Employee, outsider_user.membership.employee_id).department_id = acme.departments["FIN"].id
        db.flush()
        assert titles(outsider_user) == {"Holiday list"}
        # Published announcements are not edited; archiving hides them.
        assert (
            client.patch(f"/api/v1/announcements/{a['id']}", json={"title": "Changed title"}, headers=hr).status_code
            == 409
        )
        client.post(f"/api/v1/announcements/{a['id']}/archive", headers=hr)
        assert titles(acme.users[R.EMPLOYEE]) == {"Holiday list"}
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == a["id"])))
        assert {"announcement.created", "announcement.published", "announcement.archived"} <= actions

    def test_management_permission_and_audience_validation(self, client, acme, globex):
        assert (
            client.post(
                "/api/v1/announcements",
                json={"title": "Hi all", "body": "x"},
                headers=auth_headers(acme.users[R.EMPLOYEE]),
            ).status_code
            == 403
        )
        r = client.post(
            "/api/v1/announcements",
            json={
                "title": "Bad",
                "body": "x",
                "audience": {"all": False, "department_ids": [str(globex.departments["ENG"].id)]},
            },
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        )
        assert r.status_code == 422

    def test_tenant_isolation(self, client, acme, globex):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        a = client.post("/api/v1/announcements", json={"title": "Acme only", "body": "x"}, headers=hr).json()
        client.post(f"/api/v1/announcements/{a['id']}/publish", headers=hr)
        g = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get("/api/v1/announcements", headers=g).json()["total"] == 0
        assert client.post(f"/api/v1/announcements/{a['id']}/archive", headers=g).status_code == 404


class TestReports:
    def test_headcount_matches_database(self, client, db, acme):
        r = client.get("/api/v1/reports/headcount", headers=auth_headers(acme.users[R.HR_ADMIN]))
        assert r.status_code == 200
        body = r.json()
        live = db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        assert body["total"] == live
        assert sum(b["count"] for b in body["by_status"]) == live
        assert {b["label"]: b["count"] for b in body["accounts"]}["active"] == len(acme.users)

    def test_department_and_location_counts(self, client, db, acme):
        rows = client.get("/api/v1/reports/departments", headers=auth_headers(acme.users[R.HR_ADMIN])).json()["items"]
        by_name = {r["name"]: r["employees"] for r in rows}
        fin = db.query(Employee).filter(Employee.department_id == acme.departments["FIN"].id).count()
        assert by_name["Finance"] == fin
        locs = client.get("/api/v1/reports/locations", headers=auth_headers(acme.users[R.HR_ADMIN])).json()["items"]
        assert locs[0]["name"] == "HQ"

    def test_onboarding_and_document_reports(self, client, db, acme):
        hr = acme.users[R.HR_ADMIN]
        client.post("/api/v1/onboarding", json={"employee_id": str(acme.employees["me"].id)}, headers=auth_headers(hr))
        r = client.get("/api/v1/reports/onboarding", headers=auth_headers(hr)).json()
        assert r["open_records"] == 1 and r["rows"][0]["tasks_total"] == 5
        docs = client.get("/api/v1/reports/documents", headers=auth_headers(hr)).json()
        live = db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        assert {c["category"] for c in docs["required_categories"]} == {"Employment agreement", "Identity document"}
        assert docs["complete_employees"] == 0 and docs["total_rows"] == live

    def test_offboarding_report_never_includes_reasons(self, client, acme):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        client.post(
            "/api/v1/offboarding",
            json={
                "employee_id": str(acme.employees["me"].id),
                "exit_date": "2026-12-31",
                "reason_notes": "Secret reason",
            },
            headers=hr,
        )
        assert "Secret reason" not in client.get("/api/v1/reports/offboarding", headers=hr).text
        assert "Secret reason" not in client.get("/api/v1/reports/offboarding.csv", headers=hr).text

    def test_csv_export_and_audit(self, client, db, acme):
        r = client.get("/api/v1/reports/departments.csv", headers=auth_headers(acme.users[R.HR_ADMIN]))
        assert r.status_code == 200
        rows = list(csv.reader(io.StringIO(r.text)))
        assert rows[0] == ["Department", "Employees", "Active", "Probation", "On notice"]
        assert db.scalar(select(AuditLog).where(AuditLog.action == "report.exported")).resource_id == "departments"

    @pytest.mark.parametrize(
        "role,read,export",
        [(R.HR_EXECUTIVE, 200, 403), (R.PAYROLL_ADMIN, 200, 403), (R.MANAGER, 403, 403), (R.EMPLOYEE, 403, 403)],
    )
    def test_permissions(self, client, acme, role, read, export):
        h = auth_headers(acme.users[role])
        assert client.get("/api/v1/reports/headcount", headers=h).status_code == read
        assert client.get("/api/v1/reports/departments.csv", headers=h).status_code == export

    def test_reports_are_tenant_scoped(self, client, acme, globex):
        r = client.get("/api/v1/reports/headcount", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
        assert r["total"] == 2  # Globex's own two employees

    def test_exited_counted_after_finalisation(self, client, db, acme):
        hr = acme.users[R.HR_ADMIN]
        rec = client.post(
            "/api/v1/offboarding",
            json={
                "employee_id": str(acme.employees["outsider"].id),
                "exit_date": "2026-06-30",
                "use_default_tasks": False,
            },
            headers=auth_headers(hr),
        ).json()
        client.post(f"/api/v1/offboarding/{rec['id']}/finalize", json={"confirm": True}, headers=auth_headers(hr))
        r = client.get(
            "/api/v1/reports/headcount",
            params={"date_from": "2026-06-01", "date_to": "2026-06-30"},
            headers=auth_headers(hr),
        ).json()
        assert r["exited_in_period"] == 1
        assert {b["label"]: b["count"] for b in r["by_status"]}.get(EmployeeStatus.EXITED.value) == 1
