"""Phase 6 employee self-service: dashboard, own profile, correction requests, documents,
my onboarding, notification preferences and e-mail copies, announcement reads, leave
attachments, payslip downloads, ownership (IDOR) and tenant isolation."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.integrations.email import get_email_sender
from app.models import AuditLog, CompanySetting, Notification, OnboardingTask
from app.services import notification_service
from tests.conftest import auth_headers
from tests.test_attendance import IST, clock, ist  # noqa: F401  (fixture)
from tests.test_company_admin import png_bytes
from tests.test_documents import categories, upload
from tests.test_entitlements import override
from tests.test_payroll import approved, clean_run, setup  # noqa: F401  (fixtures)

ME = "/api/v1/me"


def h(user):
    return auth_headers(user)


class TestDashboard:
    def test_reflects_real_records(self, client, db, acme, clock):  # noqa: F811
        emp = acme.users[R.EMPLOYEE]
        clock(ist(date(2026, 3, 10), 9, 5))
        client.post("/api/v1/attendance/clock-in", headers=h(emp))
        admin = h(acme.users[R.HR_ADMIN])
        t = client.post(
            "/api/v1/leave/types",
            json={
                "leave_type": {"name": "Annual", "code": "AL"},
                "policy": {"effective_from": "2026-01-01", "allow_negative_balance": True},
            },
            headers=admin,
        ).json()
        client.post(
            "/api/v1/leave/requests",
            json={"leave_type_id": t["id"], "start_date": "2026-03-20", "end_date": "2026-03-20"},
            headers=h(emp),
        )
        cats = categories(client, acme.users[R.COMPANY_ADMIN])
        upload(client, emp, acme.employees["me"].id, cats["other"]["id"], title="My certificate")
        ann = client.post("/api/v1/announcements", json={"title": "Welcome week", "body": "Hello"}, headers=admin)
        client.post(f"/api/v1/announcements/{ann.json()['id']}/publish", headers=admin)

        d = client.get(f"{ME}/dashboard", headers=h(emp)).json()
        assert d["has_employee_record"] is True
        assert d["welcome"]["full_name"] == "Esha Employee" and d["welcome"]["manager"]["full_name"] == "Maya Manager"
        assert d["attendance"]["available"] and d["attendance"]["clocked_in"] is True
        assert d["leave"]["pending_requests"] == 1 and d["leave"]["balances"][0]["leave_type"] == "Annual"
        assert d["requests"]["leave"] == 1
        assert d["payroll"]["available"] and d["payroll"]["payslip_count"] == 0
        assert d["documents"]["total"] == 1 and d["documents"]["recent"][0]["title"] == "My certificate"
        assert d["announcements"]["unread"] == 1
        # The employee's own upload notifies HR, not them; announcements are not sent as notifications.
        assert d["notifications"]["available"] and d["notifications"]["unread"] == 0
        # Reading the announcement updates the count.
        assert client.post(f"/api/v1/announcements/{ann.json()['id']}/read", headers=h(emp)).json()["read"] is True
        assert client.get(f"{ME}/dashboard", headers=h(emp)).json()["announcements"]["unread"] == 0

    def test_sections_report_plan_and_setup(self, client, db, acme):
        override(db, acme, feature="payroll.payroll_processing", enabled=False)
        d = client.get(f"{ME}/dashboard", headers=h(acme.users[R.EMPLOYEE])).json()
        assert d["payroll"] == {**d["payroll"], "available": False, "reason": "not_in_plan"}
        assert d["leave"]["available"] is False and d["leave"]["reason"] == "not_configured"

    def test_user_without_employee_record(self, client, db, acme):
        acme.users[R.FINANCE].membership.employee_id = None
        db.flush()
        d = client.get(f"{ME}/dashboard", headers=h(acme.users[R.FINANCE])).json()
        assert d["has_employee_record"] is False and d["welcome"] is None
        assert d["attendance"]["reason"] == "no_employee_record"


class TestProfile:
    def test_read_own_without_compensation(self, client, acme):
        p = client.get(f"{ME}/profile", headers=h(acme.users[R.EMPLOYEE])).json()
        assert p["full_name"] == "Esha Employee" and p["annual_ctc"] is None

    def test_update_permitted_fields_only(self, client, db, acme):
        emp = acme.users[R.EMPLOYEE]
        p = client.get(f"{ME}/profile", headers=h(emp)).json()
        r = client.patch(
            f"{ME}/profile",
            json={
                "version": p["version"],
                "display_name": "Esh",
                "phone": "+91 98765 43210",
                "preferred_language": "hi-IN",
            },
            headers=h(emp),
        )
        assert r.status_code == 200, r.text
        assert r.json()["full_name"] == "Esh"
        for forbidden in (
            {"department_id": str(acme.departments["FIN"].id)},
            {"role": "company_admin"},
            {"employment_type": "contract"},
            {"annual_ctc": "1"},
        ):
            r = client.patch(
                f"{ME}/profile",
                json={"version": r.json()["version"] if r.status_code == 200 else 2, **forbidden},
                headers=h(emp),
            )
            assert r.status_code == 422
        stale = client.patch(f"{ME}/profile", json={"version": 1, "phone": "+91 11111 11111"}, headers=h(emp))
        assert stale.status_code == 409
        assert db.scalar(
            select(AuditLog.id).where(AuditLog.action == "employee.updated", AuditLog.actor_user_id == emp.id)
        )

    def test_company_can_lock_display_name(self, client, db, acme):
        db.add(CompanySetting(tenant_id=acme.org.id, key="ess_allow_display_name_edit", value={"v": False}))
        db.flush()
        emp = acme.users[R.EMPLOYEE]
        assert client.get(f"{ME}/profile/policy", headers=h(emp)).json()["can_edit_display_name"] is False
        v = client.get(f"{ME}/profile", headers=h(emp)).json()["version"]
        r = client.patch(f"{ME}/profile", json={"version": v, "display_name": "X"}, headers=h(emp))
        assert r.status_code == 403 and r.json()["error"]["code"] == "field_locked"


class TestCorrections:
    def request(self, client, user, field, value, reason="Promoted last month"):
        return client.post(
            f"{ME}/profile/correction-requests",
            json={"field": field, "requested_value": value, "reason": reason},
            headers=h(user),
        )

    def test_request_and_hr_approval_applies_change(self, client, db, acme):
        emp = acme.users[R.EMPLOYEE]
        fin = str(acme.departments["FIN"].id)
        r = self.request(client, emp, "department_id", fin)
        assert r.status_code == 201, r.text
        c = r.json()
        assert c["requested_label"] == "Finance" and c["current_label"] == "Engineering"
        assert self.request(client, emp, "department_id", fin).status_code == 409
        assert self.request(client, emp, "department_id", str(acme.departments["ENG"].id)).status_code in (409, 422)
        assert self.request(client, emp, "date_of_joining", "not-a-date").status_code == 422
        assert self.request(client, emp, "role", "admin").status_code == 422
        # Employees and managers cannot review.
        assert client.get("/api/v1/profile-corrections", headers=h(emp)).status_code == 403
        assert (
            client.post(
                f"/api/v1/profile-corrections/{c['id']}/decision",
                json={"approve": True},
                headers=h(acme.users[R.MANAGER]),
            ).status_code
            == 403
        )
        hr = acme.users[R.HR_ADMIN]
        pending = client.get("/api/v1/profile-corrections", params={"status": "pending"}, headers=h(hr)).json()
        assert [x["id"] for x in pending] == [c["id"]]
        ok = client.post(
            f"/api/v1/profile-corrections/{c['id']}/decision", json={"approve": True, "comment": "Done"}, headers=h(hr)
        )
        assert ok.status_code == 200 and ok.json()["status"] == "approved"
        db.refresh(acme.employees["me"])
        assert str(acme.employees["me"].department_id) == fin
        again = client.post(f"/api/v1/profile-corrections/{c['id']}/decision", json={"approve": True}, headers=h(hr))
        assert again.status_code == 409
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
        assert {"profile.correction_requested", "profile.correction_approved", "employee.updated"} <= actions

    def test_reviewer_cannot_approve_own(self, client, acme):
        hr = acme.users[R.HR_ADMIN]
        c = self.request(client, hr, "last_name", "Newname").json()
        r = client.post(f"/api/v1/profile-corrections/{c['id']}/decision", json={"approve": True}, headers=h(hr))
        assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"

    def test_cancel_and_isolation(self, client, acme, globex):
        emp = acme.users[R.EMPLOYEE]
        c = self.request(client, emp, "last_name", "Iyer").json()
        other = h(globex.users[R.COMPANY_ADMIN])
        assert (
            client.post(
                f"/api/v1/profile-corrections/{c['id']}/decision", json={"approve": True}, headers=other
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"{ME}/profile/correction-requests/{c['id']}/cancel", headers=h(acme.users[R.MANAGER])
            ).status_code
            == 404
        )
        r = client.post(f"{ME}/profile/correction-requests/{c['id']}/cancel", headers=h(emp))
        assert r.status_code == 200 and r.json()["status"] == "cancelled"

    def test_feature_switched_off(self, client, db, acme):
        override(db, acme, feature="ess.profile_self_service", enabled=False)
        r = self.request(client, acme.users[R.EMPLOYEE], "last_name", "X")
        assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"


class TestDocumentsAndPayslips:
    def test_employee_cannot_reach_another_employees_document(self, client, acme):
        cats = categories(client, acme.users[R.COMPANY_ADMIN])
        hr = acme.users[R.HR_ADMIN]
        other = upload(client, hr, acme.employees["outsider"].id, cats["other"]["id"], title="Theirs").json()
        emp = acme.users[R.EMPLOYEE]
        assert client.post(f"/api/v1/documents/{other['id']}/download", headers=h(emp)).status_code == 404
        assert upload(client, emp, acme.employees["outsider"].id, cats["other"]["id"]).status_code in (403, 404)
        mine = upload(client, emp, acme.employees["me"].id, cats["other"]["id"], title="Mine")
        assert mine.status_code == 201
        link = client.post(f"/api/v1/documents/{mine.json()['id']}/download", headers=h(emp)).json()
        assert client.get(link["url"], headers=h(emp)).status_code == 200
        tampered = link["url"][:-4] + ("AAAA" if not link["url"].endswith("AAAA") else "BBBB")
        assert client.get(tampered, headers=h(emp)).status_code in (403, 404)

    def test_payslip_download_only_own(self, client, acme, factory, approved):  # noqa: F811
        emp = acme.users[R.EMPLOYEE]
        slips = client.get("/api/v1/payslips/mine", params={"year": 2026}, headers=h(emp)).json()
        assert len(slips) == 1
        assert client.get("/api/v1/payslips/mine", params={"year": 2025}, headers=h(emp)).json() == []
        r = client.get(f"/api/v1/payslips/{slips[0]['id']}/download", headers=h(emp))
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        assert "not calculated by ConnectHiveCRM" in r.text and "43400.00" in r.text
        manager = acme.users[R.MANAGER]
        assert client.get(f"/api/v1/payslips/{slips[0]['id']}/download", headers=h(manager)).status_code == 404


class TestMyOnboarding:
    def test_employee_sees_only_their_tasks(self, client, db, acme):
        hr = acme.users[R.HR_ADMIN]
        rec = client.post(
            "/api/v1/onboarding",
            json={"employee_id": str(acme.employees["me"].id), "use_default_tasks": True, "start_date": "2026-03-02"},
            headers=h(hr),
        )
        assert rec.status_code == 201, rec.text
        detail = rec.json()
        emp = acme.users[R.EMPLOYEE]
        mine = client.get(f"{ME}/onboarding", headers=h(emp)).json()
        assert len(mine) == 1 and mine[0]["kind"] == "onboarding"
        visible = mine[0]["tasks"]
        assert visible and all(t["assigned_to_me"] or t["owner_label"] != "You" for t in visible)
        assert len(visible) < mine[0]["total_tasks"]  # HR's own tasks stay hidden
        own = next(t for t in visible if t["assigned_to_me"])
        r = client.patch(f"{ME}/onboarding/onboarding/tasks/{own['id']}", json={"status": "completed"}, headers=h(emp))
        assert r.status_code == 200
        assert next(t for t in r.json()[0]["tasks"] if t["id"] == own["id"])["status"] == "completed"
        hr_task = next(t for t in detail["tasks"] if t["assignee"] and t["assignee"]["id"] == str(hr.id))
        r = client.patch(
            f"{ME}/onboarding/onboarding/tasks/{hr_task['id']}", json={"status": "completed"}, headers=h(emp)
        )
        assert r.status_code == 404
        # HR makes a task visible to the employee.
        client.patch(f"/api/v1/onboarding/tasks/{hr_task['id']}", json={"employee_visible": True}, headers=h(hr))
        ids = {t["id"] for t in client.get(f"{ME}/onboarding", headers=h(emp)).json()[0]["tasks"]}
        assert hr_task["id"] in ids
        assert db.get(OnboardingTask, hr_task["id"]).status == "pending"

    def test_offboarding_view_has_no_exit_reason(self, client, acme):
        hr = acme.users[R.HR_ADMIN]
        r = client.post(
            "/api/v1/offboarding",
            json={
                "employee_id": str(acme.employees["me"].id),
                "use_default_tasks": True,
                "exit_date": "2026-12-31",
                "reason_category": "termination",
                "reason_notes": "Confidential",
            },
            headers=h(hr),
        )
        assert r.status_code == 201, r.text
        body = client.get(f"{ME}/onboarding", headers=h(acme.users[R.EMPLOYEE])).text
        assert "Confidential" not in body and "termination" not in body


class TestNotificationPreferences:
    def test_mute_in_app_and_email_copy(self, client, db, acme, outbox):
        emp = acme.users[R.EMPLOYEE]
        prefs = client.get(f"{ME}/notification-preferences", headers=h(emp)).json()
        assert {p["category"] for p in prefs} >= {"leave", "payroll", "announcements"}
        assert all(p["in_app"] and not p["email"] for p in prefs)
        r = client.patch(
            f"{ME}/notification-preferences",
            json={
                "items": [
                    {"category": "leave", "in_app": False, "email": True},
                    {"category": "expenses", "in_app": False, "email": False},
                ]
            },
            headers=h(emp),
        )
        assert r.status_code == 200
        notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[emp.id], type="leave.approved", title="Leave approved", link="/leave"
        )
        notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[emp.id], type="expense.approved", title="Claim approved"
        )
        notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[emp.id], type="recognition.received", title="Recognised"
        )  # not a configurable category: always in-app
        db.flush()
        rows = db.scalars(select(Notification).where(Notification.recipient_user_id == emp.id)).all()
        assert {n.type for n in rows} == {"leave.approved", "recognition.received"}
        leave = next(n for n in rows if n.type == "leave.approved")
        assert leave.in_app is False and leave.email_status == "pending"
        listed = client.get("/api/v1/notifications", headers=h(emp)).json()
        assert [n["type"] for n in listed["items"]] == ["recognition.received"]
        outbox.clear()
        assert notification_service.send_pending_emails(db) == {"sent": 1, "failed": 0, "retrying": 0}
        # Generic subject (Phase 7); the title is in the body only.
        assert outbox[-1].to == emp.email and outbox[-1].subject == "Leave update in ConnectHiveCRM"
        assert outbox[-1].text.startswith("Leave approved")
        db.refresh(leave)
        assert leave.email_status == "sent" and leave.email_attempted_at is not None

    def test_failed_delivery_is_recorded_as_failed(self, client, db, acme, monkeypatch):
        emp = acme.users[R.EMPLOYEE]
        client.patch(
            f"{ME}/notification-preferences",
            json={"items": [{"category": "payroll", "in_app": True, "email": True}]},
            headers=h(emp),
        )
        notification_service.notify(
            db, tenant_id=acme.org.id, user_ids=[emp.id], type="payroll.payslip_issued", title="Payslip"
        )
        db.flush()

        def boom(_message):
            raise OSError("smtp down")

        monkeypatch.setattr(get_email_sender(), "send", boom)
        # Retried with backoff (Phase 7), then marked failed after the last attempt.
        assert notification_service.send_pending_emails(db) == {"sent": 0, "failed": 0, "retrying": 1}
        assert notification_service.send_pending_emails(db) == {"sent": 0, "failed": 0, "retrying": 0}  # not due yet
        n = db.scalar(select(Notification).where(Notification.type == "payroll.payslip_issued"))
        for _ in range(4):
            n.email_next_attempt_at = None
            db.flush()
            notification_service.send_pending_emails(db)
        db.refresh(n)
        assert n.email_status == "failed" and n.email_attempts == 5


class TestLeaveAttachment:
    def test_required_attachment_blocks_approval_until_added(self, client, db, acme):
        hr = h(acme.users[R.HR_ADMIN])
        t = client.post(
            "/api/v1/leave/types",
            json={
                "leave_type": {"name": "Sick", "code": "SL"},
                "policy": {
                    "effective_from": "2026-01-01",
                    "allow_negative_balance": True,
                    "attachment_required_over_days": "1",
                },
            },
            headers=hr,
        ).json()
        emp = acme.users[R.EMPLOYEE]
        start = date.today() + timedelta(days=40)
        while start.weekday() != 0:
            start += timedelta(days=1)
        req = client.post(
            "/api/v1/leave/requests",
            json={"leave_type_id": t["id"], "start_date": str(start), "end_date": str(start + timedelta(days=1))},
            headers=h(emp),
        )
        rid = req.json()["id"]
        assert req.json()["attachment_required"] is True and req.json()["has_attachment"] is False
        r = client.post(f"/api/v1/leave/requests/{rid}/decision", json={"approve": True}, headers=hr)
        assert r.status_code == 409 and r.json()["error"]["code"] == "attachment_required"
        bad = client.post(
            f"/api/v1/leave/requests/{rid}/attachment",
            files={"file": ("x.exe", b"MZ\x90\x00", "application/octet-stream")},
            headers=h(emp),
        )
        assert bad.status_code == 422
        other = client.post(
            f"/api/v1/leave/requests/{rid}/attachment",
            files={"file": ("note.png", png_bytes(), "image/png")},
            headers=hr,
        )
        assert other.status_code == 404  # only the requester attaches
        ok = client.post(
            f"/api/v1/leave/requests/{rid}/attachment",
            files={"file": ("note.png", png_bytes(), "image/png")},
            headers=h(emp),
        )
        assert ok.status_code == 200 and ok.json()["has_attachment"] is True
        assert client.get(f"/api/v1/leave/requests/{rid}/attachment", headers=hr).status_code == 200
        assert (
            client.post(f"/api/v1/leave/requests/{rid}/decision", json={"approve": True}, headers=hr).status_code == 200
        )


def test_cross_tenant_self_service(client, acme, globex):
    other = h(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{ME}/profile", headers=h(acme.users[R.EMPLOYEE]), params={}).json()["id"] != str(
        globex.employees["someone"].id
    )
    # A token from one company is refused on another company's host.
    r = client.get(f"{ME}/dashboard", headers=auth_headers(acme.users[R.EMPLOYEE], globex.host))
    assert r.status_code in (401, 403)
    assert client.get(f"{ME}/dashboard", headers=other).json()["leave"]["available"] is False


def test_dashboard_decimal_types(client, acme):
    d = client.get(f"{ME}/dashboard", headers=h(acme.users[R.EMPLOYEE])).json()
    assert d["generated_at"] and isinstance(d["requests"]["open_tasks"], int)
    assert Decimal("0") == Decimal(str(d["payroll"].get("net") or 0))
    assert datetime.fromisoformat(d["generated_at"]).tzinfo == UTC or "+00:00" in d["generated_at"]
