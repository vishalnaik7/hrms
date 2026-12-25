"""Phase 19 modules 1-2: roster planning and shift rotation. Rules, drafting, conflict detection
(rest, consecutive days, weekly hours, leave, availability, published elsewhere), maker-checker
approval scoped to the reporting line, publication into schedules, overrides with reasons,
revise/cancel, history and audit, availability, rotation patterns/groups, RBAC, plan gating,
tenant isolation and RLS."""

from datetime import date, timedelta

from sqlalchemy import func, select

from app.billing.features import SHIFTS
from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, LeaveRequest, Notification, RosterEntry, RosterEvent
from app.services.schedule_service import Resolver
from tests.conftest import auth_headers
from tests.test_entitlements import override

RO = "/api/v1/rosters"
SH = "/api/v1/shifts"


def h(fx, role):
    return auth_headers(fx.users[role])


def monday_ahead(weeks: int = 2) -> date:
    today = date.today()
    return today - timedelta(days=today.weekday()) + timedelta(weeks=weeks)


def shifts(client, fx):
    hr = h(fx, R.HR_ADMIN)
    out = {}
    for code, start, end in (("MOR", "07:00", "15:00"), ("DAY", "09:00", "17:00"), ("NGT", "22:00", "06:00")):
        r = client.post(
            SH, json={"name": f"{code} shift", "code": code, "start_time": start, "end_time": end}, headers=hr
        )
        assert r.status_code == 201, r.text
        out[code] = r.json()["id"]
    return out


def make_roster(client, fx, start, days=7, department=None, role=R.HR_ADMIN):
    body = {"name": f"Week of {start}", "period_start": str(start), "period_end": str(start + timedelta(days=days - 1))}
    if department:
        body["department_id"] = str(department)
    r = client.post(RO, json=body, headers=h(fx, role))
    assert r.status_code == 201, r.text
    return r.json()


def entry(emp, day, shift=None):
    return {
        "employee_id": str(emp.id),
        "work_date": str(day),
        "kind": "shift" if shift else "off",
        "shift_template_id": shift,
    }


def put_entries(client, fx, roster, items, remove=(), role=R.HR_ADMIN):
    return client.put(
        f"{RO}/{roster['id']}/entries", json={"items": items, "remove": list(remove)}, headers=h(fx, role)
    )


def five_day_week(emp, start, shift):
    return [entry(emp, start + timedelta(days=i), shift if i < 5 else None) for i in range(7)]


# --- Rules and drafting ----------------------------------------------------------------------------


def test_rules_defaults_save_and_permissions(client, db, acme):
    hr = h(acme, R.HR_ADMIN)
    r = client.get(f"{RO}/rules", headers=hr)
    assert r.status_code == 200
    assert r.json()["min_rest_hours"] == 11 and "not statutory" in r.json()["note"]
    body = {"min_rest_hours": 10, "max_weekly_hours": 45, "max_consecutive_days": 5}
    assert client.put(f"{RO}/rules", json=body, headers=hr).json()["max_weekly_hours"] == 45
    assert client.put(f"{RO}/rules", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.get(f"{RO}/rules", headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.put(f"{RO}/rules", json={**body, "min_rest_hours": 30}, headers=hr).status_code == 422
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "roster.rules_saved")) == 1


def test_create_roster_validation_and_rbac(client, acme):
    start = monday_ahead()
    hr = h(acme, R.HR_ADMIN)
    too_long = {"name": "Quarter", "period_start": str(start), "period_end": str(start + timedelta(days=70))}
    assert client.post(RO, json=too_long, headers=hr).json()["error"]["code"] == "period_too_long"
    backwards = {"name": "Back", "period_start": str(start), "period_end": str(start - timedelta(days=1))}
    assert client.post(RO, json=backwards, headers=hr).status_code == 422
    import uuid

    bad_dept = {
        "name": "Xmas",
        "period_start": str(start),
        "period_end": str(start),
        "department_id": str(uuid.uuid4()),
    }
    assert client.post(RO, json=bad_dept, headers=hr).json()["error"]["code"] == "unknown_department"
    ok = {"name": "Plan", "period_start": str(start), "period_end": str(start + timedelta(days=6))}
    assert client.post(RO, json=ok, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(RO, json=ok, headers=h(acme, R.MANAGER)).status_code == 403
    assert client.post(RO, json=ok, headers=hr).status_code == 201


def test_entries_validation(client, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    roster = make_roster(client, acme, start, department=acme.departments["ENG"].id)
    me, outsider = acme.employees["me"], acme.employees["outsider"]
    r = put_entries(client, acme, roster, [entry(outsider, start, s["DAY"])])
    assert r.status_code == 422 and "department" in str(r.json())
    r = put_entries(client, acme, roster, [entry(me, start + timedelta(days=30), s["DAY"])])
    assert r.status_code == 422
    r = put_entries(client, acme, roster, [{**entry(me, start, s["DAY"]), "kind": "shift", "shift_template_id": None}])
    assert r.status_code == 422
    r = put_entries(client, acme, roster, five_day_week(me, start, s["DAY"]))
    assert r.status_code == 200 and r.json()["changed"] == 7
    assert put_entries(client, acme, roster, five_day_week(me, start, s["DAY"]), role=R.MANAGER).status_code == 403
    detail = client.get(f"{RO}/{roster['id']}", headers=h(acme, R.HR_ADMIN)).json()
    row = next(x for x in detail["rows"] if x["employee_id"] == str(me.id))
    assert len(row["entries"]) == 7 and detail["can_submit"] is True


# --- Conflicts --------------------------------------------------------------------------------------


def test_conflicts_rest_consecutive_weekly_leave_and_availability(client, db, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    me, report = acme.employees["me"], acme.employees["report_a"]
    roster = make_roster(client, acme, start, days=14)
    # Night shift then a morning shift: 1 hour of rest.
    items = [entry(me, start, s["NGT"]), entry(me, start + timedelta(days=1), s["MOR"])]
    # Seven 8-hour days in a row for the report: consecutive (6) and weekly hours (48 -> 56).
    items += [entry(report, start + timedelta(days=i), s["DAY"]) for i in range(7)]
    assert put_entries(client, acme, roster, items).status_code == 200
    db.add(
        LeaveRequest(
            tenant_id=acme.org.id,
            employee_id=me.id,
            leave_type_id=_leave_type(db, acme),
            start_date=start,
            end_date=start,
            days=1,
            status="approved",
        )
    )
    db.flush()
    avail = client.post(
        f"{RO}/availability",
        json={
            "start_date": str(start + timedelta(days=1)),
            "end_date": str(start + timedelta(days=1)),
            "kind": "unavailable",
        },
        headers=h(acme, R.EMPLOYEE),
    )
    assert avail.status_code == 201, avail.text
    c = client.get(f"{RO}/{roster['id']}/conflicts", headers=h(acme, R.HR_ADMIN)).json()
    codes = {(i["employee_id"], i["code"], i["severity"]) for i in c["items"]}
    assert (str(me.id), "rest", "error") in codes
    assert (str(me.id), "on_leave", "error") in codes
    assert (str(me.id), "unavailable", "warning") in codes
    assert (str(report.id), "consecutive", "error") in codes
    assert (str(report.id), "weekly_hours", "error") in codes
    r = client.post(f"{RO}/{roster['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 409 and r.json()["error"]["code"] == "roster_conflicts"


def _leave_type(db, fx):
    from app.models import LeaveType

    t = LeaveType(tenant_id=fx.org.id, name="Casual", code="CL")
    db.add(t)
    db.flush()
    return t.id


# --- Approval and publication --------------------------------------------------------------------------


def test_maker_checker_scope_and_publication(client, db, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    me, report = acme.employees["me"], acme.employees["report_a"]
    roster = make_roster(client, acme, start)
    items = five_day_week(me, start, s["MOR"]) + five_day_week(report, start, s["DAY"])
    assert put_entries(client, acme, roster, items).status_code == 200
    assert client.post(f"{RO}/{roster['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN)).status_code == 200

    # The preparer cannot approve; an employee cannot even see it.
    r = client.post(f"{RO}/{roster['id']}/decide", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"
    assert client.get(f"{RO}/{roster['id']}", headers=h(acme, R.EMPLOYEE)).status_code in (403, 404)
    # Rejection needs a reason.
    r = client.post(f"{RO}/{roster['id']}/decide", json={"approve": False}, headers=h(acme, R.MANAGER))
    assert r.json()["error"]["code"] == "comment_required"
    # The manager's whole line is rostered: the manager may approve.
    r = client.post(f"{RO}/{roster['id']}/decide", json={"approve": True, "comment": "OK"}, headers=h(acme, R.MANAGER))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"

    # Published values drive the schedule: Monday is a MOR shift, Saturday is off.
    resolver = Resolver(db, acme.org.id)
    monday = resolver.for_day(me.id, start)
    assert monday.is_working_day and monday.shift and str(monday.shift.id) == s["MOR"]
    assert resolver.for_day(me.id, start + timedelta(days=5)).day_type == "weekly_off"
    mine = client.get(
        f"{RO}/me", params={"start": str(start), "end": str(start + timedelta(days=6))}, headers=h(acme, R.EMPLOYEE)
    )
    assert mine.status_code == 200 and mine.json()[0]["source"] == "roster"
    # The employee was told.
    me_user = acme.users[R.EMPLOYEE].id
    assert (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.recipient_user_id == me_user, Notification.type == "attendance.roster_published")
        )
        == 1
    )
    actions = [
        e.action
        for e in db.scalars(select(RosterEvent).where(RosterEvent.roster_id == roster["id"]).order_by(RosterEvent.id))
    ]
    assert actions[0] == "created" and "submitted" in actions and actions[-1] == "approved"


def test_manager_cannot_approve_outside_reporting_line(client, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    roster = make_roster(client, acme, start)
    items = five_day_week(acme.employees["me"], start, s["DAY"]) + five_day_week(
        acme.employees["outsider"], start, s["DAY"]
    )
    assert put_entries(client, acme, roster, items).status_code == 200
    assert client.post(f"{RO}/{roster['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN)).status_code == 200
    r = client.post(f"{RO}/{roster['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER))
    assert r.status_code == 403 and r.json()["error"]["code"] == "outside_reporting_line"
    # Company Admin holds rosters:manage + approve and did not prepare it.
    r = client.post(f"{RO}/{roster['id']}/decide", json={"approve": True}, headers=h(acme, R.COMPANY_ADMIN))
    assert r.status_code == 200 and r.json()["status"] == "approved"


def test_a_day_is_published_by_one_roster_only(client, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    me = acme.employees["me"]
    first = make_roster(client, acme, start)
    put_entries(client, acme, first, five_day_week(me, start, s["DAY"]))
    client.post(f"{RO}/{first['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN))
    assert (
        client.post(f"{RO}/{first['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER)).status_code == 200
    )
    second = make_roster(client, acme, start)
    put_entries(client, acme, second, [entry(me, start, s["MOR"])])
    r = client.post(f"{RO}/{second['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 409 and "published_elsewhere" in str(r.json())


def test_override_revise_cancel_history_and_audit(client, db, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    me = acme.employees["me"]
    roster = make_roster(client, acme, start)
    put_entries(client, acme, roster, five_day_week(me, start, s["DAY"]))
    client.post(f"{RO}/{roster['id']}/submit", json={}, headers=h(acme, R.HR_ADMIN))
    client.post(f"{RO}/{roster['id']}/decide", json={"approve": True}, headers=h(acme, R.MANAGER))
    wed = start + timedelta(days=2)
    body = {"employee_id": str(me.id), "work_date": str(wed), "kind": "shift", "shift_template_id": s["MOR"]}
    assert client.post(f"{RO}/{roster['id']}/override", json=body, headers=h(acme, R.HR_ADMIN)).status_code == 422
    assert (
        client.post(
            f"{RO}/{roster['id']}/override",
            json={**body, "reason": "Cover for a sick colleague"},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 403
    )
    r = client.post(
        f"{RO}/{roster['id']}/override",
        json={**body, "reason": "Cover for a sick colleague"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200, r.text
    assert str(Resolver(db, acme.org.id).for_day(me.id, wed).shift.id) == s["MOR"]  # type: ignore[union-attr]
    # Editing an approved roster needs a revision first.
    assert put_entries(client, acme, roster, [entry(me, start, s["MOR"])]).json()["error"]["code"] == "not_editable"
    assert (
        client.post(
            f"{RO}/{roster['id']}/revise", json={"reason": "Change Friday"}, headers=h(acme, R.HR_ADMIN)
        ).json()["status"]
        == "draft"
    )
    # Still published while being revised.
    assert Resolver(db, acme.org.id).for_day(me.id, start).shift is not None
    r = client.post(f"{RO}/{roster['id']}/cancel", json={"reason": "Plan withdrawn"}, headers=h(acme, R.HR_ADMIN))
    assert r.json()["status"] == "cancelled"
    assert (
        db.scalar(
            select(func.count())
            .select_from(RosterEntry)
            .where(RosterEntry.roster_id == roster["id"], RosterEntry.published_kind.is_not(None))
        )
        == 0
    )
    hist = client.get(f"{RO}/{roster['id']}/history", headers=h(acme, R.HR_ADMIN)).json()
    over = next(e for e in hist if e["action"] == "override")
    assert over["comment"] == "Cover for a sick colleague" and over["data"]["before"]["kind"] == "shift"
    logged = set(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == roster["id"])))
    assert {"roster.created", "roster.approved", "roster.override", "roster.revised", "roster.cancelled"} <= logged


# --- Availability ------------------------------------------------------------------------------------


def test_availability_self_service_and_visibility(client, acme):
    s = shifts(client, acme)
    start = monday_ahead()
    emp = h(acme, R.EMPLOYEE)
    r = client.post(
        f"{RO}/availability",
        json={
            "start_date": str(start),
            "end_date": str(start + timedelta(days=1)),
            "kind": "preferred_shift",
            "shift_template_id": s["MOR"],
        },
        headers=emp,
    )
    assert r.status_code == 201
    past = {"start_date": str(date.today() - timedelta(days=3)), "end_date": str(date.today()), "kind": "unavailable"}
    assert client.post(f"{RO}/availability", json=past, headers=emp).json()["error"]["code"] == "past_date"
    other = {
        "employee_id": str(acme.employees["outsider"].id),
        "start_date": str(start),
        "end_date": str(start),
        "kind": "unavailable",
    }
    assert client.post(f"{RO}/availability", json=other, headers=emp).status_code == 404
    me_id = str(acme.employees["me"].id)
    assert len(client.get(f"{RO}/availability", params={"employee_id": me_id}, headers=h(acme, R.MANAGER)).json()) == 1
    outsider = str(acme.employees["outsider"].id)
    assert (
        client.get(f"{RO}/availability", params={"employee_id": outsider}, headers=h(acme, R.MANAGER)).status_code
        == 404
    )
    w = client.post(f"{RO}/availability/{r.json()['id']}/withdraw", headers=emp)
    assert w.json()["status"] == "withdrawn"


# --- Rotation -----------------------------------------------------------------------------------------


def test_rotation_patterns_validate_rest_and_hours(client, acme):
    s = shifts(client, acme)
    hr = h(acme, R.HR_ADMIN)
    # Night then morning every other day: 1 h rest.
    bad = {"name": "Bad", "unit": "day", "steps": [s["NGT"], s["MOR"]]}
    r = client.post(f"{RO}/rotation/patterns", json=bad, headers=hr)
    assert r.status_code == 422 and r.json()["error"]["code"] == "pattern_breaks_rules"
    v = client.post(f"{RO}/rotation/patterns/validate", json=bad, headers=hr).json()
    assert v["valid"] is False and {"rest", "consecutive"} <= {i["code"] for i in v["issues"]}
    # Seven-day weeks break the 6-day and 48-hour limits.
    week7 = {"name": "Week7", "unit": "week", "steps": [s["DAY"]], "rest_days": []}
    assert client.post(f"{RO}/rotation/patterns", json=week7, headers=hr).status_code == 422
    good = {"name": "A/B weeks", "unit": "week", "steps": [s["MOR"], s["DAY"]], "rest_days": [6, 7]}
    r = client.post(f"{RO}/rotation/patterns", json=good, headers=hr)
    assert r.status_code == 201, r.text
    assert client.post(f"{RO}/rotation/patterns", json=good, headers=hr).json()["error"]["code"] == "duplicate"
    assert (
        client.post(
            f"{RO}/rotation/patterns", json={**good, "name": "Employee try"}, headers=h(acme, R.EMPLOYEE)
        ).status_code
        == 403
    )


def test_rotation_group_members_and_apply(client, db, acme):
    s = shifts(client, acme)
    hr = h(acme, R.HR_ADMIN)
    start = monday_ahead()
    pattern = client.post(
        f"{RO}/rotation/patterns",
        json={"name": "Two-week", "unit": "week", "steps": [s["MOR"], s["DAY"]], "rest_days": [6, 7]},
        headers=hr,
    ).json()
    group = client.post(
        f"{RO}/rotation/groups",
        json={"name": "Ops", "pattern_id": pattern["id"], "anchor_date": str(start)},
        headers=hr,
    ).json()
    me, report = acme.employees["me"], acme.employees["report_a"]
    r = client.put(
        f"{RO}/rotation/groups/{group['id']}/members",
        json={"members": [{"employee_id": str(me.id)}, {"employee_id": str(report.id), "step_offset": 1}]},
        headers=hr,
    )
    assert r.status_code == 200 and len(r.json()["members"]) == 2
    other = client.post(
        f"{RO}/rotation/groups",
        json={"name": "Other", "pattern_id": pattern["id"], "anchor_date": str(start)},
        headers=hr,
    ).json()
    r = client.put(
        f"{RO}/rotation/groups/{other['id']}/members", json={"members": [{"employee_id": str(me.id)}]}, headers=hr
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "in_other_group"

    roster = make_roster(client, acme, start, days=14)
    put_entries(client, acme, roster, [entry(me, start, s["NGT"])])  # a manual entry
    r = client.post(f"{RO}/{roster['id']}/apply-rotation", json={"group_id": group["id"]}, headers=hr)
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == 1 and r.json()["created"] == 27
    plan = {
        (e.employee_id, e.work_date): (e.kind, str(e.shift_template_id) if e.shift_template_id else None)
        for e in db.scalars(select(RosterEntry).where(RosterEntry.roster_id == roster["id"]))
    }
    assert plan[(me.id, start)] == ("shift", s["NGT"])  # manual entry kept
    assert plan[(me.id, start + timedelta(days=1))] == ("shift", s["MOR"])  # week 1: MOR
    assert plan[(me.id, start + timedelta(days=8))] == ("shift", s["DAY"])  # week 2: DAY
    assert plan[(report.id, start + timedelta(days=1))] == ("shift", s["DAY"])  # offset 1
    assert plan[(me.id, start + timedelta(days=5))] == ("off", None)  # Saturday rest
    r = client.post(
        f"{RO}/{roster['id']}/apply-rotation", json={"group_id": group["id"], "overwrite": True}, headers=hr
    )
    assert r.json()["updated"] == 1 and plan is not None


# --- Plan gating and isolation -------------------------------------------------------------------------


def test_plan_gating(client, db, acme):
    override(db, acme, feature=SHIFTS, enabled=False)
    assert client.get(RO, headers=h(acme, R.HR_ADMIN)).status_code == 403


def test_tenant_isolation_and_rls(client, db, acme, globex):
    s = shifts(client, acme)
    start = monday_ahead()
    roster = make_roster(client, acme, start)
    put_entries(client, acme, roster, five_day_week(acme.employees["me"], start, s["DAY"]))
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{RO}/{roster['id']}", headers=g).status_code == 404
    assert client.get(RO, headers=g).json()["total"] == 0
    assert client.post(f"{RO}/{roster['id']}/submit", json={}, headers=g).status_code == 404
    gr = make_roster(client, globex, start, role=R.COMPANY_ADMIN)
    r = put_entries(client, globex, gr, [entry(acme.employees["me"], start, None)], role=R.COMPANY_ADMIN)
    assert r.status_code == 422  # another company's employee
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(RosterEntry)) == 0
