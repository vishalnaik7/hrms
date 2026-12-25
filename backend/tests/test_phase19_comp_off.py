"""Phase 19 module 4: compensatory off. Settings (the comp-off leave type never accrues), claims
validated against recorded attendance (day type, minutes, window, leave, overtime), approval in
the reporting line (never one's own), credits in the leave ledger used through ordinary leave
requests, FIFO expiry that is idempotent, revocation only while unused, audit, RBAC, isolation
and RLS."""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import (
    AuditLog,
    CompOffRequest,
    DailyAttendance,
    LeaveBalanceTransaction,
    LeavePolicy,
    LeaveType,
    OvertimeRequest,
)
from app.services import comp_off_service, leave_service
from tests.conftest import auth_headers

C = "/api/v1/comp-off"
L = "/api/v1/leave"


def h(fx, role):
    return auth_headers(fx.users[role])


def last_weekday(iso: int, before: date | None = None) -> date:
    """The most recent past date with ISO weekday ``iso`` (never today)."""
    day = (before or date.today()) - timedelta(days=1)
    while day.isoweekday() != iso:
        day -= timedelta(days=1)
    return day


def worked(db, fx, emp, day, minutes, *, working=False, open_=False):
    db.add(
        DailyAttendance(
            tenant_id=fx.org.id,
            employee_id=emp.id,
            work_date=day,
            is_working_day=working,
            worked_minutes=minutes,
            is_open=open_,
            status="present" if working else "weekly_off",
        )
    )
    db.flush()


SETTINGS = {
    "enabled": True,
    "create_leave_type": True,
    "validity_days": 60,
    "half_day_minutes": 240,
    "full_day_minutes": 420,
    "allow_weekly_off": True,
    "allow_holiday": True,
    "allow_working_day_extra": False,
    "working_day_extra_minutes": 180,
    "request_window_days": 30,
}


def enable(client, fx, **kw):
    r = client.put(f"{C}/settings", json={**SETTINGS, **kw}, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    return r.json()


def claim(client, fx, day, days="1.0", role=R.EMPLOYEE):
    return client.post(
        f"{C}/requests", json={"work_date": str(day), "days": days, "reason": "Release weekend"}, headers=h(fx, role)
    )


def test_settings_and_leave_type_safeguards(client, db, acme):
    sat = last_weekday(6)
    assert claim(client, acme, sat).json()["error"]["code"] == "comp_off_disabled"
    assert client.put(f"{C}/settings", json=SETTINGS, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.put(f"{C}/settings", json=SETTINGS, headers=h(acme, R.MANAGER)).status_code == 403
    r = client.put(f"{C}/settings", json={**SETTINGS, "create_leave_type": False}, headers=h(acme, R.HR_ADMIN))
    assert r.json()["error"]["code"] == "leave_type_required"
    accruing = LeaveType(tenant_id=acme.org.id, name="Earned", code="EL")
    db.add(accruing)
    db.flush()
    db.add(
        LeavePolicy(
            tenant_id=acme.org.id,
            leave_type_id=accruing.id,
            effective_from=date(2020, 1, 1),
            annual_entitlement=Decimal("18"),
            accrual_frequency="monthly",
        )
    )
    db.flush()
    r = client.put(
        f"{C}/settings",
        json={**SETTINGS, "create_leave_type": False, "leave_type_id": str(accruing.id)},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.json()["error"]["code"] == "leave_type_accrues"
    s = enable(client, acme)
    assert s["leave_type"] == "Compensatory off" and s["enabled"] is True
    t = db.scalar(select(LeaveType).where(LeaveType.tenant_id == acme.org.id, LeaveType.code == "COMP_OFF"))
    assert t is not None
    policy = leave_service.policy_on(db, t.id, date.today())
    assert policy is not None and policy.accrual_frequency == "none" and policy.annual_entitlement == 0
    # Saving again reuses the type.
    enable(client, acme)
    assert db.scalar(select(func.count()).select_from(LeaveType).where(LeaveType.code == "COMP_OFF")) == 1


def test_claims_follow_recorded_attendance(client, db, acme):
    enable(client, acme)
    me = acme.employees["me"]
    sat, sun, wed = last_weekday(6), last_weekday(7), last_weekday(3)
    worked(db, acme, me, sat, 300)
    worked(db, acme, me, sun, 480)
    worked(db, acme, me, wed, 720, working=True)
    old = sat - timedelta(days=35)
    worked(db, acme, me, old, 480)
    # Typed claims never beat the record.
    r = claim(client, acme, sat, "1.0")
    assert r.status_code == 422 and r.json()["error"]["code"] == "too_many_days"
    assert claim(client, acme, sat, "0.5").status_code == 201
    assert claim(client, acme, sat, "0.5").status_code in (409, 422)
    assert claim(client, acme, wed).json()["error"]["message"] == "Working days do not earn comp-off"
    assert "within 30 days" in claim(client, acme, old).json()["error"]["message"]
    assert claim(client, acme, date.today()).json()["error"]["code"] == "not_eligible"
    no_record = last_weekday(6, before=sat)
    assert "No recorded attendance" in claim(client, acme, no_record).json()["error"]["message"]
    # A day claimed as overtime cannot also earn comp-off.
    db.add(
        OvertimeRequest(
            tenant_id=acme.org.id,
            employee_id=me.id,
            work_date=sun,
            claimed_minutes=120,
            reason="Release",
            status="pending",
        )
    )
    db.flush()
    assert claim(client, acme, sun).json()["error"]["message"] == "Already claimed as overtime"
    eligible = client.get(f"{C}/eligible-days", headers=h(acme, R.EMPLOYEE)).json()
    assert eligible["items"] == []  # sat claimed, sun overtime, wed working, old out of window


def test_working_day_extra_when_allowed(client, db, acme):
    enable(client, acme, allow_working_day_extra=True)
    me = acme.employees["me"]
    wed = last_weekday(3)
    worked(db, acme, me, wed, 480 + 240, working=True)  # default schedule 480 minutes
    days = client.get(f"{C}/eligible-days", headers=h(acme, R.EMPLOYEE)).json()["items"]
    assert days and days[0]["day_type"] == "working" and days[0]["max_days"] == "0.5"


def test_approval_credit_usage_and_rbac(client, db, acme):
    enable(client, acme)
    me = acme.employees["me"]
    sat = last_weekday(6)
    worked(db, acme, me, sat, 480)
    req = claim(client, acme, sat).json()
    # Self-approval and outsiders are refused; rejection needs a reason.
    assert (
        client.post(f"{C}/requests/{req['id']}/decide", json={"approve": True}, headers=h(acme, R.EMPLOYEE)).status_code
        == 403
    )
    assert (
        client.post(f"{C}/requests/{req['id']}/decide", json={"approve": False}, headers=h(acme, R.MANAGER)).json()[
            "error"
        ]["code"]
        == "comment_required"
    )
    team = client.get(f"{C}/requests", params={"scope": "team"}, headers=h(acme, R.MANAGER)).json()
    assert team["total"] == 1
    assert client.get(f"{C}/requests", params={"scope": "team"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    r = client.post(
        f"{C}/requests/{req['id']}/decide", json={"approve": True, "comment": "Thanks"}, headers=h(acme, R.MANAGER)
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["expires_on"] == str(sat + timedelta(days=60))
    bal = client.get(f"{C}/balance", headers=h(acme, R.EMPLOYEE)).json()
    assert Decimal(bal["balance"]) == Decimal("1.0") and bal["credits"][0]["status"] == "approved"
    assert (
        client.post(f"{C}/requests/{req['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER)).status_code
        == 409
    )
    # Use it through an ordinary leave request on the comp-off type.
    type_id = bal["leave_type_id"]
    monday = date.today() + timedelta(days=(7 - date.today().weekday()) % 7 or 7)
    lr = client.post(
        f"{L}/requests",
        json={"leave_type_id": type_id, "start_date": str(monday), "end_date": str(monday)},
        headers=h(acme, R.EMPLOYEE),
    )
    assert lr.status_code == 201, lr.text
    ok = client.post(f"{L}/requests/{lr.json()['id']}/decision", json={"approve": True}, headers=h(acme, R.MANAGER))
    assert ok.status_code == 200, ok.text
    bal = client.get(f"{C}/balance", headers=h(acme, R.EMPLOYEE)).json()
    assert Decimal(bal["balance"]) == 0 and {u["kind"] for u in bal["usage"]} >= {"accrual", "consumption"}
    # A used credit cannot be revoked.
    rv = client.post(
        f"{C}/requests/{req['id']}/revoke", json={"reason": "Claimed in error"}, headers=h(acme, R.HR_ADMIN)
    )
    assert rv.status_code == 409 and rv.json()["error"]["code"] == "credit_used"
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == req["id"])))
    assert {"comp_off.requested", "comp_off.approved"} <= actions


def test_revoke_unused_credit(client, db, acme):
    enable(client, acme)
    me = acme.employees["me"]
    sat = last_weekday(6)
    worked(db, acme, me, sat, 480)
    req = claim(client, acme, sat).json()
    client.post(f"{C}/requests/{req['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER))
    assert (
        client.post(
            f"{C}/requests/{req['id']}/revoke", json={"reason": "Wrong day"}, headers=h(acme, R.MANAGER)
        ).status_code
        == 403
    )
    r = client.post(
        f"{C}/requests/{req['id']}/revoke", json={"reason": "Claimed in error"}, headers=h(acme, R.HR_ADMIN)
    )
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert Decimal(client.get(f"{C}/balance", headers=h(acme, R.EMPLOYEE)).json()["balance"]) == 0


def test_fifo_expiry_is_idempotent(client, db, acme):
    enable(client, acme)
    me = acme.employees["me"]
    sat, sun = last_weekday(6), last_weekday(7)
    worked(db, acme, me, sat, 480)
    worked(db, acme, me, sun, 480)
    ids = []
    for day in (sat, sun):
        req = claim(client, acme, day).json()
        client.post(f"{C}/requests/{req['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER))
        ids.append(req["id"])
    settings = comp_off_service.settings_for(db, acme.org.id)
    assert settings is not None and settings.leave_type_id is not None
    # One day was used (FIFO: it used the older credit).
    db.add(
        LeaveBalanceTransaction(
            tenant_id=acme.org.id,
            employee_id=me.id,
            leave_type_id=settings.leave_type_id,
            kind="consumption",
            days=Decimal("-1.0"),
            effective_date=date.today(),
        )
    )
    older = db.get(CompOffRequest, ids[0] if sat < sun else ids[1])
    assert older is not None and older.expires_on is not None
    after_older = older.expires_on + timedelta(days=1)
    db.flush()
    assert comp_off_service.expire_for_tenant(db, acme.org.id, after_older) == 0  # the used credit expires nothing
    db.refresh(older)
    assert older.expired_at is not None and older.expired_days == 0
    far = date.today() + timedelta(days=400)
    assert comp_off_service.expire_for_tenant(db, acme.org.id, far) == 1  # the newer one expires in full
    assert comp_off_service.expire_for_tenant(db, acme.org.id, far) == 0  # retries change nothing
    assert leave_service.balance(db, me.id, settings.leave_type_id) == 0
    expiries = db.scalar(
        select(func.count())
        .select_from(LeaveBalanceTransaction)
        .where(LeaveBalanceTransaction.employee_id == me.id, LeaveBalanceTransaction.kind == "expiry")
    )
    assert expiries == 1


def test_tenant_isolation_and_rls(client, db, acme, globex):
    enable(client, acme)
    me = acme.employees["me"]
    sat = last_weekday(6)
    worked(db, acme, me, sat, 480)
    req = claim(client, acme, sat).json()
    g = h(globex, R.COMPANY_ADMIN)
    assert client.post(f"{C}/requests/{req['id']}/decide", json={"approve": True}, headers=g).status_code == 404
    assert client.get(f"{C}/requests", params={"scope": "team"}, headers=g).json()["total"] == 0
    assert client.get(f"{C}/balance", params={"employee_id": str(me.id)}, headers=g).status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CompOffRequest)) == 0
