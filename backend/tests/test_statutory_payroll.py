"""Phase 2 statutory payroll, end to end through the API: rule versions with four-eyes approval,
a calculated payroll run (PF, PT, TDS lines; employer contributions kept out of net pay),
approval without the external-statutory declaration, payslip content, registers and exports,
employee statutory profiles (encryption, masking, audited reveal), declarations and proofs, and
access control and tenant isolation for every new endpoint.

The income-tax rule used here is a TEST FIXTURE with round numbers. It is not any year's law."""

from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.core.permissions import RoleCode as R
from app.models import AuditLog, EmployeeStatutoryProfile, StatutoryContribution
from app.models.employee import Gender
from tests.conftest import auth_headers

P = "/api/v1/payroll"
C = f"{P}/compliance"
S = f"{P}/statutory"
T = f"{P}/tax"
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"

TAX_FIXTURE = {
    "legal_framework": "TEST FIXTURE - not a statutory rule",
    "default_regime": "new",
    "regimes": {
        "new": {
            "slabs": [
                {"up_to": "400000", "rate": "0"},
                {"up_to": "800000", "rate": "5"},
                {"up_to": "1200000", "rate": "10"},
                {"up_to": None, "rate": "20"},
            ],
            "standard_deduction": "75000",
            "rebate_max_income": "1200000",
            "rebate_max_amount": "60000",
            "rebate_marginal_relief": True,
            "cess_rate": "4",
            "allowed_sections": [],
        },
        "old": {
            "slabs": [
                {"up_to": "250000", "rate": "0"},
                {"up_to": "500000", "rate": "5"},
                {"up_to": "1000000", "rate": "20"},
                {"up_to": None, "rate": "30"},
            ],
            "standard_deduction": "50000",
            "rebate_max_income": "500000",
            "rebate_max_amount": "12500",
            "cess_rate": "4",
            "allowed_sections": ["HRA", "PT", "80C"],
        },
    },
    "section_limits": {"80C": "150000"},
    "hra": {"metro_percent": "50", "non_metro_percent": "40", "rent_excess_percent": "10"},
    "employee_pf_section": "80C",
}
SOURCE = [{"title": "Test fixture source", "url": "https://example.test/fixture"}]


def h(acme, role):
    return auth_headers(acme.users[role])


def approve_rule(client, acme, rule_id):
    r = client.post(f"{C}/rules/{rule_id}/submit", headers=h(acme, R.PAYROLL_ADMIN))
    assert r.status_code == 200, r.text
    r = client.post(
        f"{C}/rules/{rule_id}/decision", json={"approve": True, "note": "Checked"}, headers=h(acme, R.FINANCE)
    )
    assert r.status_code == 200, r.text
    return r.json()


def import_and_approve(client, acme, key):
    r = client.post(f"{C}/templates/{key}/import", headers=h(acme, R.PAYROLL_ADMIN))
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "draft"  # templates never arrive approved
    return approve_rule(client, acme, r.json()["id"])


def tax_rule(client, acme, fy="2026-27"):
    r = client.post(
        f"{C}/rules",
        json={
            "kind": "income_tax",
            "jurisdiction": "IN",
            "name": f"Fixture {fy}",
            "financial_year": fy,
            "params": TAX_FIXTURE,
            "sources": SOURCE,
        },
        headers=h(acme, R.PAYROLL_ADMIN),
    )
    assert r.status_code == 201, r.text
    assert r.json()["effective_from"] == f"{fy[:4]}-04-01"
    return approve_rule(client, acme, r.json()["id"])


@pytest.fixture
def stat(client, db, acme):
    """April 2026 (FY 2026-27), one employee (Esha, male for Maharashtra PT) on 1,00,000 basic +
    40 % HRA, everyone else archived, calculated statutory mode with MH as the work state."""
    cfg = h(acme, R.PAYROLL_ADMIN)
    r = client.put(
        f"{P}/settings",
        json={"currency": "INR", "statutory_mode": "calculated", "default_work_state": "MH"},
        headers=cfg,
    )
    assert r.status_code == 200, r.text
    basic = client.post(
        f"{P}/components",
        json={
            "name": "Basic",
            "code": "BASIC",
            "kind": "earning",
            "is_basic": True,
            "statutory_bases": ["pf", "esi", "pt", "lwf", "basic_da"],
        },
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
            "statutory_bases": ["esi", "pt", "hra"],
        },
        headers=cfg,
    ).json()
    me = acme.employees["me"]
    me.gender = Gender.MALE
    for key, emp in acme.employees.items():
        if key != "me":
            emp.archived_at = emp.created_at
    from app.models import Employee

    for user in acme.users.values():
        if user.membership.employee_id != me.id:
            db.get(Employee, user.membership.employee_id).archived_at = me.created_at
    db.flush()
    r = client.post(
        f"{P}/salaries",
        json={
            "employee_id": str(me.id),
            "effective_from": "2026-01-01",
            "lines": [{"component_id": basic["id"], "amount": "100000"}, {"component_id": hra["id"]}],
        },
        headers=cfg,
    )
    assert r.status_code == 201, r.text
    period = client.post(f"{P}/periods", json={"year": 2026, "month": 4}, headers=cfg).json()
    for key in ("pf-2014-09-01", "pf-2026-09-17", "esi-2019-07-01", "pt-mh-2023-04-01"):
        import_and_approve(client, acme, key)
    return {"cfg": cfg, "period": period, "me": me, "basic": basic, "hra": hra}


def calculate(client, stat):
    r = client.post(f"{P}/runs", json={"period_id": stat["period"]["id"]}, headers=stat["cfg"])
    assert r.status_code == 201, r.text
    r = client.post(f"{P}/runs/{r.json()['id']}/calculate", json={}, headers=stat["cfg"])
    assert r.status_code == 200, r.text
    return r.json()


def submit(client, stat, run):
    """No Maharashtra LWF rule is approved in these tests, so each run carries an
    ``lwf_rule_missing`` warning; the processor acknowledges it by submitting."""
    r = client.post(f"{P}/runs/{run['id']}/submit", json={"comment": "LWF reviewed"}, headers=stat["cfg"])
    assert r.status_code == 200, r.text
    return r.json()


def only_item(client, stat, run_id):
    items = client.get(f"{P}/runs/{run_id}/items", headers=stat["cfg"]).json()["items"]
    assert len(items) == 1
    return client.get(f"{P}/items/{items[0]['id']}", headers=stat["cfg"]).json()


# --- Rules ------------------------------------------------------------------------------------


class TestRules:
    def test_four_eyes_sources_and_overlap(self, client, acme):
        admin, fin = h(acme, R.PAYROLL_ADMIN), h(acme, R.FINANCE)
        rule = client.post(f"{C}/templates/pf-2014-09-01/import", headers=admin).json()
        assert rule["sources"] and rule["unconfirmed"] is not None
        # Finance can approve but not author; the payroll admin can author but not approve.
        assert client.post(f"{C}/templates/pf-2014-09-01/import", headers=fin).status_code == 403
        assert client.post(f"{C}/rules/{rule['id']}/decision", json={"approve": True}, headers=fin).status_code == 409
        client.post(f"{C}/rules/{rule['id']}/submit", headers=admin)
        assert client.post(f"{C}/rules/{rule['id']}/decision", json={"approve": True}, headers=admin).status_code == 403
        r = client.post(f"{C}/rules/{rule['id']}/decision", json={"approve": False}, headers=fin)
        assert r.status_code == 422  # a rejection needs a reason
        assert (
            client.post(f"{C}/rules/{rule['id']}/decision", json={"approve": True}, headers=fin).json()["status"]
            == "approved"
        )
        # Approved versions cannot be edited, and a second identical version cannot overlap.
        assert client.patch(f"{C}/rules/{rule['id']}", json={"name": "Changed"}, headers=admin).status_code == 409
        dup = client.post(f"{C}/templates/pf-2014-09-01/import", headers=admin).json()
        client.post(f"{C}/rules/{dup['id']}/submit", headers=admin)
        r = client.post(f"{C}/rules/{dup['id']}/decision", json={"approve": True}, headers=fin)
        assert r.status_code == 409 and r.json()["error"]["code"] == "rule_overlap"

    def test_invalid_params_and_missing_sources(self, client, acme):
        admin = h(acme, R.PAYROLL_ADMIN)
        bad = dict(TAX_FIXTURE, default_regime="old", regimes={"new": TAX_FIXTURE["regimes"]["new"]})
        r = client.post(
            f"{C}/rules",
            json={
                "kind": "income_tax",
                "jurisdiction": "IN",
                "name": "Bad",
                "financial_year": "2026-27",
                "params": bad,
            },
            headers=admin,
        )
        assert r.status_code == 422
        r = client.post(
            f"{C}/rules",
            json={
                "kind": "income_tax",
                "jurisdiction": "IN",
                "name": "No sources",
                "financial_year": "2026-27",
                "params": TAX_FIXTURE,
            },
            headers=admin,
        )
        assert r.status_code == 201
        assert client.post(f"{C}/rules/{r.json()['id']}/submit", headers=admin).status_code in (409, 422)
        r = client.post(
            f"{C}/rules",
            json={"kind": "pt", "jurisdiction": "IN", "name": "PT", "effective_from": "2026-04-01", "params": {}},
            headers=admin,
        )
        assert r.status_code == 422  # PT belongs to a state

    def test_access(self, client, acme, globex):
        for role in (R.EMPLOYEE, R.MANAGER, R.HR_ADMIN):
            assert client.get(f"{C}/rules", headers=h(acme, role)).status_code == 403
        rule = client.post(f"{C}/templates/esi-2019-07-01/import", headers=h(acme, R.PAYROLL_ADMIN)).json()
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{C}/rules/{rule['id']}", headers=other).status_code == 404
        assert client.get(f"{C}/rules", headers=other).json() == []


# --- Calculated payroll ------------------------------------------------------------------------


class TestCalculatedRun:
    def test_missing_tax_rule_is_an_error_not_a_guess(self, client, stat):
        run = calculate(client, stat)
        assert run["status"] == "needs_review" and run["error_count"] == 1
        item = only_item(client, stat, run["id"])
        codes = [m["code"] for m in item["messages"]]
        assert "tax_rule_missing" in codes
        # No profile, pay above the PF ceiling: not deducted, and said so.
        assert "pf_not_member_above_ceiling" in codes and "PF_EE" not in [ln["code"] for ln in item["lines"]]
        assert "TDS" not in [ln["code"] for ln in item["lines"]]

    def test_full_month(self, client, db, acme, stat):
        tax_rule(client, acme)
        # A long-standing PF member whose pay is above the ceiling: PF and EPS on the capped wage.
        r = client.put(f"{S}/profiles/{stat['me'].id}", json={"pf_status": "member", "eps": "yes"}, headers=stat["cfg"])
        assert r.status_code == 200, r.text
        run = calculate(client, stat)
        assert run["status"] == "needs_review" and run["error_count"] == 0 and run["warning_count"] == 1
        item = only_item(client, stat, run["id"])
        assert "lwf_rule_missing" in [m["code"] for m in item["messages"]]  # never silently skipped
        run = submit(client, stat, run)
        assert run["approval_blockers"] == []  # no external declaration needed in calculated mode
        lines = {ln["code"]: Decimal(ln["amount"]) for ln in item["lines"]}
        # PF on the 15,000 ceiling in force in April 2026; PT Maharashtra (male, > 10,000, not February);
        # ESI not applicable (wages above the ceiling); TDS: fixture annual tax 1,46,640 / 12.
        assert lines["PF_EE"] == Decimal("1800.00")
        assert lines["PT"] == Decimal("200.00")
        assert "ESI_EE" not in lines
        assert lines["TDS"] == Decimal("12220.00")
        assert Decimal(item["gross"]) == Decimal("140000.00")
        assert Decimal(item["net"]) == Decimal("125780.00")
        employer = {c["code"]: Decimal(c["amount"]) for c in item["employer_contributions"]}
        assert employer == {
            "PF_ER_EPF": Decimal("550.00"),
            "PF_ER_EPS": Decimal("1250.00"),
            "PF_EDLI": Decimal("75.00"),
            "PF_ADMIN": Decimal("75.00"),
        }
        # Employer contributions are not deductions: gross − employee deductions = net.
        assert Decimal(item["gross"]) - Decimal(item["deductions"]) == Decimal(item["net"])
        assert item["statutory"]["tds"]["annual"]["total"] == "146640.00"
        rows = db.scalars(select(StatutoryContribution).where(StatutoryContribution.run_id == run["id"])).all()
        assert {r.kind for r in rows} == {"pf", "pt", "tds"}
        assert all(r.financial_year == "2026-27" for r in rows)

        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=h(acme, R.FINANCE))
        assert r.status_code == 200, r.text
        assert r.json()["statutory_mode"] == "calculated"
        slips = client.get("/api/v1/payslips/mine", headers=h(acme, R.EMPLOYEE)).json()
        slip = client.get(f"/api/v1/payslips/{slips[0]['id']}", headers=h(acme, R.EMPLOYEE)).json()
        assert slip["content"]["statutory"]["tds"]["financial_year"] == "2026-27"
        assert Decimal(slip["content"]["statutory"]["employer_total"]) == Decimal("1950.00")

        # Locked: an approved rule used by this run cannot be retired.
        pf_rule = next(
            x
            for x in client.get(f"{C}/rules", params={"kind": "pf"}, headers=stat["cfg"]).json()
            if x["effective_from"] == "2014-09-01"
        )
        r = client.post(f"{C}/rules/{pf_rule['id']}/end", json={"retire": True}, headers=h(acme, R.FINANCE))
        assert r.status_code == 409 and r.json()["error"]["code"] == "rule_in_use"

        # Dashboard, registers and exports.
        summary = client.get(f"{S}/summary", params={"period_id": stat["period"]["id"]}, headers=stat["cfg"]).json()
        assert summary["run"]["locked"] is True
        assert summary["totals"]["pf"]["employee"] == "1800.00"
        assert summary["pf_admin"]["payable"] == "500.00"  # establishment minimum
        assert "uan_missing" in [i["code"] for i in summary["issues"]]
        reg = client.get(f"{S}/pf", params={"period_id": stat["period"]["id"]}, headers=stat["cfg"]).json()
        assert reg["total"] == 1 and reg["rows"][0][4] == "15000.00"
        r = client.get(
            f"{S}/pf/export", params={"period_id": stat["period"]["id"], "format": "csv"}, headers=stat["cfg"]
        )
        assert r.status_code == 200 and "not an official filing format" in r.text
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "statutory.report_exported"))
        annual = client.get(f"{T}/annual", params={"financial_year": "2026-27"}, headers=stat["cfg"]).json()
        assert annual["rows"][0][5] == "12220.00"

    def test_profile_change_requires_recalculation(self, client, acme, stat):
        tax_rule(client, acme)
        client.put(f"{S}/profiles/{stat['me'].id}", json={"pf_status": "member"}, headers=stat["cfg"])
        run = submit(client, stat, calculate(client, stat))
        assert "PF_EE" in [ln["code"] for ln in only_item(client, stat, run["id"])["lines"]]
        r = client.put(f"{S}/profiles/{stat['me'].id}", json={"pf_status": "excluded"}, headers=stat["cfg"])
        assert r.status_code == 200, r.text
        r = client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=h(acme, R.FINANCE))
        assert r.status_code == 409 and r.json()["error"]["code"] == "inputs_changed"
        run = client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=stat["cfg"]).json()
        item = only_item(client, stat, run["id"])
        assert "PF_EE" not in [ln["code"] for ln in item["lines"]] and item["employer_contributions"] == []

    def test_mode_cannot_change_while_a_run_is_open(self, client, acme, stat):
        calculate(client, stat)
        r = client.put(f"{P}/settings", json={"currency": "INR", "statutory_mode": "external"}, headers=stat["cfg"])
        assert r.status_code == 409


# --- Profiles ----------------------------------------------------------------------------------


class TestProfiles:
    def test_encrypted_masked_and_reveal_audited(self, client, db, acme):
        me = acme.employees["me"]
        admin = h(acme, R.PAYROLL_ADMIN)
        r = client.put(
            f"{S}/profiles/{me.id}",
            json={"pan": "abcde1234f", "uan": "100200300400", "work_state": "mh"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        assert r.json()["pan"] == "••••234F" and r.json()["uan"] == "••••0400"
        assert r.json()["effective_state"] == "MH"
        raw = db.execute(
            text("SELECT pan_encrypted FROM employee_statutory_profiles WHERE employee_id = :e"), {"e": me.id}
        ).scalar()
        assert raw and "ABCDE1234F" not in raw
        assert client.put(f"{S}/profiles/{me.id}", json={"pan": "123"}, headers=admin).status_code == 422
        # The employee sees their own profile, masked; managers and other employees see nothing.
        mine = client.get(f"{S}/profiles/me", headers=h(acme, R.EMPLOYEE)).json()
        assert mine["pan"] == "••••234F"
        assert client.get(f"{S}/profiles/{me.id}", headers=h(acme, R.MANAGER)).status_code == 403
        assert client.get(f"{S}/profiles", headers=h(acme, R.MANAGER)).status_code == 403
        assert (
            client.post(
                f"{S}/profiles/{me.id}/reveal",
                json={"identifier": "pan", "reason": "Form 16"},
                headers=h(acme, R.FINANCE),
            ).status_code
            == 403
        )
        r = client.post(
            f"{S}/profiles/{me.id}/reveal", json={"identifier": "pan", "reason": "Form 16 check"}, headers=admin
        )
        assert r.json()["value"] == "ABCDE1234F"
        log = db.scalar(select(AuditLog).where(AuditLog.action == "statutory.identifier_revealed"))
        assert log is not None and "ABCDE1234F" not in str(log.meta)
        saved = db.scalar(select(AuditLog).where(AuditLog.action == "statutory.profile_saved"))
        assert "ABCDE1234F" not in str(saved.meta)
        assert db.scalar(select(EmployeeStatutoryProfile.pan_last4)) == "234F"

    def test_tenant_isolation(self, client, acme, globex):
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{S}/profiles/{acme.employees['me'].id}", headers=other).status_code == 404
        assert (
            client.put(
                f"{S}/profiles/{acme.employees['me'].id}", json={"uan": "100200300400"}, headers=other
            ).status_code
            == 404
        )


# --- Declarations and proofs ------------------------------------------------------------------


@pytest.fixture
def declared(client, acme):
    cfg = h(acme, R.PAYROLL_ADMIN)
    client.put(
        "/api/v1/tax-declarations/windows",
        json={"financial_year": "2026-27", "opens_on": "2026-04-01", "closes_on": "2027-03-31"},
        headers=cfg,
    )
    item = client.post(
        "/api/v1/tax-declarations/items",
        json={"code": "PPF", "label": "Public provident fund", "section": "80C", "proof_required": True},
        headers=cfg,
    ).json()
    assert item["section"] == "80C" and item["proof_required"] is True
    r = client.put(
        "/api/v1/tax-declarations/mine",
        json={
            "financial_year": "2026-27",
            "lines": [{"item_id": item["id"], "amount": "100000"}],
            "regime": "old",
            "rent": [
                {
                    "from": "2026-04",
                    "to": "2027-03",
                    "monthly_rent": "20000",
                    "metro": True,
                    "landlord_pan": "ABCDE1234F",
                }
            ],
        },
        headers=h(acme, R.EMPLOYEE),
    )
    assert r.status_code == 200, r.text
    assert r.json()["regime"] == "old" and r.json()["rent"][0]["landlord_pan"] == "••••234F"
    return item


def upload(client, acme, item, amount="60000", role=R.EMPLOYEE):
    return client.post(
        f"{T}/proofs",
        data={"financial_year": "2026-27", "item_id": item["id"], "amount": amount},
        files={"file": ("ppf.pdf", PDF, "application/pdf")},
        headers=h(acme, role),
    )


class TestDeclarationsAndProofs:
    def test_proof_review_limits_the_approved_amount(self, client, db, acme, declared):
        r = upload(client, acme, declared)
        assert r.status_code == 201, r.text
        proof = r.json()
        assert proof["status"] == "pending" and proof["item_label"] == "Public provident fund"
        # Submit; the reviewer approves the proof (60,000) and then the declaration.
        r = client.put(
            "/api/v1/tax-declarations/mine",
            json={
                "financial_year": "2026-27",
                "lines": [{"item_id": declared["id"], "amount": "100000"}],
                "submit": True,
            },
            headers=h(acme, R.EMPLOYEE),
        )
        assert r.json()["status"] == "submitted"
        decl_id = r.json()["id"]
        rev = h(acme, R.PAYROLL_ADMIN)
        assert client.post(f"{T}/proofs/{proof['id']}/review", json={"approve": False}, headers=rev).status_code == 422
        assert (
            client.post(f"{T}/proofs/{proof['id']}/review", json={"approve": True}, headers=rev).json()["status"]
            == "approved"
        )
        assert client.post(f"{T}/proofs/{proof['id']}/review", json={"approve": True}, headers=rev).status_code == 409
        r = client.post(f"/api/v1/tax-declarations/{decl_id}/decision", json={"action": "approve"}, headers=rev)
        assert r.status_code == 200, r.text
        line = r.json()["lines"][0]
        assert Decimal(line["amount"]) == Decimal("100000") and Decimal(line["approved_amount"]) == Decimal("60000")
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "tax_proof.approved"))
        # Approved: no more uploads.
        assert upload(client, acme, declared).status_code == 409

    def test_projection_needs_an_approved_rule(self, client, acme, declared):
        r = client.get(f"{T}/calculations/me", params={"financial_year": "2026-27"}, headers=h(acme, R.EMPLOYEE))
        assert r.status_code == 200 and r.json()["available"] is False
        tax_rule(client, acme)
        r = client.get(f"{T}/calculations/me", params={"financial_year": "2026-27"}, headers=h(acme, R.EMPLOYEE)).json()
        assert r["available"] is True and r["selected_regime"] == "old"
        assert set(r["scenarios"]) == {"as_declared", "as_approved"}

    def test_proofs_are_private(self, client, acme, globex, declared):
        proof = upload(client, acme, declared).json()
        # The employee can open their own file; a manager and an outsider cannot.
        assert client.get(f"{T}/proofs/{proof['id']}/file", headers=h(acme, R.EMPLOYEE)).content == PDF
        assert client.get(f"{T}/proofs/{proof['id']}/file", headers=h(acme, R.MANAGER)).status_code == 404
        assert client.get(f"{T}/proofs", headers=h(acme, R.MANAGER)).json() == []
        assert (
            client.post(
                f"{T}/proofs/{proof['id']}/review", json={"approve": True}, headers=h(acme, R.MANAGER)
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"{T}/proofs/{proof['id']}/review", json={"approve": True}, headers=h(acme, R.EMPLOYEE)
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"{T}/calculations/{acme.employees['me'].id}",
                params={"financial_year": "2026-27"},
                headers=h(acme, R.MANAGER),
            ).status_code
            == 403
        )
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{T}/proofs/{proof['id']}/file", headers=other).status_code == 404
        assert client.post(f"{T}/proofs/{proof['id']}/review", json={"approve": True}, headers=other).status_code == 404
        # A reviewer may open it; that access is audited.
        assert client.get(f"{T}/proofs/{proof['id']}/file", headers=h(acme, R.PAYROLL_ADMIN)).status_code == 200

    def test_cannot_upload_for_undeclared_item(self, client, acme, declared):
        other = client.post(
            "/api/v1/tax-declarations/items",
            json={"code": "ELSS", "label": "ELSS funds", "section": "80C"},
            headers=h(acme, R.PAYROLL_ADMIN),
        ).json()
        assert upload(client, acme, other).status_code == 422


class TestReportAccess:
    @pytest.mark.parametrize("role", [R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE])
    def test_registers_are_restricted(self, client, acme, role):
        import uuid

        pid = uuid.uuid4()
        assert client.get(f"{S}/summary", params={"period_id": str(pid)}, headers=h(acme, role)).status_code == 403
        assert client.get(f"{S}/pf/export", params={"period_id": str(pid)}, headers=h(acme, role)).status_code == 403
        assert client.get(f"{T}/annual", params={"financial_year": "2026-27"}, headers=h(acme, role)).status_code == 403

    def test_full_identifiers_need_manage(self, client, acme, stat):
        tax_rule(client, acme)
        run = submit(client, stat, calculate(client, stat))
        params = {"period_id": stat["period"]["id"], "full_identifiers": "true"}
        assert client.get(f"{S}/pf/export", params=params, headers=h(acme, R.FINANCE)).status_code == 403
        assert client.get(f"{S}/pf/export", params=params, headers=stat["cfg"]).status_code == 200
        assert run["status"] == "pending_approval"
