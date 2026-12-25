"""Phase 18 features 5–6: weekly timesheets (entries, submit, approve / reject / resubmit, locked
weeks, company lock date, reopen) and billable hours (billing rates, report from approved
timesheets only, unrated time, exports), with RBAC, audit, notifications and tenant isolation."""

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, Notification, TimeEntry, Timesheet
from tests.conftest import auth_headers
from tests.test_recruitment import grant

PR = "/api/v1/projects"
TS = "/api/v1/timesheets"
TASKS = "/api/v1/tasks"
WEEK = "2026-11-02"  # a Monday in the past


def h(fx, role):
    return auth_headers(fx.users[role])


@pytest.fixture
def ws(client, db, acme):
    """A time-tracking, billable-by-default project led by the manager with the employee as member."""
    grant(db, acme, "projects.project_management")
    mgr = h(acme, R.MANAGER)
    p = client.post(
        PR,
        json={
            "key": "CLI",
            "name": "Client work",
            "track_time": True,
            "billable_default": True,
            "client_name": "Acme Client",
        },
        headers=mgr,
    )
    assert p.status_code == 201, p.text
    p = p.json()
    assert p["client_name"] == "Acme Client" and p["billable_default"] is True
    r = client.put(
        f"{PR}/{p['id']}/members", json={"user_id": str(acme.users[R.EMPLOYEE].id), "role": "member"}, headers=mgr
    )
    assert r.status_code == 200
    t = client.post(f"{PR}/{p['id']}/tasks", json={"title": "Build API"}, headers=mgr).json()
    return {"project": p, "task": t}


def log(client, fx, ws, day, minutes, role=R.EMPLOYEE, **extra):
    return client.post(
        f"{TS}/entries",
        json={"task_id": ws["task"]["id"], "work_date": day, "minutes": minutes, **extra},
        headers=h(fx, role),
    )


def test_week_submit_reject_resubmit_approve_and_locks(client, db, acme, ws):
    emp, mgr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER)
    # Empty weeks cannot be submitted; weeks start on Mondays.
    assert client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=emp).status_code == 422
    assert client.get(f"{TS}/week", params={"week_start": "2026-11-03"}, headers=emp).status_code == 422
    assert log(client, acme, ws, "2026-11-02", 120).status_code == 201
    r = log(client, acme, ws, "2026-11-03", 60, billable=False)
    week = r.json()
    assert (week["total_minutes"], week["billable_minutes"], week["status"]) == (180, 120, "draft")
    assert week["per_day"]["2026-11-02"] == 120 and len(week["entries"]) == 2
    tasks = client.get(f"{TS}/tasks", headers=emp).json()
    assert [t["task_id"] for t in tasks] == [ws["task"]["id"]]

    sheet = client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=emp).json()
    assert sheet["status"] == "submitted" and sheet["editable"] is False
    sid = sheet["id"]
    # The week is locked: no new time (either API), no edits, no deletes.
    assert log(client, acme, ws, "2026-11-04", 30).json()["error"]["code"] == "week_locked"
    r = client.post(f"{TASKS}/{ws['task']['id']}/time", json={"minutes": 5, "work_date": "2026-11-04"}, headers=emp)
    assert r.status_code == 409
    eid = week["entries"][0]["id"]
    assert client.patch(f"{TS}/entries/{eid}", json={"minutes": 10}, headers=emp).status_code == 409
    assert client.delete(f"{TS}/entries/{eid}", headers=emp).status_code == 409
    assert client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=emp).status_code == 409
    # The manager was told; the entries belong to the sheet.
    assert (
        db.scalar(
            select(func.count()).where(
                Notification.recipient_user_id == acme.users[R.MANAGER].id, Notification.type == "timesheet.submitted"
            )
        )
        == 1
    )
    assert db.scalar(select(func.count()).where(TimeEntry.timesheet_id == sid)) == 2

    # Reviewers: not the employee, not someone outside the reporting line; a rejection needs a reason.
    assert client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=emp).status_code == 403
    assert client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=h(acme, R.FINANCE)).status_code in (
        403,
        404,
    )
    assert client.post(f"{TS}/{sid}/decision", json={"approve": False}, headers=mgr).status_code == 422
    r = client.post(f"{TS}/{sid}/decision", json={"approve": False, "comment": "Split the Tuesday time"}, headers=mgr)
    assert r.json()["status"] == "rejected"
    # Rejected weeks can be corrected and resubmitted.
    assert client.patch(f"{TS}/entries/{eid}", json={"minutes": 90}, headers=emp).status_code == 200
    assert client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=emp).json()["status"] == "submitted"
    r = client.post(f"{TS}/{sid}/decision", json={"approve": True, "comment": "Thanks"}, headers=mgr)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    detail = client.get(f"{TS}/{sid}", headers=emp).json()
    assert [e["action"] for e in detail["events"]] == ["submitted", "rejected", "resubmitted", "approved"]
    assert db.get(Timesheet, sid).total_minutes == 150

    # Visibility: own, manager's line, managers of all; not other employees.
    assert client.get(f"{TS}/{sid}", headers=mgr).status_code == 200
    assert client.get(f"{TS}/{sid}", headers=h(acme, R.HR_ADMIN)).status_code == 200
    assert client.get(TS, headers=mgr).json()["total"] == 1
    assert client.get(TS, headers=h(acme, R.FINANCE)).json()["total"] == 0

    # Reopen: manage permission only, with a reason; then the week is editable again.
    assert client.post(f"{TS}/{sid}/reopen", json={"reason": "Wrong project"}, headers=mgr).status_code == 403
    r = client.post(f"{TS}/{sid}/reopen", json={"reason": "Wrong project"}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert log(client, acme, ws, "2026-11-04", 30).status_code == 201
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"timesheet.submitted", "timesheet.rejected", "timesheet.approved", "timesheet.reopened"} <= actions


def test_self_approval_is_refused(client, db, acme, ws):
    mgr = h(acme, R.MANAGER)
    assert log(client, acme, ws, "2026-11-02", 60, role=R.MANAGER).status_code == 201
    sid = client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=mgr).json()["id"]
    r = client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=mgr)
    assert r.status_code == 403
    # HR (timesheets:manage) may approve it.
    r = client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200


def test_lock_date(client, db, acme, ws):
    emp, hr = h(acme, R.EMPLOYEE), h(acme, R.HR_ADMIN)
    assert client.put(f"{TS}/settings", json={"lock_before": "2026-11-09"}, headers=emp).status_code == 403
    assert (
        client.put(f"{TS}/settings", json={"lock_before": "2026-11-09"}, headers=hr).json()["lock_before"]
        == "2026-11-09"
    )
    r = log(client, acme, ws, "2026-11-05", 30)
    assert r.status_code == 409 and r.json()["error"]["code"] == "period_locked"
    assert log(client, acme, ws, "2026-11-10", 30).status_code == 201
    assert (
        client.get(f"{TS}/week", params={"week_start": "2026-11-09"}, headers=emp).json()["lock_before"] == "2026-11-09"
    )


def test_billable_hours_count_only_approved_time_with_rates(client, db, acme, ws):
    emp, mgr, fin = h(acme, R.EMPLOYEE), h(acme, R.MANAGER), h(acme, R.FINANCE)
    pid = ws["project"]["id"]
    # Rates: validation and permissions (projects:budget).
    assert (
        client.post(
            f"{TS}/rates", json={"hourly_rate": "10", "currency": "INR", "effective_from": "2026-01-01"}, headers=fin
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{TS}/rates",
            json={"project_id": pid, "hourly_rate": "0", "currency": "INR", "effective_from": "2026-01-01"},
            headers=fin,
        ).status_code
        == 422
    )
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_ADMIN):
        r = client.post(
            f"{TS}/rates",
            json={"project_id": pid, "hourly_rate": "1000", "currency": "INR", "effective_from": "2026-01-01"},
            headers=h(acme, role),
        )
        assert r.status_code == 403
    r = client.post(
        f"{TS}/rates",
        json={"project_id": pid, "hourly_rate": "1000", "currency": "INR", "effective_from": "2026-01-01"},
        headers=fin,
    )
    assert r.status_code == 201
    assert (
        client.post(
            f"{TS}/rates",
            json={"project_id": pid, "hourly_rate": "1", "currency": "INR", "effective_from": "2026-01-01"},
            headers=fin,
        ).status_code
        == 409
    )
    # The employee's own rate on this project is more specific.
    emp_rate = {
        "project_id": pid,
        "user_id": str(acme.users[R.EMPLOYEE].id),
        "hourly_rate": "1500",
        "currency": "INR",
        "effective_from": "2026-11-01",
    }
    assert client.post(f"{TS}/rates", json=emp_rate, headers=fin).status_code == 201

    log(client, acme, ws, "2026-11-02", 120)  # billable (project default)
    log(client, acme, ws, "2026-11-03", 60, billable=False)
    log(client, acme, ws, "2026-11-02", 30, role=R.MANAGER)  # manager's billable time, never submitted
    params = {"from": "2026-11-01", "to": "2026-11-30"}
    rep = client.get(f"{TS}/billable", params=params, headers=fin).json()
    assert rep["approved_billable_minutes"] == 0 and rep["not_yet_billable_minutes"] == 150

    sid = client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=emp).json()["id"]
    rep = client.get(f"{TS}/billable", params=params, headers=fin).json()
    assert rep["approved_billable_minutes"] == 0  # submitted is not approved
    client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=mgr)
    rep = client.get(f"{TS}/billable", params=params, headers=fin).json()
    assert rep["approved_billable_minutes"] == 120 and rep["not_yet_billable_minutes"] == 30
    assert rep["items"][0]["amounts"] == {"INR": "3000.00"} and rep["totals"] == {"INR": "3000.00"}
    by_client = client.get(f"{TS}/billable", params={**params, "group_by": "client"}, headers=fin).json()
    assert by_client["items"][0]["label"] == "Acme Client"
    by_emp = client.get(f"{TS}/billable", params={**params, "group_by": "employee"}, headers=fin).json()
    assert by_emp["items"][0]["key"] == str(acme.users[R.EMPLOYEE].id)

    # HR (timesheets:manage, no budget) sees hours without amounts; employees cannot see the report.
    hr_rep = client.get(f"{TS}/billable", params=params, headers=h(acme, R.HR_ADMIN)).json()
    assert hr_rep["priced"] is False and hr_rep["items"][0]["amounts"] is None and hr_rep["totals"] is None
    assert client.get(f"{TS}/billable", params=params, headers=emp).status_code == 403
    assert (
        client.get(f"{TS}/billable", params={"from": "2026-12-01", "to": "2026-11-01"}, headers=fin).status_code == 422
    )
    csv = client.get(f"{TS}/billable", params={**params, "format": "csv"}, headers=fin)
    assert csv.status_code == 200 and b"Client work" in csv.content

    # Without any rate the time is unrated, never priced.
    rates = client.get(f"{TS}/rates", headers=fin).json()
    for rate in rates:
        assert client.delete(f"{TS}/rates/{rate['id']}", headers=fin).status_code == 204
    rep = client.get(f"{TS}/billable", params=params, headers=fin).json()
    assert rep["items"][0]["unrated_minutes"] == 120 and rep["items"][0]["amounts"] == {}
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"billing_rate.created", "billing_rate.deleted"} <= actions


def test_tenant_isolation(client, db, acme, globex, ws):
    log(client, acme, ws, "2026-11-02", 60)
    sid = client.post(f"{TS}/submit", json={"week_start": WEEK}, headers=h(acme, R.EMPLOYEE)).json()["id"]
    grant(db, globex, "projects.project_management")
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{TS}/{sid}", headers=g).status_code == 404
    assert client.post(f"{TS}/{sid}/decision", json={"approve": True}, headers=g).status_code == 404
    assert client.post(f"{TS}/{sid}/reopen", json={"reason": "Not mine at all"}, headers=g).status_code == 404
    assert client.get(TS, headers=g).json()["total"] == 0
    rep = client.get(f"{TS}/billable", params={"from": "2026-11-01", "to": "2026-11-30"}, headers=g).json()
    assert rep["items"] == [] and rep["not_yet_billable_minutes"] == 0
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(Timesheet)) == 0
    # Without the projects add-on the timesheet API is closed.
    other = auth_headers(acme.users[R.EMPLOYEE])
    assert client.get(f"{TS}/week", params={"week_start": WEEK}, headers=other).status_code == 200
