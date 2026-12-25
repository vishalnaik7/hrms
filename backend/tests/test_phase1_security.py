"""Phase 1 critical security cases, against real records of two companies:

1-4. Company A cannot reach company B's employees, payroll, performance reviews or learning records
     (API: 404/403/empty), and
8.   the database's row-level security hides them even when a query has no tenant filter at all.
5.   Users who are not the approver cannot decide a workflow approval.
6.   Employees cannot use administration endpoints.
7.   Managers reach only their reporting line.
9.   Sensitive operations are audited.
10.  Anonymous engagement responses expose no identity (also not through department scores).
"""

# ruff: noqa: F811
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog
from tests.conftest import auth_headers
from tests.test_learning_engagement import _pending_manager_approval, _survey, course
from tests.test_payroll import P, run_for, setup  # noqa: F401 - pytest fixture
from tests.test_performance import launched, review_of


def h(fx, role):
    return auth_headers(fx.users[role])


@pytest.fixture
def acme_records(client, db, acme, setup):
    """Real Phase 14 and payroll records in Acme."""
    emp = h(acme, R.EMPLOYEE)
    goal = client.post("/api/v1/goals", json={"title": "Acme confidential goal"}, headers=emp).json()
    launched(client, db, acme)
    review = review_of(db, acme, "me")
    today = date.today()
    plan = client.post(
        "/api/v1/performance/plans",
        json={
            "employee_id": str(acme.employees["me"].id),
            "reason": "Confidential improvement plan reason.",
            "objectives": [{"title": "Objective", "measure": "Measured weekly"}],
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=30)).isoformat(),
        },
        headers=h(acme, R.MANAGER),
    ).json()
    c = course(client, acme)
    enrolment = client.post(f"/api/v1/learning/courses/{c['id']}/enrolments", json={}, headers=emp).json()[0]
    action_plan = client.post(
        "/api/v1/engagement/action-plans",
        json={"title": "Acme plan", "finding": "Acme-only finding text."},
        headers=h(acme, R.HR_ADMIN),
    ).json()
    run = run_for(client, setup)
    return {
        "goal": goal["id"],
        "review": str(review.id),
        "plan": plan["id"],
        "course": c["id"],
        "enrolment": enrolment["id"],
        "action_plan": action_plan["id"],
        "run": run["id"],
        "employee": str(acme.employees["me"].id),
    }


@pytest.fixture
def globex_staff(factory, globex):
    for role in (R.HR_ADMIN, R.PAYROLL_ADMIN, R.FINANCE):
        factory.user(globex, role)
    return globex


# --- 1-4: API isolation ------------------------------------------------------------------------


def test_other_company_cannot_reach_records_through_the_api(client, acme_records, globex_staff):
    r = acme_records
    hr, pay = h(globex_staff, R.HR_ADMIN), h(globex_staff, R.PAYROLL_ADMIN)
    denied = [
        ("GET", f"/api/v1/employees/{r['employee']}", hr),
        ("GET", f"/api/v1/goals?employee_id={r['employee']}", hr),
        ("PATCH", f"/api/v1/goals/{r['goal']}", hr),
        ("GET", f"/api/v1/performance/reviews/{r['review']}", hr),
        ("POST", f"/api/v1/performance/reviews/{r['review']}/calibrate", hr),
        ("GET", f"/api/v1/performance/plans/{r['plan']}", hr),
        ("POST", f"/api/v1/performance/plans/{r['plan']}/activate", hr),
        ("GET", f"/api/v1/employees/{r['employee']}/skills-gap", hr),
        ("PATCH", f"/api/v1/learning/courses/{r['course']}", hr),
        ("POST", f"/api/v1/learning/courses/{r['course']}/enrolments", hr),
        ("PATCH", f"/api/v1/learning/enrolments/{r['enrolment']}", hr),
        ("GET", f"/api/v1/learning/enrolments?employee_id={r['employee']}", hr),
        ("PUT", f"/api/v1/engagement/action-plans/{r['action_plan']}", hr),
        ("GET", f"{P}/runs/{r['run']}", pay),
        ("GET", f"{P}/runs/{r['run']}/items", pay),
        ("POST", f"{P}/runs/{r['run']}/calculate", pay),
    ]
    bodies = {
        "PATCH /api/v1/goals": {"title": "Hijacked"},
        "POST /api/v1/performance/reviews": {"final_rating": 1, "note": "x"},
        "PATCH /api/v1/learning/courses": {"title": "Hijacked course"},
        "PATCH /api/v1/learning/enrolments": {"action": "complete"},
        "PUT /api/v1/engagement/action-plans": {"title": "Hijacked", "finding": "Hijacked finding text"},
        "POST /api/v1/performance/plans": {},
        "POST /api/v1/learning/courses": {},
    }
    for method, url, headers in denied:
        body = next((v for k, v in bodies.items() if f"{method} {url}".startswith(k)), {})
        resp = client.request(method, url, json=body if method != "GET" else None, headers=headers)
        assert resp.status_code in (403, 404), (method, url, resp.status_code, resp.text[:200])
    # Lists show nothing of Acme.
    for url in ("/api/v1/goals?scope=all", "/api/v1/performance/plans", "/api/v1/engagement/action-plans"):
        body = client.get(url, headers=hr).json()
        assert body == [], (url, body)
    for url in (
        "/api/v1/performance/reviews?scope=all",
        "/api/v1/learning/enrolments?scope=all",
        "/api/v1/learning/courses",
    ):
        assert client.get(url, headers=hr).json()["total"] == 0, url
    runs = client.get(f"{P}/runs", headers=pay).json()
    items = runs["items"] if isinstance(runs, dict) else runs
    assert r["run"] not in {x["id"] for x in items}


def test_acme_token_cannot_be_used_on_the_other_host(client, acme, globex):
    headers = auth_headers(acme.users[R.HR_ADMIN], host=globex.host)
    assert client.get("/api/v1/goals?scope=all", headers=headers).status_code == 401


# --- 8: RLS without application filters --------------------------------------------------------


PHASE14_AND_PAYROLL = (
    "goals",
    "performance_cycles",
    "performance_reviews",
    "improvement_plans",
    "courses",
    "course_enrolments",
    "engagement_action_plans",
    "payroll_runs",
    "payroll_run_items",
    "salary_configurations",
    "pay_components",
)


def _count(db, table, where="true", **params):
    return db.execute(text(f"select count(*) from {table} where {where}"), params).scalar()  # noqa: S608


def test_row_level_security_hides_other_company_rows_without_any_filter(db, acme_records, globex_staff, acme):
    g = globex_staff.org.id
    a = acme.org.id
    for table in PHASE14_AND_PAYROLL:
        assert _count(db, table, "tenant_id = :a", a=a) > 0, f"seed missing: {table}"
    rls.set_tenant(db, g)  # as Globex, with queries that do not filter by company at all
    try:
        for table in PHASE14_AND_PAYROLL:
            assert _count(db, table) == 0, table
            assert _count(db, table, "tenant_id = :a", a=a) == 0, table
        assert db.execute(text("update goals set title = 'x'")).rowcount == 0
        assert db.execute(text("delete from course_enrolments")).rowcount == 0
    finally:
        rls.set_system(db, "test")
    assert _count(db, "goals", "tenant_id = :a", a=a) == 1


# --- 5: workflow approvals ---------------------------------------------------------------------


def test_only_the_approver_can_decide(client, db, acme, globex_staff):
    a = _pending_manager_approval(client, db, acme)
    url = f"/api/v1/workflow-approvals/{a.id}/decision"
    for headers in (
        h(acme, R.HR_ADMIN),  # broad HR rights are not approval rights
        h(acme, R.COMPANY_ADMIN),
        h(acme, R.FINANCE),
        h(globex_staff, R.HR_ADMIN),
    ):
        assert client.post(url, json={"approve": True}, headers=headers).status_code in (403, 404)
    r = client.post(url, json={"approve": True}, headers=h(acme, R.EMPLOYEE))  # the subject
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"
    db.refresh(a)
    assert a.status == "pending"
    assert client.post(url, json={"approve": True}, headers=h(acme, R.MANAGER)).status_code == 200


# --- 6: employees and administration ----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/company/roles", {"name": "Escalate", "permissions": ["employees:read:all"]}),
        ("GET", "/api/v1/company/users", None),
        ("GET", "/api/v1/audit-logs", None),
        (
            "POST",
            "/api/v1/performance/cycles",
            {"name": "Sneaky", "kind": "custom", "period_start": "2026-01-01", "period_end": "2026-06-30"},
        ),
        ("GET", "/api/v1/performance/reviews?scope=all", None),
        ("POST", "/api/v1/learning/courses", {"title": "Sneaky course"}),
        ("GET", "/api/v1/engagement/trend", None),
        ("GET", "/api/v1/workflows/sla", None),
        ("GET", "/api/v1/payroll/runs", None),
        ("GET", "/api/v1/payslips", None),
        ("GET", "/api/v1/employees/export.csv", None),
    ],
)
def test_employee_cannot_use_administration(client, acme, method, path, body):
    resp = client.request(method, path, json=body, headers=h(acme, R.EMPLOYEE))
    if path.endswith("scope=all"):
        # The list falls back to the caller's own reviews rather than failing.
        assert resp.status_code == 200 and all(
            x["employee_id"] == str(acme.employees["me"].id) for x in resp.json()["items"]
        )
    else:
        assert resp.status_code in (403, 404), (path, resp.status_code)


# --- 7: managers -------------------------------------------------------------------------------


def test_manager_reaches_only_the_reporting_line(client, acme):
    mgr = h(acme, R.MANAGER)
    for key in ("report_a", "report_a1", "me"):
        assert client.get(f"/api/v1/employees/{acme.employees[key].id}", headers=mgr).status_code == 200, key
    assert client.get(f"/api/v1/employees/{acme.employees['outsider'].id}", headers=mgr).status_code == 404
    listed = {e["id"] for e in client.get("/api/v1/employees?page_size=100", headers=mgr).json()["items"]}
    assert str(acme.employees["outsider"].id) not in listed
    assert client.get(f"/api/v1/goals?employee_id={acme.employees['outsider'].id}", headers=mgr).status_code == 404
    assert (
        client.get(f"/api/v1/learning/enrolments?employee_id={acme.employees['outsider'].id}", headers=mgr).status_code
        == 404
    )


# --- 9: audit ----------------------------------------------------------------------------------


def test_sensitive_operations_are_audited(client, db, acme, acme_records):
    db.expire_all()
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    for expected in (
        "performance.goal_created",
        "performance.cycle_launch",
        "performance.pip_created",
        "learning.course_saved",
        "learning.enrolled",
        "engagement.action_plan_saved",
    ):
        assert expected in actions, expected
    today = date.today()
    client.post(
        "/api/v1/workflow-approvals/delegations",
        json={
            "delegate_user_id": str(acme.users[R.HR_EXECUTIVE].id),
            "starts_on": today.isoformat(),
            "ends_on": today.isoformat(),
        },
        headers=h(acme, R.MANAGER),
    )
    client.put(
        f"/api/v1/employees/{acme.employees['me'].id}/skills",
        json={"skill": "python", "level": 3},
        headers=h(acme, R.MANAGER),
    )
    db.expire_all()
    logs = {
        a.action: a
        for a in db.scalars(
            select(AuditLog).where(
                AuditLog.tenant_id == acme.org.id,
                AuditLog.action.in_(("workflow.delegation_created", "performance.skill_set")),
            )
        )
    }
    assert set(logs) == {"workflow.delegation_created", "performance.skill_set"}
    assert logs["performance.skill_set"].actor_user_id == acme.users[R.MANAGER].id


# --- 10: anonymous surveys --------------------------------------------------------------------


def test_anonymous_responses_expose_no_identity(client, db, acme):
    s = _survey(db, acme, 6, [4, 5])
    rows = db.execute(
        text(
            "select respondent_user_id, respondent_employee_id, invitation_id from survey_responses where survey_id = :s"
        ),
        {"s": s.id},
    ).all()
    assert rows and all(r == (None, None, None) for r in rows)
    body = client.get(f"/api/v1/engagement/surveys/{s.id}/departments", headers=h(acme, R.HR_ADMIN)).json()
    assert body["departments"] == [] and body["anonymous_responses"] == 6 and body["named_responses"] == 0
    trend = client.get("/api/v1/engagement/trend", headers=h(acme, R.HR_ADMIN)).json()
    assert all(set(p) >= {"score", "responses"} and "respondents" not in p for p in trend["points"])
    _ = (uuid, UTC, datetime)
