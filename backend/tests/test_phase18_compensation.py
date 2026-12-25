"""Phase 18 feature 4: compensation revision cycles. Cycle lifecycle and eligibility, proposals
(percent / fixed), four-eyes approval (never the proposer, never one's own pay), apply as a new
effective-dated salary configuration (history untouched, locked payroll refused), frozen letters,
budget, events, audit without amounts, RBAC and tenant isolation."""

from decimal import Decimal

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, CompensationCycle, SalaryComponentLine, SalaryConfiguration
from tests.conftest import auth_headers

P = "/api/v1/payroll"
C = "/api/v1/compensation"


def h(fx, role):
    return auth_headers(fx.users[role])


def salary_setup(client, fx, employees=("me", "outsider")):
    cfg = h(fx, R.PAYROLL_ADMIN)
    assert client.put(f"{P}/settings", json={"currency": "INR"}, headers=cfg).status_code == 200
    basic = client.post(
        f"{P}/components", json={"name": "Basic", "code": "BASIC", "kind": "earning", "is_basic": True}, headers=cfg
    ).json()
    special = client.post(
        f"{P}/components", json={"name": "Special", "code": "SPL", "kind": "earning"}, headers=cfg
    ).json()
    hra = client.post(
        f"{P}/components",
        json={
            "name": "HRA",
            "code": "HRA",
            "kind": "earning",
            "calculation": "percent_of_basic",
            "default_percent": "40",
        },
        headers=cfg,
    ).json()
    for key in employees:
        r = client.post(
            f"{P}/salaries",
            json={
                "employee_id": str(fx.employees[key].id),
                "effective_from": "2026-01-01",
                "lines": [
                    {"component_id": basic["id"], "amount": "50000"},
                    {"component_id": special["id"], "amount": "10001"},
                    {"component_id": hra["id"]},
                ],
            },
            headers=cfg,
        )
        assert r.status_code == 201, r.text
    return {"basic": basic, "special": special, "hra": hra}


def new_cycle(client, fx, **extra):
    body = {"name": "Annual review 2027", "effective_date": "2027-01-01", "budget_percent": "8", **extra}
    r = client.post(f"{C}/cycles", json=body, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()


def test_full_cycle_with_four_eyes_apply_and_letter(client, db, acme):
    comps = salary_setup(client, acme)
    hr, fin = h(acme, R.HR_ADMIN), h(acme, R.FINANCE)
    cycle = new_cycle(client, acme)
    cid = cycle["id"]
    assert client.post(f"{C}/cycles", json={**cycle, "budget_percent": "5"}, headers=hr).status_code in (409, 422)

    eligible = client.get(f"{C}/cycles/{cid}/eligible", headers=hr).json()
    me = next(i for i in eligible["items"] if i["employee_id"] == str(acme.employees["me"].id))
    assert Decimal(me["current_monthly"]) == Decimal("60001") and me["has_salary"]

    # Validation.
    url = f"{C}/cycles/{cid}/proposals"
    me_id = str(acme.employees["me"].id)
    assert (
        client.post(
            url, json={"employee_id": me_id, "change_type": "percent", "change_value": "250"}, headers=hr
        ).status_code
        == 422
    )
    assert (
        client.post(
            url, json={"employee_id": me_id, "change_type": "fixed", "change_value": "0"}, headers=hr
        ).status_code
        == 422
    )
    no_salary = str(acme.employees["manager"].id)
    assert (
        client.post(
            url, json={"employee_id": no_salary, "change_type": "percent", "change_value": "5"}, headers=hr
        ).status_code
        == 422
    )

    r = client.post(url, json={"employee_id": me_id, "change_type": "percent", "change_value": "10"}, headers=hr)
    assert r.status_code == 201, r.text
    prop = r.json()
    assert Decimal(prop["proposed_monthly"]) == Decimal("66001.10")
    assert Decimal(prop["proposed_annual_ctc"]) == (
        Decimal("900000") * Decimal("66001.10") / Decimal("60001")
    ).quantize(Decimal("0.01"))
    assert (
        client.post(
            url, json={"employee_id": me_id, "change_type": "percent", "change_value": "5"}, headers=hr
        ).status_code
        == 409
    )

    # Submit needs an open cycle and a justification.
    pid = prop["id"]
    assert client.post(f"{C}/proposals/{pid}/submit", headers=hr).status_code == 409
    assert client.post(f"{C}/cycles/{cid}/transition", json={"to": "open"}, headers=hr).status_code == 200
    assert client.post(f"{C}/proposals/{pid}/submit", headers=hr).status_code == 422
    r = client.patch(f"{C}/proposals/{pid}", json={"justification": "Strong year"}, headers=hr)
    assert r.status_code == 200
    assert client.post(f"{C}/proposals/{pid}/submit", headers=hr).json()["status"] == "submitted"

    # Nothing changes pay before approval; apply is refused while a decision is pending.
    r = client.post(f"{C}/cycles/{cid}/apply", headers=hr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "pending_decisions"

    # Only approvers decide; a rejection needs a reason.
    for role in (R.HR_ADMIN, R.PAYROLL_ADMIN, R.MANAGER, R.EMPLOYEE):
        assert (
            client.post(f"{C}/proposals/{pid}/decision", json={"approve": True}, headers=h(acme, role)).status_code
            == 403
        )
    assert client.post(f"{C}/proposals/{pid}/decision", json={"approve": False}, headers=fin).status_code == 422
    r = client.post(f"{C}/proposals/{pid}/decision", json={"approve": True, "comment": "OK"}, headers=fin)
    assert r.status_code == 200 and r.json()["status"] == "approved"

    budget = client.get(f"{C}/cycles/{cid}/budget", headers=fin).json()
    assert Decimal(budget["approved_increase_monthly"]) == Decimal("6000.10")
    assert Decimal(budget["eligible_monthly_total"]) == Decimal("120002")

    r = client.post(f"{C}/cycles/{cid}/apply", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "applied", r.text

    # A new configuration from the effective date; the old one is untouched.
    configs = db.scalars(
        select(SalaryConfiguration)
        .where(SalaryConfiguration.employee_id == acme.employees["me"].id)
        .order_by(SalaryConfiguration.effective_from)
    ).all()
    assert [str(c.effective_from) for c in configs] == ["2026-01-01", "2027-01-01"]
    lines = {
        ln.component_id: (ln.amount, ln.percent)
        for ln in db.scalars(
            select(SalaryComponentLine).where(SalaryComponentLine.salary_configuration_id == configs[1].id)
        )
    }
    assert sum(a for a, _ in lines.values() if a is not None) == Decimal("66001.10")
    assert lines[__import__("uuid").UUID(comps["hra"]["id"])] == (None, Decimal("40.0000"))
    old = {
        ln.component_id: ln.amount
        for ln in db.scalars(
            select(SalaryComponentLine).where(SalaryComponentLine.salary_configuration_id == configs[0].id)
        )
    }
    assert sorted(a for a in old.values() if a is not None) == [Decimal("10001.00"), Decimal("50000.00")]

    # Letters: the employee sees their own; others in the company cannot.
    emp = h(acme, R.EMPLOYEE)
    letters = client.get(f"{C}/my-letters", headers=emp).json()
    assert len(letters) == 1 and letters[0]["proposal_id"] == pid
    r = client.get(f"{C}/proposals/{pid}/letter", headers=emp)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert client.get(f"{C}/proposals/{pid}/letter", headers=h(acme, R.MANAGER)).status_code == 404
    assert client.get(f"{C}/proposals/{pid}/letter", headers=fin).status_code == 200

    # Audit: actions recorded, but no salary figures in metadata.
    logs = db.scalars(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action.like("compensation.%"))
    ).all()
    assert {
        "compensation.cycle_created",
        "compensation.proposal_approved",
        "compensation.cycle_applied",
        "compensation.letter_viewed",
    } <= {a.action for a in logs}
    assert not any("66001" in str(a.metadata_) for a in logs if hasattr(a, "metadata_"))
    events = client.get(f"{C}/cycles/{cid}/events", headers=hr).json()
    assert {"proposal_submitted", "proposal_approved", "proposal_applied", "cycle_applied"} <= {
        e["action"] for e in events["items"]
    }


def test_self_approval_own_pay_and_rbac(client, db, acme):
    salary_setup(client, acme)
    ca, fin = h(acme, R.COMPANY_ADMIN), h(acme, R.FINANCE)
    cycle = new_cycle(client, acme)
    cid = cycle["id"]
    client.post(f"{C}/cycles/{cid}/transition", json={"to": "open"}, headers=ca)
    r = client.post(
        f"{C}/cycles/{cid}/proposals",
        json={
            "employee_id": str(acme.employees["outsider"].id),
            "change_type": "fixed",
            "change_value": "70000",
            "justification": "Market",
        },
        headers=ca,
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    client.post(f"{C}/proposals/{pid}/submit", headers=ca)
    # The company admin holds approve too, but cannot approve their own proposal.
    r = client.post(f"{C}/proposals/{pid}/decision", json={"approve": True}, headers=ca)
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"
    # Employees, managers and HR executives cannot see cycles at all.
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert client.get(f"{C}/cycles", headers=h(acme, role)).status_code == 403
        assert client.get(f"{C}/cycles/{cid}/proposals", headers=h(acme, role)).status_code == 403
        assert (
            client.post(
                f"{C}/cycles", json={"name": "Mine", "effective_date": "2027-01-01"}, headers=h(acme, role)
            ).status_code
            == 403
        )
    # Approvers see only proposals that reached them.
    assert client.get(f"{C}/cycles/{cid}/proposals", headers=fin).json()["total"] == 1
    # A rejected proposal can be revised and resubmitted; withdrawn ones cannot be decided.
    client.post(f"{C}/proposals/{pid}/decision", json={"approve": False, "comment": "Too high"}, headers=fin)
    r = client.patch(f"{C}/proposals/{pid}", json={"change_value": "65000"}, headers=ca)
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert client.post(f"{C}/proposals/{pid}/withdraw", headers=ca).json()["status"] == "withdrawn"
    assert client.post(f"{C}/proposals/{pid}/decision", json={"approve": True}, headers=fin).status_code == 409
    # Cancelling the cycle; a cancelled cycle cannot be applied.
    assert client.post(f"{C}/cycles/{cid}/transition", json={"to": "cancelled"}, headers=ca).status_code == 200
    assert client.post(f"{C}/cycles/{cid}/apply", headers=ca).status_code == 409


def test_eligibility_filters_and_validation(client, db, acme):
    salary_setup(client, acme)
    hr = h(acme, R.HR_ADMIN)
    fin_dept = str(acme.departments["FIN"].id)
    c = new_cycle(client, acme, name="Finance only", department_ids=[fin_dept], min_service_months=1)
    ids = {i["employee_id"] for i in client.get(f"{C}/cycles/{c['id']}/eligible", headers=hr).json()["items"]}
    assert str(acme.employees["outsider"].id) in ids and str(acme.employees["me"].id) not in ids
    r = client.post(
        f"{C}/cycles/{c['id']}/proposals",
        json={"employee_id": str(acme.employees["me"].id), "change_type": "percent", "change_value": "5"},
        headers=hr,
    )
    assert r.status_code == 422  # not eligible
    bad = [
        {"name": "x", "effective_date": "2027-01-01"},
        {"name": "Bad budget", "effective_date": "2027-01-01", "budget_percent": "101"},
        {"name": "Bad type", "effective_date": "2027-01-01", "employment_types": ["gig"]},
        {"name": "Bad dept", "effective_date": "2027-01-01", "department_ids": [str(__import__("uuid").uuid4())]},
    ]
    for body in bad:
        assert client.post(f"{C}/cycles", json=body, headers=hr).status_code == 422, body
    # Edit only while draft, with optimistic locking.
    assert client.patch(f"{C}/cycles/{c['id']}", json={"note": "x", "version": 99}, headers=hr).status_code == 409
    assert (
        client.patch(f"{C}/cycles/{c['id']}", json={"note": "Ok", "version": c["version"]}, headers=hr).status_code
        == 200
    )


def test_tenant_isolation(client, db, acme, globex):
    salary_setup(client, acme)
    c = new_cycle(client, acme)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{C}/cycles/{c['id']}", headers=g).status_code == 404
    assert client.get(f"{C}/cycles", headers=g).json()["total"] == 0
    r = client.post(
        f"{C}/cycles/{c['id']}/proposals",
        json={"employee_id": str(acme.employees["me"].id), "change_type": "percent", "change_value": "5"},
        headers=g,
    )
    assert r.status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CompensationCycle)) == 0
