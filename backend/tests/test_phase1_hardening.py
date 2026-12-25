"""Phase 1 (production readiness) fixes, each with the scenario that failed before:

- ``performance:read:all`` alone was enough to create and edit other people's goals, request 360
  feedback and write plan check-ins; it is now read-only (an auditor role).
- Managers assign goals to their reporting line (not outside it).
- Goal lists load key results in one query and still return each goal's own key results.
- Duplicate skills in a designation's requirements caused a 500 (unique constraint); now a 422.
- Certificate expiry clamped every day to the 28th; now calendar months.
- Deciding a workflow approval older than the decider's newest 200 answered 500.
- Delegates are reminded about approvals they decide on someone's behalf; colleague search for
  picking a delegate without ``users:read``.
- Engagement scores per department: named responses only, minimum group size and complementary
  suppression.
- Production settings refuse development database passwords and non-https CORS origins.
"""

# ruff: noqa: F811
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import Notification, Survey, SurveyAnswer, SurveyQuestion, SurveyResponse, WorkflowApproval
from app.services import learning_service, workflow_service
from tests.conftest import auth_headers
from tests.test_learning_engagement import _pending_manager_approval
from tests.test_performance import SELF, launched, review_of


def h(fx, role):
    return auth_headers(fx.users[role])


def _auditor(client, fx):
    """Give the finance user a custom role with only performance:read:all (+ own profile)."""
    admin = h(fx, R.COMPANY_ADMIN)
    r = client.post(
        "/api/v1/company/roles",
        json={"name": "Performance auditor", "permissions": ["performance:read:all", "employees:read:self"]},
        headers=admin,
    )
    assert r.status_code == 201, r.text
    user = fx.users[R.FINANCE]
    r = client.put(f"/api/v1/company/users/{user.id}/role", json={"role_id": r.json()["id"]}, headers=admin)
    assert r.status_code == 200, r.text
    return auth_headers(user)


# --- Performance write access ------------------------------------------------------------------


def test_read_all_is_read_only_for_goals(client, db, acme):
    me = acme.employees["me"]
    goal = client.post(
        "/api/v1/goals",
        json={"title": "Ship billing", "key_results": [{"title": "Invoices", "target_value": 10}]},
        headers=h(acme, R.EMPLOYEE),
    )
    assert goal.status_code == 201, goal.text
    auditor = _auditor(client, acme)
    # Reading is allowed ...
    seen = client.get(f"/api/v1/goals?employee_id={me.id}", headers=auditor)
    assert seen.status_code == 200 and [g["id"] for g in seen.json()] == [goal.json()["id"]]
    # ... changing is not.
    r = client.post("/api/v1/goals", json={"employee_id": str(me.id), "title": "Imposed goal"}, headers=auditor)
    assert r.status_code == 403
    r = client.patch(f"/api/v1/goals/{goal.json()['id']}", json={"title": "Edited by auditor"}, headers=auditor)
    assert r.status_code == 403
    assert client.get(f"/api/v1/goals?employee_id={me.id}", headers=auditor).json()[0]["title"] == "Ship billing"


def test_manager_assigns_goals_to_reporting_line_only(client, acme):
    mgr = h(acme, R.MANAGER)
    r = client.post(
        "/api/v1/goals", json={"employee_id": str(acme.employees["report_a1"].id), "title": "Team OKR"}, headers=mgr
    )
    assert r.status_code == 201 and r.json()["employee_id"] == str(acme.employees["report_a1"].id)
    outside = client.post(
        "/api/v1/goals", json={"employee_id": str(acme.employees["outsider"].id), "title": "Not mine"}, headers=mgr
    )
    assert outside.status_code == 404  # cannot be probed
    team = client.get("/api/v1/goals?scope=team", headers=mgr).json()
    assert [g["title"] for g in team] == ["Team OKR"]


def test_goal_list_keeps_each_goals_key_results(client, acme):
    emp = h(acme, R.EMPLOYEE)
    for n in range(3):
        r = client.post(
            "/api/v1/goals",
            json={
                "title": f"Goal {n}",
                "key_results": [
                    {"title": f"KR {n}.{i}", "start_value": 0, "target_value": 10, "current_value": 5 * i}
                    for i in range(n + 1)
                ],
            },
            headers=emp,
        )
        assert r.status_code == 201, r.text
    goals = {g["title"]: g for g in client.get("/api/v1/goals", headers=emp).json()}
    assert [k["title"] for k in goals["Goal 2"]["key_results"]] == ["KR 2.0", "KR 2.1", "KR 2.2"]
    assert [k["title"] for k in goals["Goal 0"]["key_results"]] == ["KR 0.0"]
    assert goals["Goal 2"]["progress"] == 50  # (0 + 50 + 100) / 3


def test_read_all_cannot_request_feedback_or_write_plan_checkins(client, db, acme):
    launched(client, db, acme)
    r = review_of(db, acme, "me")
    auditor = _auditor(client, acme)
    assert client.get(f"/api/v1/performance/reviews/{r.id}", headers=auditor).status_code == 200
    ask = client.post(
        f"/api/v1/performance/reviews/{r.id}/feedback-requests",
        json={"user_ids": [str(acme.users[R.HR_EXECUTIVE].id)]},
        headers=auditor,
    )
    assert ask.status_code == 403
    # The employee may still ask colleagues.
    ok = client.post(
        f"/api/v1/performance/reviews/{r.id}/feedback-requests",
        json={"user_ids": [str(acme.users[R.HR_EXECUTIVE].id)]},
        headers=h(acme, R.EMPLOYEE),
    )
    assert ok.status_code == 200, ok.text
    today = date.today()
    plan = client.post(
        "/api/v1/performance/plans",
        json={
            "employee_id": str(acme.employees["me"].id),
            "reason": "Missed the agreed delivery dates twice.",
            "objectives": [{"title": "Deliver on time", "measure": "Next two releases on the agreed date"}],
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=60)).isoformat(),
        },
        headers=h(acme, R.MANAGER),
    ).json()
    client.post(f"/api/v1/performance/plans/{plan['id']}/activate", json={}, headers=h(acme, R.MANAGER))
    assert client.get(f"/api/v1/performance/plans/{plan['id']}", headers=auditor).status_code == 200
    w = client.post(f"/api/v1/performance/plans/{plan['id']}/checkin", json={"note": "Auditor note"}, headers=auditor)
    assert w.status_code == 403
    for who in (R.MANAGER, R.EMPLOYEE):
        c = client.post(
            f"/api/v1/performance/plans/{plan['id']}/checkin", json={"note": f"{who} note"}, headers=h(acme, who)
        )
        assert c.status_code == 200, c.text
    listed = client.get("/api/v1/performance/plans", headers=h(acme, R.EMPLOYEE)).json()
    assert listed[0]["my_role"] == "self" and len(listed[0]["checkins"]) == 2
    assert client.get("/api/v1/performance/plans", headers=h(acme, R.MANAGER)).json()[0]["my_role"] == "manager"


def test_self_review_still_works(client, db, acme):
    launched(client, db, acme)
    r = review_of(db, acme, "me")
    done = client.post(f"/api/v1/performance/reviews/{r.id}/self", json=SELF, headers=h(acme, R.EMPLOYEE))
    assert done.status_code == 200 and done.json()["status"] == "manager_review"


def test_duplicate_skill_requirements_are_a_validation_error(client, acme):
    r = client.put(
        f"/api/v1/performance/skill-requirements/{acme.designation.id}",
        json=[{"skill": "Python", "level": 3}, {"skill": "python ", "level": 4}],
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 422


# --- Learning ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 3, 31), 1, date(2026, 4, 30)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2028, 2, 29), 12, date(2029, 2, 28)),
        (date(2026, 11, 15), 3, date(2027, 2, 15)),
        (date(2026, 12, 31), 12, date(2027, 12, 31)),
    ],
)
def test_certificate_expiry_uses_calendar_months(start, months, expected):
    assert learning_service.add_months(start, months) == expected


# --- Workflow approvals ------------------------------------------------------------------------


def test_deciding_an_old_approval_does_not_fail(client, db, acme):
    """The decision response used to be looked up in the decider's newest 200 approvals."""
    a = _pending_manager_approval(client, db, acme)
    manager = acme.users[R.MANAGER]
    # 205 newer approvals already decided by the manager, so ``a`` is outside the newest 200.
    newer = datetime.now(UTC) + timedelta(minutes=1)
    for i in range(205):
        db.add(
            WorkflowApproval(
                tenant_id=a.tenant_id,
                execution_id=a.execution_id,
                step_index=100 + i,  # unique per (execution, step, approver); never the current step
                approver_kind="user",
                approver_user_id=manager.id,
                title=f"Old {i}",
                status="approved",
                decided_by=manager.id,
                decided_at=newer,
                created_at=newer + timedelta(seconds=i),
            )
        )
    db.commit()
    r = client.post(f"/api/v1/workflow-approvals/{a.id}/decision", json={"approve": True}, headers=h(acme, R.MANAGER))
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(a.id) and r.json()["status"] == "approved"


def test_delegate_is_reminded_and_candidates_search(client, db, acme):
    a = _pending_manager_approval(client, db, acme)
    today = date.today()
    d = client.post(
        "/api/v1/workflow-approvals/delegations",
        json={
            "delegate_user_id": str(acme.users[R.HR_EXECUTIVE].id),
            "starts_on": today.isoformat(),
            "ends_on": (today + timedelta(days=3)).isoformat(),
        },
        headers=h(acme, R.MANAGER),
    )
    assert d.status_code == 201
    a.due_at = datetime.now(UTC) + timedelta(hours=5)
    db.commit()
    assert workflow_service.send_approval_reminders(db) == 1
    reminded = set(
        db.scalars(select(Notification.recipient_user_id).where(Notification.type == "workflow.approval_reminder"))
    )
    assert reminded == {acme.users[R.MANAGER].id, acme.users[R.HR_EXECUTIVE].id}
    # An employee without users:read can find a colleague to delegate to: names only, 2+ letters.
    emp = h(acme, R.EMPLOYEE)
    assert client.get("/api/v1/workflow-approvals/delegations/candidates?q=M", headers=emp).json() == []
    found = client.get("/api/v1/workflow-approvals/delegations/candidates?q=maya", headers=emp)
    assert found.status_code == 200
    assert [x["user_id"] for x in found.json()] == [str(acme.users[R.MANAGER].id)]
    assert set(found.json()[0]) == {"user_id", "name"}
    me = client.get("/api/v1/workflow-approvals/delegations/candidates?q=esha", headers=emp).json()
    assert me == []  # never oneself


def test_delegate_candidates_stay_in_the_company(client, acme, globex):
    r = client.get("/api/v1/workflow-approvals/delegations/candidates?q=gina", headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 200 and r.json() == []


# --- Engagement by department ------------------------------------------------------------------


def _named_survey(db, fx, factory, groups: dict, min_group=5):
    """``groups``: department code (or None) -> list of 1-5 ratings, one named response each."""
    s = Survey(
        tenant_id=fx.org.id,
        kind="engagement",
        title="Named survey",
        anonymous=False,
        status="closed",
        min_group_size=min_group,
        opened_at=datetime.now(UTC),
    )
    db.add(s)
    db.flush()
    q = SurveyQuestion(tenant_id=fx.org.id, survey_id=s.id, position=0, text="Happy?", type="rating", required=True)
    db.add(q)
    db.flush()
    for code, values in groups.items():
        for v in values:
            dept = fx.departments[code].id if code else None
            emp = factory.employee(fx, first_name="Resp", department_id=dept)
            resp = SurveyResponse(
                tenant_id=fx.org.id,
                survey_id=s.id,
                anonymous=False,
                respondent_user_id=fx.users[R.HR_ADMIN].id,
                respondent_employee_id=emp.id,
                submitted_on=date.today(),
            )
            db.add(resp)
            db.flush()
            db.add(SurveyAnswer(tenant_id=fx.org.id, response_id=resp.id, question_id=q.id, number_value=v))
    db.commit()
    return s


def test_engagement_by_department_suppresses_small_groups(client, db, acme, factory):
    s = _named_survey(db, acme, factory, {"ENG": [5, 5, 5, 5, 5, 5], "FIN": [1, 1, 1, 1, 1], None: [3, 3]})
    url = f"/api/v1/engagement/surveys/{s.id}/departments"
    assert client.get(url, headers=h(acme, R.MANAGER)).status_code == 403
    r = client.get(url, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    body = r.json()
    # "No department" (2 < 5) is hidden; Finance (5, the smallest visible) is hidden with it so
    # the small group's score cannot be derived from the others.
    assert [(d["department"], d["score"]) for d in body["departments"]] == [("Engineering", 100.0)]
    assert body["hidden_departments"] == 2 and body["named_responses"] == 13


def test_engagement_by_department_all_visible_and_isolated(client, db, acme, globex, factory):
    s = _named_survey(db, acme, factory, {"ENG": [4] * 5, "FIN": [2] * 5})
    body = client.get(f"/api/v1/engagement/surveys/{s.id}/departments", headers=h(acme, R.HR_ADMIN)).json()
    assert [(d["department"], d["score"], d["low"]) for d in body["departments"]] == [
        ("Engineering", 75.0, False),
        ("Finance", 25.0, True),
    ]
    assert body["hidden_departments"] == 0
    other = client.get(f"/api/v1/engagement/surveys/{s.id}/departments", headers=h(globex, R.COMPANY_ADMIN))
    assert other.status_code in (403, 404)


# --- Schema ------------------------------------------------------------------------------------


def test_models_match_the_migrated_schema():
    """The test database is built from the migrations; app.models must describe exactly that
    schema (tables, columns, indexes, constraints), so a model change without a migration — or a
    migration without the model — fails here."""
    import os

    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.models.base import Base

    engine = create_engine(os.environ["DATABASE_URL"])
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": False, "compare_server_default": False})
            assert compare_metadata(ctx, Base.metadata) == []
    finally:
        engine.dispose()


# --- Production settings -----------------------------------------------------------------------


def _prod(**overrides):
    from app.core.config import Settings

    values = dict(
        environment="production",
        jwt_secret="x" * 64,
        secrets_encryption_key="y" * 64,
        cookie_secure=True,
        public_url_scheme="https",
        tenant_base_domains=["hr.example.com"],
        email_backend="smtp",
        billing_provider="razorpay",
        razorpay_key_id="rzp_test_x",
        razorpay_key_secret="s",
        razorpay_webhook_secret="w",
        esignature_providers=[],
        document_scanner="clamav",
        storage_backend="s3",
        sms_backend="none",
        database_url="postgresql+psycopg://hrms:Str0ng-owner-pw@db.internal:5432/hrms",
        app_database_url="postgresql+psycopg://hrms_app:Str0ng-app-pw@db.internal:5432/hrms",
        cors_origins=["https://app.example.com"],
    )
    values.update(overrides)
    return Settings(**values)


def test_production_settings_accept_a_hardened_configuration():
    assert _prod().environment == "production"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"database_url": "postgresql+psycopg://hrms:hrms@db:5432/hrms"}, "development password"),
        (
            {"app_database_url": "postgresql+psycopg://hrms_app:hrms_app_dev@db:5432/hrms"},
            "development password",
        ),
        ({"cors_origins": ["http://localhost:5173"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["*"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["http://app.example.com"]}, "CORS_ORIGINS"),
    ],
)
def test_production_settings_refuse_development_values(overrides, message):
    with pytest.raises(ValueError, match=message):
        _prod(**overrides)
