"""Cross-module integration (Phase 11, increment 4): approved leave shows as project availability
(days only), a department change asks project leads to review assignments (no silent
reassignment), an exit adds one project hand-over task and tells the leads, and headcount planning
sees open requisitions. Every hook respects the module's plan gate and stays within the company."""

# ruff: noqa: F811
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import LeaveRequest, LeaveType, Notification, OffboardingTask
from tests.conftest import auth_headers
from tests.test_projects import add, project, task
from tests.test_recruitment import approved, grant


def h(fx, role):
    return auth_headers(fx.users[role])


def leave(db, fx, emp, start, end, status="approved"):
    lt = db.scalar(select(LeaveType).where(LeaveType.tenant_id == fx.org.id))
    if lt is None:
        lt = LeaveType(tenant_id=fx.org.id, name="Casual", code="CL")
        db.add(lt)
        db.flush()
    db.add(
        LeaveRequest(
            tenant_id=fx.org.id,
            employee_id=emp.id,
            leave_type_id=lt.id,
            start_date=start,
            end_date=end,
            days=Decimal((end - start).days + 1),
            status=status,
            reason="Family wedding",
        )
    )
    db.commit()


def test_approved_leave_shows_as_availability_without_details(client, db, acme):
    grant(db, acme, "projects.project_management")
    p = project(client, acme)
    add(client, acme, p["id"], R.EMPLOYEE)
    me = acme.users[R.EMPLOYEE]
    task(client, acme, p["id"], assignee_id=str(me.id))
    today = date.today()
    leave(db, acme, acme.employees["me"], today + timedelta(days=12), today + timedelta(days=20))  # 2 days in window
    leave(db, acme, acme.employees["me"], today + timedelta(days=1), today + timedelta(days=1), status="pending")
    rows = client.get(f"/api/v1/projects/{p['id']}/workload", headers=h(acme, R.MANAGER)).json()
    mine = next(r for r in rows if r["user_id"] == str(me.id))
    assert mine["away_days_next_14"] == 2  # pending leave and days outside the window are not counted
    assert "Family" not in str(rows) and "Casual" not in str(rows)


def test_department_change_notifies_project_leads_only(client, db, acme):
    grant(db, acme, "projects.project_management")
    p = project(client, acme)  # manager is the owner
    add(client, acme, p["id"], R.EMPLOYEE)
    emp = acme.employees["me"]
    r = client.patch(
        f"/api/v1/employees/{emp.id}",
        json={"department_id": str(acme.departments["FIN"].id), "version": emp.version},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200, r.text
    sent = db.scalars(select(Notification).where(Notification.type == "project.member_moved")).all()
    assert [n.recipient_user_id for n in sent] == [acme.users[R.MANAGER].id]
    assert "Esha" not in sent[0].title  # no personal details in the title
    # Nothing was reassigned automatically.
    members = client.get(f"/api/v1/projects/{p['id']}", headers=h(acme, R.MANAGER)).json()["members"]
    assert any(m["user_id"] == str(acme.users[R.EMPLOYEE].id) for m in members)


def test_department_change_without_projects_add_on_does_nothing(client, db, acme):
    emp = acme.employees["me"]
    r = client.patch(
        f"/api/v1/employees/{emp.id}",
        json={"department_id": str(acme.departments["FIN"].id), "version": emp.version},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200
    assert (
        db.scalar(select(func.count()).select_from(Notification).where(Notification.type == "project.member_moved"))
        == 0
    )


def test_exit_adds_one_handover_task_and_tells_leads(client, db, acme):
    grant(db, acme, "projects.project_management")
    p = project(client, acme)
    add(client, acme, p["id"], R.EMPLOYEE)
    for _ in range(2):
        task(client, acme, p["id"], assignee_id=str(acme.users[R.EMPLOYEE].id))
    r = client.post(
        "/api/v1/offboarding",
        json={"employee_id": str(acme.employees["me"].id), "exit_date": "2026-12-31", "reason_category": "resignation"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    handover = db.scalars(select(OffboardingTask).where(OffboardingTask.source_key.like("projects:%"))).all()
    assert len(handover) == 1 and handover[0].title == "Hand over 2 open project task(s)"
    assert "WEB" in handover[0].description and not handover[0].employee_visible
    assert db.scalar(
        select(Notification).where(
            Notification.type == "project.member_leaving", Notification.recipient_user_id == acme.users[R.MANAGER].id
        )
    )


def test_headcount_summary_shows_open_hiring(client, db, acme):
    hr = h(acme, R.HR_ADMIN)
    s = client.get("/api/v1/headcount/summary", headers=hr).json()
    assert s["recruitment_pipeline"] == [] and s["recruitment_pipeline_unavailable"] == "not_in_plan"
    grant(db, acme)
    approved(client, acme, department_id=str(acme.departments["ENG"].id))
    s = client.get("/api/v1/headcount/summary", headers=hr).json()
    assert s["recruitment_pipeline_unavailable"] is None
    assert s["recruitment_pipeline"] == [
        {
            "department_id": str(acme.departments["ENG"].id),
            "department": "Engineering",
            "open_requisitions": 1,
            "open_vacancies": 2,
            "accepted_offers_not_handed_over": 0,
        }
    ]
