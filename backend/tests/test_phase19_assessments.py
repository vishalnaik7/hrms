"""Phase 19 batch 3, module 12: course assessments. HR writes questions (validated; frozen once
attempted); learners never receive the answer key before submitting; grading is done by the
server; attempts are limited; a time limit expires late submissions; a required assessment is the
only way to complete its course, and a pass completes it (with a certificate); tenant isolation."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.permissions import RoleCode as R
from app.models import AssessmentAttempt, AuditLog, Enrolment
from tests.conftest import auth_headers

C = "/api/v1/learning/courses"

QUESTIONS = [
    {
        "kind": "single",
        "prompt": "Which port does HTTPS use by default?",
        "options": [{"id": "a", "text": "80"}, {"id": "b", "text": "443"}, {"id": "c", "text": "22"}],
        "correct": ["b"],
        "points": 2,
        "explanation": "443 is the default for HTTPS.",
    },
    {
        "kind": "multiple",
        "prompt": "Which of these are secrets?",
        "options": [{"id": "a", "text": "API key"}, {"id": "b", "text": "Password"}, {"id": "c", "text": "Page title"}],
        "correct": ["a", "b"],
    },
    {"kind": "true_false", "prompt": "Passwords may be shared by e-mail.", "correct": ["false"]},
]


def h(fx, role):
    return auth_headers(fx.users[role])


def setup(client, fx, **kw):
    c = client.post(C, json={"title": "Security awareness", "status": "published"}, headers=h(fx, R.HR_ADMIN)).json()
    body = {"title": "Final quiz", "pass_mark": 70, "max_attempts": 2, "questions": QUESTIONS, "status": "published"}
    a = client.put(f"{C}/{c['id']}/assessment", json={**body, **kw}, headers=h(fx, R.HR_ADMIN))
    assert a.status_code == 200, a.text
    e = client.post(f"{C}/{c['id']}/enrolments", json={}, headers=h(fx, R.EMPLOYEE))
    assert e.status_code == 201, e.text
    return c["id"], a.json(), e.json()[0]["id"]


def right(attempt):
    out = {}
    for q in attempt["questions"]:
        out[q["id"]] = {"single": ["b"], "multiple": ["a", "b"], "true_false": ["false"]}[q["kind"]]
    return out


def test_authoring_rules(client, acme, globex):
    c = client.post(C, json={"title": "Security awareness", "status": "published"}, headers=h(acme, R.HR_ADMIN)).json()
    url = f"{C}/{c['id']}/assessment"
    base = {"title": "Quiz", "pass_mark": 70}
    assert client.put(url, json={**base, "questions": QUESTIONS}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.put(url, json={**base, "questions": QUESTIONS}, headers=h(acme, R.MANAGER)).status_code == 403
    wrong = [{**QUESTIONS[0], "correct": ["z"]}]
    assert client.put(url, json={**base, "questions": wrong}, headers=h(acme, R.HR_ADMIN)).json()["error"]["code"] == (
        "invalid_question"
    )
    two = [{**QUESTIONS[0], "correct": ["a", "b"]}]
    assert client.put(url, json={**base, "questions": two}, headers=h(acme, R.HR_ADMIN)).status_code == 422
    empty = client.put(url, json={**base, "status": "published"}, headers=h(acme, R.HR_ADMIN))
    assert empty.status_code == 409 and empty.json()["error"]["code"] == "no_questions"
    ok = client.put(url, json={**base, "questions": QUESTIONS}, headers=h(acme, R.HR_ADMIN))
    assert ok.status_code == 200 and ok.json()["questions_count"] == 3 and ok.json()["total_points"] == 4
    assert client.get(url, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404


def test_attempt_grading_and_completion(client, db, acme):
    cid, _, eid = setup(client, acme)
    # Completing by hand is refused while a required assessment exists.
    blocked = client.patch(
        f"/api/v1/learning/enrolments/{eid}", json={"action": "complete"}, headers=h(acme, R.EMPLOYEE)
    )
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "assessment_required"
    me = client.get(f"{C}/{cid}/assessment/me", headers=h(acme, R.EMPLOYEE)).json()
    assert me["questions"] == [] and me["my_attempts"] == []
    t = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE))
    assert t.status_code == 201, t.text
    attempt = t.json()
    assert len(attempt["questions"]) == 3
    assert all("correct" not in q and "explanation" not in q for q in attempt["questions"])  # no answer key
    # Starting again returns the same open attempt.
    assert client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE)).json()["id"] == attempt["id"]
    # Someone else cannot submit it; answers outside the attempt or the options are refused.
    sub = f"{C}/{cid}/assessment/attempts/{attempt['id']}/submit"
    assert client.post(sub, json={"answers": {}}, headers=h(acme, R.MANAGER)).status_code in (404, 409)
    q0 = attempt["questions"][0]["id"]
    assert client.post(sub, json={"answers": {q0: ["zz"]}}, headers=h(acme, R.EMPLOYEE)).status_code == 422
    # A failing attempt (only the true/false answered right).
    answers = {q["id"]: (["false"] if q["kind"] == "true_false" else ["a"]) for q in attempt["questions"]}
    fail = client.post(sub, json={"answers": answers}, headers=h(acme, R.EMPLOYEE))
    assert fail.status_code == 200, fail.text
    assert fail.json()["passed"] is False and fail.json()["score_points"] == 1 and fail.json()["max_points"] == 4
    assert fail.json()["enrolment_status"] == "in_progress" and fail.json()["attempts_left"] == 1
    assert len(fail.json()["review"]) == 3
    assert client.post(sub, json={"answers": answers}, headers=h(acme, R.EMPLOYEE)).json()["error"]["code"] == (
        "attempt_closed"
    )
    # Questions are frozen once attempted.
    frozen = client.put(
        f"{C}/{cid}/assessment",
        json={"title": "Final quiz", "pass_mark": 70, "questions": QUESTIONS[:1]},
        headers=h(acme, R.HR_ADMIN),
    )
    assert frozen.status_code == 409 and frozen.json()["error"]["code"] == "assessment_in_use"
    # The second attempt passes and completes the course.
    second = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE)).json()
    ok = client.post(
        f"{C}/{cid}/assessment/attempts/{second['id']}/submit",
        json={"answers": right(second)},
        headers=h(acme, R.EMPLOYEE),
    )
    assert ok.json()["passed"] is True and float(ok.json()["score_pct"]) == 100.0
    assert ok.json()["enrolment_status"] == "completed"
    db.expire_all()
    e = db.get(Enrolment, eid)
    assert e.status == "completed" and e.certificate_number
    # Attempts are used up / already passed.
    again = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE))
    assert again.status_code == 409
    results = client.get(f"{C}/{cid}/assessment/results", headers=h(acme, R.HR_ADMIN))
    assert results.status_code == 200 and len(results.json()) == 2
    assert client.get(f"{C}/{cid}/assessment/results", headers=h(acme, R.EMPLOYEE)).status_code == 403
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("learning.assessment%"))))
    assert {"learning.assessment_saved", "learning.assessment_started", "learning.assessment_submitted"} <= actions


def test_time_limit_and_attempt_limit(client, db, acme):
    cid, _, _ = setup(client, acme, time_limit_minutes=5, max_attempts=1)
    attempt = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE)).json()
    assert attempt["deadline_at"]
    past = datetime.now(UTC) - timedelta(minutes=10)
    db.execute(update(AssessmentAttempt).where(AssessmentAttempt.id == attempt["id"]).values(deadline_at=past))
    db.commit()
    late = client.post(
        f"{C}/{cid}/assessment/attempts/{attempt['id']}/submit",
        json={"answers": right(attempt)},
        headers=h(acme, R.EMPLOYEE),
    )
    assert late.status_code == 409 and late.json()["error"]["code"] == "time_up"
    db.expire_all()
    row = db.get(AssessmentAttempt, attempt["id"])
    assert row.status == "expired" and row.passed is False
    none_left = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.EMPLOYEE))
    assert none_left.status_code == 409 and none_left.json()["error"]["code"] == "no_attempts_left"


def test_must_be_enrolled(client, acme):
    cid, _, _ = setup(client, acme)
    r = client.post(f"{C}/{cid}/assessment/attempts", headers=h(acme, R.MANAGER))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_enrolled"
