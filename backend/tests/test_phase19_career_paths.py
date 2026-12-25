"""Phase 19 batch 2, module 5: career paths. HR (performance:manage) defines steps between
designations; an employee sees the next steps from their own designation with a checklist against
their own records (time in role, latest completed final rating, skill levels), where missing data
is "unknown", never estimated, and the result is guidance only (the designation never changes);
interest notifies the manager, who (or HR) can respond; visibility and isolation."""

from sqlalchemy import func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import (
    AuditLog,
    CareerInterest,
    CareerPath,
    Designation,
    Employee,
    EmployeeSkill,
    Notification,
    PerformanceReview,
    SkillRequirement,
)
from tests.conftest import auth_headers
from tests.test_performance import launched

C = "/api/v1/career-paths"


def h(fx, role):
    return auth_headers(fx.users[role])


def senior(db, fx, title="Senior Engineer"):
    d = Designation(tenant_id=fx.org.id, title=title, level=2)
    db.add(d)
    db.commit()
    return d


def path_with_step(client, db, fx, **step):
    target = senior(db, fx)
    p = client.post(C, json={"name": "Engineering ladder"}, headers=h(fx, R.HR_ADMIN))
    assert p.status_code == 201, p.text
    body = {
        "from_designation_id": str(fx.designation.id),
        "to_designation_id": str(target.id),
        "min_months_in_role": 12,
        "min_rating": 4,
        "expectations": "Owns a service end to end",
        **step,
    }
    r = client.post(f"{C}/{p.json()['id']}/steps", json=body, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    return r.json(), target


def test_paths_are_managed_by_hr_only(client, db, acme, globex):
    for who in (R.EMPLOYEE, R.MANAGER):
        assert client.get(C, headers=h(acme, who)).status_code == 403
        assert client.post(C, json={"name": "Ladder"}, headers=h(acme, who)).status_code == 403
    path, target = path_with_step(client, db, acme)
    step = path["steps"][0]
    assert step["from_designation"] == acme.designation.title and step["to_designation"] == "Senior Engineer"
    pid = path["id"]
    same = client.post(
        f"{C}/{pid}/steps",
        json={"from_designation_id": str(target.id), "to_designation_id": str(target.id)},
        headers=h(acme, R.HR_ADMIN),
    )
    assert same.status_code == 422 and same.json()["error"]["code"] == "same_designation"
    dup = client.post(
        f"{C}/{pid}/steps",
        json={"from_designation_id": str(acme.designation.id), "to_designation_id": str(target.id)},
        headers=h(acme, R.HR_ADMIN),
    )
    assert dup.json()["error"]["code"] == "duplicate_step"
    foreign = senior(db, globex)
    assert (
        client.post(
            f"{C}/{pid}/steps",
            json={"from_designation_id": str(acme.designation.id), "to_designation_id": str(foreign.id)},
            headers=h(acme, R.HR_ADMIN),
        ).status_code
        == 404
    )
    assert client.post(C, json={"name": "Engineering ladder"}, headers=h(acme, R.HR_ADMIN)).json()["error"]["code"] == (
        "duplicate_name"
    )
    assert (
        client.post(
            f"{C}/{pid}/steps", json={**{"from_designation_id": str(acme.designation.id)}}, headers=h(acme, R.HR_ADMIN)
        ).status_code
        == 422
    )
    # Isolation.
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(C, headers=g).json() == []
    assert client.put(f"{C}/{pid}", json={"name": "Taken over"}, headers=g).status_code == 404
    assert client.delete(f"{C}/{pid}/steps/{step['id']}", headers=g).status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CareerPath)) == 0
    removed = client.delete(f"{C}/{pid}/steps/{step['id']}", headers=h(acme, R.HR_ADMIN))
    assert removed.status_code == 200 and removed.json()["steps"] == []
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("career_path.%"))))
    assert {"career_path.saved", "career_path.step_added", "career_path.step_removed"} <= actions


def test_next_steps_checklist_uses_real_records_only(client, db, acme):
    path, target = path_with_step(client, db, acme)
    db.add(SkillRequirement(tenant_id=acme.org.id, designation_id=target.id, skill="System design", required_level=3))
    db.add(SkillRequirement(tenant_id=acme.org.id, designation_id=target.id, skill="Mentoring", required_level=2))
    db.add(
        EmployeeSkill(
            tenant_id=acme.org.id, employee_id=acme.employees["me"].id, skill="System design", level=2, source="manual"
        )
    )
    db.commit()
    me = client.get(f"{C}/me", headers=h(acme, R.EMPLOYEE)).json()
    assert me["designation"] == acme.designation.title and me["latest_rating"] is None
    assert "Guidance only" in me["note"]
    step = me["steps"][0]
    checks = {(c["item"], c["label"]): c["status"] for c in step["checks"]}
    assert checks[("time_in_role", "At least 12 months in the current role")] == "met"  # joined 2024-01-15
    assert checks[("rating", "Latest final rating of at least 4")] == "unknown"  # no completed review
    assert checks[("skill", "System design at level 3")] == "not_met"
    assert checks[("skill", "Mentoring at level 2")] == "unknown"  # never assessed, not assumed
    assert step["met"] == 1 and step["total"] == 4
    assert {g["skill"] for g in step["skill_gaps"]} == {"System design", "Mentoring"}
    # A completed review with a final rating is used once it exists.
    launched(client, db, acme)
    db.execute(
        update(PerformanceReview)
        .where(PerformanceReview.employee_id == acme.employees["me"].id)
        .values(status="completed", final_rating=4)
    )
    db.commit()
    me = client.get(f"{C}/me", headers=h(acme, R.EMPLOYEE)).json()
    assert me["latest_rating"] == 4
    assert next(c for c in me["steps"][0]["checks"] if c["item"] == "rating")["status"] == "met"
    # Guidance only: nothing about the employee changes.
    db.expire_all()
    assert db.get(Employee, acme.employees["me"].id).designation_id == acme.designation.id
    # Visibility: the manager sees their report; the outsider's checklist stays private.
    assert client.get(f"{C}/me?employee_id={acme.employees['me'].id}", headers=h(acme, R.MANAGER)).status_code == 200
    assert (
        client.get(f"{C}/me?employee_id={acme.employees['outsider'].id}", headers=h(acme, R.MANAGER)).status_code == 404
    )
    assert (
        client.get(f"{C}/me?employee_id={acme.employees['report_a'].id}", headers=h(acme, R.EMPLOYEE)).status_code
        == 404
    )
    # An archived path offers no steps.
    client.put(
        f"{C}/{path['id']}", json={"name": "Engineering ladder", "status": "archived"}, headers=h(acme, R.HR_ADMIN)
    )
    assert client.get(f"{C}/me", headers=h(acme, R.EMPLOYEE)).json()["steps"] == []


def test_interest_notifies_and_is_answered(client, db, acme, globex):
    path, _ = path_with_step(client, db, acme)
    step_id = path["steps"][0]["id"]
    r = client.post(f"{C}/interests", json={"step_id": step_id, "note": "Keen to grow"}, headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    dup = client.post(f"{C}/interests", json={"step_id": step_id}, headers=h(acme, R.EMPLOYEE))
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate_interest"
    manager_user = acme.users[R.MANAGER].id
    assert db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.recipient_user_id == manager_user, Notification.type == "performance.career_interest")
    )
    # The step must start from the person's own designation.
    hr_emp = acme.users[R.HR_ADMIN].membership.employee_id
    db.execute(update(Employee).where(Employee.id == hr_emp).values(designation_id=None))
    db.commit()
    other = client.post(f"{C}/interests", json={"step_id": step_id}, headers=h(acme, R.HR_ADMIN))
    assert other.status_code == 404
    # Who sees interests: the manager (their line) and HR; not employees; never your own.
    assert client.get(f"{C}/interests", headers=h(acme, R.EMPLOYEE)).status_code == 403
    mine = client.get(f"{C}/interests", headers=h(acme, R.MANAGER)).json()
    assert [i["employee_name"] for i in mine] == ["Esha Employee"] and mine[0]["to_designation"] == "Senior Engineer"
    assert len(client.get(f"{C}/interests", headers=h(acme, R.HR_ADMIN)).json()) == 1
    assert client.get(f"{C}/interests", headers=h(globex, R.COMPANY_ADMIN)).json() == []
    assert (
        client.post(
            f"{C}/interests/{iid}/respond", json={"response": "Let us plan it"}, headers=h(globex, R.COMPANY_ADMIN)
        ).status_code
        == 404
    )
    ok = client.post(
        f"{C}/interests/{iid}/respond", json={"response": "Let us plan it in our 1:1"}, headers=h(acme, R.MANAGER)
    )
    assert ok.status_code == 200, ok.text
    again = client.post(f"{C}/interests/{iid}/respond", json={"response": "Again"}, headers=h(acme, R.MANAGER))
    assert again.json()["error"]["code"] == "already_closed"
    employee_user = acme.users[R.EMPLOYEE].id
    assert db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.recipient_user_id == employee_user, Notification.type == "performance.career_interest_response"
        )
    )
    # Withdrawal belongs to the employee; a new interest can follow.
    assert client.post(f"{C}/interests/{iid}/withdraw", headers=h(acme, R.MANAGER)).status_code == 404
    assert client.post(f"{C}/interests/{iid}/withdraw", headers=h(acme, R.EMPLOYEE)).json()["status"] == "discussed"
    assert client.post(f"{C}/interests", json={"step_id": step_id}, headers=h(acme, R.EMPLOYEE)).status_code == 201
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CareerInterest)) == 0
