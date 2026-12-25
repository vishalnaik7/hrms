"""Phase 19 batch 2, module 4: the 9-box grid. Performance comes only from a completed review's
final rating; potential only from a submitted (or calibrated) assessment with a written reason;
anyone missing either is listed as not placed with the reason, never estimated. Managers assess
their reporting line only, nobody assesses or sees themselves, submitted assessments are locked
except for calibration by HR (with a note), the grid never changes reviews or employees, audit and
isolation."""

from sqlalchemy import func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, Employee, PerformanceReview, PotentialAssessment
from app.services.talent_service import BOXES, performance_band
from tests.conftest import auth_headers
from tests.test_performance import launched

T = "/api/v1/talent"


def h(fx, role):
    return auth_headers(fx.users[role])


def complete(db, fx, key, rating):
    db.execute(
        update(PerformanceReview)
        .where(PerformanceReview.employee_id == fx.employees[key].id)
        .values(status="completed", final_rating=rating, manager_rating=rating)
    )
    db.commit()


def assess(client, fx, cycle_id, key, potential=3, submit=True, who=R.MANAGER, **kw):
    body = {"potential": potential, "rationale": "Leads design reviews and mentors two engineers", "submit": submit}
    return client.put(
        f"{T}/cycles/{cycle_id}/assessments/{fx.employees[key].id}", json={**body, **kw}, headers=h(fx, who)
    )


def people(grid, part):
    return {p["employee_name"]: p for p in grid[part]}


def test_bands_and_boxes():
    assert [performance_band(r) for r in (None, 1, 2, 3, 4, 5)] == [None, 1, 1, 2, 3, 3]
    assert len(BOXES) == 9 and len(set(BOXES.values())) == 9


def test_access_and_scope(client, db, acme):
    c = launched(client, db, acme)
    for who in (R.EMPLOYEE, R.HR_EXECUTIVE, R.PAYROLL_ADMIN):
        assert client.get(f"{T}/cycles", headers=h(acme, who)).status_code == 403
        assert client.get(f"{T}/cycles/{c['id']}/grid", headers=h(acme, who)).status_code == 403
    assert [x["id"] for x in client.get(f"{T}/cycles", headers=h(acme, R.MANAGER)).json()] == [c["id"]]
    # A manager sees their reporting line only, never themselves.
    mine = client.get(f"{T}/cycles/{c['id']}/grid", headers=h(acme, R.MANAGER)).json()
    names = set(people(mine, "not_placed"))
    assert {"Ravi Report", "Indira Indirect", "Esha Employee"} <= names
    assert "Omar Outsider" not in names and "Maya Manager" not in names
    # HR calibrators see the company, but not themselves.
    hr = client.get(f"{T}/cycles/{c['id']}/grid", headers=h(acme, R.HR_ADMIN)).json()
    hr_names = set(people(hr, "not_placed"))
    assert {"Omar Outsider", "Maya Manager"} <= hr_names
    assert acme.users[R.HR_ADMIN].full_name not in hr_names
    # Assessing outside the line or yourself is refused.
    assert assess(client, acme, c["id"], "outsider").status_code == 404
    own = client.put(
        f"{T}/cycles/{c['id']}/assessments/{acme.employees['manager'].id}",
        json={"potential": 3, "rationale": "I am clearly ready for more"},
        headers=h(acme, R.MANAGER),
    )
    assert own.status_code == 403 and own.json()["error"]["code"] == "self_assessment"
    assert (
        client.get(
            f"{T}/cycles/{c['id']}/assessments/{acme.employees['outsider'].id}", headers=h(acme, R.MANAGER)
        ).status_code
        == 404
    )


def test_placement_needs_both_authorised_inputs(client, db, acme):
    c = launched(client, db, acme)
    cid = c["id"]
    complete(db, acme, "report_a", 5)
    grid = client.get(f"{T}/cycles/{cid}/grid", headers=h(acme, R.MANAGER)).json()
    ravi = people(grid, "not_placed")["Ravi Report"]
    assert ravi["final_rating"] == 5 and ravi["reason"] == "no submitted potential assessment"
    # A draft is not counted; a short reason is refused.
    assert assess(client, acme, cid, "report_a", rationale="good").status_code == 422
    draft = assess(client, acme, cid, "report_a", submit=False)
    assert draft.status_code == 200 and draft.json()["status"] == "draft"
    grid = client.get(f"{T}/cycles/{cid}/grid", headers=h(acme, R.MANAGER)).json()
    assert "Ravi Report" in people(grid, "not_placed")
    # Optimistic locking on drafts.
    stale = assess(client, acme, cid, "report_a", version=draft.json()["version"] - 1)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"
    sub = assess(client, acme, cid, "report_a", version=draft.json()["version"])
    assert sub.status_code == 200 and sub.json()["status"] == "submitted"
    grid = client.get(f"{T}/cycles/{cid}/grid", headers=h(acme, R.MANAGER)).json()
    placed = people(grid, "placed")["Ravi Report"]
    assert placed["performance"] == 3 and placed["potential"] == 3 and placed["box"] == BOXES[(3, 3)]
    assert next(b for b in grid["boxes"] if (b["performance"], b["potential"]) == (3, 3))["count"] == 1
    # Potential without a completed review is not placed either.
    assert assess(client, acme, cid, "report_a1", potential=2).status_code == 200
    grid = client.get(f"{T}/cycles/{cid}/grid", headers=h(acme, R.MANAGER)).json()
    assert people(grid, "not_placed")["Indira Indirect"]["reason"] == "no completed review with a final rating"
    # Submitted assessments are locked for the assessor.
    locked = assess(client, acme, cid, "report_a", potential=1)
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "already_submitted"
    # The grid never changes the review or the employee.
    db.expire_all()
    review = db.scalar(select(PerformanceReview).where(PerformanceReview.employee_id == acme.employees["report_a"].id))
    assert review.final_rating == 5 and review.status == "completed"
    assert db.get(Employee, acme.employees["report_a"].id).status == "active"


def test_calibration_is_hr_only_with_a_note(client, db, acme):
    c = launched(client, db, acme)
    cid = c["id"]
    complete(db, acme, "report_a", 4)
    path = f"{T}/cycles/{cid}/assessments/{acme.employees['report_a'].id}/calibrate"
    # Nothing to calibrate before a submission.
    early = client.post(path, json={"potential": 2, "note": "Calibration panel"}, headers=h(acme, R.HR_ADMIN))
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_submitted"
    assert assess(client, acme, cid, "report_a", potential=3).status_code == 200
    assert (
        client.post(path, json={"potential": 2, "note": "Calibration panel"}, headers=h(acme, R.MANAGER)).status_code
        == 403
    )
    assert client.post(path, json={"potential": 2, "note": ""}, headers=h(acme, R.HR_ADMIN)).status_code == 422
    r = client.post(path, json={"potential": 2, "note": "Calibration panel agreed"}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "calibrated" and r.json()["potential"] == 3 and r.json()["calibrated_potential"] == 2
    grid = client.get(f"{T}/cycles/{cid}/grid", headers=h(acme, R.HR_ADMIN)).json()
    ravi = people(grid, "placed")["Ravi Report"]
    assert ravi["potential"] == 2 and ravi["calibrated"] is True and ravi["box"] == BOXES[(3, 2)]
    # HR cannot calibrate themselves.
    own = client.post(
        f"{T}/cycles/{cid}/assessments/{acme.users[R.HR_ADMIN].membership.employee_id}/calibrate",
        json={"potential": 3, "note": "Self calibration"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert own.status_code == 403
    actions = list(db.scalars(select(AuditLog.action).where(AuditLog.action.like("talent.%"))))
    assert actions.count("talent.potential_submitted") == 1 and actions.count("talent.potential_calibrated") == 1


def test_isolation(client, db, acme, globex):
    c = launched(client, db, acme)
    complete(db, acme, "report_a", 4)
    assert assess(client, acme, c["id"], "report_a").status_code == 200
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{T}/cycles", headers=g).json() == []
    assert client.get(f"{T}/cycles/{c['id']}/grid", headers=g).status_code == 404
    assert client.get(f"{T}/cycles/{c['id']}/assessments/{acme.employees['report_a'].id}", headers=g).status_code == 404
    # Another company's employee in our own cycle is also unknown.
    assert (
        client.put(
            f"{T}/cycles/{c['id']}/assessments/{globex.employees['someone'].id}",
            json={"potential": 3, "rationale": "Cross-company attempt here"},
            headers=h(acme, R.HR_ADMIN),
        ).status_code
        == 404
    )
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(PotentialAssessment)) == 0
