"""Performance management (Phase 14): goals/OKRs, cycles, self/manager assessments, 360 feedback
privacy, calibration (never on one's own review), improvement plans, history, skills gap, access by
relationship (self / reporting line / HR), plan gating and tenant isolation."""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, Notification, PerformanceReview, ReviewEvent
from tests.conftest import auth_headers

COMPETENCIES = [{"key": "delivery", "label": "Delivery"}, {"key": "teamwork", "label": "Teamwork"}]


def h(fx, role):
    return auth_headers(fx.users[role])


def cycle(client, fx, **extra):
    today = date.today()
    body = {
        "name": "H2 review",
        "kind": "custom",
        "period_start": (today - timedelta(days=60)).isoformat(),
        "period_end": (today + timedelta(days=30)).isoformat(),
        "competencies": COMPETENCIES,
        **extra,
    }
    r = client.post("/api/v1/performance/cycles", json=body, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()


def launched(client, db, fx):
    c = cycle(client, fx)
    r = client.post(f"/api/v1/performance/cycles/{c['id']}/launch", headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    return r.json()


def review_of(db, fx, key):
    return db.scalar(select(PerformanceReview).where(PerformanceReview.employee_id == fx.employees[key].id))


SELF = {"summary": "Delivered the billing migration on time.", "competencies": {"delivery": 4, "teamwork": 3}}


def test_okr_progress_and_visibility(client, db, acme, globex):
    r = client.post(
        "/api/v1/goals",
        json={
            "title": "Reduce churn",
            "key_results": [
                {"title": "Churn below 5%", "start_value": 10, "target_value": 5, "current_value": 7.5},
                {"title": "NPS 50", "start_value": 30, "target_value": 50, "current_value": 30},
            ],
        },
        headers=h(acme, R.EMPLOYEE),
    )
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["progress"] == 25 and g["employee_id"] == str(acme.employees["me"].id)  # (50% + 0%) / 2
    # Progress of an OKR comes from key results, not a typed number.
    assert (
        client.patch(f"/api/v1/goals/{g['id']}", json={"progress": 90}, headers=h(acme, R.EMPLOYEE)).status_code == 422
    )
    team = client.get("/api/v1/goals", params={"scope": "team"}, headers=h(acme, R.MANAGER)).json()
    assert [x["title"] for x in team] == ["Reduce churn"]
    # Someone outside the reporting line without performance:read:all cannot see it, nor another company.
    assert (
        client.get(
            "/api/v1/goals", params={"employee_id": str(acme.employees["me"].id)}, headers=h(acme, R.HR_EXECUTIVE)
        ).status_code
        == 404
    )
    other = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.patch(f"/api/v1/goals/{g['id']}", json={"title": "Hijacked goal"}, headers=other).status_code == 404
    # Stale versions are refused.
    ok = client.patch(
        f"/api/v1/goals/{g['id']}", json={"version": 1, "status": "completed"}, headers=h(acme, R.EMPLOYEE)
    )
    assert ok.status_code == 200
    assert (
        client.patch(
            f"/api/v1/goals/{g['id']}", json={"version": 1, "title": "Again title"}, headers=h(acme, R.EMPLOYEE)
        ).status_code
        == 409
    )


def test_cycle_management_needs_permission_and_launch_creates_reviews(client, db, acme):
    assert (
        client.post(
            "/api/v1/performance/cycles",
            json={"name": "x" * 5, "kind": "annual", "period_start": "2026-01-01", "period_end": "2026-12-31"},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 403
    )
    c = launched(client, db, acme)
    assert c["status"] == "active" and sum(c["reviews"].values()) == 10
    r = review_of(db, acme, "me")
    assert r.manager_employee_id == acme.employees["manager"].id and r.status == "self_review"
    assert db.scalar(
        select(Notification).where(
            Notification.type == "performance.cycle_launched",
            Notification.recipient_user_id == acme.users[R.EMPLOYEE].id,
        )
    )
    assert client.post(f"/api/v1/performance/cycles/{c['id']}/launch", headers=h(acme, R.HR_ADMIN)).status_code == 409


def test_review_flow_visibility_calibration_and_history(client, db, acme):
    c = launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    url = f"/api/v1/performance/reviews/{rid}"
    emp, mgr, hr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER), h(acme, R.HR_ADMIN)
    # Every competency must be rated; only the employee writes the self assessment.
    assert client.post(f"{url}/self", json={**SELF, "competencies": {"delivery": 4}}, headers=emp).status_code == 422
    assert client.post(f"{url}/self", json=SELF, headers=mgr).status_code == 403
    assert client.post(f"{url}/self", json=SELF, headers=emp).json()["status"] == "manager_review"
    # The manager sees the self assessment and writes theirs; others cannot.
    assert client.get(url, headers=mgr).json()["self_assessment"]["summary"].startswith("Delivered")
    assert client.post(f"{url}/manager", json={**SELF, "rating": 4}, headers=emp).status_code == 403
    assert client.post(f"{url}/manager", json={**SELF, "rating": 4}, headers=h(acme, R.HR_EXECUTIVE)).status_code == 404
    assert client.post(f"{url}/manager", json={**SELF, "rating": 4}, headers=mgr).json()["status"] == "calibration"
    # Not completed: the employee does not see the manager's rating yet.
    mine = client.get(url, headers=emp).json()
    assert mine["manager_rating"] is None and mine["manager_assessment"] is None and mine["final_rating"] is None
    # Calibration: HR only; a different rating needs a reason.
    assert client.post(f"{url}/calibrate", json={"final_rating": 3}, headers=mgr).status_code == 403
    assert client.post(f"{url}/calibrate", json={"final_rating": 3}, headers=hr).status_code == 422
    done = client.post(
        f"{url}/calibrate", json={"final_rating": 3, "note": "Calibrated against the department"}, headers=hr
    )
    assert done.status_code == 200 and done.json()["status"] == "completed"
    mine = client.get(url, headers=emp).json()
    assert (mine["manager_rating"], mine["final_rating"], mine["calibration_note"]) == (4, 3, None)
    assert client.post(f"{url}/acknowledge", headers=emp).json()["acknowledged_at"]
    assert [e["action"] for e in mine["history"]] == ["self_submitted", "manager_submitted", "calibrated"]
    assert db.scalar(select(AuditLog).where(AuditLog.action == "performance.calibrated"))
    view = client.get(f"/api/v1/performance/cycles/{c['id']}/calibration", headers=hr).json()
    assert view["final_distribution"] == {"3": 1} and view["changed_in_calibration"] == 1
    assert client.get(f"/api/v1/performance/cycles/{c['id']}/calibration", headers=emp).status_code == 403
    # The cycle cannot close while reviews are open.
    client.post(f"/api/v1/performance/cycles/{c['id']}/calibrate", headers=hr)
    r = client.post(f"/api/v1/performance/cycles/{c['id']}/close", headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "reviews_open"


def test_nobody_calibrates_their_own_review(client, db, acme):
    launched(client, db, acme)
    hr_emp = acme.users[R.HR_ADMIN].membership.employee_id
    r = db.scalar(select(PerformanceReview).where(PerformanceReview.employee_id == hr_emp))
    r.status, r.manager_rating = "calibration", 4
    db.commit()
    res = client.post(
        f"/api/v1/performance/reviews/{r.id}/calibrate",
        json={"final_rating": 5, "note": "Mine"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert res.status_code == 403 and res.json()["error"]["code"] == "self_approval"


def test_360_feedback_is_anonymous_below_and_above_threshold(client, db, acme):
    launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    peers = [acme.users[R.HR_EXECUTIVE], acme.users[R.FINANCE], acme.users[R.PAYROLL_ADMIN]]
    emp = h(acme, R.EMPLOYEE)
    bad = client.post(
        f"/api/v1/performance/reviews/{rid}/feedback-requests",
        json={"user_ids": [str(acme.users[R.EMPLOYEE].id)]},
        headers=emp,
    )
    assert bad.status_code == 422
    r = client.post(
        f"/api/v1/performance/reviews/{rid}/feedback-requests",
        json={"user_ids": [str(u.id) for u in peers]},
        headers=emp,
    )
    assert r.status_code == 200 and r.json()["feedback"]["requested"] == 3
    for i, u in enumerate(peers):
        req = client.get("/api/v1/performance/feedback", headers=auth_headers(u)).json()[0]
        ans = client.post(
            f"/api/v1/performance/feedback/{req['id']}",
            json={"ratings": {"delivery": 3 + i % 2, "teamwork": 4}, "comments": f"Comment {chr(67 - i)}"},
            headers=auth_headers(u),
        )
        assert ans.status_code == 200
        view = client.get(f"/api/v1/performance/reviews/{rid}", headers=emp).json()["feedback"]
        if i < 2:
            assert view["visible"] is False and view["comments"] == [] and view["averages"] == {}
    view = client.get(f"/api/v1/performance/reviews/{rid}", headers=emp).json()["feedback"]
    assert view["visible"] and view["reviewers"] is None
    assert view["comments"] == ["Comment A", "Comment B", "Comment C"]  # sorted, not in answer order
    assert view["averages"] == {"delivery": 3.33, "teamwork": 4.0}
    hr_view = client.get(f"/api/v1/performance/reviews/{rid}", headers=h(acme, R.HR_ADMIN)).json()["feedback"]
    assert len(hr_view["reviewers"]) == 3
    again = client.post(
        f"/api/v1/performance/feedback/{req['id']}",
        json={"ratings": {"delivery": 1, "teamwork": 1}},
        headers=auth_headers(peers[-1]),
    )
    assert again.status_code == 409


def test_improvement_plan_lifecycle_and_privacy(client, db, acme):
    body = {
        "employee_id": str(acme.employees["me"].id),
        "reason": "Delivery commitments were missed three times this quarter.",
        "objectives": [{"title": "Ship on time", "measure": "All sprint commitments met for 6 weeks"}],
        "start_date": date.today().isoformat(),
        "end_date": (date.today() + timedelta(days=42)).isoformat(),
    }
    assert client.post("/api/v1/performance/plans", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert (
        client.post(
            "/api/v1/performance/plans",
            json={**body, "employee_id": str(acme.employees["outsider"].id)},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 403
    )
    p = client.post("/api/v1/performance/plans", json=body, headers=h(acme, R.MANAGER)).json()
    url = f"/api/v1/performance/plans/{p['id']}"
    assert client.get(url, headers=h(acme, R.EMPLOYEE)).status_code == 404  # draft: not shared yet
    assert client.post(f"{url}/activate", json={}, headers=h(acme, R.MANAGER)).json()["status"] == "active"
    assert client.get(url, headers=h(acme, R.EMPLOYEE)).status_code == 200
    assert client.post(f"{url}/acknowledge", json={}, headers=h(acme, R.EMPLOYEE)).json()["employee_acknowledged_at"]
    assert (
        client.post(f"{url}/checkin", json={"note": "Two sprints on time."}, headers=h(acme, R.EMPLOYEE)).status_code
        == 200
    )
    assert client.post(f"{url}/succeed", json={}, headers=h(acme, R.MANAGER)).status_code == 422  # outcome needed
    assert client.post(f"{url}/succeed", json={"note": "Met"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    done = client.post(
        f"{url}/succeed", json={"note": "All objectives met", "objectives_met": [True]}, headers=h(acme, R.MANAGER)
    ).json()
    assert done["status"] == "succeeded" and done["objectives"][0]["met"] is True and len(done["checkins"]) == 1


def test_skills_gap_from_requirements_and_course_completion(client, db, acme):
    designation = acme.designation.id
    assert (
        client.put(
            f"/api/v1/performance/skill-requirements/{designation}",
            json=[{"skill": "Python", "level": 4}],
            headers=h(acme, R.MANAGER),
        ).status_code
        == 403
    )
    client.put(
        f"/api/v1/performance/skill-requirements/{designation}",
        json=[{"skill": "Python", "level": 4}, {"skill": "SQL", "level": 3}],
        headers=h(acme, R.HR_ADMIN),
    )
    emp_id = acme.employees["me"].id
    gap = client.get(f"/api/v1/employees/{emp_id}/skills-gap", headers=h(acme, R.EMPLOYEE)).json()
    assert [g["skill"] for g in gap["gaps"]] == ["python", "sql"]
    course = client.post(
        "/api/v1/learning/courses",
        json={"title": "Advanced SQL", "skills": [{"skill": "sql", "level": 3}], "status": "published"},
        headers=h(acme, R.HR_ADMIN),
    ).json()
    e = client.post(f"/api/v1/learning/courses/{course['id']}/enrolments", json={}, headers=h(acme, R.EMPLOYEE)).json()[
        0
    ]
    client.patch(f"/api/v1/learning/enrolments/{e['id']}", json={"action": "complete"}, headers=h(acme, R.EMPLOYEE))
    gap = client.get(f"/api/v1/employees/{emp_id}/skills-gap", headers=h(acme, R.MANAGER)).json()
    assert [g["skill"] for g in gap["gaps"]] == ["python"]
    assert client.get(f"/api/v1/employees/{emp_id}/skills-gap", headers=h(acme, R.FINANCE)).status_code == 404


def test_plan_gating(client, factory):
    fx = factory.org("small", plan="foundation")
    admin = factory.user(fx, R.COMPANY_ADMIN)
    r = client.get("/api/v1/performance/cycles", headers=auth_headers(admin))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
    assert client.get("/api/v1/learning/courses", headers=auth_headers(admin)).status_code == 403


@pytest.mark.parametrize("path", ["/api/v1/performance/reviews/{rid}", "/api/v1/performance/reviews/{rid}/acknowledge"])
def test_other_company_cannot_reach_reviews(client, db, acme, globex, path):
    launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    other = auth_headers(globex.users[R.COMPANY_ADMIN])
    method = client.post if path.endswith("acknowledge") else client.get
    assert method(path.format(rid=rid), headers=other).status_code == 404
    assert db.scalar(select(func.count()).select_from(ReviewEvent)) == 0


def test_dashboard_and_reports_use_real_review_data(client, db, acme):
    c = launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    client.post(f"/api/v1/performance/reviews/{rid}/self", json=SELF, headers=h(acme, R.EMPLOYEE))
    client.post(f"/api/v1/performance/reviews/{rid}/manager", json={**SELF, "rating": 4}, headers=h(acme, R.MANAGER))
    client.post(f"/api/v1/performance/reviews/{rid}/calibrate", json={"final_rating": 4}, headers=h(acme, R.HR_ADMIN))
    body = client.get("/api/v1/enterprise-dashboard", headers=h(acme, R.HR_ADMIN)).json()
    perf = next(s for s in body["sections"] if s["key"] == "performance")
    vals = {m["key"]: m["value"] for m in perf["metrics"]}
    assert (vals["reviews"], vals["completed"], vals["avg_rating"]) == (10, 1, 4.0)
    assert perf["title"] == f"Performance — {c['name']}"
    # Payroll admin has dashboard:org but no performance permission: the section is refused, not leaked.
    fin = client.get("/api/v1/enterprise-dashboard", headers=h(acme, R.PAYROLL_ADMIN)).json()
    assert next(s for s in fin["sections"] if s["key"] == "performance")["reason"] == "no_permission"


def test_phase14_reports_are_aggregated_permissioned_and_exportable(client, db, acme):
    from app.services import report_library_service  # noqa: PLC0415

    launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    client.post(f"/api/v1/performance/reviews/{rid}/self", json=SELF, headers=h(acme, R.EMPLOYEE))
    client.post(f"/api/v1/performance/reviews/{rid}/manager", json={**SELF, "rating": 5}, headers=h(acme, R.MANAGER))
    client.post(f"/api/v1/performance/reviews/{rid}/calibrate", json={"final_rating": 5}, headers=h(acme, R.HR_ADMIN))
    lib = "/api/v1/reports/library"
    r = client.post(
        f"{lib}/preview",
        json={
            "report_key": "performance_ratings",
            "filters": {
                "period": "custom",
                "start": date.today().isoformat(),
                "end": (date.today() + timedelta(days=60)).isoformat(),
            },
        },
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200, r.text
    eng = next(row for row in r.json()["rows"] if row[1] == "Engineering")
    assert eng[2:4] == ["9", "1"] and eng[-1] == "1"  # 9 Engineering reviews, 1 completed, 1 rated 5
    assert "Esha" not in str(r.json())  # aggregated: no names
    defs = {d["key"]: d for d in client.get(f"{lib}/definitions", headers=h(acme, R.HR_EXECUTIVE)).json()}
    assert defs["performance_ratings"]["reason"] == "no_permission"
    assert defs["training_completion"]["available"]  # HR executive holds learning:read:all
    run = client.post(
        f"{lib}/runs", json={"report_key": "training_completion", "format": "xlsx"}, headers=h(acme, R.HR_ADMIN)
    )
    assert run.status_code == 202
    report_library_service.process_runs(db)
    got = client.get(f"{lib}/runs/{run.json()['id']}/download", headers=h(acme, R.HR_ADMIN))
    assert got.status_code == 200 and got.content[:2] == b"PK"  # an .xlsx (zip) file


def test_feedback_candidates_are_limited(client, db, acme, globex):
    launched(client, db, acme)
    rid = review_of(db, acme, "me").id
    url = f"/api/v1/performance/reviews/{rid}/feedback-candidates"
    assert client.get(url, params={"q": "M"}, headers=h(acme, R.EMPLOYEE)).json() == []  # 2+ characters
    names = [x["name"] for x in client.get(url, params={"q": "man"}, headers=h(acme, R.EMPLOYEE)).json()]
    assert "Maya Manager" in names and all("Esha" not in n for n in names)
    assert set(client.get(url, params={"q": "man"}, headers=h(acme, R.EMPLOYEE)).json()[0]) == {
        "user_id",
        "name",
        "department",
    }
    assert client.get(url, params={"q": "man"}, headers=h(acme, R.FINANCE)).status_code == 404
    assert client.get(url, params={"q": "man"}, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404
