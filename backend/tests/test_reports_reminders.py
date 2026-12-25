"""Advanced reports and reminder rules (Phase 7): approved definitions only, validated filters,
permission-aware data (checked again at run and download), queued runs, schedules created once,
expiry, reminder slots, dedupe, preferences and generic e-mail subjects."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode
from app.models import Notification, ReminderRule, ReportRun, SavedReport
from app.services import notification_service, reminder_service, report_library_service
from tests.conftest import auth_headers

R = RoleCode
LIB = "/api/v1/reports/library"


def test_definitions_reflect_permissions_and_plan(client, acme):
    hr = {d["key"]: d for d in client.get(f"{LIB}/definitions", headers=auth_headers(acme.users[R.HR_ADMIN])).json()}
    assert hr["employee_directory"]["available"] and hr["leave_taken"]["available"]
    assert hr["expense_claims"] == {**hr["expense_claims"], "available": False, "reason": "no_permission"}
    assert client.get(f"{LIB}/definitions", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403


def test_preview_with_filters(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    r = client.post(
        f"{LIB}/preview",
        json={"report_key": "employee_directory", "filters": {"department_id": str(acme.departments["FIN"].id)}},
        headers=hr,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [row[1] for row in body["rows"]] == [acme.employees["outsider"].full_name]
    assert "annual_ctc" not in body["columns"] and "Salary" not in " ".join(body["columns"])
    # Filters a report does not accept, unknown values and other companies' ids are refused.
    bad = [
        {"report_key": "employee_directory", "filters": {"leave_type_id": str(acme.departments["FIN"].id)}},
        {"report_key": "employee_directory", "filters": {"status": "fired"}},
        {"report_key": "employee_directory", "filters": {"sql": "1=1"}},
        {"report_key": "attendance_summary", "filters": {"period": "last_year"}},  # longer than 93 days
        {"report_key": "nope", "filters": {}},
    ]
    for body in bad:
        assert client.post(f"{LIB}/preview", json=body, headers=hr).status_code in (404, 422), body


def test_relative_periods():
    d = report_library_service.DEFINITIONS["joiners_and_leavers"]
    f = report_library_service.ReportFilters
    today = date(2026, 5, 15)
    r = report_library_service.resolve_range(d, f(period="last_month"), today)
    assert (r.start, r.end) == (date(2026, 4, 1), date(2026, 4, 30))
    r = report_library_service.resolve_range(d, f(period="last_quarter"), today)
    assert (r.start, r.end) == (date(2026, 1, 1), date(2026, 3, 31))
    r = report_library_service.resolve_range(d, f(period="last_quarter"), date(2026, 2, 10))
    assert (r.start, r.end) == (date(2025, 10, 1), date(2025, 12, 31))
    r = report_library_service.resolve_range(d, f(), today)  # default: last 90 days
    assert r.end == today and (r.end - r.start).days == 89


def test_run_generate_download_and_permission_recheck(client, db, acme):
    hr_user = acme.users[R.HR_ADMIN]
    hr = auth_headers(hr_user)
    r = client.post(f"{LIB}/runs", json={"report_key": "employee_directory", "filters": {}}, headers=hr)
    assert r.status_code == 202 and r.json()["status"] == "queued"
    run_id = r.json()["id"]
    assert report_library_service.process_runs(db) == 1
    run = client.get(f"{LIB}/runs/{run_id}", headers=hr).json()
    assert run["status"] == "succeeded" and run["row_count"] == 10 and run["downloadable"]
    csv = client.get(f"{LIB}/runs/{run_id}/download", headers=hr)
    assert csv.status_code == 200 and csv.text.startswith("Code,Name") and "no-store" in csv.headers["cache-control"]
    assert db.scalar(select(Notification).where(Notification.type == "report.ready")).recipient_user_id == hr_user.id
    # Someone else (even an admin) cannot download it.
    assert (
        client.get(f"{LIB}/runs/{run_id}/download", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).status_code
        == 404
    )
    # Employees cannot export.
    assert (
        client.post(
            f"{LIB}/runs", json={"report_key": "employee_directory"}, headers=auth_headers(acme.users[R.EMPLOYEE])
        ).status_code
        == 403
    )
    # Expired files cannot be downloaded.
    later = datetime.now(UTC) + timedelta(days=30)
    assert report_library_service.expire_files(db, now=later) == 1
    r = client.get(f"{LIB}/runs/{run_id}/download", headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "expired"


def test_run_fails_when_requester_lost_permission(client, db, acme):
    payroll = acme.users[R.PAYROLL_ADMIN]  # reports:read, but no reports:export
    r = client.post(f"{LIB}/runs", json={"report_key": "employee_directory"}, headers=auth_headers(payroll))
    assert r.status_code == 403
    # A queued run whose requester is no longer active fails without data.
    db.add(ReportRun(tenant_id=acme.org.id, report_key="employee_directory", filters={}, requested_by=None))
    db.flush()
    report_library_service.process_runs(db)
    failed = db.scalar(select(ReportRun).where(ReportRun.requested_by.is_(None)))
    assert failed.status == "failed" and failed.file_id is None


def test_saved_and_scheduled_reports(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {
        "name": "Monthly joiners",
        "report_key": "joiners_and_leavers",
        "filters": {"period": "last_month"},
        "schedule": "monthly",
    }
    r = client.post(f"{LIB}/saved", json=body, headers=hr)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["next_run_at"] and saved["filters"] == {"period": "last_month"}
    assert client.post(f"{LIB}/saved", json=body, headers=hr).status_code == 409
    # Other users do not see it.
    assert client.get(f"{LIB}/saved", headers=auth_headers(acme.users[R.COMPANY_ADMIN])).json() == []
    # Due schedules create exactly one run per scheduled time, even if the job runs twice.
    s = db.get(SavedReport, saved["id"])
    s.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
    due_at = s.next_run_at
    db.flush()
    assert report_library_service.schedule_due(db) == 1
    s.next_run_at = due_at
    db.flush()
    assert report_library_service.schedule_due(db) == 0
    assert db.scalar(select(func.count()).select_from(ReportRun).where(ReportRun.saved_report_id == s.id)) == 1
    assert client.post(f"{LIB}/saved/{saved['id']}/run", headers=hr).status_code == 202


# --- Reminder rules ---------------------------------------------------------------------


def test_slots():
    rule = ReminderRule(days_before=2, repeat_every_days=3, max_reminders=3)
    due = date(2026, 6, 10)
    assert reminder_service.slot(date(2026, 6, 7), due, rule) is None
    assert reminder_service.slot(date(2026, 6, 8), due, rule) == date(2026, 6, 8)
    assert reminder_service.slot(date(2026, 6, 12), due, rule) == date(2026, 6, 8)
    assert reminder_service.slot(date(2026, 6, 13), due, rule) == date(2026, 6, 13)
    assert reminder_service.slot(date(2026, 6, 17), due, rule) == date(2026, 6, 16)
    assert reminder_service.slot(date(2026, 6, 30), due, rule) is None  # stale, and max reached


def test_rule_configuration_and_permissions(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    rules = client.get("/api/v1/reminder-rules", headers=hr).json()
    assert {r["kind"] for r in rules} >= {"onboarding_task_due", "asset_return_due"} and not any(
        r["enabled"] for r in rules
    )
    body = {"enabled": True, "days_before": 2, "repeat_every_days": None, "max_reminders": 3}
    assert client.put("/api/v1/reminder-rules/asset_return_due", json=body, headers=hr).status_code == 422
    body["repeat_every_days"] = 2
    r = client.put("/api/v1/reminder-rules/asset_return_due", json=body, headers=hr)
    assert r.status_code == 200 and r.json()["enabled"]
    assert client.get("/api/v1/reminder-rules", headers=auth_headers(acme.users[R.MANAGER])).status_code == 403
    assert client.put("/api/v1/reminder-rules/bogus", json=body, headers=hr).status_code == 422


def test_asset_return_reminders_are_sent_once(client, db, acme, outbox):
    hr_user = acme.users[R.HR_ADMIN]
    hr = auth_headers(hr_user)
    client.put(
        "/api/v1/reminder-rules/asset_return_due",
        json={"enabled": True, "days_before": 3, "repeat_every_days": 2, "max_reminders": 2},
        headers=hr,
    )
    cat = next(c["id"] for c in client.get("/api/v1/assets/categories", headers=hr).json() if c["name"] == "Laptop")
    a = client.post("/api/v1/assets", json={"asset_tag": "REM-1", "category_id": cat}, headers=hr).json()
    due = (date.today() + timedelta(days=1)).isoformat()
    client.post(
        f"/api/v1/assets/{a['id']}/assign",
        json={"employee_id": str(acme.employees["me"].id), "expected_return_date": due},
        headers=hr,
    )
    emp = acme.users[R.EMPLOYEE]
    first = reminder_service.run(db)
    assert first == 2  # the employee and the person who assigned it
    assert reminder_service.run(db) == 0  # same slot: deduplicated
    note = db.scalar(
        select(Notification).where(
            Notification.type == "asset.return_reminder", Notification.recipient_user_id == emp.id
        )
    )
    assert note.title == "Reminder: a company asset is due back" and "REM-1" not in note.title


def test_task_rule_replaces_builtin_reminders_and_email_subject_is_generic(client, db, acme, outbox):
    from app.services import checklist_service

    hr = auth_headers(acme.users[R.HR_ADMIN])
    emp = acme.users[R.EMPLOYEE]
    client.patch(
        "/api/v1/me/notification-preferences",
        json={"items": [{"category": "onboarding", "in_app": True, "email": True}]},
        headers=auth_headers(emp),
    )
    rec = client.post(
        "/api/v1/onboarding",
        json={
            "employee_id": str(acme.employees["me"].id),
            "start_date": date.today().isoformat(),
            "use_default_tasks": False,
        },
        headers=hr,
    ).json()
    client.post(
        f"/api/v1/onboarding/{rec['id']}/tasks",
        json={
            "title": "Sign the confidential NDA for Project X",
            "assignee_user_id": str(emp.id),
            "due_date": date.today().isoformat(),
        },
        headers=hr,
    )
    client.put(
        "/api/v1/reminder-rules/onboarding_task_due",
        json={"enabled": True, "days_before": 0, "repeat_every_days": 1, "max_reminders": 2},
        headers=hr,
    )
    assert checklist_service.send_due_reminders(db) == 0  # rule is on: built-in reminders skipped
    assert reminder_service.run(db) == 1
    outbox.clear()
    notification_service.send_pending_emails(db)
    mail = next(m for m in outbox if m.to == emp.email)
    assert mail.subject == "Onboarding update in ConnectHiveCRM"
    assert "NDA" not in mail.subject and "Project X" not in mail.subject


def test_plan_gating(client, factory):
    fx = factory.org("small", plan="foundation")
    hr = factory.user(fx, R.HR_ADMIN)
    for path in (f"{LIB}/definitions", "/api/v1/reminder-rules"):
        r = client.get(path, headers=auth_headers(hr))
        assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied", path
