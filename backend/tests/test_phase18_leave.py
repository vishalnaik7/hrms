"""Phase 18 features 1–2: configurable leave year (calendar / financial, effective dates,
transition years, history, overlap and backdating validation) and accrual rules (quarterly,
joining-date basis, proration, maximum balance, accrual history, idempotent and logged runs,
manual runs), with RBAC, audit and tenant isolation."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, LeaveAccrualEvent, LeaveBalanceTransaction, LeaveYear, LeaveYearConfig
from app.services import leave_service, leave_year_service
from tests.conftest import auth_headers
from tests.test_attendance import IST, clock  # noqa: F401  (fixture)
from tests.test_leave import annual  # noqa: F401  (fixture)

L = "/api/v1/leave"


def hr(fx):
    return auth_headers(fx.users[R.HR_ADMIN])


def leave_type(client, fx, code, **policy):
    body = {
        "leave_type": {"name": f"Leave {code}", "code": code},
        "policy": {"effective_from": "2026-01-01", "annual_entitlement": "12", **policy},
    }
    r = client.post(f"{L}/types", json=body, headers=hr(fx))
    assert r.status_code == 201, r.text
    return r.json()


def accrued(db, emp_id, type_id):
    return db.scalar(
        select(func.coalesce(func.sum(LeaveBalanceTransaction.days), 0)).where(
            LeaveBalanceTransaction.employee_id == emp_id,
            LeaveBalanceTransaction.leave_type_id == type_id,
            LeaveBalanceTransaction.kind == "accrual",
        )
    )


# ------------------------------------------------------------------ leave year


def test_default_leave_year_is_the_calendar_year(client, acme, clock):  # noqa: F811
    clock(datetime(2026, 3, 2, 10, 0, tzinfo=IST))
    r = client.get(f"{L}/year", headers=auth_headers(acme.users[R.EMPLOYEE]))
    assert r.status_code == 200
    cur = r.json()["current"]
    assert (cur["start"], cur["end"], cur["label"], cur["kind"]) == ("2026-01-01", "2026-12-31", "2026", "calendar")
    assert r.json()["configs"] == []


def test_financial_year_configuration_with_transition_and_validation(client, db, acme, annual):  # noqa: F811
    # Today is 2 March 2026 (annual fixture) and balances exist: only a future start is allowed.
    url = f"{L}/year/configs"
    bad = [
        ({"start_month": 4, "effective_from": "2026-04-15"}, 422),  # not the 1st
        ({"start_month": 4, "effective_from": "2026-05-01"}, 422),  # not the start month
        ({"start_month": 1, "effective_from": "2027-01-01"}, 422),  # no change
        ({"start_month": 13, "effective_from": "2027-01-01"}, 422),
        ({"start_month": 3, "effective_from": "2026-03-01"}, 422),  # in the past with balances
    ]
    for body, code in bad:
        assert client.post(url, json=body, headers=hr(acme)).status_code == code, body
    for role in (R.EMPLOYEE, R.MANAGER, R.PAYROLL_ADMIN, R.FINANCE):
        h = auth_headers(acme.users[role])
        assert client.post(url, json={"start_month": 4, "effective_from": "2026-04-01"}, headers=h).status_code == 403
    r = client.post(url, json={"start_month": 4, "effective_from": "2026-04-01", "note": "FY"}, headers=hr(acme))
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "financial" and r.json()["future"] is True
    assert (
        client.post(url, json={"start_month": 4, "effective_from": "2026-04-01"}, headers=hr(acme)).status_code == 409
    )

    over = client.get(f"{L}/year", headers=hr(acme)).json()
    cur, nxt = over["current"], over["next"]
    assert (cur["start"], cur["end"], cur["transition"], cur["label"]) == (
        "2026-01-01",
        "2026-03-31",
        True,
        "2026-01-01",
    )
    assert (nxt["start"], nxt["end"], nxt["label"], nxt["kind"]) == ("2026-04-01", "2027-03-31", "2026-27", "financial")
    span = leave_year_service.year_for(db, acme.org.id, date(2027, 6, 30))
    assert (span.start, span.end, span.label) == (date(2027, 4, 1), date(2028, 3, 31), "2027-28")

    # Withdraw a future configuration; isolation: another company cannot see or touch it.
    cfg_id = r.json()["id"]
    assert client.delete(f"{url}/{cfg_id}", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403
    assert client.delete(f"{url}/{cfg_id}", headers=hr(acme)).status_code == 204
    assert client.get(f"{L}/year", headers=hr(acme)).json()["current"]["end"] == "2026-12-31"
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {"leave_year.configured", "leave_year.withdrawn"} <= actions


def test_leave_year_rows_are_isolated_by_rls(client, db, acme, globex, clock):  # noqa: F811
    clock(datetime(2026, 3, 2, 10, 0, tzinfo=IST))
    r = client.post(f"{L}/year/configs", json={"start_month": 4, "effective_from": "2026-04-01"}, headers=hr(acme))
    assert r.status_code == 201  # no balances yet: initial set-up
    gx = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.delete(f"{L}/year/configs/{r.json()['id']}", headers=gx).status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(LeaveYearConfig)) == 0
    with rls.tenant_scope(db, acme.org.id):
        assert db.scalar(select(func.count()).select_from(LeaveYearConfig)) == 1
    g = client.get(f"{L}/year", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert g["configs"] == [] and g["current"]["label"] == "2026"


def test_transition_year_accrual_close_and_history(client, db, acme, clock):  # noqa: F811
    clock(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
    t = leave_type(client, acme, "FYL", annual_entitlement="12", carry_forward_max="2")
    assert (
        client.post(
            f"{L}/year/configs", json={"start_month": 4, "effective_from": "2026-04-01"}, headers=hr(acme)
        ).status_code
        == 201
    )
    me = acme.employees["me"].id
    # January–March 2026 is a three-month year: a quarter of the entitlement.
    leave_service.accrue(db, acme.org.id, date(2026, 2, 1))
    assert accrued(db, me, t["id"]) == Decimal(3)
    # On 2 April the transition year closes (3 unused: carry 2) and FY 2026-27 is credited.
    run = leave_service.run_for_tenant(db, acme.org.id, date(2026, 4, 2))
    assert run.status == "completed" and run.year_end_entries >= 2 and run.credited >= 1
    keys = set(
        db.scalars(
            select(LeaveBalanceTransaction.period_key).where(
                LeaveBalanceTransaction.employee_id == me, LeaveBalanceTransaction.leave_type_id == t["id"]
            )
        )
    )
    assert {"2026-01-01", "2026-27"} <= keys
    assert leave_service.balance(db, me, t["id"]) == Decimal(14)  # 2 carried + 12
    years = db.scalars(select(LeaveYear).where(LeaveYear.tenant_id == acme.org.id).order_by(LeaveYear.start_date))
    rows = [(y.label, y.status) for y in years]
    assert rows == [("2026-01-01", "closed"), ("2026-27", "open")]
    # Idempotent: a second pass the same day changes nothing.
    again = leave_service.run_for_tenant(db, acme.org.id, date(2026, 4, 2))
    assert (again.credited, again.year_end_entries) == (0, 0)
    assert leave_service.balance(db, me, t["id"]) == Decimal(14)
    # Once balances exist and the year started, the configuration cannot be backdated.
    clock(datetime(2026, 4, 3, 10, 0, tzinfo=IST))
    r = client.post(f"{L}/year/configs", json={"start_month": 1, "effective_from": "2026-01-01"}, headers=hr(acme))
    assert r.status_code in (409, 422)


# ------------------------------------------------------------------ accrual rules


def test_quarterly_accrual_with_maximum_balance_and_history(client, db, acme, clock):  # noqa: F811
    clock(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
    t = leave_type(client, acme, "QL", annual_entitlement="12", accrual_frequency="quarterly", max_balance="5")
    me = acme.employees["me"].id
    assert leave_service.accrue(db, acme.org.id, date(2026, 12, 1)) > 0
    assert accrued(db, me, t["id"]) == Decimal(5)  # 3 + 2 (capped), then nothing
    events = db.scalars(
        select(LeaveAccrualEvent)
        .where(LeaveAccrualEvent.employee_id == me, LeaveAccrualEvent.leave_type_id == t["id"])
        .order_by(LeaveAccrualEvent.period_start)
    ).all()
    assert [(e.period_key, e.entitled, e.credited, e.capped) for e in events] == [
        ("2026-Q1", Decimal(3), Decimal(3), False),
        ("2026-Q2", Decimal(3), Decimal(2), True),
        ("2026-Q3", Decimal(3), Decimal(0), True),
        ("2026-Q4", Decimal(3), Decimal(0), True),
    ]
    # Retried jobs (and later passes after the balance drops) never re-credit a period.
    assert leave_service.accrue(db, acme.org.id, date(2026, 12, 1)) == 0
    assert leave_service.accrue(db, acme.org.id, date(2026, 12, 2)) == 0
    # Employee sees their own history; the outsider's history is not visible to them.
    emp = auth_headers(acme.users[R.EMPLOYEE])
    hist = client.get(f"{L}/accruals/history", params={"leave_type_id": t["id"]}, headers=emp).json()
    assert hist["total"] == 4 and sum(1 for i in hist["items"] if i["capped"]) == 3
    other = {"employee_id": str(acme.employees["outsider"].id)}
    assert client.get(f"{L}/accruals/history", params=other, headers=emp).status_code == 404
    mgr = auth_headers(acme.users[R.MANAGER])
    assert client.get(f"{L}/accruals/history", params={"employee_id": str(me)}, headers=mgr).status_code == 200


def test_joining_date_basis_and_day_proration(client, db, acme, factory, clock):  # noqa: F811
    clock(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
    joiner = factory.employee(acme, first_name="June", date_of_joining=date(2025, 6, 15))
    service = leave_type(
        client, acme, "SL", annual_entitlement="10", accrual_basis="joining_date", effective_from="2025-01-01"
    )
    leave_service.accrue(db, acme.org.id, date(2026, 7, 1))
    keys = set(
        db.scalars(
            select(LeaveAccrualEvent.period_key).where(
                LeaveAccrualEvent.employee_id == joiner.id, LeaveAccrualEvent.leave_type_id == service["id"]
            )
        )
    )
    assert keys == {"JA2025-06-15", "JA2026-06-15"}
    assert accrued(db, joiner.id, service["id"]) == Decimal(20)

    mid = factory.employee(acme, first_name="Mid", date_of_joining=date(2026, 3, 16))
    monthly = leave_type(client, acme, "ML", annual_entitlement="24", accrual_frequency="monthly", proration="days")
    leave_service.accrue(db, acme.org.id, date(2026, 3, 31))
    march = db.scalar(
        select(LeaveAccrualEvent).where(
            LeaveAccrualEvent.employee_id == mid.id,
            LeaveAccrualEvent.leave_type_id == monthly["id"],
            LeaveAccrualEvent.period_key == "2026-03",
        )
    )
    assert march.entitled == Decimal("1")  # 2 days × 16/31, to the nearest half day
    assert accrued(db, mid.id, monthly["id"]) == Decimal(1)


def test_policy_validation_and_manual_run_rbac(client, db, acme, clock):  # noqa: F811
    clock(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
    body = {"leave_type": {"name": "Bad", "code": "BAD"}, "policy": {"effective_from": "2026-01-01"}}
    for policy in ({"max_balance": "0"}, {"accrual_frequency": "weekly"}, {"proration": "hours"}):
        r = client.post(f"{L}/types", json={**body, "policy": {**body["policy"], **policy}}, headers=hr(acme))
        assert r.status_code == 422, policy
    leave_type(client, acme, "RL")
    for role in (R.EMPLOYEE, R.MANAGER, R.FINANCE):
        assert client.post(f"{L}/accruals/run", headers=auth_headers(acme.users[role])).status_code == 403
        assert client.get(f"{L}/accruals/runs", headers=auth_headers(acme.users[role])).status_code == 403
    r = client.post(f"{L}/accruals/run", headers=hr(acme))
    assert r.status_code == 200 and r.json()["status"] == "completed" and r.json()["trigger"] == "manual"
    first = r.json()["credited"]
    assert first > 0
    assert client.post(f"{L}/accruals/run", headers=hr(acme)).json()["credited"] == 0
    runs = client.get(f"{L}/accruals/runs", headers=hr(acme)).json()
    assert runs["total"] == 2
    assert (
        db.scalar(select(func.count()).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "leave.accrual_run"))
        == 2
    )


def test_balance_adjustment_requires_a_reason_and_is_audited(client, db, acme, annual):  # noqa: F811
    body = {
        "employee_id": str(acme.employees["me"].id),
        "leave_type_id": annual["id"],
        "days": "2",
        "effective_date": "2026-03-01",
    }
    assert client.post(f"{L}/balances/adjust", json=body, headers=hr(acme)).status_code == 422
    r = client.post(f"{L}/balances/adjust", json={**body, "note": "Correction"}, headers=hr(acme))
    assert r.status_code == 200
    assert client.post(
        f"{L}/balances/adjust", json={**body, "note": "x"}, headers=auth_headers(acme.users[R.MANAGER])
    ).status_code in (403, 422)
    assert (
        db.scalar(
            select(func.count()).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "leave.balance_adjusted")
        )
        >= 2
    )
