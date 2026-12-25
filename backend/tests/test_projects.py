"""Projects and tasks (Phase 10, increments 5–6): add-on entitlement, membership-based access and
project roles, budget visibility, sequential task numbers, configurable statuses and transitions,
dependencies (no cycles, blocking "done"), subtasks, optimistic versions, comments with member-only
mentions, notifications without content, due/overdue notices once per day, restricted time entries,
workload and report aggregation, archive, tenant isolation."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import Notification
from app.services import project_service
from tests.conftest import auth_headers
from tests.test_recruitment import grant

URL = "/api/v1/projects"
TASKS = "/api/v1/tasks"


@pytest.fixture
def pm(db, acme):
    grant(db, acme, "projects.project_management")
    return acme


def h(fx, role):
    return auth_headers(fx.users[role])


def project(client, fx, role=R.MANAGER, **extra):
    r = client.post(URL, json={"key": "WEB", "name": "Website", **extra}, headers=h(fx, role))
    assert r.status_code == 201, r.text
    return r.json()


def add(client, fx, pid, role_of, member_role="member", by=R.MANAGER):
    r = client.put(
        f"{URL}/{pid}/members", json={"user_id": str(fx.users[role_of].id), "role": member_role}, headers=h(fx, by)
    )
    assert r.status_code == 200, r.text


def task(client, fx, pid, role=R.MANAGER, **extra):
    r = client.post(f"{URL}/{pid}/tasks", json={"title": "Build login page", **extra}, headers=h(fx, role))
    assert r.status_code == 201, r.text
    return r.json()


def test_needs_add_on_and_create_permission(client, db, acme):
    assert client.get(URL, headers=h(acme, R.MANAGER)).json()["error"]["code"] == "entitlement_denied"
    grant(db, acme, "projects.project_management")
    assert client.post(URL, json={"key": "X1", "name": "Nope"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert (
        client.post(
            URL, json={"key": "OK", "name": "Fine", "budget_amount": "5000"}, headers=h(acme, R.MANAGER)
        ).status_code
        == 403
    )  # no budget permission


def test_membership_access_and_roles(client, db, pm):
    p = project(client, pm)
    assert p["my_role"] == "owner"
    # Not a member, no read-all: invisible.
    assert client.get(f"{URL}/{p['id']}", headers=h(pm, R.EMPLOYEE)).status_code == 404
    assert client.get(URL, headers=h(pm, R.EMPLOYEE)).json()["items"] == []
    # HR admin has projects:read:all (sees it, but has no project role to edit tasks).
    assert client.get(f"{URL}/{p['id']}", headers=h(pm, R.HR_ADMIN)).status_code == 200
    assert client.post(f"{URL}/{p['id']}/tasks", json={"title": "x"}, headers=h(pm, R.HR_ADMIN)).status_code == 403
    add(client, pm, p["id"], R.EMPLOYEE, "viewer")
    assert client.post(f"{URL}/{p['id']}/tasks", json={"title": "x"}, headers=h(pm, R.EMPLOYEE)).status_code == 403
    add(client, pm, p["id"], R.EMPLOYEE, "member")
    assert client.post(f"{URL}/{p['id']}/tasks", json={"title": "x"}, headers=h(pm, R.EMPLOYEE)).status_code == 201
    # Members cannot manage the project or members; the last owner cannot leave.
    assert client.patch(f"{URL}/{p['id']}", json={"name": "Hacked"}, headers=h(pm, R.EMPLOYEE)).status_code == 403
    r = client.put(
        f"{URL}/{p['id']}/members",
        json={"user_id": str(pm.users[R.MANAGER].id), "role": None},
        headers=h(pm, R.MANAGER),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "last_owner"


def test_budget_visibility(client, pm):
    p = project(client, pm, role=R.COMPANY_ADMIN, budget_amount="250000", budget_currency="INR")
    assert float(p["budget_amount"]) == 250000
    add(client, pm, p["id"], R.MANAGER, "manager", by=R.COMPANY_ADMIN)
    seen = client.get(f"{URL}/{p['id']}", headers=h(pm, R.MANAGER)).json()
    assert seen["budget_amount"] is None and seen["budget_visible"] is False
    assert client.patch(f"{URL}/{p['id']}", json={"budget_amount": "1"}, headers=h(pm, R.MANAGER)).status_code == 403
    assert (
        float(client.get(f"{URL}/{p['id']}", headers=h(pm, R.FINANCE)).json()["budget_amount"]) == 250000
    )  # finance: read-all + budget


def test_tasks_numbers_statuses_transitions_and_versions(client, pm):
    p = project(client, pm)
    t1, t2 = task(client, pm, p["id"]), task(client, pm, p["id"], title="API")
    assert (t1["ref"], t2["ref"]) == ("WEB-1", "WEB-2") and t1["status"]["key"] == "todo"
    statuses = {s["key"]: s["id"] for s in client.get(f"{URL}/{p['id']}", headers=h(pm, R.MANAGER)).json()["statuses"]}
    # "done" may only be reached from "review".
    items = [
        {"key": "todo", "label": "To do", "category": "todo"},
        {"key": "in_progress", "label": "Doing", "category": "in_progress"},
        {"key": "review", "label": "Review", "category": "in_progress"},
        {"key": "done", "label": "Done", "category": "done", "allowed_from": ["review"]},
    ]
    assert client.put(f"{URL}/{p['id']}/statuses", json={"items": items}, headers=h(pm, R.MANAGER)).status_code == 200
    r = client.patch(f"{TASKS}/{t1['id']}", json={"status_id": statuses["done"]}, headers=h(pm, R.MANAGER))
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_transition"
    r = client.patch(
        f"{TASKS}/{t1['id']}",
        json={"status_id": statuses["review"], "version": t1["version"]},
        headers=h(pm, R.MANAGER),
    )
    assert r.json()["status"]["key"] == "review"
    stale = client.patch(f"{TASKS}/{t1['id']}", json={"title": "x", "version": t1["version"]}, headers=h(pm, R.MANAGER))
    assert stale.json()["error"]["code"] == "stale_version"
    done = client.patch(f"{TASKS}/{t1['id']}", json={"status_id": statuses["done"]}, headers=h(pm, R.MANAGER)).json()
    assert done["completed_at"] is not None
    bad = [i for i in items if i["category"] != "done"]
    assert client.put(f"{URL}/{p['id']}/statuses", json={"items": bad}, headers=h(pm, R.MANAGER)).status_code == 422


def test_dependencies_reject_cycles_and_block_done(client, pm):
    p = project(client, pm)
    a, b, c = (task(client, pm, p["id"], title=t) for t in ("A", "B", "C"))
    hm = h(pm, R.MANAGER)
    assert (
        client.post(f"{TASKS}/{b['id']}/dependencies", json={"depends_on_id": a["id"]}, headers=hm).status_code == 200
    )
    assert (
        client.post(f"{TASKS}/{c['id']}/dependencies", json={"depends_on_id": b["id"]}, headers=hm).status_code == 200
    )
    cyc = client.post(f"{TASKS}/{a['id']}/dependencies", json={"depends_on_id": c["id"]}, headers=hm)
    assert cyc.status_code == 409 and cyc.json()["error"]["code"] == "circular_dependency"
    selfdep = client.post(f"{TASKS}/{a['id']}/dependencies", json={"depends_on_id": a["id"]}, headers=hm)
    assert selfdep.json()["error"]["code"] == "circular_dependency"
    done = next(
        s["id"] for s in client.get(f"{URL}/{p['id']}", headers=hm).json()["statuses"] if s["category"] == "done"
    )
    blocked = client.patch(f"{TASKS}/{b['id']}", json={"status_id": done}, headers=hm)
    assert blocked.json()["error"]["code"] == "blocked_by_dependency"
    client.patch(f"{TASKS}/{a['id']}", json={"status_id": done}, headers=hm)
    assert client.patch(f"{TASKS}/{b['id']}", json={"status_id": done}, headers=hm).status_code == 200
    other = project(client, pm, key="OPS", name="Ops")
    x = task(client, pm, other["id"])
    assert (
        client.post(f"{TASKS}/{x['id']}/dependencies", json={"depends_on_id": a["id"]}, headers=hm).status_code == 422
    )


def test_subtasks_assignees_and_filters(client, pm):
    p = project(client, pm)
    add(client, pm, p["id"], R.EMPLOYEE)
    parent = task(client, pm, p["id"], title="Epic", labels=["frontend"])
    sub = task(
        client,
        pm,
        p["id"],
        title="Sub",
        parent_id=parent["id"],
        assignee_id=str(pm.users[R.EMPLOYEE].id),
        due_date=str(date.today() - timedelta(days=1)),
    )
    assert (
        client.post(
            f"{URL}/{p['id']}/tasks", json={"title": "Subsub", "parent_id": sub["id"]}, headers=h(pm, R.MANAGER)
        ).status_code
        == 422
    )
    outsider = client.post(
        f"{URL}/{p['id']}/tasks",
        json={"title": "x", "assignee_id": str(pm.users[R.HR_ADMIN].id)},
        headers=h(pm, R.MANAGER),
    )
    assert outsider.status_code == 422  # assignee must be a member
    mine = client.get(f"{TASKS}?mine=true", headers=h(pm, R.EMPLOYEE)).json()["items"]
    assert [t["ref"] for t in mine] == [sub["ref"]]
    assert [
        t["ref"]
        for t in client.get(f"{TASKS}?project_id={p['id']}&overdue=true", headers=h(pm, R.MANAGER)).json()["items"]
    ] == [sub["ref"]]
    assert [
        t["ref"]
        for t in client.get(f"{TASKS}?project_id={p['id']}&label=frontend", headers=h(pm, R.MANAGER)).json()["items"]
    ] == [parent["ref"]]
    detail = client.get(f"{TASKS}/{parent['id']}", headers=h(pm, R.MANAGER)).json()
    assert detail["subtasks"][0]["ref"] == sub["ref"]


def test_notifications_and_mentions(client, db, pm):
    p = project(client, pm)
    add(client, pm, p["id"], R.EMPLOYEE)
    t = task(client, pm, p["id"], assignee_id=str(pm.users[R.EMPLOYEE].id), description="Confidential launch plan")
    note = db.scalar(select(Notification).where(Notification.type == "project.task_assigned"))
    assert note.recipient_user_id == pm.users[R.EMPLOYEE].id and "Confidential" not in note.title
    emp, hr = pm.users[R.EMPLOYEE], pm.users[R.HR_ADMIN]
    body = f"Please check @[{emp.id}] and @[{hr.id}]"
    r = client.post(f"{TASKS}/{t['id']}/comments", json={"body": body}, headers=h(pm, R.MANAGER))
    assert r.json()[0]["mentions"] == [str(emp.id)]  # HR admin is not a member: ignored
    mentions = db.scalars(select(Notification).where(Notification.type == "project.mention")).all()
    assert [n.recipient_user_id for n in mentions] == [emp.id]
    # Non-members cannot comment even with read-all.
    assert client.post(f"{TASKS}/{t['id']}/comments", json={"body": "hi"}, headers=h(pm, R.HR_ADMIN)).status_code == 403


def test_due_and_overdue_notices_once_per_day(client, db, pm):
    p = project(client, pm)
    add(client, pm, p["id"], R.EMPLOYEE)
    today = date(2026, 11, 10)
    task(client, pm, p["id"], title="Tomorrow", assignee_id=str(pm.users[R.EMPLOYEE].id), due_date="2026-11-11")
    task(client, pm, p["id"], title="Late", assignee_id=str(pm.users[R.EMPLOYEE].id), due_date="2026-11-01")
    assert project_service.send_due_notices(db, today=today) == {"due_reminders": 1, "overdue": 1}
    assert project_service.send_due_notices(db, today=today) == {"due_reminders": 0, "overdue": 0}
    assert project_service.send_due_notices(db, today=today + timedelta(days=7))["overdue"] == 2  # weekly for overdue


def test_time_entries_restricted(client, db, pm):
    p = project(client, pm, track_time=True)
    add(client, pm, p["id"], R.EMPLOYEE)
    add(client, pm, p["id"], R.HR_EXECUTIVE)
    t = task(client, pm, p["id"], estimate_hours="10")
    today = date.today()
    assert (
        client.post(
            f"{TASKS}/{t['id']}/time",
            json={"minutes": 90, "work_date": str(today + timedelta(days=2))},
            headers=h(pm, R.EMPLOYEE),
        ).status_code
        == 422
    )
    client.post(f"{TASKS}/{t['id']}/time", json={"minutes": 90, "work_date": str(today)}, headers=h(pm, R.EMPLOYEE))
    client.post(f"{TASKS}/{t['id']}/time", json={"minutes": 30, "work_date": str(today)}, headers=h(pm, R.HR_EXECUTIVE))
    # A member sees only their own time; the project owner sees everyone's.
    assert [e["minutes"] for e in client.get(f"{TASKS}/{t['id']}/time", headers=h(pm, R.EMPLOYEE)).json()] == [90]
    assert sorted(e["minutes"] for e in client.get(f"{TASKS}/{t['id']}/time", headers=h(pm, R.MANAGER)).json()) == [
        30,
        90,
    ]
    assert client.get(f"{TASKS}/{t['id']}", headers=h(pm, R.EMPLOYEE)).json()["time_logged_minutes"] == 90
    assert client.get(f"{URL}/{p['id']}/workload", headers=h(pm, R.EMPLOYEE)).status_code == 403
    rep = client.get(f"{URL}/{p['id']}/report", headers=h(pm, R.MANAGER)).json()
    assert rep["effort"] == {"estimate_hours": "10.00", "logged_hours": "2.00"}
    assert "effort" not in client.get(f"{URL}/{p['id']}/report", headers=h(pm, R.EMPLOYEE)).json()
    off = project(client, pm, key="NOT", name="No time")
    t2 = task(client, pm, off["id"])
    assert (
        client.post(
            f"{TASKS}/{t2['id']}/time", json={"minutes": 5, "work_date": str(today)}, headers=h(pm, R.MANAGER)
        ).json()["error"]["code"]
        == "time_tracking_off"
    )


def test_report_milestones_archive_and_activity(client, db, pm):
    p = project(client, pm)
    ms = client.post(
        f"{URL}/{p['id']}/milestones", json={"name": "Beta", "due_date": "2026-12-01"}, headers=h(pm, R.MANAGER)
    ).json()[0]
    t = task(client, pm, p["id"], milestone_id=ms["id"])
    done = next(
        s["id"]
        for s in client.get(f"{URL}/{p['id']}", headers=h(pm, R.MANAGER)).json()["statuses"]
        if s["category"] == "done"
    )
    client.patch(f"{TASKS}/{t['id']}", json={"status_id": done}, headers=h(pm, R.MANAGER))
    rep = client.get(f"{URL}/{p['id']}/report", headers=h(pm, R.MANAGER)).json()
    assert rep["milestones"][0]["tasks_done"] == 1 and {s["status"]: s["count"] for s in rep["by_status"]}["Done"] == 1
    client.patch(
        f"{URL}/{p['id']}/milestones/{ms['id']}", json={"name": "Beta", "status": "completed"}, headers=h(pm, R.MANAGER)
    )
    actions = [a["action"] for a in client.get(f"{URL}/{p['id']}/activity", headers=h(pm, R.MANAGER)).json()]
    assert "milestone_completed" in actions and "task_created" in actions
    assert client.post(f"{URL}/{p['id']}/archive", headers=h(pm, R.MANAGER)).json()["archived"] is True
    assert client.get(URL, headers=h(pm, R.MANAGER)).json()["items"] == []
    assert (
        client.post(f"{URL}/{p['id']}/tasks", json={"title": "x"}, headers=h(pm, R.MANAGER)).json()["error"]["code"]
        == "archived"
    )


def test_tenant_isolation(client, db, pm, globex):
    grant(db, globex, "projects.project_management")
    p = project(client, pm)
    t = task(client, pm, p["id"])
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{URL}/{p['id']}", headers=g).status_code == 404
    assert client.get(f"{TASKS}/{t['id']}", headers=g).status_code == 404
    assert client.get(TASKS, headers=g).json()["items"] == []
