"""People analytics (Phase 7): aggregate counts, exits only from recorded exit dates,
small-group suppression, filter privacy, section permissions, isolation and no personal data."""

import json
from datetime import UTC, date, datetime, timedelta

from app.core.permissions import RoleCode
from app.models import OffboardingRecord
from tests.conftest import auth_headers

R = RoleCode


def get(client, user, **params):
    return client.get("/api/v1/people-analytics", params=params, headers=auth_headers(user))


def section(body, key):
    return next(s for s in body["sections"] if s["key"] == key)


def test_counts_joiners_exits_and_data_quality(client, db, factory, acme):
    today = date.today()
    month_start = today.replace(day=1)
    # Two joiners this month, one finalised exit this month, one exit without a recorded date.
    factory.employee(acme, date_of_joining=month_start)
    factory.employee(acme, date_of_joining=month_start)
    leaver = factory.employee(acme)
    db.add(
        OffboardingRecord(
            tenant_id=acme.org.id,
            employee_id=leaver.id,
            exit_date=month_start,
            status="completed",
            completed_at=datetime.now(UTC),
            finalized_at=datetime.now(UTC),
        )
    )
    factory.employee(acme, status="exited")
    db.flush()
    body = get(client, acme.users[R.COMPANY_ADMIN]).json()
    # acme fixture: 10 employees joined 2024-01-15; +2 joiners; leaver exited; unknown exit excluded.
    assert body["headcount"] == 12
    assert body["data_quality"] == {"exited_without_exit_date": 1}
    movement = section(body, "movement")["data"]
    this_month = today.strftime("%Y-%m")
    assert next(r for r in movement["joiners"] if r["month"] == this_month)["count"] == 2
    assert next(r for r in movement["exits"] if r["month"] == this_month)["count"] == 1
    trend = section(body, "headcount_trend")["data"]["series"]
    # Last month: the 10 + the leaver (not yet exited), no joiners yet.
    assert len(trend) == 12 and trend[-1]["headcount"] == 12 and trend[-2]["headcount"] == 11
    tenure = {b["label"]: b["count"] for b in section(body, "tenure")["data"]["buckets"]}
    # 2 joiners are below the minimum; the only other non-empty bucket is hidden too, since it
    # could otherwise be derived from the headcount.
    assert tenure["Under 1 year"] is None and tenure["1–3 years"] is None and tenure["10+ years"] == 0


def test_small_groups_are_suppressed(client, acme):
    body = get(client, acme.users[R.COMPANY_ADMIN]).json()
    depts = {r["label"]: r for r in section(body, "breakdown")["data"]["by_department"]}
    # Finance has 1 person (hidden); Engineering is then hidden too so Finance cannot be derived.
    assert depts["Finance"]["count"] is None and depts["Finance"]["suppressed"]
    assert depts["Engineering"]["count"] is None and depts["Engineering"]["suppressed"]
    # A filter that leaves fewer than the minimum shows nothing.
    small = get(client, acme.users[R.COMPANY_ADMIN], department_id=str(acme.departments["FIN"].id)).json()
    assert small["headcount_hidden"] is True and small["sections"] == []


def test_threshold_is_configurable(client, acme):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    eng = {"department_id": str(acme.departments["ENG"].id)}
    # Engineering (9 people) is shown with the default minimum of 5 ...
    assert get(client, acme.users[R.COMPANY_ADMIN], **eng).json()["headcount_hidden"] is False
    # ... and hidden once the company raises the minimum to 10. Below 3 is not allowed.
    assert (
        client.patch("/api/v1/company/settings", json={"analytics_min_group_size": 2}, headers=admin).status_code == 422
    )
    r = client.patch("/api/v1/company/settings", json={"analytics_min_group_size": 10}, headers=admin)
    assert r.status_code == 200, r.text
    body = get(client, acme.users[R.COMPANY_ADMIN], **eng).json()
    assert body["min_group_size"] == 10 and body["headcount_hidden"] is True


def test_sections_follow_permissions_and_no_personal_data(client, acme):
    hr = get(client, acme.users[R.HR_ADMIN]).json()
    assert section(hr, "expenses") == {**section(hr, "expenses"), "available": False, "reason": "no_permission"}
    assert section(hr, "leave")["available"] and section(hr, "assets")["available"]
    text = json.dumps(get(client, acme.users[R.COMPANY_ADMIN]).json())
    for e in acme.employees.values():
        assert e.first_name not in text and str(e.id) not in text and e.employee_code not in text
    for role in (R.HR_EXECUTIVE, R.MANAGER, R.EMPLOYEE, R.FINANCE):
        assert get(client, acme.users[role]).status_code == 403


def test_validation_isolation_and_plan(client, acme, globex, factory):
    admin = acme.users[R.COMPANY_ADMIN]
    assert get(client, admin, department_id=str(globex.departments["ENG"].id)).status_code == 422
    start = (date.today() - timedelta(days=4 * 365)).isoformat()
    assert get(client, admin, start=start).status_code == 422
    assert (
        get(
            client, admin, start=date.today().isoformat(), end=(date.today() - timedelta(days=5)).isoformat()
        ).status_code
        == 422
    )
    g = get(client, globex.users[R.COMPANY_ADMIN]).json()
    assert g["headcount"] == 2
    small = factory.org("small", plan="foundation")
    r = get(client, factory.user(small, R.COMPANY_ADMIN))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
