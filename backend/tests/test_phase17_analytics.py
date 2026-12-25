"""Phase 17: attrition and retention in people analytics. Checks the arithmetic against a hand
calculation, small-group suppression under filters, and that no personal data is returned."""

import json
from datetime import UTC, date, datetime

import pytest

from app.core.permissions import RoleCode
from app.models import OffboardingRecord
from tests.conftest import auth_headers

R = RoleCode


def _attrition(client, user, **params):
    r = client.get("/api/v1/people-analytics", params=params, headers=auth_headers(user))
    assert r.status_code == 200, r.text
    return next(s for s in r.json()["sections"] if s["key"] == "attrition")


def _exit(db, acme, emp, on: date) -> None:
    db.add(
        OffboardingRecord(
            tenant_id=acme.org.id,
            employee_id=emp.id,
            exit_date=on,
            status="completed",
            completed_at=datetime.now(UTC),
            finalized_at=datetime.now(UTC),
        )
    )


def test_attrition_and_retention_match_a_hand_calculation(client, db, factory, acme):
    month_start = date.today().replace(day=1)
    leaver = factory.employee(acme, date_of_joining=date(2024, 1, 1))
    _exit(db, acme, leaver, month_start)
    db.flush()

    section = _attrition(client, acme.users[R.COMPANY_ADMIN])
    assert section["available"] and "average of the opening and closing headcount" in section["definition"]
    data = section["data"]
    # acme: 10 employees since 2024-01-15 plus the leaver, so 11 at the start of the window.
    assert data["months"] == 12 and data["exits"] == 1
    *earlier, last = data["monthly"]
    assert all(m["opening"] == m["closing"] == 11 and m["rate_pct"] == 0 for m in earlier)
    assert (last["opening"], last["closing"], last["average"]) == (11, 10, 10.5)
    assert last["rate_pct"] == pytest.approx(round(100 / 10.5, 2))
    period_average = (11 * 11 + 10.5) / 12
    assert data["average_headcount"] == round(period_average, 1)
    assert data["period_rate_pct"] == pytest.approx(round(100 / period_average, 2))
    assert data["annualised_rate_pct"] == pytest.approx(data["period_rate_pct"])
    retention = data["retention"]
    assert (retention["cohort"], retention["retained"], retention["suppressed"]) == (11, 10, False)
    assert retention["rate_pct"] == pytest.approx(round(1000 / 11, 2))


def test_a_shorter_period_is_annualised(client, db, factory, acme):
    today = date.today()
    start = today.replace(day=1)
    leaver = factory.employee(acme, date_of_joining=date(2024, 1, 1))
    _exit(db, acme, leaver, start)
    db.flush()
    data = _attrition(client, acme.users[R.COMPANY_ADMIN], start=start.isoformat(), end=today.isoformat())["data"]
    assert data["months"] == 1
    assert data["annualised_rate_pct"] == pytest.approx(round(data["period_rate_pct"] * 12, 2))


def test_filtered_small_exit_counts_hide_the_rate(client, db, factory, acme):
    """With a department filter, a month with fewer than k exits must not reveal the count
    through its rate, and a small group of leavers must not reveal itself through retention."""
    dept = acme.departments["FIN"]
    month_start = date.today().replace(day=1)
    staff = [factory.employee(acme, date_of_joining=date(2024, 1, 1), department_id=dept.id) for _ in range(6)]
    _exit(db, acme, staff[0], month_start)
    db.flush()
    data = _attrition(client, acme.users[R.COMPANY_ADMIN], department_id=str(dept.id))["data"]
    last = data["monthly"][-1]
    assert last["rate_pct"] is None and last["suppressed"] is True
    assert data["retention"]["suppressed"] is True and data["retention"]["rate_pct"] is None


def test_no_personal_data_and_permissions(client, db, factory, acme):
    leaver = factory.employee(acme, date_of_joining=date(2024, 1, 1))
    _exit(db, acme, leaver, date.today().replace(day=1))
    db.flush()
    text = json.dumps(_attrition(client, acme.users[R.COMPANY_ADMIN]))
    assert leaver.first_name not in text and str(leaver.id) not in text and leaver.employee_code not in text
    for role in (R.MANAGER, R.EMPLOYEE):
        r = client.get("/api/v1/people-analytics", headers=auth_headers(acme.users[role]))
        assert r.status_code == 403
