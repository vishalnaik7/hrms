"""Payroll: the deterministic Decimal engine, and the run workflow — duplicate prevention,
statutory gating (external declaration), separation of duties, input-change detection,
locking, payslips, payment recording, adjustments, permissions and tenant isolation."""

import io
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, PayrollRun, Payslip
from app.services import payroll_service
from app.services.payroll_engine import Adjustment, ComponentLine, PayInputs, Segment, calculate, round_money
from app.services.role_service import system_role_id
from tests.conftest import auth_headers

P = "/api/v1/payroll"
MARCH = [date(2026, 3, 1) + timedelta(days=i) for i in range(31)]


def line(code, amount=None, *, kind="earning", calc="fixed", percent=None, prorated=True, basic=False, statutory=False):
    return ComponentLine(
        code=code,
        name=code.title(),
        kind=kind,
        calculation=calc,
        amount=Decimal(amount) if amount is not None else None,
        percent=Decimal(percent) if percent is not None else None,
        prorated=prorated,
        is_basic=basic,
        is_statutory=statutory,
    )


def inputs(*segments, **kw):
    base = dict(
        employee_id="e1",
        currency="INR",
        rounding="half_up",
        period_start=MARCH[0],
        period_end=MARCH[-1],
        day_weights={d: Decimal(1) for d in MARCH},
        employment_start=MARCH[0],
        employment_end=MARCH[-1],
        segments=segments
        or (
            Segment(
                MARCH[0],
                MARCH[-1],
                "s1",
                (
                    line("BASIC", "31000", basic=True),
                    line("HRA", calc="percent_of_basic", percent="40"),
                    line("TRAVEL", "1600", prorated=False),
                ),
            ),
        ),
    )
    base.update(kw)
    return PayInputs(**base)


class TestEngine:
    def amounts(self, result):
        return {ln["code"]: Decimal(ln["amount"]) for ln in result.lines}

    def test_full_month(self):
        r = calculate(inputs())
        assert self.amounts(r) == {
            "BASIC": Decimal("31000.00"),
            "HRA": Decimal("12400.00"),
            "TRAVEL": Decimal("1600.00"),
        }
        assert r.gross == Decimal("45000.00") and r.net == r.gross and r.status == "ok"

    def test_unpaid_days_reduce_only_prorated_components(self):
        r = calculate(inputs(unpaid_days={MARCH[9]: Decimal(1), MARCH[10]: Decimal("0.5")}))
        a = self.amounts(r)
        assert a["BASIC"] == Decimal("29500.00")  # 31000 × 29.5 / 31
        assert a["HRA"] == Decimal("11800.00")
        assert a["TRAVEL"] == Decimal("1600.00")  # not prorated
        assert r.unpaid_days == Decimal("1.50") and r.payable_days == Decimal("29.50")

    def test_mid_month_joiner(self):
        r = calculate(inputs(employment_start=date(2026, 3, 17)))
        assert self.amounts(r)["BASIC"] == Decimal("15000.00")  # 15 of 31 days
        assert self.amounts(r)["TRAVEL"] == Decimal("774.19")  # non-prorated still bounded by employment

    def test_salary_change_mid_period(self):
        r = calculate(
            inputs(
                Segment(MARCH[0], date(2026, 3, 15), "old", (line("BASIC", "31000", basic=True),)),
                Segment(date(2026, 3, 16), MARCH[-1], "new", (line("BASIC", "62000", basic=True),)),
            )
        )
        assert self.amounts(r)["BASIC"] == Decimal("47000.00")  # 15/31 × 31000 + 16/31 × 62000

    def test_rounding_modes_and_minor_units(self):
        assert round_money(Decimal("10.125"), "INR", "half_up") == Decimal("10.13")
        assert round_money(Decimal("10.125"), "INR", "half_even") == Decimal("10.12")
        assert round_money(Decimal("1000.5"), "JPY") == Decimal("1001")
        assert round_money(Decimal("1.2345"), "KWD") == Decimal("1.235")

    def test_working_days_basis(self):
        weights = {d: Decimal(1 if d.isoweekday() <= 5 else 0) for d in MARCH}  # 22 working days
        r = calculate(
            inputs(day_weights=weights, unpaid_days={date(2026, 3, 2): Decimal(1), date(2026, 3, 7): Decimal(1)})
        )
        # Saturday 7 March has weight 0, so only one day is deducted: 31000 × 21/22.
        assert self.amounts(r)["BASIC"] == Decimal("29590.91")

    def test_overtime_adjustments_and_deductions(self):
        segs = (
            Segment(
                MARCH[0],
                MARCH[-1],
                "s",
                (line("BASIC", "20800", basic=True), line("LOAN", "1000", kind="deduction", prorated=False)),
            ),
        )
        r = calculate(
            inputs(
                *segs,
                overtime_minutes=120,
                overtime_multiplier=Decimal("1.5"),
                adjustments=(Adjustment("a" * 32, "earning", "Bonus", Decimal("500")),),
            )
        )
        a = self.amounts(r)
        assert a["OVERTIME"] == Decimal("300.00")  # 20800 / 208 × 1.5 × 2 h
        assert r.gross == Decimal("21600.00") and r.deductions == Decimal("1000.00")
        assert r.net == Decimal("20600.00")

    def test_statutory_component_is_never_calculated(self):
        segs = (
            Segment(
                MARCH[0],
                MARCH[-1],
                "s",
                (
                    line("BASIC", "30000", basic=True),
                    line("PF", kind="deduction", calc="percent_of_basic", percent="12", statutory=True),
                ),
            ),
        )
        r = calculate(inputs(*segs))
        assert r.status == "error" and "PF" not in self.amounts(r)
        assert r.messages[0]["code"] == "statutory_unsupported"

    def test_negative_net_and_missing_salary_are_errors(self):
        segs = (
            Segment(
                MARCH[0], MARCH[-1], "s", (line("BASIC", "100", basic=True), line("FINE", "500", kind="deduction"))
            ),
        )
        assert calculate(inputs(*segs)).messages[0]["code"] == "negative_net"
        empty = replace(inputs(), segments=())
        assert calculate(empty).status == "error"

    def test_deterministic_and_hashed(self):
        a, b = inputs(), inputs()
        assert calculate(a).lines == calculate(b).lines and a.hash() == b.hash()
        assert a.hash() != inputs(overtime_minutes=1).hash()


# --- Workflow ---------------------------------------------------------------------------


@pytest.fixture
def setup(client, acme):
    """Components, a salary for the employee and the March 2026 period."""
    cfg = auth_headers(acme.users[R.PAYROLL_ADMIN])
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
    return {"basic": basic, "hra": hra, "period": period, "cfg": cfg}


def run_for(client, setup):
    r = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"])
    assert r.status_code == 201, r.text
    run = r.json()
    r = client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=setup["cfg"])
    assert r.status_code == 200, r.text
    return r.json()


def employee_item(client, setup, run_id, acme):
    items = client.get(f"{P}/runs/{run_id}/items", params={"page_size": 200}, headers=setup["cfg"]).json()["items"]
    return next(i for i in items if i["employee"]["id"] == str(acme.employees["me"].id))


class TestRunWorkflow:
    def test_calculation_breakdown_and_errors_for_missing_salary(self, client, acme, setup):
        run = run_for(client, setup)
        assert run["status"] == "needs_review"  # other employees have no salary configuration
        assert run["employee_count"] == run["processed_count"] >= 10
        item = employee_item(client, setup, run["id"], acme)
        assert item["status"] == "ok" and Decimal(item["gross"]) == Decimal("43400.00")
        assert [ln["code"] for ln in item["lines"]] == ["BASIC", "HRA"]
        assert len(item["input_hash"]) == 64
        detail = client.get(f"{P}/items/{item['id']}", headers=setup["cfg"]).json()
        assert detail["input_snapshot"]["segments"][0]["lines"][0]["code"] == "BASIC"
        errors = client.get(f"{P}/runs/{run['id']}/items", params={"status": "error"}, headers=setup["cfg"]).json()
        assert errors["total"] == run["error_count"] > 0
        r = client.post(f"{P}/runs/{run['id']}/submit", json={}, headers=setup["cfg"])
        assert r.status_code == 409 and r.json()["error"]["code"] == "run_has_errors"

    def test_only_one_live_run_per_period(self, client, setup):
        r1 = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"])
        r2 = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"])
        assert r1.status_code == 201 and r2.status_code == 409 and r2.json()["error"]["code"] == "run_exists"
        client.post(f"{P}/runs/{r1.json()['id']}/cancel", json={"comment": "restart"}, headers=setup["cfg"])
        assert (
            client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"]).status_code == 201
        )


@pytest.fixture
def clean_run(client, db, acme, setup):
    """A run where every employee except Esha is excluded (archived), so it calculates cleanly."""
    for key, emp in acme.employees.items():
        if key != "me":
            emp.archived_at = emp.created_at
    for role, user in acme.users.items():
        if role not in (R.EMPLOYEE,):
            from app.models import Employee

            e = db.get(Employee, user.membership.employee_id)
            e.archived_at = e.created_at
    db.flush()
    run = run_for(client, setup)
    assert run["status"] == "pending_approval", run
    return run


class TestApproval:
    def test_statutory_declaration_is_required(self, client, acme, setup, clean_run):
        fin = auth_headers(acme.users[R.FINANCE])
        assert clean_run["approval_blockers"]
        r = client.post(f"{P}/runs/{clean_run['id']}/approve", json={}, headers=fin)
        assert r.status_code == 409 and r.json()["error"]["code"] == "statutory_unsupported"
        bad = client.post(
            f"{P}/periods/{setup['period']['id']}/statutory", json={"external": True, "note": "x"}, headers=setup["cfg"]
        )
        assert bad.status_code == 422  # a meaningful note is required
        ok = client.post(
            f"{P}/periods/{setup['period']['id']}/statutory",
            json={"external": True, "note": "Tax and PF are calculated by our accountants."},
            headers=setup["cfg"],
        )
        assert ok.status_code == 200 and ok.json()["statutory_external"] is True
        r = client.post(f"{P}/runs/{clean_run['id']}/approve", json={}, headers=fin)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "approved" and body["statutory_mode"] == "external" and body["locked_at"]
        assert body["paid_at"] is None  # approval is not payment

    def test_processor_cannot_approve(self, client, db, acme, setup, clean_run):
        client.post(
            f"{P}/periods/{setup['period']['id']}/statutory",
            json={"external": True, "note": "Handled by our external payroll bureau."},
            headers=setup["cfg"],
        )
        # Company Admin holds payroll:approve; still refused when they calculated the run.
        admin = acme.users[R.COMPANY_ADMIN]
        from app.models import Employee

        db.get(Employee, admin.membership.employee_id).archived_at = None
        db.flush()
        r = client.post(f"{P}/runs/{clean_run['id']}/calculate", json={}, headers=auth_headers(admin))
        assert r.status_code == 200
        r = client.post(f"{P}/runs/{clean_run['id']}/approve", json={}, headers=auth_headers(admin))
        assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"

    def test_statutory_component_blocks_approval(self, client, acme, setup, clean_run):
        pf = client.post(
            f"{P}/components",
            json={
                "name": "Provident fund",
                "code": "PF",
                "kind": "deduction",
                "calculation": "percent_of_basic",
                "default_percent": "12",
                "is_statutory": True,
            },
            headers=setup["cfg"],
        ).json()
        client.post(
            f"{P}/salaries",
            json={
                "employee_id": str(acme.employees["me"].id),
                "effective_from": "2026-03-01",
                "lines": [{"component_id": setup["basic"]["id"], "amount": "31000"}, {"component_id": pf["id"]}],
            },
            headers=setup["cfg"],
        )
        run = client.post(f"{P}/runs/{clean_run['id']}/calculate", json={}, headers=setup["cfg"]).json()
        assert run["status"] == "needs_review" and run["error_count"] == 1
        item = employee_item(client, setup, run["id"], acme)
        assert item["messages"][0]["code"] == "statutory_unsupported"
        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=auth_headers(acme.users[R.FINANCE]))
        assert r.status_code == 409

    def test_changed_inputs_require_recalculation(self, client, acme, setup, clean_run):
        client.post(
            f"{P}/periods/{setup['period']['id']}/statutory",
            json={"external": True, "note": "Handled by our external payroll bureau."},
            headers=setup["cfg"],
        )
        client.post(
            f"{P}/adjustments",
            json={
                "employee_id": str(acme.employees["me"].id),
                "period_id": setup["period"]["id"],
                "kind": "earning",
                "label": "Bonus",
                "amount": "1000",
                "reason": "Quarterly bonus",
            },
            headers=setup["cfg"],
        )
        r = client.post(f"{P}/runs/{clean_run['id']}/approve", json={}, headers=auth_headers(acme.users[R.FINANCE]))
        assert r.status_code == 409 and r.json()["error"]["code"] == "inputs_changed"
        run = client.post(f"{P}/runs/{clean_run['id']}/calculate", json={}, headers=setup["cfg"]).json()
        assert Decimal(run["total_net"]) == Decimal("44400.00")
        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=auth_headers(acme.users[R.FINANCE]))
        assert r.status_code == 200


@pytest.fixture
def approved(client, acme, setup, clean_run):
    client.post(
        f"{P}/periods/{setup['period']['id']}/statutory",
        json={"external": True, "note": "Handled by our external payroll bureau."},
        headers=setup["cfg"],
    )
    r = client.post(
        f"{P}/runs/{clean_run['id']}/approve", json={"comment": "Checked"}, headers=auth_headers(acme.users[R.FINANCE])
    )
    assert r.status_code == 200, r.text
    return r.json()


class TestAfterApproval:
    def test_locked_run_cannot_change(self, client, acme, setup, approved):
        rid = approved["id"]
        assert client.post(f"{P}/runs/{rid}/calculate", json={}, headers=setup["cfg"]).status_code == 409
        assert client.post(f"{P}/runs/{rid}/cancel", json={}, headers=setup["cfg"]).status_code == 409
        r = client.post(
            f"{P}/salaries",
            json={
                "employee_id": str(acme.employees["me"].id),
                "effective_from": "2026-03-15",
                "lines": [{"component_id": setup["basic"]["id"], "amount": "1"}],
            },
            headers=setup["cfg"],
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "period_locked"
        r = client.post(
            f"{P}/periods/{setup['period']['id']}/statutory", json={"external": False}, headers=setup["cfg"]
        )
        assert r.status_code == 409
        adj = client.post(
            f"{P}/adjustments",
            json={
                "employee_id": str(acme.employees["me"].id),
                "period_id": setup["period"]["id"],
                "kind": "deduction",
                "label": "Recovery",
                "amount": "10",
                "reason": "Overpaid",
            },
            headers=setup["cfg"],
        )
        assert adj.status_code == 409  # corrections go into a later period

    def test_payslips_only_for_own_employee(self, client, db, acme, factory, approved):
        mine = client.get("/api/v1/payslips/mine", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
        assert len(mine) == 1 and Decimal(mine[0]["net"]) == Decimal("43400.00")
        slip = client.get(f"/api/v1/payslips/{mine[0]['id']}", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
        assert "not calculated by ConnectHiveCRM" in slip["statutory_note"]
        assert slip["content"]["earnings"][0]["code"] == "BASIC"
        assert (
            client.get(f"/api/v1/payslips/{mine[0]['id']}", headers=auth_headers(acme.users[R.MANAGER])).status_code
            == 404
        )
        assert client.get("/api/v1/payslips", headers=auth_headers(acme.users[R.MANAGER])).status_code == 403
        assert (
            client.get(f"/api/v1/payslips/{mine[0]['id']}", headers=auth_headers(acme.users[R.FINANCE])).status_code
            == 200
        )
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "payroll.payslip_viewed"))

    def test_payment_recording(self, client, acme, setup, approved):
        rid = approved["id"]
        r = client.post(f"{P}/runs/{rid}/payments", json={"status": "paid"}, headers=setup["cfg"])
        assert r.status_code == 422  # a reference is required
        r = client.post(
            f"{P}/runs/{rid}/payments", json={"status": "processing", "note": "Bank file sent"}, headers=setup["cfg"]
        )
        assert r.json()["status"] == "payment_processing"
        r = client.post(
            f"{P}/runs/{rid}/payments", json={"status": "paid", "reference": "UTR123"}, headers=setup["cfg"]
        )
        assert r.json()["status"] == "paid" and r.json()["paid_at"]
        item = employee_item(client, setup, rid, acme)
        assert item["payment_status"] == "paid" and item["payment_reference"] == "UTR123"
        history = [h["action"] for h in client.get(f"{P}/runs/{rid}/history", headers=setup["cfg"]).json()]
        assert history[-3:] == ["approved", "payment_processing", "payment_paid"]

    def test_export_is_audited(self, client, db, setup, approved):
        r = client.get(f"{P}/runs/{approved['id']}/export.csv", headers=setup["cfg"])
        assert r.status_code == 200 and "BASIC" in r.text.splitlines()[0]
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "payroll.run_exported"))


class TestAccess:
    @pytest.mark.parametrize("role", [R.EMPLOYEE, R.MANAGER, R.HR_ADMIN, R.HR_EXECUTIVE])
    def test_payroll_data_is_restricted(self, client, acme, role):
        assert client.get(f"{P}/runs", headers=auth_headers(acme.users[role])).status_code == 403
        assert (
            client.get(f"{P}/salaries/{acme.employees['me'].id}", headers=auth_headers(acme.users[role])).status_code
            == 403
        )

    def test_finance_cannot_process_and_payroll_admin_cannot_approve(self, client, acme, setup):
        fin = auth_headers(acme.users[R.FINANCE])
        assert client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=fin).status_code == 403
        run = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"]).json()
        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=setup["cfg"])
        assert r.status_code == 403

    def test_tenant_isolation(self, client, acme, globex, setup):
        run = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"]).json()
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{P}/runs/{run['id']}", headers=other).status_code == 404
        assert client.get(f"{P}/salaries/{acme.employees['me'].id}", headers=other).status_code == 404
        assert client.get(f"{P}/runs", headers=other).json()["total"] == 0


def test_large_runs_are_calculated_by_the_worker(client, db, acme, setup, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "payroll_sync_limit", 0)
    run = client.post(f"{P}/runs", json={"period_id": setup["period"]["id"]}, headers=setup["cfg"]).json()
    r = client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=setup["cfg"]).json()
    assert r["status"] == "processing" and r["processed_count"] == 0
    assert payroll_service.process_pending_runs(db) == 1
    db.expire_all()
    assert db.get(PayrollRun, run["id"]).status == "needs_review"
    assert db.scalar(select(Payslip.id)) is None  # no payslips before approval


# --- Phase 9: approval stages and payslip PDFs ------------------------------------------

DECLARATION = {"external": True, "note": "Handled by our external payroll bureau."}


def settings_with(client, setup, stages):
    current = client.get(f"{P}/settings", headers=setup["cfg"]).json()
    body = {
        k: current[k]
        for k in (
            "currency",
            "pay_day",
            "proration_basis",
            "fixed_days",
            "rounding",
            "deduct_unpaid_absence",
            "pay_overtime",
            "standard_monthly_hours",
        )
    }
    return client.put(f"{P}/settings", json={**body, "approval_stages": stages}, headers=setup["cfg"])


@pytest.fixture
def staged(client, db, setup):
    stages = [
        {"name": "Finance review", "role_ids": [system_role_id(db, R.FINANCE)]},
        {"name": "Company sign-off", "role_ids": [system_role_id(db, R.COMPANY_ADMIN)]},
    ]
    r = settings_with(client, setup, stages)
    assert r.status_code == 200, r.text
    return stages


def test_stage_roles_must_hold_payroll_approval(client, db, setup):
    bad = settings_with(client, setup, [{"name": "HR", "role_ids": [system_role_id(db, R.HR_ADMIN)]}])
    assert bad.status_code == 422
    assert settings_with(client, setup, [{"name": "X", "role_ids": [999999]}]).status_code == 422


def test_stages_in_order_by_different_people(client, acme, setup, staged, clean_run):
    client.post(f"{P}/periods/{setup['period']['id']}/statutory", json=DECLARATION, headers=setup["cfg"])
    fin = auth_headers(acme.users[R.FINANCE])
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    rid = clean_run["id"]
    assert client.get(f"{P}/runs/{rid}", headers=setup["cfg"]).json()["awaiting_stage"] == "Finance review"
    # The company admin may not jump ahead of the finance stage.
    r = client.post(f"{P}/runs/{rid}/approve", json={}, headers=admin)
    assert r.status_code == 403 and r.json()["error"]["code"] == "wrong_stage"
    r = client.post(f"{P}/runs/{rid}/approve", json={"comment": "Totals checked"}, headers=fin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "pending_approval" and body["locked_at"] is None  # not final yet
    assert body["awaiting_stage"] == "Company sign-off"
    assert [s["stage_name"] for s in body["stage_approvals"]] == ["Finance review"]
    # Finance cannot also give the second stage.
    assert client.post(f"{P}/runs/{rid}/approve", json={}, headers=fin).status_code == 403
    r = client.post(f"{P}/runs/{rid}/approve", json={}, headers=admin)
    assert r.status_code == 200, r.text
    final = r.json()
    assert final["status"] == "approved" and final["locked_at"] and len(final["stage_approvals"]) == 2


def test_resubmission_resets_stages(client, acme, setup, staged, clean_run):
    client.post(f"{P}/periods/{setup['period']['id']}/statutory", json=DECLARATION, headers=setup["cfg"])
    rid = clean_run["id"]
    client.post(f"{P}/runs/{rid}/approve", json={}, headers=auth_headers(acme.users[R.FINANCE]))
    version = client.get(f"{P}/runs/{rid}", headers=setup["cfg"]).json()["version"]
    r = client.post(f"{P}/runs/{rid}/submit", json={"version": version}, headers=setup["cfg"])
    assert r.status_code == 200, r.text
    assert r.json()["stage_approvals"] == [] and r.json()["awaiting_stage"] == "Finance review"
    # Stages cannot be edited while a run is open.
    assert settings_with(client, setup, []).status_code == 409


def test_payslip_pdf_from_the_locked_run(client, db, acme, setup, approved):
    me = auth_headers(acme.users[R.EMPLOYEE])
    slips = client.get("/api/v1/payslips/mine", headers=me).json()
    assert slips
    r = client.get(f"/api/v1/payslips/{slips[0]['id']}/pdf", headers=me)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert "no-store" in r.headers["cache-control"] and slips[0]["number"] in r.headers["content-disposition"]
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    slip = db.scalar(select(Payslip).where(Payslip.id == slips[0]["id"]))
    assert slip.content["net"] in text and "Net pay" in text and "Issued from the approved, locked payroll run" in text
    # Another employee cannot fetch it; payroll staff can (audited).
    other = auth_headers(acme.users[R.MANAGER])
    assert client.get(f"/api/v1/payslips/{slips[0]['id']}/pdf", headers=other).status_code == 404
    assert client.get(f"/api/v1/payslips/{slips[0]['id']}/pdf", headers=setup["cfg"]).status_code == 200
