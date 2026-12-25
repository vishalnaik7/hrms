"""Phase 19 batch 3, module 11: learning paths. HR builds and publishes paths of published courses;
managers assign their line only; sequential paths lock later steps; completing every required
course completes the path; a path in use keeps its courses; tenant isolation; audit."""

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, LearningPathAssignment
from tests.conftest import auth_headers

C = "/api/v1/learning/courses"
P = "/api/v1/learning/paths"


def h(fx, role):
    return auth_headers(fx.users[role])


def course(client, fx, title, status="published"):
    r = client.post(C, json={"title": title, "status": status}, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def path(client, fx, courses, sequential=True, publish=True):
    p = client.post(P, json={"title": "New manager track", "sequential": sequential}, headers=h(fx, R.HR_ADMIN))
    assert p.status_code == 201, p.text
    pid = p.json()["id"]
    s = client.put(f"{P}/{pid}/steps", json={"steps": [{"course_id": c} for c in courses]}, headers=h(fx, R.HR_ADMIN))
    assert s.status_code == 200, s.text
    if publish:
        r = client.put(
            f"{P}/{pid}",
            json={"title": "New manager track", "sequential": sequential, "status": "published"},
            headers=h(fx, R.HR_ADMIN),
        )
        assert r.status_code == 200, r.text
    return pid


def test_building_paths_is_hr_only_and_needs_published_courses(client, acme, globex):
    c1 = course(client, acme, "Feedback basics")
    draft = course(client, acme, "Draft course", status="draft")
    assert client.post(P, json={"title": "Mine"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(P, json={"title": "Mine"}, headers=h(acme, R.MANAGER)).status_code == 403
    empty = client.post(P, json={"title": "Empty"}, headers=h(acme, R.HR_ADMIN)).json()
    pub = client.put(f"{P}/{empty['id']}", json={"title": "Empty", "status": "published"}, headers=h(acme, R.HR_ADMIN))
    assert pub.status_code in (409, 422)
    pid = path(client, acme, [c1, draft], publish=False)
    bad = client.put(
        f"{P}/{pid}", json={"title": "New manager track", "status": "published"}, headers=h(acme, R.HR_ADMIN)
    )
    assert bad.status_code in (409, 422)
    dup = client.put(
        f"{P}/{pid}/steps", json={"steps": [{"course_id": c1}, {"course_id": c1}]}, headers=h(acme, R.HR_ADMIN)
    )
    assert dup.status_code == 422 and dup.json()["error"]["code"] == "duplicate_course"
    # Another company's course cannot be put on the path, nor can it see the path.
    other = client.post(
        C, json={"title": "Globex course", "status": "published"}, headers=auth_headers(globex.users[R.COMPANY_ADMIN])
    )
    assert other.status_code == 201
    cross = client.put(
        f"{P}/{pid}/steps", json={"steps": [{"course_id": other.json()["id"]}]}, headers=h(acme, R.HR_ADMIN)
    )
    assert cross.status_code == 404
    assert client.get(P, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json() == []
    assert client.get(f"{P}/{pid}/report", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404


def test_assignment_sequence_and_completion(client, db, acme):
    c1, c2 = course(client, acme, "Feedback basics"), course(client, acme, "Running 1:1s")
    pid = path(client, acme, [c1, c2])
    # Managers assign their line only.
    no = client.post(
        f"{P}/{pid}/assignments",
        json={"employee_ids": [str(acme.employees["outsider"].id)]},
        headers=h(acme, R.MANAGER),
    )
    assert no.status_code == 403
    ok = client.post(
        f"{P}/{pid}/assignments", json={"employee_ids": [str(acme.employees["me"].id)]}, headers=h(acme, R.MANAGER)
    )
    assert ok.status_code == 201, ok.text
    a = ok.json()[0]
    assert a["source"] == "assigned" and [s["state"] for s in a["steps"]] == ["available", "locked"]
    # The learner cannot jump ahead in a sequential path.
    base = f"/api/v1/learning/path-assignments/{a['id']}/steps"
    locked = client.post(f"{base}/{a['steps'][1]['step_id']}/start", headers=h(acme, R.EMPLOYEE))
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "step_locked"
    # Someone else cannot start the learner's steps.
    assert client.post(f"{base}/{a['steps'][0]['step_id']}/start", headers=h(acme, R.MANAGER)).status_code == 403
    started = client.post(f"{base}/{a['steps'][0]['step_id']}/start", headers=h(acme, R.EMPLOYEE))
    assert started.status_code == 200 and started.json()["steps"][0]["state"] == "in_progress"
    # The learner cannot cancel a path assigned to them.
    assert (
        client.post(f"/api/v1/learning/path-assignments/{a['id']}/cancel", headers=h(acme, R.EMPLOYEE)).status_code
        == 403
    )
    # Completing both courses completes the path.
    for i in (0, 1):
        mine = client.get("/api/v1/learning/my-paths", headers=h(acme, R.EMPLOYEE)).json()[0]
        if mine["steps"][i]["state"] == "available":
            client.post(f"{base}/{mine['steps'][i]['step_id']}/start", headers=h(acme, R.EMPLOYEE))
            mine = client.get("/api/v1/learning/my-paths", headers=h(acme, R.EMPLOYEE)).json()[0]
        eid = mine["steps"][i]["enrolment_id"]
        r = client.patch(f"/api/v1/learning/enrolments/{eid}", json={"action": "complete"}, headers=h(acme, R.EMPLOYEE))
        assert r.status_code == 200, r.text
    done = client.get("/api/v1/learning/my-paths", headers=h(acme, R.EMPLOYEE)).json()[0]
    assert done["status"] == "completed" and done["required_done"] == 2
    db.expire_all()
    assert db.scalar(select(LearningPathAssignment.completed_at).where(LearningPathAssignment.id == a["id"]))
    # A path in use keeps its courses.
    shrink = client.put(f"{P}/{pid}/steps", json={"steps": [{"course_id": c1}]}, headers=h(acme, R.HR_ADMIN))
    assert shrink.status_code == 409 and shrink.json()["error"]["code"] == "path_in_use"
    # The manager sees their report's paths; the outsider's are hidden from them.
    assert (
        client.get(
            "/api/v1/learning/my-paths",
            params={"employee_id": str(acme.employees["me"].id)},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/learning/my-paths",
            params={"employee_id": str(acme.employees["outsider"].id)},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 404
    )
    report = client.get(f"{P}/{pid}/report", headers=h(acme, R.HR_ADMIN))
    assert report.status_code == 200
    assert client.get(f"{P}/{pid}/report", headers=h(acme, R.EMPLOYEE)).status_code == 403
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"learning_path.steps_saved", "learning_path.assigned", "learning_path.completed"} <= actions


def test_self_join_and_cancel(client, acme):
    c1 = course(client, acme, "Feedback basics")
    pid = path(client, acme, [c1], sequential=False)
    me = client.post(f"{P}/{pid}/assignments", json={}, headers=h(acme, R.EMPLOYEE))
    assert me.status_code == 201 and me.json()[0]["source"] == "self"
    again = client.post(f"{P}/{pid}/assignments", json={}, headers=h(acme, R.EMPLOYEE))
    assert again.status_code == 409
    aid = me.json()[0]["id"]
    out = client.post(f"/api/v1/learning/path-assignments/{aid}/cancel", headers=h(acme, R.EMPLOYEE))
    assert out.status_code == 200 and out.json()["status"] == "cancelled"
