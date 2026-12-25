# ruff: noqa: F811 - pytest fixtures imported from test_recruitment are used as parameters
"""Interviews, feedback, offers and handoff (Phase 10, increment 4): time zones and panels, no
calendar provider claims, ICS export, reminders; feedback visibility (no anchoring) and revision
history; offer versions, maker-checker approval, recorded response, expiry; accepted offer marks
the application hired and hands over to pre-boarding without creating an employee."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import Employee, Notification, PreboardingRecord
from app.services import hiring_service
from tests.test_recruitment import URL, approved, candidate, h, rec  # noqa: F401

START = datetime(2026, 11, 10, 4, 30, tzinfo=UTC)  # 10:00 in Asia/Kolkata


def setup(client, fx, cand=None, **req):
    r = approved(client, fx, **req)
    c = candidate(client, fx, **(cand or {}))
    app = client.post(
        f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": r["id"]}, headers=h(fx, R.HR_EXECUTIVE)
    ).json()
    return r, c, app


def interview(client, fx, app, panel=None, **extra):
    body = {
        "title": "Technical round",
        "starts_at": START.isoformat(),
        "ends_at": (START + timedelta(hours=1)).isoformat(),
        "timezone": "Asia/Kolkata",
        "competencies": ["Python", "System design"],
        "panel": [str(u.id) for u in (panel or [fx.users[R.MANAGER], fx.users[R.HR_ADMIN]])],
        **extra,
    }
    r = client.post(f"{URL}/applications/{app['id']}/interviews", json=body, headers=h(fx, R.HR_EXECUTIVE))
    return r


def test_schedule_validation_calendar_and_ics(client, db, rec):
    _r, _c, app = setup(client, rec)
    bad_tz = interview(client, rec, app, timezone="Mars/Olympus")
    assert bad_tz.status_code == 422
    backwards = interview(client, rec, app, ends_at=(START - timedelta(hours=1)).isoformat())
    assert backwards.status_code == 422
    r = interview(client, rec, app)
    assert r.status_code == 201, r.text
    i = r.json()
    assert i["round"] == 1 and i["calendar_status"] == "no_provider"
    assert i["local_start"].startswith("2026-11-10T10:00:00+05:30")
    notes = db.scalars(select(Notification).where(Notification.type == "recruitment.interview_scheduled")).all()
    assert {n.recipient_user_id for n in notes} == {rec.users[R.MANAGER].id, rec.users[R.HR_ADMIN].id}
    ics = client.get(f"{URL}/interviews/{i['id']}/calendar.ics", headers=h(rec, R.MANAGER))
    assert ics.status_code == 200 and ics.headers["content-type"].startswith("text/calendar")
    assert "DTSTART:20261110T043000Z" in ics.text and "SUMMARY:Technical round" in ics.text
    # Outsiders (not on the panel, no recruitment access) cannot see it.
    assert client.get(f"{URL}/interviews/{i['id']}", headers=h(rec, R.EMPLOYEE)).status_code == 404


def test_reminder_once_and_reschedule(client, db, rec):
    _r, _c, app = setup(client, rec)
    i = interview(client, rec, app).json()
    now = START - timedelta(hours=20)
    assert hiring_service.send_reminders(db, now=now) == 1
    assert hiring_service.send_reminders(db, now=now + timedelta(hours=1)) == 0
    moved = client.post(
        f"{URL}/interviews/{i['id']}/reschedule",
        json={
            "starts_at": (START + timedelta(days=1)).isoformat(),
            "ends_at": (START + timedelta(days=1, hours=1)).isoformat(),
            "timezone": "Asia/Kolkata",
        },
        headers=h(rec, R.HR_EXECUTIVE),
    )
    assert moved.status_code == 200
    assert hiring_service.send_reminders(db, now=START + timedelta(hours=8)) == 1  # a new reminder for the new time


def fb(client, fx, iid, role, submit=True, rec_="yes", rating=4):
    return client.put(
        f"{URL}/interviews/{iid}/feedback",
        json={
            "ratings": [{"criterion": "Python", "rating": rating, "evidence": "Wrote a correct parser"}],
            "strengths": "Clear",
            "recommendation": rec_,
            "submit": submit,
        },
        headers=h(fx, role),
    )


def test_feedback_visibility_and_revisions(client, db, rec):
    _r, _c, app = setup(client, rec)
    i = interview(client, rec, app).json()
    # Only panelists write feedback; unknown criteria are refused.
    assert fb(client, rec, i["id"], R.HR_EXECUTIVE).status_code == 403
    bad = client.put(
        f"{URL}/interviews/{i['id']}/feedback",
        json={"ratings": [{"criterion": "Charisma", "rating": 5}], "recommendation": "yes"},
        headers=h(rec, R.HR_ADMIN),
    )
    assert bad.status_code == 422
    assert fb(client, rec, i["id"], R.HR_ADMIN).json()["status"] == "submitted"
    # The other panelist (Manager, also the hiring manager) sees all submitted feedback...
    assert len(client.get(f"{URL}/interviews/{i['id']}/feedback", headers=h(rec, R.MANAGER)).json()) == 1
    # ...but a panelist without notes permission who has not submitted sees nothing of others.
    other = setup(
        client,
        rec,
        cand={"first_name": "Bina", "email": "bina@example.org", "phone": "+91 91111 22222"},
        title="Ops role",
        manager=rec.employees["outsider"],
    )[2]
    j = interview(client, rec, other, panel=[rec.users[R.EMPLOYEE], rec.users[R.HR_ADMIN]]).json()
    fb(client, rec, j["id"], R.HR_ADMIN)
    assert client.get(f"{URL}/interviews/{j['id']}/feedback", headers=h(rec, R.EMPLOYEE)).json() == []
    fb(client, rec, j["id"], R.EMPLOYEE, submit=False)
    assert (
        len(client.get(f"{URL}/interviews/{j['id']}/feedback", headers=h(rec, R.EMPLOYEE)).json()) == 1
    )  # own draft only
    fb(client, rec, j["id"], R.EMPLOYEE)
    assert len(client.get(f"{URL}/interviews/{j['id']}/feedback", headers=h(rec, R.EMPLOYEE)).json()) == 2
    # Changing submitted feedback keeps the previous version.
    changed = fb(client, rec, i["id"], R.HR_ADMIN, rec_="no", rating=2).json()
    assert changed["revision"] == 2
    revs = client.get(f"{URL}/feedback/{changed['id']}/revisions", headers=h(rec, R.HR_ADMIN)).json()
    assert revs[0]["revision"] == 1 and revs[0]["snapshot"]["recommendation"] == "yes"
    assert (
        client.get(f"{URL}/feedback/{changed['id']}/revisions", headers=h(rec, R.HR_EXECUTIVE)).status_code == 200
    )  # HR exec has notes
    assert client.get(f"{URL}/feedback/{changed['id']}/revisions", headers=h(rec, R.EMPLOYEE)).status_code == 403


# Dates relative to today: fixed calendar dates made these tests fail once the dates passed
# (the service correctly refuses to send an offer that has already expired).
def _start() -> date:
    return datetime.now(UTC).date() + timedelta(days=30)


def _expires() -> date:
    return datetime.now(UTC).date() + timedelta(days=14)


def offer(client, fx, app, **extra):
    body = {
        "job_title": "Backend Engineer",
        "start_date": _start().isoformat(),
        "expires_on": _expires().isoformat(),
        **extra,
    }
    return client.post(f"{URL}/applications/{app['id']}/offers", json=body, headers=h(fx, R.HR_EXECUTIVE))


def test_offer_flow_hires_and_hands_over(client, db, rec):
    _r, c, app = setup(client, rec)
    assert (
        offer(client, rec, app, salary_amount="1500000", salary_currency="INR").status_code == 403
    )  # no salary permission
    o = offer(client, rec, app).json()
    assert o["status"] == "draft" and o["esignature"] == "not_used"
    hr_exec, hr_admin = h(rec, R.HR_EXECUTIVE), h(rec, R.HR_ADMIN)
    assert client.post(f"{URL}/offers/{o['id']}/mark-sent", json={}, headers=hr_exec).status_code == 409  # not approved
    client.post(f"{URL}/offers/{o['id']}/submit", json={}, headers=hr_exec)
    assert client.post(f"{URL}/offers/{o['id']}/approve", json={}, headers=hr_exec).status_code == 403
    assert client.post(f"{URL}/offers/{o['id']}/approve", json={}, headers=hr_admin).json()["status"] == "approved"
    client.post(f"{URL}/offers/{o['id']}/mark-sent", json={}, headers=hr_exec)
    # Handoff before acceptance is refused.
    assert client.post(f"{URL}/offers/{o['id']}/handoff", json={}, headers=hr_admin).status_code == 409
    r = client.post(
        f"{URL}/offers/{o['id']}/response",
        json={
            "accepted": True,
            "note": "Signed letter received by e-mail",
            "responded_on": datetime.now(UTC).date().isoformat(),
        },
        headers=hr_exec,
    )
    assert r.json()["status"] == "accepted"
    apps = client.get(f"{URL}/applications?requisition_id={app['requisition_id']}", headers=hr_exec).json()["items"]
    assert apps[0]["status"] == "hired" and apps[0]["stage"]["key"] == "hired"
    employees_before = db.scalar(select(func.count()).select_from(Employee))
    # Handoff needs preboarding:manage (HR exec lacks it).
    assert client.post(f"{URL}/offers/{o['id']}/handoff", json={}, headers=hr_exec).status_code == 403
    done = client.post(f"{URL}/offers/{o['id']}/handoff", json={}, headers=hr_admin)
    assert done.status_code == 200, done.text
    record = db.get(PreboardingRecord, done.json()["preboarding_record_id"])
    assert record.personal_email == c["email"] and record.planned_joining_date == _start()
    assert db.scalar(select(func.count()).select_from(Employee)) == employees_before  # no employee yet
    again = client.post(f"{URL}/offers/{o['id']}/handoff", json={}, headers=hr_admin)
    assert again.json()["error"]["code"] == "already_handed_over"
    history = client.get(f"{URL}/offers/{o['id']}/history", headers=hr_admin).json()
    assert [e["to_status"] for e in history] == ["draft", "pending_approval", "approved", "sent", "accepted"]


def test_offer_versions_expiry_and_decline(client, db, rec):
    _r, _c, app = setup(client, rec)
    first = offer(client, rec, app).json()
    second = offer(client, rec, app, job_title="Senior Backend Engineer").json()
    assert second["version"] == 2
    versions = client.get(f"{URL}/applications/{app['id']}/offers", headers=h(rec, R.HR_ADMIN)).json()
    assert [(v["version"], v["status"]) for v in versions] == [(1, "superseded"), (2, "draft")]
    client.post(f"{URL}/offers/{second['id']}/submit", json={}, headers=h(rec, R.HR_EXECUTIVE))
    client.post(f"{URL}/offers/{second['id']}/approve", json={}, headers=h(rec, R.HR_ADMIN))
    client.post(f"{URL}/offers/{second['id']}/mark-sent", json={}, headers=h(rec, R.HR_EXECUTIVE))
    assert hiring_service.expire_offers(db, today=_expires() + timedelta(days=1)) == 1
    late = client.post(f"{URL}/offers/{second['id']}/response", json={"accepted": True}, headers=h(rec, R.HR_EXECUTIVE))
    assert late.status_code == 409
    _ = first


def test_salary_visibility_on_offers(client, rec):
    _r, _c, app = setup(client, rec)
    o = client.post(
        f"{URL}/applications/{app['id']}/offers",
        json={"job_title": "Engineer", "salary_amount": "1200000", "salary_currency": "INR"},
        headers=h(rec, R.HR_ADMIN),
    ).json()
    assert float(o["salary_amount"]) == 1200000
    hidden = client.get(f"{URL}/applications/{app['id']}/offers", headers=h(rec, R.HR_EXECUTIVE)).json()[0]
    assert hidden["salary_amount"] is None and hidden["salary_visible"] is False
