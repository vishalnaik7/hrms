"""Surveys (Phase 7): audience enforcement, one answer per person (also under parallel
requests), anonymous storage and API privacy, minimum group size for results, identifiable
responses behind their own permission, exit surveys for offboarding, retention, plan gating."""

from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.core.permissions import RoleCode
from app.db import rls
from app.main import app
from app.models import (
    AuditLog,
    Feature,
    Survey,
    SurveyInvitation,
    SurveyQuestion,
    SurveyResponse,
    TenantEntitlementOverride,
)
from app.services import survey_service
from tests.conftest import auth_headers
from tests.test_time_concurrency import parallel

R = RoleCode

QUESTIONS = [
    {"text": "How do you rate your week?", "type": "rating"},
    {"text": "Which office do you prefer?", "type": "single_choice", "options": ["Home", "Office"]},
    {"text": "Anything else?", "type": "text", "required": False},
]


def make(client, acme, *, anonymous=True, kind="pulse", **extra):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    body = {"kind": kind, "title": "Weekly pulse", "anonymous": anonymous, "questions": QUESTIONS, **extra}
    r = client.post("/api/v1/surveys", json=body, headers=hr)
    assert r.status_code == 201, r.text
    s = r.json()
    if kind != "exit" or extra.get("open", True):
        r = client.post(f"/api/v1/surveys/{s['id']}/open", headers=hr)
        assert r.status_code == 200, r.text
        s = r.json()
    return s


def answers(survey, rating=4, choice=0, text=None):
    q = {x["type"]: x["id"] for x in survey["questions"]}
    out = [{"question_id": q["rating"], "number": rating}, {"question_id": q["single_choice"], "choices": [choice]}]
    if text:
        out.append({"question_id": q["text"], "text": text})
    return {"answers": out}


def respond(client, user, survey, **kw):
    return client.post(
        f"/api/v1/surveys/{survey['id']}/responses", json=answers(survey, **kw), headers=auth_headers(user)
    )


def test_audience_and_single_response(client, acme):
    s = make(client, acme, audience={"all": False, "department_ids": [str(acme.departments["FIN"].id)]})
    # Only the outsider is in Finance and has no user; nobody in Engineering is invited.
    assert s["invited"] == 0
    s = make(client, acme)
    assert s["invited"] == len(acme.users)  # every user with an employee record and surveys:respond
    emp = acme.users[R.EMPLOYEE]
    mine = client.get("/api/v1/surveys/mine", headers=auth_headers(emp)).json()
    assert [m["survey_id"] for m in mine] == [s["id"]] and mine[0]["status"] == "pending"
    assert respond(client, emp, s).status_code == 201
    again = respond(client, emp, s)
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_answered"


def test_answers_are_validated(client, acme):
    s = make(client, acme)
    emp = acme.users[R.EMPLOYEE]
    assert respond(client, emp, s, rating=6).status_code == 422
    assert respond(client, emp, s, choice=5).status_code == 422
    r = client.post(f"/api/v1/surveys/{s['id']}/responses", json={"answers": []}, headers=auth_headers(emp))
    assert r.status_code == 422  # required questions missing


def test_anonymous_storage_and_results(client, db, acme):
    s = make(client, acme, min_group_size=3)
    users = [acme.users[r] for r in (R.EMPLOYEE, R.MANAGER, R.FINANCE)]
    hr = auth_headers(acme.users[R.HR_ADMIN])
    assert respond(client, users[0], s, text="Secret remark").status_code == 201
    # Below the minimum: nothing is shown.
    res = client.get(f"/api/v1/surveys/{s['id']}/results", headers=hr).json()
    assert res["hidden"] is True and res["responses"] == 1 and all(q["answered"] == 0 for q in res["questions"])
    for u in users[1:]:
        assert respond(client, u, s, rating=2).status_code == 201
    res = client.get(f"/api/v1/surveys/{s['id']}/results", headers=hr).json()
    assert res["hidden"] is False and res["completed"] == 3
    rating = next(q for q in res["questions"] if q["type"] == "rating")
    assert rating["average"] == round((4 + 2 + 2) / 3, 2)
    assert next(q for q in res["questions"] if q["type"] == "text")["texts"] == ["Secret remark"]
    # Storage: no person, no invitation, month only; the invitation does not record when.
    rows = db.scalars(select(SurveyResponse).where(SurveyResponse.survey_id == s["id"])).all()
    assert all(r.respondent_user_id is None and r.invitation_id is None for r in rows)
    assert all(r.submitted_on.day == 1 for r in rows)
    invs = db.scalars(
        select(SurveyInvitation).where(SurveyInvitation.survey_id == s["id"], SurveyInvitation.status == "completed")
    ).all()
    assert len(invs) == 3 and all(i.completed_on is None for i in invs)
    # No audit entry ties a person to an anonymous submission.
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "survey.answered")) == 0
    # Individual answers are not available, even to the Company Admin.
    r = client.get(f"/api/v1/surveys/{s['id']}/responses", headers=auth_headers(acme.users[R.COMPANY_ADMIN]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "anonymous"


def test_identifiable_responses_need_their_own_permission(client, db, acme):
    s = make(client, acme, anonymous=False)
    assert respond(client, acme.users[R.EMPLOYEE], s, text="Named remark").status_code == 201
    # HR Admin manages surveys but cannot read individual answers.
    assert (
        client.get(f"/api/v1/surveys/{s['id']}/responses", headers=auth_headers(acme.users[R.HR_ADMIN])).status_code
        == 403
    )
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    page = client.get(f"/api/v1/surveys/{s['id']}/responses", headers=admin).json()
    assert page["items"][0]["full_name"] == acme.users[R.EMPLOYEE].full_name
    assert page["items"][0]["answers"]["Anything else?"] == "Named remark"
    csv = client.get(f"/api/v1/surveys/{s['id']}/responses.csv", headers=admin)
    assert csv.status_code == 200 and "Named remark" in csv.text and "@" not in csv.text  # no e-mails
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == s["id"])))
    assert {"survey.answered", "survey.responses_viewed", "survey.responses_exported"} <= actions
    # Results of identifiable surveys are shown below the minimum group size.
    res = client.get(f"/api/v1/surveys/{s['id']}/results", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert res["hidden"] is False


def test_people_outside_audience_and_other_companies(client, acme, globex):
    s = make(client, acme)
    g = globex.users[R.COMPANY_ADMIN]
    assert client.get(f"/api/v1/surveys/{s['id']}/form", headers=auth_headers(g)).status_code == 404
    assert respond(client, g, s).status_code == 404
    assert client.get(f"/api/v1/surveys/{s['id']}/results", headers=auth_headers(g)).status_code == 404
    # Employees cannot see results or manage surveys.
    emp = auth_headers(acme.users[R.EMPLOYEE])
    assert client.get(f"/api/v1/surveys/{s['id']}/results", headers=emp).status_code == 403
    assert (
        client.post(
            "/api/v1/surveys",
            json={"kind": "pulse", "title": "x title", "anonymous": True, "questions": QUESTIONS},
            headers=emp,
        ).status_code
        == 403
    )


def test_closed_survey_refuses_answers_and_draft_rules(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    s = make(client, acme)
    assert client.post(f"/api/v1/surveys/{s['id']}/close", headers=hr).json()["status"] == "closed"
    assert respond(client, acme.users[R.EMPLOYEE], s).status_code == 409
    body = {"kind": "pulse", "title": "Changed", "anonymous": True, "questions": QUESTIONS}
    assert client.put(f"/api/v1/surveys/{s['id']}", json=body, headers=hr).status_code == 409
    draft = client.post("/api/v1/surveys", json=body, headers=hr).json()
    r = client.put(f"/api/v1/surveys/{draft['id']}", json={**body, "anonymous": False}, headers=hr)
    assert r.status_code == 422  # privacy model is fixed


def test_exit_survey_assignment(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    s = make(client, acme, kind="exit", anonymous=False, response_days=10)
    assert s["invited"] == 0  # exit surveys invite leavers one by one
    rec = client.post(
        "/api/v1/offboarding",
        json={
            "employee_id": str(acme.employees["me"].id),
            "exit_date": (date.today() + timedelta(days=20)).isoformat(),
        },
        headers=hr,
    ).json()
    r = client.post(f"/api/v1/surveys/{s['id']}/assign", json={"offboarding_record_id": rec["id"]}, headers=hr)
    assert r.status_code == 201
    again = client.post(f"/api/v1/surveys/{s['id']}/assign", json={"offboarding_record_id": rec["id"]}, headers=hr)
    assert again.status_code == 409
    mine = client.get("/api/v1/surveys/mine", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
    assert mine[0]["due_on"] == (date.today() + timedelta(days=10)).isoformat()
    assert respond(client, acme.users[R.EMPLOYEE], s).status_code == 201
    # Exit survey answers never appear in the timeline.
    tl = client.get(f"/api/v1/employees/{acme.employees['me'].id}/timeline", headers=hr).json()
    assert not [e for e in tl["items"] if "survey" in (e["title"] + (e["detail"] or "")).lower()]


def test_retention_purges_answers(client, db, acme):
    s = make(client, acme, anonymous=False, retention_days=30)
    respond(client, acme.users[R.EMPLOYEE], s)
    hr = auth_headers(acme.users[R.HR_ADMIN])
    client.post(f"/api/v1/surveys/{s['id']}/close", headers=hr)
    assert survey_service.purge_expired(db) == 0
    row = db.get(Survey, s["id"])
    row.closed_at = datetime.now(UTC) - timedelta(days=40)
    db.flush()
    assert survey_service.purge_expired(db) == 1
    assert db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == s["id"])) == 0


def test_plan_gating_per_kind(client, factory, db):
    fx = factory.org("small", plan="foundation")
    hr = factory.user(fx, R.HR_ADMIN)
    r = client.get("/api/v1/surveys", headers=auth_headers(hr))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"


def test_parallel_submissions_record_one_response(limited_tenant):
    user = limited_tenant
    tenant_id = user.membership.tenant_id
    with rls.system_session("test") as db:
        feature = db.scalar(select(Feature).where(Feature.key == "strength.employee_pulse"))
        db.add(TenantEntitlementOverride(tenant_id=tenant_id, feature_id=feature.id, enabled=True, reason="test"))
        survey = Survey(tenant_id=tenant_id, kind="pulse", title="Parallel", anonymous=True, status="open")
        db.add(survey)
        db.flush()
        q = SurveyQuestion(
            tenant_id=tenant_id, survey_id=survey.id, position=0, text="Rate", type="rating", required=True
        )
        db.add(q)
        db.add(
            SurveyInvitation(
                tenant_id=tenant_id, survey_id=survey.id, user_id=user.id, status="pending", invited_on=date.today()
            )
        )
        db.commit()
        sid, qid = survey.id, q.id
    client = TestClient(app)
    headers = auth_headers(user)
    body = {"answers": [{"question_id": str(qid), "number": 3}]}
    try:
        results = parallel(6, lambda: client.post(f"/api/v1/surveys/{sid}/responses", json=body, headers=headers))
        assert results == [201] + [409] * 5
        with rls.system_session("test") as db:
            n = db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == sid))
            assert n == 1
    finally:
        with rls.system_session("test") as db:
            db.execute(delete(Survey).where(Survey.id == sid))
            db.commit()
