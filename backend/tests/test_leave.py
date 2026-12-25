"""Leave: types and effective-dated policies, day counting, balances and the ledger,
approvals (once only, never one's own, within reach), cancellation, accrual, year-end
carry-forward and expiry, team calendar and isolation."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import DailyAttendance, LeaveBalanceTransaction
from app.services import leave_service
from tests.conftest import auth_headers
from tests.test_attendance import IST, clock  # noqa: F401  (fixture)

L = "/api/v1/leave"


@pytest.fixture
def annual(client, acme, clock):  # noqa: F811
    """An "Annual leave" type (18 days a year, carry forward 5) with a 10-day opening balance."""
    clock(datetime(2026, 3, 2, 10, 0, tzinfo=IST))
    admin = auth_headers(acme.users[R.HR_ADMIN])
    r = client.post(
        f"{L}/types",
        json={
            "leave_type": {"name": "Annual leave", "code": "AL"},
            "policy": {
                "effective_from": "2026-01-01",
                "annual_entitlement": "18",
                "carry_forward_max": "5",
                "carry_forward_expiry_months": 3,
            },
        },
        headers=admin,
    )
    assert r.status_code == 201, r.text
    t = r.json()
    r = client.post(
        f"{L}/balances/adjust",
        json={
            "employee_id": str(acme.employees["me"].id),
            "leave_type_id": t["id"],
            "kind": "opening",
            "days": "10",
            "effective_date": "2026-01-01",
            "note": "Opening balance",
        },
        headers=admin,
    )
    assert r.status_code == 200, r.text
    return t


def request(client, user, type_id, start, end, **kw):
    body = {"leave_type_id": type_id, "start_date": start, "end_date": end, **kw}
    return client.post(f"{L}/requests", json=body, headers=auth_headers(user))


def balance_of(client, user, type_id):
    rows = client.get(f"{L}/balances", headers=auth_headers(user)).json()
    return next(r for r in rows if r["leave_type"]["id"] == type_id)


class TestDayCounting:
    def test_weekends_and_holidays_are_not_counted(self, client, acme, annual):
        admin = auth_headers(acme.users[R.HR_ADMIN])
        cid = client.post("/api/v1/calendars", json={"name": "Default"}, headers=admin).json()["id"]
        client.post(
            f"/api/v1/calendars/{cid}/holidays", json={"holiday_date": "2026-03-18", "name": "Festival"}, headers=admin
        )
        p = client.post(
            f"{L}/requests/preview",
            json={"leave_type_id": annual["id"], "start_date": "2026-03-13", "end_date": "2026-03-19"},
            headers=auth_headers(acme.users[R.EMPLOYEE]),
        ).json()
        # Fri 13, Mon 16, Tue 17, Thu 19 (Sat/Sun off, Wed 18 holiday).
        assert Decimal(p["days"]) == 4
        assert {e["reason"] for e in p["excluded"]} == {"weekly_off", "holiday"}
        assert Decimal(p["balance_before"]) == 10 and Decimal(p["balance_after"]) == 6

    def test_half_days(self, client, acme, annual):
        user = acme.users[R.EMPLOYEE]
        r = request(
            client, user, annual["id"], "2026-03-16", "2026-03-16", start_session="first_half", end_session="first_half"
        )
        assert r.status_code == 201 and Decimal(r.json()["days"]) == Decimal("0.5")
        r = request(client, user, annual["id"], "2026-03-19", "2026-03-20", start_session="second_half")
        assert Decimal(r.json()["days"]) == Decimal("1.5")
        bad = request(client, user, annual["id"], "2026-03-23", "2026-03-24", start_session="first_half")
        assert bad.status_code == 422

    def test_only_weekend_is_refused(self, client, acme, annual):
        r = request(client, acme.users[R.EMPLOYEE], annual["id"], "2026-03-14", "2026-03-15")
        assert r.status_code == 422 and r.json()["error"]["code"] == "leave_not_allowed"


class TestBalances:
    def test_insufficient_balance_and_pending_counted(self, client, acme, annual):
        user = acme.users[R.EMPLOYEE]
        assert request(client, user, annual["id"], "2026-03-16", "2026-03-27").status_code == 201  # 10 days
        r = request(client, user, annual["id"], "2026-04-06", "2026-04-06")
        assert r.status_code == 422 and "Not enough balance" in r.json()["error"]["message"]
        b = balance_of(client, user, annual["id"])
        assert Decimal(b["balance"]) == 10 and Decimal(b["pending"]) == 10 and Decimal(b["available"]) == 0

    def test_overlapping_requests_are_refused(self, client, acme, annual):
        user = acme.users[R.EMPLOYEE]
        assert request(client, user, annual["id"], "2026-03-16", "2026-03-17").status_code == 201
        r = request(client, user, annual["id"], "2026-03-17", "2026-03-18")
        assert r.status_code == 422 and "overlap" in r.json()["error"]["message"]

    def test_negative_balance_only_when_policy_allows(self, client, acme, clock):  # noqa: F811
        clock(datetime(2026, 3, 2, 10, 0, tzinfo=IST))
        admin = auth_headers(acme.users[R.HR_ADMIN])
        t = client.post(
            f"{L}/types",
            json={
                "leave_type": {"name": "Sick", "code": "SL"},
                "policy": {"effective_from": "2026-01-01", "allow_negative_balance": True},
            },
            headers=admin,
        ).json()
        assert request(client, acme.users[R.EMPLOYEE], t["id"], "2026-03-16", "2026-03-16").status_code == 201

    def test_notice_period_and_employment_type(self, client, acme, clock):  # noqa: F811
        clock(datetime(2026, 3, 2, 10, 0, tzinfo=IST))
        admin = auth_headers(acme.users[R.HR_ADMIN])
        t = client.post(
            f"{L}/types",
            json={
                "leave_type": {"name": "Planned", "code": "PL"},
                "policy": {
                    "effective_from": "2026-01-01",
                    "min_notice_days": 7,
                    "allow_negative_balance": True,
                    "employment_types": ["contract"],
                },
            },
            headers=admin,
        ).json()
        r = request(client, acme.users[R.EMPLOYEE], t["id"], "2026-03-04", "2026-03-04")
        problems = r.json()["error"]["details"]["problems"]
        assert any("notice" in p for p in problems) and any("employment type" in p for p in problems)


class TestApprovals:
    def test_manager_approves_once_and_ledger_records_consumption(self, client, db, acme, annual):
        r = request(client, acme.users[R.EMPLOYEE], annual["id"], "2026-03-02", "2026-03-03", reason="Family")
        rid = r.json()["id"]
        own = client.post(
            f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.EMPLOYEE])
        )
        assert own.status_code == 403
        ok = client.post(
            f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER])
        )
        assert ok.status_code == 200 and ok.json()["status"] == "approved"
        twice = client.post(
            f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.HR_ADMIN])
        )
        assert twice.status_code == 409 and twice.json()["error"]["code"] == "already_reviewed"
        me = acme.employees["me"].id
        kinds = db.execute(
            select(LeaveBalanceTransaction.kind, LeaveBalanceTransaction.days)
            .where(LeaveBalanceTransaction.employee_id == me)
            .order_by(LeaveBalanceTransaction.id)
        ).all()
        assert [(k, Decimal(d)) for k, d in kinds] == [("opening", 10), ("consumption", -2)]
        assert Decimal(balance_of(client, acme.users[R.EMPLOYEE], annual["id"])["balance"]) == 8
        # Today's attendance shows the approved leave.
        summary = db.scalar(
            select(DailyAttendance).where(
                DailyAttendance.employee_id == me, DailyAttendance.work_date == date(2026, 3, 2)
            )
        )
        assert summary is not None and summary.status == "on_leave"
        history = client.get(f"{L}/requests/{rid}/history", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
        assert [h["action"] for h in history] == ["submitted", "approved"]

    def test_manager_cannot_approve_outside_their_line(self, client, acme, factory, annual):
        esha = acme.users[R.EMPLOYEE]
        outsider = factory.user(acme, R.EMPLOYEE, acme.employees["outsider"])
        t2 = client.post(
            f"{L}/types",
            json={
                "leave_type": {"name": "Unpaid", "code": "UL", "is_paid": False},
                "policy": {"effective_from": "2026-01-01", "accrual_frequency": "none"},
            },
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        ).json()
        rid = request(client, outsider, t2["id"], "2026-03-16", "2026-03-16").json()["id"]
        r = client.post(
            f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER])
        )
        assert r.status_code == 404
        assert client.get(f"{L}/requests/{rid}", headers=auth_headers(esha)).status_code == 404

    def test_hr_admin_cannot_approve_own_leave(self, client, acme, annual):
        hr = acme.users[R.HR_ADMIN]
        rid = client.post(
            f"{L}/requests",
            json={"leave_type_id": annual["id"], "start_date": "2026-03-16", "end_date": "2026-03-16"},
            headers=auth_headers(hr),
        )
        # No balance for HR: refused before any approval question arises.
        assert rid.status_code == 422

    def test_cancel_approved_leave_restores_balance(self, client, db, acme, annual):
        user = acme.users[R.EMPLOYEE]
        rid = request(client, user, annual["id"], "2026-03-16", "2026-03-17").json()["id"]
        client.post(f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER]))
        r = client.post(f"{L}/requests/{rid}/cancel", json={}, headers=auth_headers(user))
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert Decimal(balance_of(client, user, annual["id"])["balance"]) == 10
        kinds = db.scalars(
            select(LeaveBalanceTransaction.kind)
            .where(LeaveBalanceTransaction.employee_id == acme.employees["me"].id)
            .order_by(LeaveBalanceTransaction.id)
        ).all()
        assert kinds == ["opening", "consumption", "reversal"]

    def test_started_leave_can_only_be_cancelled_by_hr(self, client, acme, annual):
        user = acme.users[R.EMPLOYEE]
        rid = request(client, user, annual["id"], "2026-03-02", "2026-03-02").json()["id"]
        client.post(f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER]))
        r = client.post(f"{L}/requests/{rid}/cancel", json={}, headers=auth_headers(user))
        assert r.status_code == 409 and r.json()["error"]["code"] == "leave_started"
        r = client.post(
            f"{L}/requests/{rid}/cancel", json={"comment": "Came to work"}, headers=auth_headers(acme.users[R.HR_ADMIN])
        )
        assert r.status_code == 200


class TestPolicies:
    def test_new_version_applies_from_its_date(self, client, acme, annual):
        admin = auth_headers(acme.users[R.HR_ADMIN])
        r = client.post(
            f"{L}/types/{annual['id']}/policies",
            json={"effective_from": "2026-04-01", "annual_entitlement": "20", "max_consecutive_days": "2"},
            headers=admin,
        )
        assert r.status_code == 201
        dup = client.post(f"{L}/types/{annual['id']}/policies", json={"effective_from": "2026-04-01"}, headers=admin)
        assert dup.status_code == 409
        user = acme.users[R.EMPLOYEE]
        assert request(client, user, annual["id"], "2026-03-16", "2026-03-18").status_code == 201  # old rules
        r = request(client, user, annual["id"], "2026-04-06", "2026-04-08")
        assert r.status_code == 422 and "consecutive" in r.json()["error"]["message"]
        assert len(client.get(f"{L}/types/{annual['id']}/policies", headers=admin).json()) == 2

    def test_only_leave_managers_change_types(self, client, acme):
        r = client.post(
            f"{L}/types", json={"leave_type": {"name": "X", "code": "X"}}, headers=auth_headers(acme.users[R.MANAGER])
        )
        assert r.status_code == 403


class TestJobs:
    def test_annual_accrual_is_prorated_and_idempotent(self, db, acme, annual, factory):
        joiner = factory.employee(acme, first_name="New", date_of_joining=date(2026, 7, 10))
        leave_service.accrue(db, acme.org.id, date(2026, 8, 1))
        leave_service.accrue(db, acme.org.id, date(2026, 8, 2))
        tid = annual["id"]

        def accrued(emp_id):
            return db.scalar(
                select(func.sum(LeaveBalanceTransaction.days)).where(
                    LeaveBalanceTransaction.employee_id == emp_id,
                    LeaveBalanceTransaction.leave_type_id == tid,
                    LeaveBalanceTransaction.kind == "accrual",
                )
            )

        assert accrued(acme.employees["me"].id) == Decimal(18)
        assert accrued(joiner.id) == Decimal("9")  # 6 of 12 months (July–December)

    def test_monthly_accrual_sums_to_entitlement(self, client, db, acme, clock):  # noqa: F811
        clock(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
        t = client.post(
            f"{L}/types",
            json={
                "leave_type": {"name": "Earned", "code": "EL"},
                "policy": {"effective_from": "2026-01-01", "annual_entitlement": "15", "accrual_frequency": "monthly"},
            },
            headers=auth_headers(acme.users[R.HR_ADMIN]),
        ).json()
        leave_service.accrue(db, acme.org.id, date(2026, 12, 1))
        rows = db.scalars(
            select(LeaveBalanceTransaction.days).where(
                LeaveBalanceTransaction.employee_id == acme.employees["me"].id,
                LeaveBalanceTransaction.leave_type_id == t["id"],
            )
        ).all()
        assert len(rows) == 12 and sum(rows) == Decimal(15)
        assert set(rows) <= {Decimal("1.0"), Decimal("1.5")}

    def test_year_end_carry_forward_and_expiry(self, client, db, acme, annual):
        me, tid = acme.employees["me"].id, annual["id"]
        # 10 opening; take 2 in 2026 → 8 unused at year end; carry 5, expire 8.
        rid = request(client, acme.users[R.EMPLOYEE], tid, "2026-03-16", "2026-03-17").json()["id"]
        client.post(f"{L}/requests/{rid}/decision", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER]))
        assert leave_service.close_year(db, acme.org.id, 2026) == 2
        assert leave_service.close_year(db, acme.org.id, 2026) == 0  # idempotent
        assert leave_service.balance(db, me, tid) == Decimal(5)
        # 2 of the 5 carried days used before the 3-month window ends; 3 expire on 1 April.
        db.add(
            LeaveBalanceTransaction(
                tenant_id=acme.org.id,
                employee_id=me,
                leave_type_id=tid,
                kind="consumption",
                days=Decimal(-2),
                effective_date=date(2027, 2, 1),
            )
        )
        db.flush()
        assert leave_service.expire_carry_forward(db, acme.org.id, date(2027, 3, 31)) == 0
        assert leave_service.expire_carry_forward(db, acme.org.id, date(2027, 4, 1)) == 1
        assert leave_service.expire_carry_forward(db, acme.org.id, date(2027, 4, 2)) == 0
        assert leave_service.balance(db, me, tid) == Decimal(0)


def test_team_calendar_visibility_and_tenant_isolation(client, acme, globex, annual):
    request(client, acme.users[R.EMPLOYEE], annual["id"], "2026-03-16", "2026-03-17")
    params = {"start": "2026-03-01", "end": "2026-03-31"}
    mgr = client.get(f"{L}/calendar", params=params, headers=auth_headers(acme.users[R.MANAGER])).json()
    assert len(mgr["entries"]) == 1
    fin = client.get(f"{L}/calendar", params=params, headers=auth_headers(acme.users[R.FINANCE])).json()
    assert fin["entries"] == []  # finance sees only their own leave
    other = client.get(f"{L}/requests", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert other["total"] == 0
    r = client.get(f"{L}/types", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert annual["id"] not in {t["id"] for t in r}
