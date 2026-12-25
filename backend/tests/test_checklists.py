"""Onboarding and offboarding: creation, defaults, assignment, status transitions, overdue
calculation in the company time zone, owner-only completion, finalisation, reminders,
audit and isolation."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, Employee, Notification, OnboardingTask, TenantMembership
from app.services import checklist_service
from tests.conftest import auth_headers

R = RoleCode


def start_onboarding(client, user, employee_id, **extra):
    return client.post(
        "/api/v1/onboarding", json={"employee_id": str(employee_id), **extra}, headers=auth_headers(user)
    )


class TestOnboarding:
    def test_create_with_default_tasks_and_notify_owners(self, client, db, acme):
        me = acme.employees["me"]
        r = start_onboarding(client, acme.users[R.HR_ADMIN], me.id, start_date="2026-11-02")
        assert r.status_code == 201, r.text
        rec = r.json()
        assert rec["status"] == "not_started" and len(rec["tasks"]) == 5
        assert rec["target_date"] == "2026-11-16"
        owners = {t["title"]: t["assignee"]["id"] for t in rec["tasks"]}
        assert owners["Complete employee profile"] == str(acme.users[R.EMPLOYEE].id)
        assert owners["Complete joining formalities"] == str(acme.users[R.HR_ADMIN].id)
        note = db.scalar(select(Notification).where(Notification.recipient_user_id == acme.users[R.EMPLOYEE].id))
        assert note.type == "onboarding.task_assigned" and note.link == f"/onboarding/{rec['id']}"
        assert db.scalar(select(AuditLog).where(AuditLog.action == "onboarding.started")).meta["employee_id"] == str(
            me.id
        )

    def test_one_open_record_per_employee(self, client, acme):
        me = acme.employees["me"]
        assert start_onboarding(client, acme.users[R.HR_ADMIN], me.id).status_code == 201
        r = start_onboarding(client, acme.users[R.HR_ADMIN], me.id)
        assert r.status_code == 409 and r.json()["error"]["code"] == "already_open"

    def test_status_follows_tasks(self, client, acme):
        hr = acme.users[R.HR_ADMIN]
        rec = start_onboarding(client, hr, acme.employees["outsider"].id, use_default_tasks=False).json()
        rec = client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks", json={"title": "Sign NDA"}, headers=auth_headers(hr)
        ).json()
        rec = client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks", json={"title": "Laptop"}, headers=auth_headers(hr)
        ).json()
        t1, t2 = rec["tasks"]
        r = client.patch(f"/api/v1/onboarding/tasks/{t1['id']}", json={"status": "completed"}, headers=auth_headers(hr))
        assert r.json()["status"] == "in_progress" and r.json()["progress"] == {
            "total": 2,
            "completed": 1,
            "overdue": 0,
        }
        r = client.patch(f"/api/v1/onboarding/tasks/{t2['id']}", json={"status": "cancelled"}, headers=auth_headers(hr))
        assert r.json()["status"] == "completed" and r.json()["completed_at"]
        # Closed records are history: no more changes to tasks.
        assert (
            client.patch(
                f"/api/v1/onboarding/tasks/{t1['id']}", json={"status": "pending"}, headers=auth_headers(hr)
            ).status_code
            == 409
        )

    def test_cannot_complete_with_pending_tasks_but_can_cancel(self, client, acme):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        rec = start_onboarding(client, acme.users[R.HR_ADMIN], acme.employees["outsider"].id).json()
        r = client.patch(f"/api/v1/onboarding/{rec['id']}", json={"status": "completed"}, headers=hr)
        assert r.status_code == 409 and r.json()["error"]["code"] == "tasks_pending"
        r = client.patch(f"/api/v1/onboarding/{rec['id']}", json={"status": "cancelled"}, headers=hr)
        assert r.json()["status"] == "cancelled" and {t["status"] for t in r.json()["tasks"]} == {"cancelled"}
        # A new onboarding can start after cancellation.
        assert start_onboarding(client, acme.users[R.HR_ADMIN], acme.employees["outsider"].id).status_code == 201

    def test_overdue_uses_company_time_zone(self, client, db, acme, monkeypatch):
        hr = acme.users[R.HR_ADMIN]
        rec = start_onboarding(client, hr, acme.employees["outsider"].id, use_default_tasks=False).json()
        client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks",
            json={"title": "Due yesterday", "due_date": "2026-03-01"},
            headers=auth_headers(hr),
        )
        client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks",
            json={"title": "Due today", "due_date": "2026-03-02"},
            headers=auth_headers(hr),
        )
        monkeypatch.setattr(checklist_service, "company_today", lambda db, tenant_id: date(2026, 3, 2))
        detail = client.get(f"/api/v1/onboarding/{rec['id']}", headers=auth_headers(hr)).json()
        assert {t["title"]: t["overdue"] for t in detail["tasks"]} == {"Due yesterday": True, "Due today": False}
        listed = client.get("/api/v1/onboarding", params={"overdue_only": True}, headers=auth_headers(hr)).json()
        assert [x["id"] for x in listed["items"]] == [rec["id"]]
        monkeypatch.undo()
        acme.org.timezone = "Pacific/Kiritimati"  # UTC+14
        db.flush()
        tz_today = datetime.now(__import__("zoneinfo").ZoneInfo("Pacific/Kiritimati")).date()
        assert checklist_service.company_today(db, acme.org.id) == tz_today

    def test_task_owner_may_only_toggle_completion(self, client, acme):
        hr = acme.users[R.HR_ADMIN]
        employee = acme.users[R.EMPLOYEE]
        rec = start_onboarding(client, hr, acme.employees["me"].id).json()
        mine = next(t for t in rec["tasks"] if t["assignee"]["id"] == str(employee.id))
        theirs = next(t for t in rec["tasks"] if t["assignee"]["id"] == str(hr.id))
        h = auth_headers(employee)
        assert (
            client.patch(f"/api/v1/onboarding/tasks/{mine['id']}", json={"status": "completed"}, headers=h).status_code
            == 200
        )
        assert (
            client.patch(f"/api/v1/onboarding/tasks/{mine['id']}", json={"title": "Renamed"}, headers=h).status_code
            == 403
        )
        assert (
            client.patch(f"/api/v1/onboarding/tasks/{mine['id']}", json={"status": "cancelled"}, headers=h).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/onboarding/tasks/{theirs['id']}", json={"status": "completed"}, headers=h
            ).status_code
            == 404
        )
        # Owners see the record their task is on, and their own task list.
        assert client.get(f"/api/v1/onboarding/{rec['id']}", headers=h).status_code == 200
        my = client.get("/api/v1/tasks/mine", headers=h).json()
        assert {t["kind"] for t in my} == {"onboarding"} and all(t["status"] == "pending" for t in my)

    def test_assignee_must_be_active_member_of_company(self, client, acme, globex):
        hr = auth_headers(acme.users[R.HR_ADMIN])
        rec = start_onboarding(
            client, acme.users[R.HR_ADMIN], acme.employees["outsider"].id, use_default_tasks=False
        ).json()
        r = client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks",
            json={"title": "Bad owner", "assignee_user_id": str(globex.users[R.COMPANY_ADMIN].id)},
            headers=hr,
        )
        assert r.status_code == 422

    @pytest.mark.parametrize("role", [R.MANAGER, R.EMPLOYEE, R.FINANCE, R.PAYROLL_ADMIN])
    def test_permissions(self, client, acme, role):
        h = auth_headers(acme.users[role])
        assert client.get("/api/v1/onboarding", headers=h).status_code == 403
        assert start_onboarding(client, acme.users[role], acme.employees["outsider"].id).status_code == 403

    def test_isolation(self, client, acme, globex):
        rec = start_onboarding(client, acme.users[R.HR_ADMIN], acme.employees["outsider"].id).json()
        g = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"/api/v1/onboarding/{rec['id']}", headers=g).status_code == 404
        assert client.get("/api/v1/onboarding", headers=g).json()["total"] == 0
        assert start_onboarding(client, globex.users[R.COMPANY_ADMIN], acme.employees["outsider"].id).status_code == 404
        task = rec["tasks"][0]["id"]
        assert (
            client.patch(f"/api/v1/onboarding/tasks/{task}", json={"status": "completed"}, headers=g).status_code == 404
        )


class TestOffboarding:
    def start(self, client, user, employee_id, **extra):
        payload = {
            "employee_id": str(employee_id),
            "exit_date": "2026-12-31",
            "reason_category": "resignation",
            "reason_notes": "Moving abroad",
        }
        return client.post("/api/v1/offboarding", json={**payload, **extra}, headers=auth_headers(user))

    def test_exit_reason_visible_only_to_managers(self, client, acme):
        rec = self.start(client, acme.users[R.HR_ADMIN], acme.employees["outsider"].id).json()
        assert rec["reason_category"] == "resignation" and rec["reason_notes"] == "Moving abroad"
        exec_view = client.get(
            f"/api/v1/offboarding/{rec['id']}", headers=auth_headers(acme.users[R.HR_EXECUTIVE])
        ).json()
        assert exec_view["reason_category"] is None and exec_view["reason_notes"] is None
        assert (
            client.post(
                "/api/v1/offboarding",
                json={"employee_id": str(acme.employees["me"].id), "exit_date": "2026-12-31"},
                headers=auth_headers(acme.users[R.HR_EXECUTIVE]),
            ).status_code
            == 403
        )

    def test_creating_offboarding_does_not_deactivate_anything(self, client, db, acme):
        me = acme.employees["me"]
        self.start(client, acme.users[R.HR_ADMIN], me.id)
        membership = db.scalar(select(TenantMembership).where(TenantMembership.employee_id == me.id))
        assert membership.status == "active"
        assert client.get("/api/v1/auth/me", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 200

    def test_finalize_requires_done_tasks_confirmation_and_permission(self, client, db, acme):
        me = acme.employees["me"]
        hr = acme.users[R.HR_ADMIN]
        rec = self.start(client, hr, me.id).json()
        url = f"/api/v1/offboarding/{rec['id']}/finalize"
        r = client.post(url, json={"confirm": True}, headers=auth_headers(hr))
        assert r.status_code == 409 and r.json()["error"]["code"] == "tasks_pending"
        for t in rec["tasks"]:
            client.patch(f"/api/v1/offboarding/tasks/{t['id']}", json={"status": "completed"}, headers=auth_headers(hr))
        assert client.post(url, json={"confirm": False}, headers=auth_headers(hr)).status_code == 422
        r = client.post(url, json={"confirm": True, "deactivate_account": True}, headers=auth_headers(hr))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["finalized_at"] and body["account_deactivated"] is True and body["can_finalize"] is False
        db.expire_all()
        assert db.get(Employee, me.id).status.value == "exited"
        assert client.get("/api/v1/auth/me", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 401
        log = db.scalar(select(AuditLog).where(AuditLog.action == "offboarding.finalized"))
        assert log.meta["deactivate_account"] is True and "Moving abroad" not in str(log.meta)
        assert client.post(url, json={"confirm": True}, headers=auth_headers(hr)).status_code == 409

    def test_finalize_without_account_deactivation(self, client, db, acme):
        me = acme.employees["me"]
        hr = acme.users[R.HR_ADMIN]
        rec = self.start(client, hr, me.id, use_default_tasks=False).json()
        r = client.post(f"/api/v1/offboarding/{rec['id']}/finalize", json={"confirm": True}, headers=auth_headers(hr))
        assert r.status_code == 200 and r.json()["account_deactivated"] is False
        assert client.get("/api/v1/auth/me", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 200

    def test_deactivating_account_needs_users_deactivate(self, client, db, acme):
        # A custom role that manages offboarding but cannot deactivate users.
        admin = acme.users[R.COMPANY_ADMIN]
        role = client.post(
            "/api/v1/company/roles",
            json={
                "name": "Exit coordinator",
                "permissions": ["offboarding:read", "offboarding:manage", "employees:read:all"],
            },
            headers=auth_headers(admin),
        ).json()
        coord = acme.users[R.HR_EXECUTIVE]
        client.put(f"/api/v1/company/users/{coord.id}/role", json={"role_id": role["id"]}, headers=auth_headers(admin))
        rec = self.start(client, coord, acme.employees["me"].id, use_default_tasks=False).json()
        r = client.post(
            f"/api/v1/offboarding/{rec['id']}/finalize",
            json={"confirm": True, "deactivate_account": True},
            headers=auth_headers(coord),
        )
        assert r.status_code == 403


class TestReminders:
    def test_due_and_overdue_reminders_are_sent_once(self, client, db, acme, monkeypatch):
        hr = acme.users[R.HR_ADMIN]
        rec = start_onboarding(client, hr, acme.employees["outsider"].id, use_default_tasks=False).json()
        today = checklist_service.company_today(db, acme.org.id)
        for title, due in (
            ("Tomorrow", today + timedelta(days=1)),
            ("Late", today - timedelta(days=2)),
            ("Later", today + timedelta(days=9)),
        ):
            client.post(
                f"/api/v1/onboarding/{rec['id']}/tasks",
                json={
                    "title": title,
                    "due_date": due.isoformat(),
                    "assignee_user_id": str(acme.users[R.HR_EXECUTIVE].id),
                },
                headers=auth_headers(hr),
            )
        first = checklist_service.send_due_reminders(db)
        second = checklist_service.send_due_reminders(db)
        assert first == 2 and second == 0
        types = set(
            db.scalars(select(Notification.type).where(Notification.recipient_user_id == acme.users[R.HR_EXECUTIVE].id))
        )
        assert {"onboarding.task_due", "onboarding.task_overdue"} <= types

    def test_reminders_skip_completed_tasks(self, client, db, acme):
        hr = acme.users[R.HR_ADMIN]
        rec = start_onboarding(client, hr, acme.employees["outsider"].id, use_default_tasks=False).json()
        rec = client.post(
            f"/api/v1/onboarding/{rec['id']}/tasks",
            json={"title": "Done", "due_date": date.today().isoformat(), "assignee_user_id": str(hr.id)},
            headers=auth_headers(hr),
        ).json()
        client.patch(
            f"/api/v1/onboarding/tasks/{rec['tasks'][0]['id']}", json={"status": "completed"}, headers=auth_headers(hr)
        )
        assert checklist_service.send_due_reminders(db) == 0
        assert db.scalar(select(OnboardingTask).where(OnboardingTask.title == "Done")).status == "completed"
