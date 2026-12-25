"""Phase 3 loans and salary advances through the API: types, eligibility, the configured approval
stages (no self-approval, no two stages by one person), disbursement only with a reference and
idempotency, recovery by payroll after statutory deductions (ledger written once, on run
approval), manual repayment and closure, reversal, separation of loans and advances, and access
control and tenant isolation."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import Employee, EmployeeLoan, LoanTransaction
from tests.conftest import auth_headers

P = "/api/v1/payroll"
L = "/api/v1/loans"
A = "/api/v1/advances"


def h(acme, role):
    return auth_headers(acme.users[role])


@pytest.fixture
def pay(client, acme):
    """Basic 31,000 + HRA 40 % for Esha from January 2026 and the March 2026 period."""
    cfg = h(acme, R.PAYROLL_ADMIN)
    basic = client.post(
        f"{P}/components", json={"name": "Basic", "code": "BASIC", "kind": "earning", "is_basic": True}, headers=cfg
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
    me = acme.employees["me"]
    r = client.post(
        f"{P}/salaries",
        json={
            "employee_id": str(me.id),
            "effective_from": "2026-01-01",
            "lines": [{"component_id": basic["id"], "amount": "31000"}, {"component_id": hra["id"]}],
        },
        headers=cfg,
    )
    assert r.status_code == 201, r.text
    period = client.post(f"{P}/periods", json={"year": 2026, "month": 3}, headers=cfg).json()
    # Manual statutory mode: the company declares PF/ESI/PT/TDS are handled outside the product.
    r = client.post(
        f"{P}/periods/{period['id']}/statutory",
        json={"external": True, "note": "Statutory deductions are handled by our accountants."},
        headers=cfg,
    )
    assert r.status_code == 200, r.text
    return {"cfg": cfg, "period": period, "basic": basic, "hra": hra, "me": me}


def loan_type(client, acme, prefix=L, **kw):
    body = {
        "kind": "loan" if prefix == L else "advance",
        "code": "PERS" if prefix == L else "ADV",
        "name": "Personal loan" if prefix == L else "Salary advance",
        "max_amount": "100000",
        "max_installments": 12,
        "approval_stages": [{"name": "Manager", "approver": "manager"}, {"name": "Finance", "approver": "permission"}],
        **kw,
    }
    r = client.post(f"{prefix}/types", json=body, headers=h(acme, R.PAYROLL_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()


def applied(client, acme, t, prefix=L, amount="12000", installments=3):
    emp = h(acme, R.EMPLOYEE)
    r = client.post(
        prefix,
        json={
            "loan_type_id": t["id"],
            "requested_amount": amount,
            "purpose": "Medical bills",
            "preferred_installments": installments,
        },
        headers=emp,
    )
    assert r.status_code == 201, r.text
    loan = r.json()
    assert loan["status"] == "draft"
    r = client.post(f"{prefix}/{loan['id']}/submit", headers=emp)
    assert r.status_code == 200, r.text
    return r.json()


def approved(client, acme, t, prefix=L, **kw):
    loan = applied(client, acme, t, prefix, **kw)
    r = client.post(f"{prefix}/{loan['id']}/decision", json={"action": "approve"}, headers=h(acme, R.MANAGER))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "under_approval"
    r = client.post(f"{prefix}/{loan['id']}/decision", json={"action": "approve"}, headers=h(acme, R.FINANCE))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    return r.json()


def disbursed(client, acme, t, prefix=L, **kw):
    loan = approved(client, acme, t, prefix, **kw)
    r = client.post(
        f"{prefix}/{loan['id']}/disbursement",
        json={
            "amount": loan["approved_amount"],
            "disbursed_on": "2026-02-20",
            "method": "bank_transfer",
            "reference": "UTR-DISB-1",
            "first_recovery_month": "2026-03-01",
            "idempotency_key": "disb-0001",
        },
        headers=h(acme, R.FINANCE),
    )
    assert r.status_code == 200, r.text
    return r.json()


def isolate(db, acme):
    """Only Esha is in payroll (everyone else archived) so runs calculate cleanly."""
    me = acme.employees["me"]
    for emp in db.scalars(select(Employee).where(Employee.tenant_id == acme.org.id, Employee.id != me.id)):
        emp.archived_at = emp.created_at
    db.flush()


def approved_run(client, acme, pay):
    cfg = pay["cfg"]
    run = client.post(f"{P}/runs", json={"period_id": pay["period"]["id"]}, headers=cfg).json()
    r = client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=cfg)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval", r.json()
    r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=h(acme, R.FINANCE))
    assert r.status_code == 200, r.text
    return r.json()


def item_of(client, pay, run_id):
    items = client.get(f"{P}/runs/{run_id}/items", headers=pay["cfg"]).json()["items"]
    assert len(items) == 1
    return client.get(f"{P}/items/{items[0]['id']}", headers=pay["cfg"]).json()


class TestApplication:
    def test_eligibility_explains_each_check(self, client, acme, pay):
        t = loan_type(client, acme, max_amount="5000")
        r = client.post(
            f"{L}/eligibility",
            json={"loan_type_id": t["id"], "requested_amount": "12000", "purpose": "Test", "preferred_installments": 3},
            headers=h(acme, R.EMPLOYEE),
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["eligible"] is False
        assert any(c["check"] == "maximum_amount" and not c["passed"] for c in out["checks"])
        # An ineligible application can be drafted but not submitted.
        loan = client.post(
            L,
            json={"loan_type_id": t["id"], "requested_amount": "12000", "purpose": "Test", "preferred_installments": 3},
            headers=h(acme, R.EMPLOYEE),
        ).json()
        r = client.post(f"{L}/{loan['id']}/submit", headers=h(acme, R.EMPLOYEE))
        assert r.status_code == 422 and r.json()["error"]["code"] == "not_eligible"

    def test_stages_and_separation_of_duties(self, client, acme, pay):
        t = loan_type(client, acme)
        loan = applied(client, acme, t)
        # Finance cannot jump the manager stage; the employee cannot decide their own application.
        assert (
            client.post(f"{L}/{loan['id']}/decision", json={"action": "approve"}, headers=h(acme, R.EMPLOYEE))
        ).status_code == 403
        r = client.post(f"{L}/{loan['id']}/decision", json={"action": "approve"}, headers=h(acme, R.FINANCE))
        assert r.status_code == 403
        r = client.post(f"{L}/{loan['id']}/decision", json={"action": "approve"}, headers=h(acme, R.MANAGER))
        assert r.json()["status"] == "under_approval"
        r = client.post(f"{L}/{loan['id']}/decision", json={"action": "reject"}, headers=h(acme, R.FINANCE))
        assert r.status_code == 422  # a rejection needs a reason
        r = client.post(
            f"{L}/{loan['id']}/decision",
            json={"action": "approve", "approved_amount": "10000", "installments": 2},
            headers=h(acme, R.FINANCE),
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "approved" and Decimal(r.json()["approved_amount"]) == Decimal("10000")
        assert [x["action"] for x in r.json()["history"]][:2] == ["created", "submitted"]

    def test_advance_and_loan_are_separate(self, client, acme, pay):
        lt = loan_type(client, acme)
        at = loan_type(client, acme, A, max_installments=3, max_amount="20000")
        assert [x["id"] for x in client.get(f"{A}/types", headers=h(acme, R.EMPLOYEE)).json()] == [at["id"]]
        loan = applied(client, acme, lt)
        assert client.get(f"{A}/{loan['id']}", headers=h(acme, R.EMPLOYEE)).status_code == 404
        r = client.post(
            A,
            json={"loan_type_id": lt["id"], "requested_amount": "1000", "purpose": "Wrong type"},
            headers=h(acme, R.EMPLOYEE),
        )
        assert r.status_code == 404
        r = client.post(
            f"{A}/types",
            json={
                "kind": "loan",
                "code": "ADV2",
                "name": "Advance with interest",
                "interest_method": "simple",
                "annual_interest_rate": "10",
            },
            headers=h(acme, R.PAYROLL_ADMIN),
        )
        assert r.status_code == 422  # advances are interest-free whatever kind the body claims

    def test_access_and_isolation(self, client, acme, globex, pay):
        t = loan_type(client, acme)
        loan = applied(client, acme, t)
        assert client.get(f"{L}/{loan['id']}", headers=h(acme, R.HR_EXECUTIVE)).status_code == 404
        assert client.get(f"{L}/{loan['id']}", headers=h(acme, R.MANAGER)).status_code == 200  # reporting line
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{L}/{loan['id']}", headers=other).status_code == 404
        assert client.get(L, headers=other).json()["total"] == 0
        assert (
            client.post(
                f"{L}/types", json={"kind": "loan", "code": "X1", "name": "Nope"}, headers=h(acme, R.EMPLOYEE)
            ).status_code
            == 403
        )
        # Someone else's employee id in the body is refused for a self-service applicant.
        r = client.post(
            L,
            json={
                "loan_type_id": t["id"],
                "employee_id": str(acme.employees["outsider"].id),
                "requested_amount": "1000",
                "purpose": "For someone else",
            },
            headers=h(acme, R.EMPLOYEE),
        )
        assert r.status_code == 403


class TestDisbursementAndRecovery:
    def test_disbursement_needs_reference_and_is_idempotent(self, client, db, acme, pay):
        t = loan_type(client, acme)
        loan = approved(client, acme, t)
        fin = h(acme, R.FINANCE)
        body = {
            "amount": "12000",
            "disbursed_on": "2026-02-20",
            "method": "bank_transfer",
            "reference": "UTR-9",
            "first_recovery_month": "2026-03-01",
            "idempotency_key": "key-00001",
        }
        assert (
            client.post(f"{L}/{loan['id']}/disbursement", json={**body, "reference": ""}, headers=fin).status_code
            == 422
        )
        r1 = client.post(f"{L}/{loan['id']}/disbursement", json=body, headers=fin)
        r2 = client.post(f"{L}/{loan['id']}/disbursement", json=body, headers=fin)
        assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
        assert r1.json()["status"] == "disbursed" and len(r1.json()["schedule"]) == 3
        n = db.scalar(select(func.count()).where(LoanTransaction.loan_id == loan["id"]))
        assert n == 1  # the retry did not disburse twice
        assert Decimal(r1.json()["principal_outstanding"]) == Decimal("12000")

    def test_payroll_recovers_once_on_approval(self, client, db, acme, pay):
        t = loan_type(client, acme)
        loan = disbursed(client, acme, t)
        isolate(db, acme)
        run = approved_run(client, acme, pay)
        item = item_of(client, pay, run["id"])
        rec = [ln for ln in item["lines"] if ln.get("loan_id")]
        assert len(rec) == 1 and Decimal(rec[0]["amount"]) == Decimal("4000.00")
        assert Decimal(item["net"]) == Decimal("43400.00") - Decimal("4000.00")
        detail = client.get(f"{L}/{loan['id']}", headers=h(acme, R.FINANCE)).json()
        assert Decimal(detail["principal_outstanding"]) == Decimal("8000.00")
        kinds = [x["kind"] for x in detail["transactions"]]
        assert kinds.count("payroll_recovery") == 1
        assert detail["schedule"][0]["status"] == "recovered"
        # The employee sees their own loan and its recovery.
        mine = client.get(L, params={"mine": True}, headers=h(acme, R.EMPLOYEE)).json()
        assert mine["total"] == 1

    def test_protected_net_defers_recovery(self, client, db, acme, pay):
        t = loan_type(client, acme, min_net_pay_percent="80", shortfall_policy="defer")
        disbursed(client, acme, t)
        isolate(db, acme)
        cfg = pay["cfg"]
        # A 5,000 deduction this month leaves 38,400; 80 % of 43,400 gross (34,720) must stay, so 4,000 cannot.
        r = client.post(
            f"{P}/adjustments",
            json={
                "employee_id": str(pay["me"].id),
                "period_id": pay["period"]["id"],
                "kind": "deduction",
                "label": "Canteen",
                "amount": "5000",
                "reason": "Canteen dues",
            },
            headers=cfg,
        )
        assert r.status_code == 201, r.text
        run = client.post(f"{P}/runs", json={"period_id": pay["period"]["id"]}, headers=cfg).json()
        client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=cfg)
        item = item_of(client, pay, run["id"])
        assert not [ln for ln in item["lines"] if ln.get("loan_id")]
        assert any(m["code"] == "loan_recovery_deferred" for m in item["messages"])

    def test_manual_repayment_closure_and_reversal(self, client, db, acme, pay):
        t = loan_type(client, acme)
        loan = disbursed(client, acme, t)
        admin = h(acme, R.PAYROLL_ADMIN)
        r = client.post(
            f"{L}/{loan['id']}/repayments",
            json={"amount": "2000", "paid_on": "2026-02-25", "reference": "RCPT-1", "idempotency_key": "repay-0001"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        assert Decimal(r.json()["principal_outstanding"]) == Decimal("10000.00")
        again = client.post(
            f"{L}/{loan['id']}/repayments",
            json={"amount": "2000", "paid_on": "2026-02-25", "reference": "RCPT-1", "idempotency_key": "repay-0001"},
            headers=admin,
        )
        assert Decimal(again.json()["principal_outstanding"]) == Decimal("10000.00")  # not applied twice
        txn = next(x for x in r.json()["transactions"] if x["kind"] == "manual_repayment")
        r = client.post(
            f"{L}/{loan['id']}/reversals",
            json={"transaction_id": txn["id"], "reason": "Cheque bounced"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        assert Decimal(r.json()["principal_outstanding"]) == Decimal("12000.00")
        closure = Decimal(r.json()["closure_amount"])
        r = client.post(
            f"{L}/{loan['id']}/repayments",
            json={"amount": str(closure), "paid_on": "2026-02-26", "reference": "RCPT-2", "close": True},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "closed" and Decimal(r.json()["principal_outstanding"]) == 0
        assert db.get(EmployeeLoan, loan["id"]).status == "closed"
