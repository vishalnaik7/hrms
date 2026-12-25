"""Phase 19 batch 2, module 3: succession planning. Critical roles and nominations are
confidential (HR with succession permissions only); a nomination needs a readiness and a reason;
the incumbent, exited people and duplicates are refused; maker-checker approval (never the
nominator, never the nominee); rejection needs a reason; changing an approved readiness sends it
back for approval; approval never changes the employee; bench and at-risk summary; audit; isolation."""

from sqlalchemy import func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, CriticalRole, Employee, SuccessionNomination
from tests.conftest import auth_headers

S = "/api/v1/succession"


def h(fx, role):
    return auth_headers(fx.users[role])


def emp_of(fx, role):
    return fx.users[role].membership.employee_id


def role(client, fx, title="Head of Engineering", **kw):
    body = {"title": title, "criticality": "high", "vacancy_risk": "medium", **kw}
    r = client.post(f"{S}/roles", json=body, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()


def nominate(client, fx, role_id, employee_id, readiness="ready_now", who=R.HR_ADMIN):
    return client.post(
        f"{S}/roles/{role_id}/nominations",
        json={"employee_id": str(employee_id), "readiness": readiness, "rationale": "Led the platform rewrite"},
        headers=h(fx, who),
    )


def test_confidential_to_succession_roles(client, acme):
    r = role(client, acme, incumbent_employee_id=str(acme.employees["manager"].id), notes="Board-level")
    for who in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE, R.PAYROLL_ADMIN):
        assert client.get(f"{S}/roles", headers=h(acme, who)).status_code == 403
        assert client.get(f"{S}/roles/{r['id']}", headers=h(acme, who)).status_code == 403
    assert (
        client.post(
            f"{S}/roles",
            json={"title": "CFO", "criticality": "high", "vacancy_risk": "high"},
            headers=h(acme, R.MANAGER),
        ).status_code
        == 403
    )
    assert client.get(f"{S}/roles", headers=h(acme, R.HR_ADMIN)).json()["summary"]["roles"] == 1


def test_nomination_rules_and_maker_checker(client, db, acme):
    designation_before = acme.employees["report_a"].designation_id
    r = role(client, acme, incumbent_employee_id=str(acme.employees["manager"].id))
    assert r["at_risk"] is True and r["incumbent"] == "Maya Manager"
    # Refusals.
    bad = nominate(client, acme, r["id"], acme.employees["manager"].id)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "incumbent"
    short = client.post(
        f"{S}/roles/{r['id']}/nominations",
        json={"employee_id": str(acme.employees["report_a"].id), "readiness": "ready_now", "rationale": "ok"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert short.status_code == 422
    db.execute(update(Employee).where(Employee.id == acme.employees["outsider"].id).values(status="exited"))
    db.commit()
    assert nominate(client, acme, r["id"], acme.employees["outsider"].id).json()["error"]["code"] == "not_employed"
    # A nomination, then the duplicate.
    out = nominate(client, acme, r["id"], acme.employees["report_a"].id)
    assert out.status_code == 201, out.text
    n = out.json()["nominations"][0]
    assert n["status"] == "nominated" and n["can_decide"] is False  # the nominator cannot decide
    assert out.json()["bench"]["pending"] == 1
    assert nominate(client, acme, r["id"], acme.employees["report_a"].id).json()["error"]["code"] == (
        "duplicate_nomination"
    )
    # Maker-checker: the nominator cannot approve.
    own = client.post(f"{S}/nominations/{n['id']}/decide", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert own.status_code == 403 and own.json()["error"]["code"] == "self_approval"
    # Rejection needs a reason.
    rej = client.post(f"{S}/nominations/{n['id']}/decide", json={"approve": False}, headers=h(acme, R.COMPANY_ADMIN))
    assert rej.status_code == 422 and rej.json()["error"]["code"] == "comment_required"
    seen = client.get(f"{S}/roles/{r['id']}", headers=h(acme, R.COMPANY_ADMIN)).json()["nominations"][0]
    assert seen["can_decide"] is True
    ok = client.post(
        f"{S}/nominations/{n['id']}/decide",
        json={"approve": True, "comment": "Agreed"},
        headers=h(acme, R.COMPANY_ADMIN),
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["nominations"][0]["status"] == "approved" and body["bench"]["ready_now"] == 1
    assert body["at_risk"] is False
    again = client.post(f"{S}/nominations/{n['id']}/decide", json={"approve": True}, headers=h(acme, R.COMPANY_ADMIN))
    assert again.json()["error"]["code"] == "already_decided"
    # Approval records a plan only: the employee is not changed.
    db.expire_all()
    assert db.get(Employee, acme.employees["report_a"].id).designation_id == designation_before
    # Changing the readiness of an approved nomination sends it back for approval.
    upd = client.patch(
        f"{S}/nominations/{n['id']}", json={"readiness": "one_to_two_years"}, headers=h(acme, R.COMPANY_ADMIN)
    )
    assert upd.json()["nominations"][0]["status"] == "nominated" and upd.json()["bench"]["ready_now"] == 0
    # Withdrawal needs a reason and closes it.
    assert (
        client.post(f"{S}/nominations/{n['id']}/withdraw", json={"reason": "no"}, headers=h(acme, R.HR_ADMIN))
    ).status_code == 422
    w = client.post(
        f"{S}/nominations/{n['id']}/withdraw", json={"reason": "Moved to another team"}, headers=h(acme, R.HR_ADMIN)
    )
    assert w.json()["nominations"][0]["status"] == "withdrawn"
    # A withdrawn person can be nominated again.
    assert nominate(client, acme, r["id"], acme.employees["report_a"].id).status_code == 201
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("succession.%"))))
    assert {
        "succession.role_created",
        "succession.nominated",
        "succession.approved",
        "succession.nomination_updated",
        "succession.withdrawn",
    } <= actions


def test_nominee_cannot_decide_about_themselves(client, acme):
    r = role(client, acme)
    # HR nominates the company admin; neither of them can decide it.
    out = nominate(client, acme, r["id"], emp_of(acme, R.COMPANY_ADMIN)).json()
    nid = out["nominations"][0]["id"]
    for who in (R.COMPANY_ADMIN, R.HR_ADMIN):
        res = client.post(f"{S}/nominations/{nid}/decide", json={"approve": True}, headers=h(acme, who))
        assert res.status_code == 403 and res.json()["error"]["code"] == "self_approval"


def test_roles_validation_archive_and_isolation(client, db, acme, globex):
    r = role(client, acme)
    dup = client.post(
        f"{S}/roles",
        json={"title": "Head of Engineering", "criticality": "low", "vacancy_risk": "low"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert dup.json()["error"]["code"] == "duplicate_title"
    bad = client.post(
        f"{S}/roles",
        json={"title": "CTO", "criticality": "extreme", "vacancy_risk": "low"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert bad.status_code == 422
    # Another company's employee or designation cannot be referenced.
    foreign = client.post(
        f"{S}/roles",
        json={
            "title": "CTO",
            "criticality": "low",
            "vacancy_risk": "low",
            "incumbent_employee_id": str(globex.employees["someone"].id),
        },
        headers=h(acme, R.HR_ADMIN),
    )
    assert foreign.status_code == 404
    assert nominate(client, acme, r["id"], globex.employees["someone"].id).status_code == 404
    # Archived roles take no nominations and leave the default list.
    body = {"title": "Head of Engineering", "criticality": "high", "vacancy_risk": "medium", "status": "archived"}
    assert client.put(f"{S}/roles/{r['id']}", json=body, headers=h(acme, R.HR_ADMIN)).json()["status"] == "archived"
    assert nominate(client, acme, r["id"], acme.employees["report_a"].id).json()["error"]["code"] == "role_archived"
    assert client.get(f"{S}/roles", headers=h(acme, R.HR_ADMIN)).json()["items"] == []
    assert len(client.get(f"{S}/roles?status=archived", headers=h(acme, R.HR_ADMIN)).json()["items"]) == 1
    # Isolation.
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{S}/roles/{r['id']}", headers=g).status_code == 404
    assert client.put(f"{S}/roles/{r['id']}", json=body, headers=g).status_code == 404
    assert client.get(f"{S}/roles?status=archived", headers=g).json()["items"] == []
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CriticalRole)) == 0
        assert db.scalar(select(func.count()).select_from(SuccessionNomination)) == 0
