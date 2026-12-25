"""Phase 18 feature 3: statutory payroll validation. Worked-example cases (entered by people,
with sources) run through the real engines against a rule version; independent expert sign-off;
revocation; production enablement gated on validation; calculated runs labelled and history
left untouched; RBAC, validation errors, audit and tenant isolation.

Every rule parameter and expected figure below is a TEST FIXTURE with round numbers. None of it
is any state's or year's law."""

from datetime import date

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, PayrollRun, StatutoryValidationCase
from app.services import statutory_validation_service as svs
from tests.conftest import auth_headers
from tests.test_statutory_payroll import calculate, stat  # noqa: F401  (fixture)

C = "/api/v1/payroll/compliance"
V = f"{C}/validation"
SOURCE = [{"title": "Test fixture source", "url": "https://example.test/fixture"}]
LWF_FIXTURE = {"deduction_months": [6, 12], "employee_amount": "10", "employer_amount": "20"}
PF_FIXTURE = {
    "employee_rate": "10",
    "employer_rate": "10",
    "eps_rate": "5",
    "edli_rate": "1",
    "admin_rate": "1",
    "wage_ceiling": "10000",
    "eps_age_limit": 60,
}


def h(fx, role):
    return auth_headers(fx.users[role])


def approved_rule(client, fx, kind, jurisdiction, params, *, author=R.PAYROLL_ADMIN, start="2026-01-01"):
    body = {
        "kind": kind,
        "jurisdiction": jurisdiction,
        "name": f"Fixture {kind}",
        "effective_from": start,
        "params": params,
        "sources": SOURCE,
    }
    r = client.post(f"{C}/rules", json=body, headers=h(fx, author))
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert client.post(f"{C}/rules/{rid}/submit", headers=h(fx, author)).status_code == 200
    r = client.post(f"{C}/rules/{rid}/decision", json={"approve": True, "note": "ok"}, headers=h(fx, R.FINANCE))
    assert r.status_code == 200, r.text
    return rid


def lwf_case(client, fx, expected=None, role=R.PAYROLL_ADMIN):
    body = {
        "kind": "lwf",
        "jurisdiction": "MH",
        "name": "June deduction",
        "inputs": {"wages": "20000", "month": 6},
        "expected": {"employee": "10", "employer": "20.00", "applies": True} if expected is None else expected,
        "source": "Fixture worked example, page 1",
    }
    return client.post(f"{V}/cases", json=body, headers=h(fx, role))


def sign_off(client, fx, rule_id, run_id, role=R.COMPANY_ADMIN, outcome="validated"):
    body = {
        "outcome": outcome,
        "validation_run_id": run_id,
        "validator_name": "A. Expert",
        "qualification": "Fixture qualification",
        "organisation": "Fixture LLP",
        "scope": "Checked the fixture rule against the fixture worked example.",
        "evidence": [{"title": "Fixture note", "url": "https://example.test/note"}],
    }
    return client.post(f"{C}/rules/{rule_id}/validations", json=body, headers=h(fx, role))


def test_cases_runs_expert_validation_and_production_gate(client, db, acme):
    admin, validator = h(acme, R.PAYROLL_ADMIN), h(acme, R.COMPANY_ADMIN)
    assert client.put("/api/v1/payroll/settings", json={"currency": "INR"}, headers=admin).status_code == 200
    rule = approved_rule(client, acme, "lwf", "MH", LWF_FIXTURE)

    # A run needs cases; a case must be well formed.
    assert client.post(f"{C}/rules/{rule}/validation-runs", headers=admin).status_code == 422
    bad = [
        {"expected": {"bogus": "1"}},
        {"expected": {"employee": "1.234"}},
        {"expected": {"applies": "yes"}},
        {"expected": {}},
    ]
    for b in bad:
        assert lwf_case(client, acme, expected=b["expected"]).status_code == 422, b
    r = client.post(
        f"{V}/cases",
        json={
            "kind": "lwf",
            "jurisdiction": "IN",
            "name": "Wrong jurisdiction",
            "inputs": {"wages": "1", "month": 1},
            "expected": {"employee": "0"},
            "source": "Fixture",
        },
        headers=admin,
    )
    assert r.status_code == 422
    r = client.post(
        f"{V}/cases",
        json={
            "kind": "lwf",
            "jurisdiction": "MH",
            "name": "Bad month",
            "inputs": {"wages": "1", "month": 13},
            "expected": {"employee": "0"},
            "source": "Fixture",
        },
        headers=admin,
    )
    assert r.status_code == 422
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_ADMIN):
        assert lwf_case(client, acme, role=role).status_code == 403

    # A case that disagrees with the engine fails the run, and a failed run cannot be signed off.
    wrong = lwf_case(client, acme, expected={"employee": "11"})
    assert wrong.status_code == 201
    run = client.post(f"{C}/rules/{rule}/validation-runs", headers=admin).json()
    assert (run["total"], run["passed"], run["failed"]) == (1, 0, 1)
    assert run["results"][0]["differences"] == {"employee": {"expected": "11.00", "actual": "10.00"}}
    assert sign_off(client, acme, rule, run["id"]).status_code == 409
    # Retire it, add a correct case: the run passes.
    assert client.post(f"{V}/cases/{wrong.json()['id']}/retire", headers=admin).status_code == 200
    assert lwf_case(client, acme).status_code == 201
    run = client.post(f"{C}/rules/{rule}/validation-runs", headers=admin).json()
    assert (run["total"], run["passed"], run["failed"]) == (1, 1, 0)
    assert client.get(f"{C}/rules/{rule}/validation-runs", headers=admin).json()["total"] == 2

    # Only a validator may sign off; production cannot be enabled before.
    for role in (R.PAYROLL_ADMIN, R.FINANCE, R.HR_ADMIN):
        assert sign_off(client, acme, rule, run["id"], role=role).status_code == 403
    prod = {"enable": True, "note": "Go live for fixture"}
    assert client.post(f"{V}/production", json=prod, headers=admin).status_code == 403
    r = client.post(f"{V}/production", json=prod, headers=validator)
    assert r.status_code == 409 and r.json()["error"]["code"] == "validation_incomplete"
    status = client.get(V, headers=admin).json()
    assert status["rules"][0]["state"] == "not_validated" and "not a certification" in status["disclaimer"]

    v = sign_off(client, acme, rule, run["id"])
    assert v.status_code == 201, v.text
    r = client.post(f"{V}/production", json=prod, headers=validator)
    assert r.status_code == 200 and r.json()["production_enabled"] is True
    assert client.get("/api/v1/payroll/settings", headers=admin).json()["statutory_production_enabled"] is True
    assert svs.label_for_period(db, acme.org.id, date(2026, 6, 1), date(2026, 6, 30)) == "validated"

    # A new approved rule without validation makes later periods unvalidated again.
    approved_rule(client, acme, "pf", "IN", PF_FIXTURE, start="2026-07-01")
    assert svs.label_for_period(db, acme.org.id, date(2026, 7, 1), date(2026, 7, 31)) == "unvalidated"
    assert svs.label_for_period(db, acme.org.id, date(2026, 6, 1), date(2026, 6, 30)) == "validated"

    # Revoking the validation: the rule is no longer validated; production stays an explicit switch.
    assert (
        client.post(f"{C}/validations/{v.json()['id']}/revoke", json={"reason": "short"}, headers=admin).status_code
        == 403
    )
    r = client.post(f"{C}/validations/{v.json()['id']}/revoke", json={"reason": "Source superseded"}, headers=validator)
    assert r.status_code == 200 and r.json()["revoked_at"]
    assert (
        client.post(
            f"{C}/validations/{v.json()['id']}/revoke", json={"reason": "again!"}, headers=validator
        ).status_code
        == 409
    )
    assert svs.label_for_period(db, acme.org.id, date(2026, 6, 1), date(2026, 6, 30)) == "unvalidated"
    r = client.post(f"{V}/production", json={"enable": False, "note": "Revalidating"}, headers=validator)
    assert r.status_code == 200 and r.json()["production_enabled"] is False

    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.tenant_id == acme.org.id)))
    assert {
        "statutory.validation_case_created",
        "statutory.validation_case_retired",
        "statutory.validation_run",
        "statutory.rule_validated",
        "statutory.rule_validation_revoked",
        "statutory.production_enabled",
        "statutory.production_disabled",
    } <= actions
    exp = client.get(f"{V}/export", params={"format": "csv"}, headers=admin)
    assert exp.status_code == 200 and b"Fixture lwf" in exp.content


def test_engine_runs_for_pf_and_independent_validator(client, db, acme):
    # Company admin drafts the rule, so the same person may not validate it.
    rule = approved_rule(client, acme, "pf", "IN", PF_FIXTURE, author=R.COMPANY_ADMIN)
    r = client.post(
        f"{V}/cases",
        json={
            "kind": "pf",
            "jurisdiction": "IN",
            "name": "Below ceiling",
            "inputs": {
                "period_start": "2026-04-01",
                "period_end": "2026-04-30",
                "contractual_wage": "8000",
                "earned_wage": "8000",
            },
            "expected": {"member": True, "employee": "800", "employer_eps": "400", "employer_epf": "400"},
            "source": "Fixture worked example",
        },
        headers=h(acme, R.PAYROLL_ADMIN),
    )
    assert r.status_code == 201, r.text
    run = client.post(f"{C}/rules/{rule}/validation-runs", headers=h(acme, R.FINANCE)).json()
    assert run["passed"] == 1, run
    r = sign_off(client, acme, rule, run["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_validation"
    # Inputs that do not fit the engine are refused.
    r = client.post(
        f"{V}/cases",
        json={
            "kind": "pf",
            "jurisdiction": "IN",
            "name": "Bad dates",
            "inputs": {
                "period_start": "2026-04-30",
                "period_end": "2026-04-01",
                "contractual_wage": "1",
                "earned_wage": "1",
            },
            "expected": {"employee": "0"},
            "source": "Fixture",
        },
        headers=h(acme, R.PAYROLL_ADMIN),
    )
    assert r.status_code == 422


def test_calculated_run_is_labelled_and_history_is_not_relabelled(client, db, acme, stat):  # noqa: F811
    run = calculate(client, stat)
    assert run["statutory_mode"] == "calculated" and run["statutory_validation"] == "unvalidated"
    # Enabling is refused while the approved rule versions are unvalidated; the run is unchanged.
    r = client.post(f"{V}/production", json={"enable": True, "note": "Try it now"}, headers=h(acme, R.COMPANY_ADMIN))
    assert r.status_code == 409
    db.expire_all()
    assert db.get(PayrollRun, run["id"]).statutory_validation == "unvalidated"
    status = client.get(V, headers=stat["cfg"]).json()
    assert status["total"] >= 3 and status["validated"] == 0 and status["ready_for_production"] is False


def test_tenant_isolation_and_rls(client, db, acme, globex):
    admin = h(acme, R.PAYROLL_ADMIN)
    rule = approved_rule(client, acme, "lwf", "MH", LWF_FIXTURE)
    case = lwf_case(client, acme).json()
    run = client.post(f"{C}/rules/{rule}/validation-runs", headers=admin).json()
    v = sign_off(client, acme, rule, run["id"]).json()
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{V}/cases", headers=g).json()["total"] == 0
    assert client.post(f"{C}/rules/{rule}/validation-runs", headers=g).status_code == 404
    assert client.get(f"{C}/rules/{rule}/validation-runs", headers=g).status_code == 404
    assert client.patch(f"{V}/cases/{case['id']}", json={"name": "Hijack"}, headers=g).status_code == 404
    assert sign_off(client, globex, rule, run["id"]).status_code == 404
    assert client.post(f"{C}/validations/{v['id']}/revoke", json={"reason": "Not mine"}, headers=g).status_code == 404
    assert client.get(V, headers=g).json()["rules"] == []
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(StatutoryValidationCase)) == 0
    # Employees and managers cannot read the validation workspace at all.
    for role in (R.EMPLOYEE, R.MANAGER):
        assert client.get(V, headers=h(acme, role)).status_code == 403
        assert client.get(f"{V}/cases", headers=h(acme, role)).status_code == 403
