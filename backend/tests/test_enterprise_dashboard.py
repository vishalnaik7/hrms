"""Unified enterprise dashboard (Phase 11, increment 2): scope by permission (company vs reporting
line), per-section plan + permission gating, filters validated against the caller's company,
figures from real records, drill-down links, CSV export permission/formula safety/audit, no
cross-tenant leakage."""

# ruff: noqa: F811
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, LeaveRequest, LeaveType
from tests.conftest import auth_headers
from tests.test_recruitment import approved, grant

URL = "/api/v1/enterprise-dashboard"


def h(fx, role):
    return auth_headers(fx.users[role])


def sections(body):
    return {s["key"]: s for s in body["sections"]}


def metric(section, key):
    return next(m for m in section["metrics"] if m["key"] == key)


def test_employee_without_dashboard_permission_is_refused(client, acme):
    assert client.get(URL, headers=h(acme, R.EMPLOYEE)).status_code == 403


def test_company_scope_counts_real_records_and_filters(client, acme, factory):
    body = client.get(URL, headers=h(acme, R.HR_ADMIN)).json()
    assert body["scope"] == "company"
    s = sections(body)
    assert metric(s["workforce"], "headcount")["value"] == 10
    assert metric(s["workforce"], "joiners")["value"] == 0
    # A joiner inside the period is counted; department filter narrows the population.
    factory.employee(acme, date_of_joining=date.today() - timedelta(days=2))
    eng = acme.departments["ENG"].id
    body = client.get(URL, params={"department_id": str(eng)}, headers=h(acme, R.HR_ADMIN)).json()
    w = sections(body)["workforce"]
    assert metric(w, "headcount")["value"] == 10  # 11 employees, the outsider is in Finance
    assert metric(w, "joiners")["value"] == 1
    assert metric(w, "headcount")["link"] == f"/employees?department_id={eng}"
    # Phase 14: performance exists; with no cycle launched the section says so instead of inventing data.
    perf = sections(body)["performance"]
    assert perf["available"] and perf["metrics"] == [] and perf["note"] == "No review cycle has been launched yet."


def test_team_scope_sees_only_the_reporting_line_and_people_sections(client, acme):
    body = client.get(URL, headers=h(acme, R.MANAGER)).json()
    assert body["scope"] == "team"
    s = sections(body)
    assert metric(s["workforce"], "headcount")["value"] == 3  # report_a, report_a1, me
    assert not {"payroll", "recruitment", "projects", "workflows", "ai"} & s.keys()


def test_sections_follow_plan_and_permissions(client, db, acme):
    s = sections(client.get(URL, headers=h(acme, R.HR_ADMIN)).json())
    assert s["recruitment"]["reason"] == "not_in_plan"  # add-on not bought
    assert s["payroll"]["reason"] == "no_permission"  # HR admin has no payroll:read
    assert sections(client.get(URL, headers=h(acme, R.PAYROLL_ADMIN)).json())["payroll"]["available"]

    grant(db, acme)
    from app.core.redis import memory_store  # noqa: PLC0415 - clear the per-permission cache

    memory_store.clear()
    approved(client, acme)  # one approved requisition with two vacancies
    rec = sections(client.get(URL, headers=h(acme, R.HR_ADMIN)).json())["recruitment"]
    assert rec["available"]
    assert metric(rec, "open_requisitions")["value"] == 1
    assert metric(rec, "open_vacancies")["value"] == 2


def test_pending_approvals_and_aging(client, db, acme):
    lt = db.scalar(select(LeaveType).where(LeaveType.tenant_id == acme.org.id))
    if lt is None:
        lt = LeaveType(tenant_id=acme.org.id, name="Casual", code="CL")
        db.add(lt)
        db.flush()
    start = date.today() + timedelta(days=5)
    for emp in (acme.employees["me"], acme.employees["outsider"]):
        db.add(
            LeaveRequest(
                tenant_id=acme.org.id,
                employee_id=emp.id,
                leave_type_id=lt.id,
                start_date=start,
                end_date=start,
                days=Decimal("1"),
                status="pending",
            )
        )
    db.commit()
    hr = sections(client.get(URL, headers=h(acme, R.HR_ADMIN)).json())
    assert metric(hr["approvals"], "leave")["value"] == 2
    assert metric(hr["approvals"], "leave")["secondary"] == 0
    assert metric(hr["attendance_leave"], "leave_pending")["value"] == 2
    team = sections(client.get(URL, headers=h(acme, R.MANAGER)).json())
    assert metric(team["approvals"], "leave")["value"] == 1  # only the manager's report


def test_filters_must_belong_to_the_company(client, acme, globex):
    foreign = globex.departments["ENG"].id
    r = client.get(URL, params={"department_id": str(foreign)}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 422
    r = client.get(URL, params={"start": "2026-01-10", "end": "2026-01-01"}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 422


def test_export_needs_permission_is_formula_safe_and_audited(client, db, acme, factory):
    assert client.get(f"{URL}/export", headers=h(acme, R.MANAGER)).status_code == 403
    db.execute(
        acme.departments["ENG"]
        .__table__.update()
        .where(acme.departments["ENG"].__table__.c.id == acme.departments["ENG"].id)
        .values(name="=HYPERLINK(1)")
    )
    db.commit()
    from app.core.redis import memory_store  # noqa: PLC0415

    memory_store.clear()
    r = client.get(f"{URL}/export", headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "'=HYPERLINK(1)" in r.text and "\n=HYPERLINK" not in r.text
    assert db.scalar(
        select(AuditLog).where(AuditLog.action == "enterprise_dashboard.exported", AuditLog.tenant_id == acme.org.id)
    )


def test_other_company_figures_never_appear(client, acme, globex, factory):
    for _ in range(3):
        factory.employee(globex)
    body = client.get(URL, headers=h(acme, R.HR_ADMIN)).json()
    assert metric(sections(body)["workforce"], "headcount")["value"] == 10
    assert client.get(URL, headers=auth_headers(acme.users[R.HR_ADMIN], globex.host)).status_code in (401, 403)


def test_projects_workflow_and_ai_sections_use_live_records(client, db, acme):
    from tests.test_projects import project, task  # noqa: PLC0415

    grant(db, acme, "projects.project_management")
    p = project(client, acme)
    task(client, acme, p["id"], due_date=(date.today() - timedelta(days=1)).isoformat())
    s = sections(client.get(URL, headers=h(acme, R.HR_ADMIN)).json())
    pr = s["projects"]
    assert metric(pr, "active_projects")["value"] == 1
    assert metric(pr, "open_tasks")["value"] == 1
    assert metric(pr, "overdue_tasks")["value"] == 1
    assert s["workflows"]["available"] and metric(s["workflows"], "runs")["value"] == 0
    assert s["ai"]["available"] and metric(s["ai"], "requests")["value"] == 0
    assert metric(s["ai"], "failure_rate")["value"] is None  # no requests: no rate is invented
