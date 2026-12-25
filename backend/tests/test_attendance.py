"""Attendance: punches, daily status rules, overnight shifts, time zones, corrections,
schedules (shifts, calendars, holidays), finalisation, dashboard, isolation and entitlements."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import AttendancePunch, AuditLog, DailyAttendance, Team, TeamMembership
from app.services import attendance_service, schedule_service
from app.services.schedule_service import Resolver
from tests.conftest import auth_headers
from tests.test_entitlements import override

IST = ZoneInfo("Asia/Kolkata")
A = "/api/v1/attendance"
TUE = date(2026, 3, 10)


@pytest.fixture
def clock(monkeypatch):
    """Fix the attendance clock: clock(aware_datetime)."""
    state = {"now": datetime(2026, 3, 10, 9, 5, tzinfo=IST)}
    monkeypatch.setattr(schedule_service, "now_utc", lambda: state["now"].astimezone(UTC))

    def set_now(value: datetime) -> None:
        state["now"] = value

    return set_now


def ist(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), IST)


def test_clock_in_and_out_calculates_the_day(client, acme, clock):
    h = auth_headers(acme.users[R.EMPLOYEE])
    clock(ist(TUE, 9, 5))
    r = client.post(f"{A}/clock-in", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["clocked_in"] is True and body["work_date"] == "2026-03-10"
    assert body["summary"]["status"] == "present" and body["summary"]["is_open"] is True

    clock(ist(TUE, 18, 0))
    body = client.post(f"{A}/clock-out", headers=h).json()
    s = body["summary"]
    assert body["clocked_in"] is False
    # One 535-minute session: the policy's 60-minute automatic break is deducted.
    assert s["worked_minutes"] == 475 and s["break_minutes"] == 60
    assert s["status"] == "present" and s["late_minutes"] == 0
    assert s["overtime_eligible_minutes"] == 0


def test_duplicate_clock_in_and_clock_out_without_clock_in_are_refused(client, acme, clock):
    h = auth_headers(acme.users[R.EMPLOYEE])
    clock(ist(TUE, 9, 0))
    r = client.post(f"{A}/clock-out", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_clocked_in"
    assert client.post(f"{A}/clock-in", headers=h).status_code == 200
    clock(ist(TUE, 9, 1))
    r = client.post(f"{A}/clock-in", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_clocked_in"


def test_late_arrival_after_grace(client, acme, clock):
    h = auth_headers(acme.users[R.EMPLOYEE])
    clock(ist(TUE, 9, 25))
    client.post(f"{A}/clock-in", headers=h)
    clock(ist(TUE, 18, 30))
    s = client.post(f"{A}/clock-out", headers=h).json()["summary"]
    assert s["status"] == "late" and s["late_minutes"] == 25


def test_overnight_shift_belongs_to_the_start_day(client, acme, clock):
    admin = auth_headers(acme.users[R.HR_ADMIN])
    shift = client.post(
        "/api/v1/shifts",
        json={"name": "Night", "code": "N", "start_time": "22:00", "end_time": "06:00", "break_minutes": 30},
        headers=admin,
    )
    assert shift.status_code == 201 and shift.json()["overnight"] is True
    me = acme.employees["me"]
    r = client.post(
        "/api/v1/shifts/assignments",
        json={"shift_template_id": shift.json()["id"], "employee_id": str(me.id), "effective_from": "2026-03-01"},
        headers=admin,
    )
    assert r.status_code == 201
    h = auth_headers(acme.users[R.EMPLOYEE])
    # A late arrival after midnight still belongs to Tuesday's shift.
    clock(ist(TUE + timedelta(days=1), 0, 30))
    assert client.post(f"{A}/clock-in", headers=h).json()["work_date"] == "2026-03-10"
    clock(ist(TUE + timedelta(days=1), 6, 15))
    body = client.post(f"{A}/clock-out", headers=h).json()
    assert body["work_date"] == "2026-03-10"
    s = body["summary"]
    assert s["worked_minutes"] == 345 and s["late_minutes"] == 150
    assert s["scheduled_minutes"] == 450  # 8 h minus a 30-minute break


def test_work_date_follows_company_time_zone(client, db, acme, clock):
    acme.org.timezone = "America/New_York"
    db.flush()
    h = auth_headers(acme.users[R.EMPLOYEE])
    # 03:00 UTC on 10 March is 23:00 on 9 March in New York.
    clock(datetime(2026, 3, 10, 3, 0, tzinfo=UTC))
    assert client.post(f"{A}/clock-in", headers=h).json()["work_date"] == "2026-03-09"


def test_cannot_clock_in_without_employee_record(client, db, acme, clock):
    acme.users[R.FINANCE].membership.employee_id = None
    db.flush()
    r = client.post(f"{A}/clock-in", headers=auth_headers(acme.users[R.FINANCE]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "no_employee_record"


class TestStatusRules:
    """The pure calculation used for every day."""

    def schedule(self, db, acme, day=TUE):
        return Resolver(db, acme.org.id).for_day(acme.employees["me"].id, day)

    def punch(self, kind, at):
        return AttendancePunch(kind=kind, occurred_at=at, work_date=at.date(), id=0)

    def calc(self, db, acme, punches, *, day=TUE, leave=None, pending=False, day_over=True):
        return attendance_service.calculate(
            schedule=self.schedule(db, acme, day),
            punches=punches,
            leave=leave,
            pending_correction=pending,
            day_over=day_over,
        )

    def test_half_day_and_absent_thresholds(self, db, acme):
        half = self.calc(db, acme, [self.punch("in", ist(TUE, 9)), self.punch("out", ist(TUE, 14))])
        assert half["status"] == "half_day" and half["worked_minutes"] == 300
        short = self.calc(db, acme, [self.punch("in", ist(TUE, 9)), self.punch("out", ist(TUE, 11))])
        assert short["status"] == "absent"
        assert self.calc(db, acme, [])["status"] == "absent"

    def test_missing_punch_only_after_the_day_ends(self, db, acme):
        open_day = [self.punch("in", ist(TUE, 9))]
        assert self.calc(db, acme, open_day, day_over=True)["status"] == "missing_punch"
        assert self.calc(db, acme, open_day, day_over=False)["status"] == "present"

    def test_multiple_sessions_and_breaks(self, db, acme):
        r = self.calc(
            db,
            acme,
            [
                self.punch("in", ist(TUE, 9)),
                self.punch("out", ist(TUE, 13)),
                self.punch("in", ist(TUE, 14)),
                self.punch("out", ist(TUE, 18, 30)),
            ],
        )
        assert r["worked_minutes"] == 510 and r["break_minutes"] == 60 and r["status"] == "present"

    def test_weekly_off_and_work_on_day_off(self, db, acme):
        sunday = date(2026, 3, 15)
        assert self.calc(db, acme, [], day=sunday)["status"] == "weekly_off"
        worked = self.calc(
            db, acme, [self.punch("in", ist(sunday, 10)), self.punch("out", ist(sunday, 13))], day=sunday
        )
        assert worked["status"] == "present" and worked["overtime_eligible_minutes"] == 180

    def test_pending_correction_wins(self, db, acme):
        assert self.calc(db, acme, [], pending=True)["status"] == "pending_correction"

    def test_overtime_threshold_and_cap(self, db, acme):
        # 560 minutes minus the 60-minute break minus 480 scheduled = 20 < 30-minute threshold.
        small = self.calc(db, acme, [self.punch("in", ist(TUE, 9)), self.punch("out", ist(TUE, 18, 20))])
        assert small["overtime_eligible_minutes"] == 0
        over = self.calc(db, acme, [self.punch("in", ist(TUE, 9)), self.punch("out", ist(TUE, 19))])
        assert over["overtime_eligible_minutes"] == 60
        long = self.calc(db, acme, [self.punch("in", ist(TUE, 6)), self.punch("out", ist(TUE, 23))])
        assert long["overtime_eligible_minutes"] == 240  # capped


class TestCalendars:
    def test_holiday_and_calendar_work_week(self, client, db, acme):
        admin = auth_headers(acme.users[R.HR_ADMIN])
        cal = client.post("/api/v1/calendars", json={"name": "India", "work_week": [1, 2, 3, 4, 5, 6]}, headers=admin)
        assert cal.status_code == 201 and cal.json()["is_default"] is True  # the first calendar becomes default
        cid = cal.json()["id"]
        holiday = {"holiday_date": "2026-03-10", "name": "Holi"}
        assert client.post(f"/api/v1/calendars/{cid}/holidays", json=holiday, headers=admin).status_code == 201
        dup = client.post(f"/api/v1/calendars/{cid}/holidays", json=holiday, headers=admin)
        assert dup.status_code == 409
        r = Resolver(db, acme.org.id)
        me = acme.employees["me"].id
        assert r.for_day(me, TUE).day_type == "holiday"
        assert r.for_day(me, date(2026, 3, 14)).is_working_day is True  # Saturday in this calendar

        h = auth_headers(acme.users[R.EMPLOYEE])
        days = client.get(f"{A}/schedule", params={"start": "2026-03-09", "end": "2026-03-15"}, headers=h).json()
        assert [d["day_type"] for d in days] == [
            "working",
            "holiday",
            "working",
            "working",
            "working",
            "working",
            "weekly_off",
        ]

    def test_overlapping_shift_assignments_are_refused(self, client, acme):
        admin = auth_headers(acme.users[R.HR_ADMIN])
        sid = client.post(
            "/api/v1/shifts",
            json={"name": "Day", "code": "D", "start_time": "09:00", "end_time": "17:00"},
            headers=admin,
        ).json()["id"]
        me = str(acme.employees["me"].id)
        body = {
            "shift_template_id": sid,
            "employee_id": me,
            "effective_from": "2026-03-01",
            "effective_to": "2026-03-31",
        }
        assert client.post("/api/v1/shifts/assignments", json=body, headers=admin).status_code == 201
        clash = {**body, "effective_from": "2026-03-15", "effective_to": None}
        r = client.post("/api/v1/shifts/assignments", json=clash, headers=admin)
        assert r.status_code == 409 and r.json()["error"]["code"] == "assignment_overlap"
        later = {**body, "effective_from": "2026-04-01", "effective_to": None}
        assert client.post("/api/v1/shifts/assignments", json=later, headers=admin).status_code == 201

    def test_team_shift_applies(self, client, db, acme):
        team = Team(tenant_id=acme.org.id, name="Support")
        db.add(team)
        db.flush()
        db.add(TeamMembership(tenant_id=acme.org.id, team_id=team.id, employee_id=acme.employees["me"].id))
        db.flush()
        admin = auth_headers(acme.users[R.HR_ADMIN])
        sid = client.post(
            "/api/v1/shifts",
            json={"name": "Early", "code": "E", "start_time": "07:00", "end_time": "15:00"},
            headers=admin,
        ).json()["id"]
        r = client.post(
            "/api/v1/shifts/assignments",
            json={"shift_template_id": sid, "team_id": str(team.id), "effective_from": "2026-01-01"},
            headers=admin,
        )
        assert r.status_code == 201
        sched = Resolver(db, acme.org.id).for_day(acme.employees["me"].id, TUE)
        assert sched.shift is not None and sched.shift.name == "Early"

    def test_employees_cannot_manage_shifts(self, client, acme):
        r = client.post(
            "/api/v1/shifts",
            json={"name": "X", "code": "X", "start_time": "09:00", "end_time": "17:00"},
            headers=auth_headers(acme.users[R.EMPLOYEE]),
        )
        assert r.status_code == 403


class TestCorrections:
    def request(self, client, user, **kw):
        body = {
            "work_date": "2026-03-10",
            "requested_in": ist(TUE, 9).isoformat(),
            "requested_out": ist(TUE, 18).isoformat(),
            "reason": "Forgot to clock out",
            **kw,
        }
        return client.post(f"{A}/corrections", json=body, headers=auth_headers(user))

    def test_full_correction_flow_preserves_original_punches(self, client, db, acme, clock):
        emp_user = acme.users[R.EMPLOYEE]
        clock(ist(TUE, 9, 30))
        client.post(f"{A}/clock-in", headers=auth_headers(emp_user))
        clock(ist(TUE + timedelta(days=1), 10))
        r = self.request(client, emp_user)
        assert r.status_code == 201, r.text
        c = r.json()
        assert c["original"]["punches"][0]["kind"] == "in"
        me = acme.employees["me"].id
        summary = db.scalar(
            select(DailyAttendance).where(DailyAttendance.employee_id == me, DailyAttendance.work_date == TUE)
        )
        assert summary.status == "pending_correction"
        dup = self.request(client, emp_user)
        assert dup.status_code == 409 and dup.json()["error"]["code"] == "correction_pending"

        # The employee cannot review their own request; their manager can.
        own = client.post(f"{A}/corrections/{c['id']}/review", json={"approve": True}, headers=auth_headers(emp_user))
        assert own.status_code == 403
        ok = client.post(
            f"{A}/corrections/{c['id']}/review",
            json={"approve": True, "comment": "OK"},
            headers=auth_headers(acme.users[R.MANAGER]),
        )
        assert ok.status_code == 200 and ok.json()["status"] == "approved"
        again = client.post(
            f"{A}/corrections/{c['id']}/review", json={"approve": True}, headers=auth_headers(acme.users[R.HR_ADMIN])
        )
        assert again.status_code == 409

        punches = db.scalars(
            select(AttendancePunch).where(AttendancePunch.employee_id == me).order_by(AttendancePunch.id)
        ).all()
        assert len(punches) == 3
        assert punches[0].voided_at is not None and punches[0].voided_by_correction_id is not None
        assert {p.source for p in punches[1:]} == {"correction"}
        db.refresh(summary)
        assert summary.status == "present" and summary.worked_minutes == 480 and summary.has_correction

        history = client.get(f"{A}/corrections/{c['id']}/history", headers=auth_headers(emp_user)).json()
        assert [x["action"] for x in history] == ["submitted", "approved"]

    def test_manager_cannot_review_outside_reporting_line(self, client, acme, factory, clock):
        outsider_user = factory.user(acme, R.EMPLOYEE, acme.employees["outsider"])
        clock(ist(TUE + timedelta(days=1), 10))
        c = self.request(client, outsider_user).json()
        r = client.post(
            f"{A}/corrections/{c['id']}/review", json={"approve": True}, headers=auth_headers(acme.users[R.MANAGER])
        )
        assert r.status_code == 404
        listed = client.get(f"{A}/corrections", headers=auth_headers(acme.users[R.MANAGER])).json()
        assert c["id"] not in {x["id"] for x in listed["items"]}

    def test_future_days_and_times_are_refused(self, client, acme, clock):
        clock(ist(TUE, 12))
        r = self.request(
            client,
            acme.users[R.EMPLOYEE],
            work_date="2026-03-11",
            requested_in=ist(TUE + timedelta(days=1), 9).isoformat(),
            requested_out=None,
        )
        assert r.status_code == 422
        r = self.request(client, acme.users[R.EMPLOYEE], requested_out=ist(TUE, 18).isoformat())
        assert r.status_code == 422  # 18:00 is after "now" (12:00)


def test_finalize_day_marks_absent_and_weekly_off(db, acme, clock):
    clock(ist(date(2026, 3, 16), 8))  # Monday: finalise last week
    assert attendance_service.finalize_day(db, acme.org.id, TUE) >= 6
    assert attendance_service.finalize_day(db, acme.org.id, date(2026, 3, 15)) >= 6
    me = acme.employees["me"].id
    rows = {r.work_date: r.status for r in db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == me))}
    assert rows[TUE] == "absent" and rows[date(2026, 3, 15)] == "weekly_off"
    attendance_service.finalize_day(db, acme.org.id, TUE)  # idempotent
    count = db.scalar(select(func.count()).where(DailyAttendance.employee_id == me, DailyAttendance.work_date == TUE))
    assert count == 1


def test_dashboard_and_visibility(client, acme, globex, clock):
    clock(ist(TUE, 9, 5))
    client.post(f"{A}/clock-in", headers=auth_headers(acme.users[R.EMPLOYEE]))
    d = client.get(f"{A}/dashboard", headers=auth_headers(acme.users[R.HR_ADMIN])).json()
    assert d["present"] == 1 and d["clocked_in_now"] == 1 and d["headcount"] >= 10
    team = client.get(f"{A}/dashboard", headers=auth_headers(acme.users[R.MANAGER])).json()
    assert team["headcount"] == 4  # the manager, report_a, report_a1 and employee
    assert client.get(f"{A}/dashboard", headers=auth_headers(acme.users[R.EMPLOYEE])).status_code == 403

    params = {"start": "2026-03-01", "end": "2026-03-31"}
    own = client.get(f"{A}/records", params=params, headers=auth_headers(acme.users[R.EMPLOYEE])).json()
    assert own["total"] == 1
    other = client.get(f"{A}/records", params=params, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert other["total"] == 0
    me = acme.employees["me"].id
    r = client.get(f"{A}/records/{me}/2026-03-10", headers=auth_headers(globex.users[R.COMPANY_ADMIN]))
    assert r.status_code == 404


def test_csv_export_is_audited_and_formula_safe(client, db, acme, clock):
    acme.employees["me"].display_name = "=HYPERLINK(1)"
    db.flush()
    clock(ist(TUE, 9))
    client.post(f"{A}/clock-in", headers=auth_headers(acme.users[R.EMPLOYEE]))
    r = client.get(
        f"{A}/export.csv",
        params={"start": "2026-03-01", "end": "2026-03-31"},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    assert r.status_code == 200 and "'=HYPERLINK(1)" in r.text
    assert db.scalar(
        select(AuditLog.id).where(AuditLog.action == "attendance.exported", AuditLog.tenant_id == acme.org.id)
    )


def test_policy_versions_are_history(client, acme, clock):
    admin = auth_headers(acme.users[R.HR_ADMIN])
    clock(ist(TUE, 9))
    r = client.post(f"{A}/policies", json={"effective_from": "2026-01-01", "grace_minutes": 5}, headers=admin)
    assert r.status_code == 201
    r = client.post(f"{A}/policies", json={"effective_from": "2026-01-01", "grace_minutes": 15}, headers=admin)
    assert r.status_code == 409 and r.json()["error"]["code"] == "policy_in_effect"
    future = {"effective_from": "2026-04-01", "grace_minutes": 15}
    assert client.post(f"{A}/policies", json=future, headers=admin).status_code == 201
    assert client.get(f"{A}/policies/current", headers=admin).json()["grace_minutes"] == 5
    # A version that has not taken effect yet can still be replaced.
    assert client.post(f"{A}/policies", json={**future, "grace_minutes": 20}, headers=admin).status_code == 201
    assert len(client.get(f"{A}/policies", headers=admin).json()) == 2


def test_feature_not_included_blocks_attendance(client, db, acme):
    override(db, acme, feature="attendance.time_tracking", enabled=False)
    r = client.get(f"{A}/today", headers=auth_headers(acme.users[R.EMPLOYEE]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
