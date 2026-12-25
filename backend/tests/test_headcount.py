"""Headcount planning (Phase 8): permissions and budget restriction, scenario lifecycle with
snapshots, separation of duties, defined metrics and transparent forecast, fills of real
employees only, comparison, tenant isolation and plan gating."""

from datetime import date

from sqlalchemy import func, select

from app.core.permissions import RoleCode
from app.models import Employee, HeadcountScenarioVersion, Notification
from tests.conftest import auth_headers

R = RoleCode
URL = "/api/v1/headcount"
THIS_YEAR = date.today().year


def scenario(client, acme, user=None, **kw):
    body = {
        "name": "Engineering growth",
        "assumptions": "Two new squads; attrition as last year.",
        "period_start": f"{THIS_YEAR}-01-01",
        "period_end": f"{THIS_YEAR}-12-31",
        "department_ids": [str(acme.departments["ENG"].id)],
        **kw,
    }
    r = client.post(f"{URL}/scenarios", json=body, headers=auth_headers(user or acme.users[R.HR_ADMIN]))
    assert r.status_code == 201, r.text
    return r.json()


def position(client, acme, sid, user=None, **kw):
    body = {
        "title": "Backend engineer",
        "department_id": str(acme.departments["ENG"].id),
        "planned_count": 3,
        "target_start_date": f"{THIS_YEAR}-03-01",
        **kw,
    }
    return client.post(
        f"{URL}/scenarios/{sid}/positions", json=body, headers=auth_headers(user or acme.users[R.HR_ADMIN])
    )


def test_permissions(client, acme):
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert client.get(f"{URL}/scenarios", headers=auth_headers(acme.users[role])).status_code == 403
    assert client.get(f"{URL}/scenarios", headers=auth_headers(acme.users[R.FINANCE])).status_code == 200
    r = client.post(
        f"{URL}/scenarios",
        json={"name": "Finance plan", "period_start": f"{THIS_YEAR}-01-01", "period_end": f"{THIS_YEAR}-12-31"},
        headers=auth_headers(acme.users[R.FINANCE]),
    )
    assert r.status_code == 403


def test_budget_is_restricted(client, acme):
    s = scenario(client, acme)
    r = position(client, acme, s["id"], budget_amount="1500000", budget_currency="INR")
    assert r.status_code == 403  # HR admin has no headcount:budget
    assert position(client, acme, s["id"]).status_code == 201
    r = position(
        client,
        acme,
        s["id"],
        user=acme.users[R.COMPANY_ADMIN],
        title="SRE",
        planned_count=1,
        budget_amount="2000000",
        budget_currency="INR",
    )
    assert r.status_code == 201, r.text
    hr_view = client.get(f"{URL}/scenarios/{s['id']}", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert hr_view["budget_visible"] is False and hr_view["budget_total"] is None
    assert all(p["budget_amount"] is None for p in hr_view["positions"])
    fin_view = client.get(f"{URL}/scenarios/{s['id']}", headers=auth_headers(acme.users[R.FINANCE])).json()
    assert fin_view["budget_total"] == "2000000.00"
    # HR editing a position without budget fields keeps the budget set by someone allowed to.
    sre = next(p for p in hr_view["positions"] if p["title"] == "SRE")
    client.put(
        f"{URL}/scenarios/{s['id']}/positions/{sre['id']}",
        json={"title": "Site reliability engineer", "planned_count": 2, "target_start_date": f"{THIS_YEAR}-04-01"},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    fin_view = client.get(f"{URL}/scenarios/{s['id']}", headers=auth_headers(acme.users[R.FINANCE])).json()
    assert fin_view["budget_total"] == "4000000.00"


def test_validation(client, acme, globex):
    s = scenario(client, acme)
    assert position(client, acme, s["id"], target_start_date=f"{THIS_YEAR + 1}-02-01").status_code == 422
    assert position(client, acme, s["id"], department_id=str(globex.departments["ENG"].id)).status_code == 422
    assert position(client, acme, s["id"], planned_count=0).status_code == 422
    r = client.post(
        f"{URL}/scenarios",
        json={"name": "Backwards", "period_start": f"{THIS_YEAR}-12-01", "period_end": f"{THIS_YEAR}-01-01"},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 422
    # Nothing to submit yet.
    empty = scenario(client, acme, name="Empty")
    assert (
        client.post(
            f"{URL}/scenarios/{empty['id']}/submit", json={}, headers=auth_headers(acme.users[R.HR_ADMIN])
        ).status_code
        == 422
    )


def test_lifecycle_separation_of_duties_and_snapshots(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    fin = auth_headers(acme.users[R.FINANCE])
    s = scenario(client, acme)
    position(client, acme, s["id"])
    r = client.post(f"{URL}/scenarios/{s['id']}/submit", json={"comment": "Please review"}, headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    note = db.scalar(select(Notification).where(Notification.type == "headcount.submitted"))
    assert note is not None and note.recipient_user_id != acme.users[R.HR_ADMIN].id
    # Submitted scenarios are frozen; HR cannot approve (no permission).
    assert position(client, acme, s["id"]).status_code == 409
    assert client.post(f"{URL}/scenarios/{s['id']}/decision", json={"approve": True}, headers=hr).status_code == 403
    assert client.post(f"{URL}/scenarios/{s['id']}/decision", json={"approve": False}, headers=fin).status_code == 422
    r = client.post(f"{URL}/scenarios/{s['id']}/decision", json={"approve": False, "comment": "Too many"}, headers=fin)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    # Rejected → edit → resubmit (version 2) → approve.
    detail = r.json()
    client.put(
        f"{URL}/scenarios/{s['id']}/positions/{detail['positions'][0]['id']}",
        json={"title": "Backend engineer", "planned_count": 2, "target_start_date": f"{THIS_YEAR}-03-01"},
        headers=hr,
    )
    assert client.post(f"{URL}/scenarios/{s['id']}/submit", json={}, headers=hr).json()["version"] == 2
    r = client.post(f"{URL}/scenarios/{s['id']}/decision", json={"approve": True}, headers=fin)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "approved" and body["baseline_headcount"] == 9
    assert [(h["version"], h["event"]) for h in body["history"]] == [
        (1, "submitted"),
        (1, "rejected"),
        (2, "submitted"),
        (2, "approved"),
    ]
    snaps = db.scalars(select(HeadcountScenarioVersion).order_by(HeadcountScenarioVersion.id)).all()
    assert (
        snaps[0].snapshot["positions"][0]["planned_count"] == 3
        and snaps[-1].snapshot["positions"][0]["planned_count"] == 2
    )
    assert (
        client.put(
            f"{URL}/scenarios/{s['id']}",
            json={"name": "Changed", "period_start": f"{THIS_YEAR}-01-01", "period_end": f"{THIS_YEAR}-12-31"},
            headers=hr,
        ).status_code
        == 409
    )


def test_no_self_approval(client, acme):
    admin = acme.users[R.COMPANY_ADMIN]  # holds manage and approve
    s = scenario(client, acme, user=admin)
    position(client, acme, s["id"], user=admin)
    client.post(f"{URL}/scenarios/{s['id']}/submit", json={}, headers=auth_headers(admin))
    r = client.post(f"{URL}/scenarios/{s['id']}/decision", json={"approve": True}, headers=auth_headers(admin))
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"
    listed = client.get(f"{URL}/scenarios/{s['id']}", headers=auth_headers(admin)).json()
    assert listed["can_decide"] is False
    assert client.get(f"{URL}/scenarios/{s['id']}", headers=auth_headers(acme.users[R.FINANCE])).json()["can_decide"]


def approved(client, acme, departures=()):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    s = scenario(client, acme)
    p = position(client, acme, s["id"]).json()["positions"][0]
    if departures:
        r = client.put(f"{URL}/scenarios/{s['id']}/departures", json={"items": list(departures)}, headers=hr)
        assert r.status_code == 200, r.text
    client.post(f"{URL}/scenarios/{s['id']}/submit", json={}, headers=hr)
    client.post(
        f"{URL}/scenarios/{s['id']}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.FINANCE])
    )
    return s, p


def test_metrics_forecast_and_fills(client, db, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    eng = str(acme.departments["ENG"].id)
    s, p = approved(client, acme, departures=[{"month": f"{THIS_YEAR}-06-01", "department_id": eng, "departures": 1}])
    employees_before = db.scalar(select(func.count()).select_from(Employee))
    summary = client.get(f"{URL}/summary", headers=hr).json()
    assert summary["scenario_id"] == s["id"]  # the approved plan covering today
    t = summary["totals"]
    assert (t["active_employees"], t["planned_positions"], t["filled_positions"], t["open_positions"]) == (9, 3, 0, 3)
    assert (t["approved_headcount"], t["remaining_capacity"]) == (12, 3)
    assert "not a prediction" in summary["definitions"]["forecast"]
    months = {m["month"][:7]: m for m in summary["months"]}
    assert len(months) == 12
    assert months[f"{THIS_YEAR}-02"]["forecast"] == 9 and months[f"{THIS_YEAR}-03"]["forecast"] == 12
    assert months[f"{THIS_YEAR}-06"]["forecast"] == 11 and months[f"{THIS_YEAR}-12"]["forecast"] == 11
    current = date.today().strftime("%Y-%m")
    assert months[current]["actual"] == 9
    if date.today().month < 12:
        assert months[f"{THIS_YEAR}-12"]["actual"] is None  # no "actual" for future months
    # Fill with a real employee; capacity and limits are enforced; nothing is created.
    me = acme.employees["me"]
    r = client.post(
        f"{URL}/scenarios/{s['id']}/positions/{p['id']}/fills", json={"employee_id": str(me.id)}, headers=hr
    )
    assert r.status_code == 200 and r.json()["positions"][0]["filled_count"] == 1
    again = client.post(
        f"{URL}/scenarios/{s['id']}/positions/{p['id']}/fills", json={"employee_id": str(me.id)}, headers=hr
    )
    assert again.status_code == 409
    t = client.get(f"{URL}/summary", headers=hr).json()["totals"]
    assert (t["filled_positions"], t["open_positions"]) == (1, 2)
    assert db.scalar(select(func.count()).select_from(Employee)) == employees_before
    # An exited employee is no longer active.
    acme.employees["report_a1"].status = "exited"
    db.flush()
    assert client.get(f"{URL}/summary", headers=hr).json()["totals"]["active_employees"] == 8


def test_compare_and_clone(client, acme):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    s, _ = approved(client, acme)
    copy = client.post(f"{URL}/scenarios/{s['id']}/clone", headers=hr).json()
    assert copy["status"] == "draft" and copy["planned_total"] == 3
    position(client, acme, copy["id"], title="QA", planned_count=2)
    rows = client.get(f"{URL}/compare", params=[("ids", s["id"]), ("ids", copy["id"])], headers=hr).json()
    assert [(r["planned_hires"], r["forecast_end"]) for r in rows] == [(3, 12), (5, 14)]
    assert rows[0]["budget_total"] is None
    assert client.get(f"{URL}/compare", params=[("ids", s["id"])], headers=hr).status_code == 422


def test_tenant_isolation_and_plan(client, acme, globex, factory):
    s = scenario(client, acme)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{URL}/scenarios/{s['id']}", headers=g).status_code == 404
    assert client.get(f"{URL}/scenarios", headers=g).json() == []
    assert client.get(f"{URL}/summary", params={"scenario_id": s["id"]}, headers=g).status_code == 404
    small = factory.org("small", plan="strength")
    admin = factory.user(small, R.COMPANY_ADMIN)
    assert client.get(f"{URL}/scenarios", headers=auth_headers(admin)).status_code == 403
