"""Phase 3 arrears and Full & Final settlement through the API.

Arrears: recalculated from the approved run's stored inputs, four-eyes approval, paid as tagged
adjustments in an open period (never by editing the approved month), optional going-forward
salary, and managed adjustments that only the arrear can cancel.

Settlement: company policy with four-eyes approval, exit notice details, generated clearances
decided by the right people, notice recovery, leave encashment (ledger debited once), gratuity
"unavailable" without an approved rule and calculated with one, HR → finance → final approval by
different people, payout through the payroll run, payment recorded with a reference, ESS view,
statement PDF, reports, and tenant isolation.

The gratuity rule used here is the shipped PENDING-VALIDATION template approved in a test
database only; nothing here asserts it is the law."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.models import (
    Employee,
    LeaveBalanceTransaction,
    LeaveType,
    OffboardingRecord,
    PayrollAdjustment,
    SalaryConfiguration,
)
from app.models.employee import EmployeeStatus
from app.services.role_service import system_role_id
from tests.conftest import auth_headers

P = "/api/v1/payroll"
S = "/api/v1/settlements"
D = Decimal


def h(acme, role):
    return auth_headers(acme.users[role])


def isolate(db, acme):
    me = acme.employees["me"]
    for emp in db.scalars(select(Employee).where(Employee.tenant_id == acme.org.id, Employee.id != me.id)):
        emp.archived_at = emp.created_at
    db.flush()


def declare(client, cfg, period):
    r = client.post(
        f"{P}/periods/{period['id']}/statutory",
        json={"external": True, "note": "Statutory deductions are handled by our accountants."},
        headers=cfg,
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def pay(client, acme):
    cfg = h(acme, R.PAYROLL_ADMIN)
    basic = client.post(
        f"{P}/components",
        json={"name": "Basic", "code": "BASIC", "kind": "earning", "is_basic": True, "statutory_bases": ["basic_da"]},
        headers=cfg,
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
    march = client.post(f"{P}/periods", json={"year": 2026, "month": 3}, headers=cfg).json()
    declare(client, cfg, march)
    return {"cfg": cfg, "march": march, "basic": basic, "hra": hra, "me": me}


def run_period(client, acme, cfg, period, *, approve=True):
    run = client.post(f"{P}/runs", json={"period_id": period["id"]}, headers=cfg).json()
    r = client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=cfg)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval", r.json()
    if approve:
        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=h(acme, R.FINANCE))
        assert r.status_code == 200, r.text
    return r.json()


def only_item(client, cfg, run_id):
    items = client.get(f"{P}/runs/{run_id}/items", headers=cfg).json()["items"]
    assert len(items) == 1
    return client.get(f"{P}/items/{items[0]['id']}", headers=cfg).json()


# --- Arrears ---------------------------------------------------------------------------------


class TestArrears:
    def test_nothing_to_recalculate_without_approved_payroll(self, client, acme, pay):
        r = client.post(
            f"{P}/arrears",
            json={
                "employee_id": str(pay["me"].id),
                "reason_type": "increment",
                "reason": "Annual increment",
                "effective_from": "2026-03-01",
                "revised_lines": [{"component_id": pay["basic"]["id"], "amount": "40000"}],
            },
            headers=pay["cfg"],
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "nothing_to_recalculate"

    def test_backdated_revision_is_paid_through_payroll(self, client, db, acme, pay):
        cfg = pay["cfg"]
        isolate(db, acme)
        march_run = run_period(client, acme, cfg, pay["march"])
        march_item = only_item(client, cfg, march_run["id"])
        assert D(march_item["gross"]) == D("43400.00")
        # The approved month cannot be changed by a backdated salary.
        r = client.post(
            f"{P}/salaries",
            json={
                "employee_id": str(pay["me"].id),
                "effective_from": "2026-03-01",
                "lines": [{"component_id": pay["basic"]["id"], "amount": "40000"}],
            },
            headers=cfg,
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "period_locked"
        r = client.post(
            f"{P}/arrears",
            json={
                "employee_id": str(pay["me"].id),
                "reason_type": "increment",
                "reason": "Increment from March",
                "effective_from": "2026-03-01",
                "apply_going_forward": True,
                "revised_lines": [{"component_id": pay["basic"]["id"], "amount": "40000"}],
            },
            headers=cfg,
        )
        assert r.status_code == 201, r.text
        a = r.json()
        assert a["status"] == "calculated"
        diffs = {ln["code"]: D(ln["difference"]) for ln in a["lines"]}
        assert diffs == {"BASIC": D("9000.00"), "HRA": D("3600.00")}
        assert D(a["total_earnings"]) == D("12600.00") and D(a["net"]) == D("12600.00")
        assert a["periods"][0]["period_id"] == pay["march"]["id"]
        # The approved run item is unchanged.
        assert only_item(client, cfg, march_run["id"])["gross"] == march_item["gross"]

        aid = a["id"]
        assert client.post(f"{P}/arrears/{aid}/submit", json={}, headers=cfg).status_code == 409  # validate first
        assert client.post(f"{P}/arrears/{aid}/validate", json={}, headers=cfg).json()["status"] == "validated"
        assert client.post(f"{P}/arrears/{aid}/submit", json={}, headers=cfg).json()["status"] == "pending_approval"
        assert client.post(f"{P}/arrears/{aid}/decision", json={"action": "approve"}, headers=cfg).status_code == 403
        r = client.post(f"{P}/arrears/{aid}/decision", json={"action": "approve"}, headers=h(acme, R.FINANCE))
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "approved"
        # Going forward: a new salary configuration from the first unlocked day.
        cfgs = db.scalars(
            select(SalaryConfiguration.effective_from).where(SalaryConfiguration.employee_id == pay["me"].id)
        ).all()
        assert date(2026, 4, 1) in cfgs

        april = client.post(f"{P}/periods", json={"year": 2026, "month": 4}, headers=cfg).json()
        declare(client, cfg, april)
        r = client.post(f"{P}/arrears/{aid}/include", json={"period_id": pay["march"]["id"]}, headers=cfg)
        assert r.status_code == 409 and r.json()["error"]["code"] == "period_locked"
        r = client.post(f"{P}/arrears/{aid}/include", json={"period_id": april["id"]}, headers=cfg)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "included_in_payroll"
        again = client.post(f"{P}/arrears/{aid}/include", json={"period_id": april["id"]}, headers=cfg)
        assert again.status_code == 409
        adjs = db.scalars(select(PayrollAdjustment).where(PayrollAdjustment.source_id == a["id"])).all()
        assert sorted(x.amount for x in adjs) == [D("3600.00"), D("9000.00")]
        assert {x.source for x in adjs} == {"arrears"}
        basic_adj = next(x for x in adjs if x.amount == D("9000.00"))
        assert basic_adj.statutory_bases == ["basic_da"]  # Phase 2 tags carried for the month it is paid
        r = client.post(f"{P}/adjustments/{basic_adj.id}/cancel", json={}, headers=cfg)
        assert r.status_code == 409 and r.json()["error"]["code"] == "managed_adjustment"

        april_run = run_period(client, acme, cfg, april)
        item = only_item(client, cfg, april_run["id"])
        assert D(item["gross"]) == D("56000.00") + D("12600.00")  # revised April salary + arrears
        r = client.post(
            f"{P}/runs/{april_run['id']}/payments", json={"status": "paid", "reference": "UTR-APR"}, headers=cfg
        )
        assert r.status_code == 200, r.text
        assert client.get(f"{P}/arrears/{aid}", headers=cfg).json()["status"] == "paid"

    def test_cancel_before_payroll_and_access(self, client, db, acme, globex, pay):
        cfg = pay["cfg"]
        isolate(db, acme)
        run_period(client, acme, cfg, pay["march"])
        a = client.post(
            f"{P}/arrears",
            json={
                "employee_id": str(pay["me"].id),
                "reason_type": "allowance_correction",
                "reason": "HRA fix",
                "effective_from": "2026-03-01",
                "revised_lines": [{"component_id": pay["hra"]["id"], "percent": "50"}],
            },
            headers=cfg,
        ).json()
        assert {ln["code"]: D(ln["difference"]) for ln in a["lines"]} == {"HRA": D("3100.00")}
        assert client.get(f"{P}/arrears/{a['id']}", headers=h(acme, R.EMPLOYEE)).status_code == 403
        assert (
            client.get(f"{P}/arrears/{a['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404
        )
        r = client.post(f"{P}/arrears/{a['id']}/cancel", json={"comment": "Duplicate"}, headers=cfg)
        assert r.json()["status"] == "cancelled"


# --- Full & Final ------------------------------------------------------------------------------


def policy(client, db, acme):
    body = {
        "name": "Exit policy 2026",
        "effective_from": "2026-01-01",
        "params": {
            "default_notice_days": 30,
            "recover_notice_shortfall_for": ["resignation"],
            "notice_wage_bases": ["basic_da"],
            "notice_divisor_kind": "fixed",
            "notice_divisor": "30",
            "clearance_departments": [
                {
                    "key": "it",
                    "name": "IT",
                    "role_ids": [system_role_id(db, R.HR_EXECUTIVE)],
                    "items": ["Laptop returned"],
                    "checks": ["assets", "loans"],
                },
                {"key": "manager", "name": "Reporting manager", "manager_clears": True},
            ],
        },
    }
    r = client.post(f"{S}/policies", json=body, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert client.post(f"{S}/policies/{pid}/submit", headers=h(acme, R.HR_ADMIN)).status_code == 200
    r = client.post(f"{S}/policies/{pid}/decision", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 403  # the author cannot approve
    r = client.post(f"{S}/policies/{pid}/decision", json={"approve": True, "note": "OK"}, headers=h(acme, R.FINANCE))
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    return r.json()


def encashment_setup(client, db, acme):
    me = acme.employees["me"]
    lt = LeaveType(tenant_id=acme.org.id, name="Earned leave", code="EL", is_paid=True)
    db.add(lt)
    db.flush()
    db.add(
        LeaveBalanceTransaction(
            tenant_id=acme.org.id,
            employee_id=me.id,
            leave_type_id=lt.id,
            kind="adjustment",
            days=D("10"),
            effective_date=date(2026, 1, 1),
            note="Opening",
        )
    )
    db.flush()
    r = client.post(
        "/api/v1/leave/encashment/policies",
        json={
            "leave_type_id": str(lt.id),
            "effective_from": "2026-01-01",
            "on_exit": True,
            "max_days_exit": "30",
            "wage_bases": ["basic_da"],
            "divisor_kind": "fixed",
            "divisor": "30",
        },
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    client.post(f"/api/v1/leave/encashment/policies/{pid}/submit", headers=h(acme, R.HR_ADMIN))
    r = client.post(
        f"/api/v1/leave/encashment/policies/{pid}/decision", json={"approve": True}, headers=h(acme, R.FINANCE)
    )
    assert r.json()["status"] == "approved", r.text
    return lt


@pytest.fixture
def leaver(client, db, acme, pay):
    me = acme.employees["me"]
    me.date_of_joining = date(2019, 1, 1)
    me.status = EmployeeStatus.ON_NOTICE
    rec = OffboardingRecord(
        tenant_id=acme.org.id, employee_id=me.id, exit_date=date(2026, 3, 20), reason_category="resignation"
    )
    db.add(rec)
    db.flush()
    policy(client, db, acme)
    lt = encashment_setup(client, db, acme)
    r = client.patch(
        f"/api/v1/exits/{rec.id}",
        json={"resignation_date": "2026-02-21", "notice_date": "2026-02-21", "notice_required_days": 60},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 200, r.text
    assert r.json()["policy_notice_days"] == 30
    return {"record": rec, "leave_type": lt}


def clear_all(client, acme, record_id):
    r = client.post(f"/api/v1/exits/{record_id}/clearances", headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    cl = {c["department_key"]: c for c in r.json()}
    assert set(cl) == {"it", "manager"}
    # The manager cannot clear IT; IT cannot clear before ticking its checklist.
    r = client.post(
        f"/api/v1/clearances/{cl['it']['id']}/decision", json={"action": "clear"}, headers=h(acme, R.MANAGER)
    )
    assert r.status_code == 403
    r = client.post(
        f"/api/v1/clearances/{cl['it']['id']}/decision", json={"action": "clear"}, headers=h(acme, R.HR_EXECUTIVE)
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "checklist"
    r = client.post(
        f"/api/v1/clearances/{cl['it']['id']}/decision",
        json={"action": "clear", "checklist": {"i0": True}},
        headers=h(acme, R.HR_EXECUTIVE),
    )
    assert r.status_code == 200 and r.json()["status"] == "cleared", r.text
    r = client.post(
        f"/api/v1/clearances/{cl['manager']['id']}/decision", json={"action": "clear"}, headers=h(acme, R.MANAGER)
    )
    assert r.status_code == 200, r.text


class TestSettlement:
    def test_full_lifecycle(self, client, db, acme, pay, leaver):
        cfg, rec = pay["cfg"], leaver["record"]
        r = client.post(
            S, json={"offboarding_record_id": str(rec.id), "payout_period_id": pay["march"]["id"]}, headers=cfg
        )
        assert r.status_code == 201, r.text
        s = r.json()
        codes = {m["code"] for m in s["messages"]}
        assert {"gratuity_unavailable", "clearance_pending"} <= codes
        items = {i["code"]: i for i in s["items"]}
        # Notice: 60 required, 28 served (21 Feb – 20 Mar), shortfall 32 × 31000/30.
        assert D(items["NOTICE_RECOVERY"]["amount"]) == D("33066.67")
        assert items["NOTICE_RECOVERY"]["category"] == "deduction"
        assert D(items["LEAVE_ENC"]["amount"]) == D("10333.33")  # 10 days × 31000/30
        assert items["GRATUITY"]["category"] == "info" and D(items["GRATUITY"]["amount"]) == 0
        assert client.post(S, json={"offboarding_record_id": str(rec.id)}, headers=cfg).status_code == 409

        # Gratuity becomes available once a rule is approved by a second person.
        rule = client.post(f"{P}/compliance/templates/gratuity-pga-1972/import", headers=cfg).json()
        assert rule["status"] == "draft" and rule["unconfirmed"]
        client.post(f"{P}/compliance/rules/{rule['id']}/submit", headers=cfg)
        r = client.post(
            f"{P}/compliance/rules/{rule['id']}/decision",
            json={"approve": True, "note": "Test DB"},
            headers=h(acme, R.FINANCE),
        )
        assert r.status_code == 200, r.text
        clear_all(client, acme, rec.id)
        s = client.post(f"{S}/{s['id']}/calculate", json={}, headers=cfg).json()
        items = {i["code"]: i for i in s["items"]}
        # 1 Jan 2019 – 20 Mar 2026: 7 completed years (2 months is not over 6): 31000 × 15 × 7 ÷ 26.
        assert D(items["GRATUITY"]["amount"]) == D("125192") and items["GRATUITY"]["category"] == "earning"
        assert "clearance_pending" not in {m["code"] for m in s["messages"]}
        assert D(s["net_before_statutory"]) == D("125192") + D("10333.33") - D("33066.67")

        # Separation of duties: calculator ≠ HR reviewer ≠ finance ≠ final approver.
        sid = s["id"]
        assert client.post(f"{S}/{sid}/finance-approval", json={}, headers=h(acme, R.FINANCE)).status_code == 409
        r = client.post(f"{S}/{sid}/hr-review", json={"comment": "Checked"}, headers=h(acme, R.HR_ADMIN))
        assert r.status_code == 200 and r.json()["status"] == "hr_reviewed", r.text
        gid = next(i["id"] for i in r.json()["items"] if i["code"] == "GRATUITY")
        r = client.post(
            f"{S}/{sid}/items/{gid}/exemption",
            json={"taxable_amount": "0", "reason": "Exempt per approver's legal review"},
            headers=h(acme, R.FINANCE),
        )
        assert r.status_code == 200, r.text
        assert client.post(f"{S}/{sid}/finance-approval", json={}, headers=h(acme, R.FINANCE)).status_code == 200
        r = client.post(f"{S}/{sid}/approve", json={}, headers=h(acme, R.FINANCE))
        assert r.status_code == 403  # the finance approver cannot also give final approval
        r = client.post(f"{S}/{sid}/approve", json={}, headers=h(acme, R.COMPANY_ADMIN))
        assert r.status_code == 200 and r.json()["status"] == "approved", r.text

        adjs = db.scalars(select(PayrollAdjustment).where(PayrollAdjustment.period_id == pay["march"]["id"])).all()
        by_label = {a.label: a for a in adjs}
        grat = next(a for a in adjs if a.label == "Gratuity")
        assert grat.taxable is False and grat.statutory_bases == []
        assert any(a.source == "leave_encashment" for a in adjs)
        assert next(a for a in adjs if a.label == "Notice period shortfall").kind == "deduction"
        assert len(by_label) == len(adjs)
        debit = db.scalar(
            select(func.sum(LeaveBalanceTransaction.days)).where(LeaveBalanceTransaction.kind == "encashment")
        )
        assert debit == D("-10")

        # Payout through payroll; payment recorded with a reference.
        isolate(db, acme)
        run = run_period(client, acme, cfg, pay["march"])
        item = only_item(client, cfg, run["id"])
        labels = {ln["name"] for ln in item["lines"]}
        assert {"Gratuity", "Notice period shortfall"} <= labels
        d = client.get(f"{S}/{sid}", headers=cfg).json()
        assert d["status"] == "payment_processing" and d["payroll_item"]["id"] == item["id"]
        r = client.post(f"{S}/{sid}/close", json={}, headers=cfg)
        assert r.status_code == 409  # not paid yet
        r = client.post(f"{P}/runs/{run['id']}/payments", json={"status": "paid", "reference": "UTR-FNF"}, headers=cfg)
        assert r.status_code == 200, r.text
        d = client.get(f"{S}/{sid}", headers=cfg).json()
        assert d["status"] == "paid" and d["payment_reference"] == "UTR-FNF"
        assert client.post(f"{S}/{sid}/close", json={}, headers=cfg).json()["status"] == "closed"

        # ESS, statement and reports.
        mine = client.get(f"{S}/mine", headers=h(acme, R.EMPLOYEE)).json()
        assert [x["id"] for x in mine] == [sid]
        pdf = client.get(f"{S}/{sid}/statement", headers=h(acme, R.EMPLOYEE))
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        rep = client.get(f"{S}/reports/paid_settlements", headers=cfg).json()
        assert rep["total"] == 1
        assert client.get(f"{S}/reports/gratuity", params={"format": "csv"}, headers=cfg).status_code == 200

    def test_reject_reopen_cancel(self, client, db, acme, pay, leaver):
        cfg, rec = pay["cfg"], leaver["record"]
        clear_all(client, acme, rec.id)
        s = client.post(
            S, json={"offboarding_record_id": str(rec.id), "payout_period_id": pay["march"]["id"]}, headers=cfg
        ).json()
        sid = s["id"]
        r = client.post(
            f"{S}/{sid}/items",
            json={
                "category": "deduction",
                "code": "LAPTOP",
                "label": "Laptop damage",
                "amount": "1000",
                "reason": "Damage",
                "kind": "asset_recovery",
            },
            headers=cfg,
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "not_allowed"  # the policy forbids it
        r = client.post(
            f"{S}/{sid}/items",
            json={
                "category": "earning",
                "code": "BONUS",
                "label": "Retention bonus",
                "amount": "5000",
                "reason": "Agreed in exit interview",
            },
            headers=cfg,
        )
        assert r.status_code == 201, r.text
        assert any(i["manual"] and i["reason"] for i in r.json()["items"])
        client.post(f"{S}/{sid}/hr-review", json={}, headers=h(acme, R.HR_ADMIN))
        r = client.post(f"{S}/{sid}/reject", json={"reason": "Recheck the notice period"}, headers=h(acme, R.FINANCE))
        assert r.json()["status"] == "draft"
        s = client.post(f"{S}/{sid}/calculate", json={}, headers=cfg).json()
        assert any(i["code"] == "BONUS" for i in s["items"])  # manual items survive recalculation
        client.post(f"{S}/{sid}/hr-review", json={}, headers=h(acme, R.HR_ADMIN))
        client.post(f"{S}/{sid}/finance-approval", json={}, headers=h(acme, R.FINANCE))
        assert client.post(f"{S}/{sid}/approve", json={}, headers=h(acme, R.COMPANY_ADMIN)).status_code == 200
        n = db.scalar(
            select(func.count()).where(
                PayrollAdjustment.status == "pending", PayrollAdjustment.period_id == pay["march"]["id"]
            )
        )
        assert n >= 2
        r = client.post(f"{S}/{sid}/reopen", json={"reason": "Wrong encashment days"}, headers=h(acme, R.FINANCE))
        assert r.status_code == 200 and r.json()["status"] == "calculated", r.text
        n = db.scalar(
            select(func.count()).where(
                PayrollAdjustment.status == "pending", PayrollAdjustment.period_id == pay["march"]["id"]
            )
        )
        assert n == 0
        balance = db.scalar(
            select(func.sum(LeaveBalanceTransaction.days)).where(
                LeaveBalanceTransaction.leave_type_id == leaver["leave_type"].id
            )
        )
        assert balance == D("10")  # the encashment debit was credited back
        r = client.post(f"{S}/{sid}/cancel", json={"reason": "Employee withdrew resignation"}, headers=cfg)
        assert r.json()["status"] == "cancelled"
        assert client.post(S, json={"offboarding_record_id": str(rec.id)}, headers=cfg).status_code == 201

    def test_access_and_isolation(self, client, db, acme, globex, pay, leaver):
        cfg, rec = pay["cfg"], leaver["record"]
        s = client.post(S, json={"offboarding_record_id": str(rec.id)}, headers=cfg).json()
        assert client.get(f"{S}/{s['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404
        assert client.get(S, headers=h(acme, R.MANAGER)).status_code == 403
        assert client.get(f"{S}/{s['id']}", headers=h(acme, R.MANAGER)).status_code == 404
        # Draft settlements are not shown to the employee; calculated ones are.
        assert client.get(f"{S}/{s['id']}", headers=h(acme, R.EMPLOYEE)).status_code == 200
        assert client.post(f"{S}/{s['id']}/approve", json={}, headers=h(acme, R.EMPLOYEE)).status_code == 403
        r = client.post(
            S, json={"offboarding_record_id": str(rec.id)}, headers=auth_headers(globex.users[R.COMPANY_ADMIN])
        )
        assert r.status_code == 404
