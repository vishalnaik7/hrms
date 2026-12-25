"""Phase 19, batch 4: bank salary files and GL journal export."""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, BankSalaryFile, PayrollRunItem, StoredFile
from tests import test_payroll as payroll_tests
from tests.conftest import auth_headers

P = payroll_tests.P
# Payroll fixtures, shared with tests/test_payroll.py.
setup = payroll_tests.setup
clean_run = payroll_tests.clean_run
approved = payroll_tests.approved

BANK = {
    "account_holder": "Esha Employee",
    "bank_name": "Example Bank",
    "routing_code": "EXMP0001234",
    "account_number": "1234 5678 9012",
}
FORMAT = {
    "name": "Example Bank bulk upload",
    "columns": [
        "employee_code",
        "account_holder",
        "account_number",
        "routing_code",
        "amount",
        "value_date",
        "reference",
    ],
    "delimiter": ",",
    "header": True,
    "date_format": "%d/%m/%Y",
    "decimals": 2,
}


def h(fx, role):
    return auth_headers(fx.users[role])


def verified_account(client, acme):
    me = acme.employees["me"]
    url = f"/api/v1/employees/{me.id}/bank-account"
    assert client.put(url, json=BANK, headers=h(acme, R.EMPLOYEE)).status_code == 200
    r = client.post(f"{url}/verification", json={"approve": True}, headers=h(acme, R.PAYROLL_ADMIN))
    assert r.json()["status"] == "verified"


def make_format(client, acme):
    r = client.post(f"{P}/bank-file-formats", json=FORMAT, headers=h(acme, R.PAYROLL_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()


def value_date():
    return (date.today() + timedelta(days=2)).isoformat()


def test_bank_file_needs_approved_run(client, acme, setup, clean_run):
    verified_account(client, acme)
    fmt = make_format(client, acme)
    r = client.post(
        f"{P}/bank-files",
        json={"run_id": clean_run["id"], "format_id": fmt["id"], "value_date": value_date()},
        headers=h(acme, R.PAYROLL_ADMIN),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "run_not_approved"


def test_format_validation_and_permissions(client, acme):
    bad = dict(FORMAT, columns=["employee_code", "password_hash"])
    assert client.post(f"{P}/bank-file-formats", json=bad, headers=h(acme, R.PAYROLL_ADMIN)).status_code == 422
    missing = dict(FORMAT, columns=["employee_code", "amount"])
    assert client.post(f"{P}/bank-file-formats", json=missing, headers=h(acme, R.PAYROLL_ADMIN)).status_code == 422
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert client.post(f"{P}/bank-file-formats", json=FORMAT, headers=h(acme, role)).status_code == 403
        assert client.get(f"{P}/bank-files", headers=h(acme, role)).status_code == 403


def test_maker_checker_generation_masking_and_duplicates(client, db, acme, globex, setup, approved):
    verified_account(client, acme)
    fmt = make_format(client, acme)
    maker, checker = h(acme, R.PAYROLL_ADMIN), h(acme, R.FINANCE)
    body = {"run_id": approved["id"], "format_id": fmt["id"], "value_date": value_date()}
    # Past value dates are refused.
    past = dict(body, value_date=(date.today() - timedelta(days=1)).isoformat())
    assert client.post(f"{P}/bank-files", json=past, headers=maker).status_code == 422
    # The checker role cannot prepare.
    assert client.post(f"{P}/bank-files", json=body, headers=checker).status_code == 403

    r = client.post(f"{P}/bank-files", json=body, headers=maker)
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["status"] == "pending_approval" and f["line_count"] == 1 and not f["generated"]
    assert Decimal(f["total_amount"]) == Decimal(approved["total_net"])
    assert f["lines"][0]["account"] == "••••9012"
    assert "123456789012" not in r.text  # never shown on screen

    # Duplicate payment prevention: the same people cannot go into a second live file.
    r2 = client.post(f"{P}/bank-files", json=body, headers=maker)
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "nothing_to_pay"

    # Not downloadable before approval; the maker cannot approve.
    assert client.get(f"{P}/bank-files/{f['id']}/download", headers=maker).status_code == 409
    r = client.post(f"{P}/bank-files/{f['id']}/decision", json={"approve": True}, headers=maker)
    assert r.status_code in (403, 409)
    # Another company cannot see or decide it.
    assert client.get(f"{P}/bank-files/{f['id']}", headers=h(globex, R.COMPANY_ADMIN)).status_code == 404
    assert (
        client.post(
            f"{P}/bank-files/{f['id']}/decision", json={"approve": True}, headers=h(globex, R.COMPANY_ADMIN)
        ).status_code
        == 404
    )

    r = client.post(
        f"{P}/bank-files/{f['id']}/decision", json={"approve": True, "comment": "Matches register"}, headers=checker
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "approved" and out["generated"] and out["validation"]["ok"] is True

    # Stored encrypted: the raw account number is not in the stored bytes.
    from app.integrations.storage import get_storage

    row = db.get(BankSalaryFile, f["id"])
    stored = db.get(StoredFile, row.file_id)
    assert b"123456789012" not in get_storage().get(stored.storage_key)

    dl = client.get(f"{P}/bank-files/{f['id']}/download", headers=maker)
    assert dl.status_code == 200
    rows = list(csv.reader(io.StringIO(dl.text)))
    assert rows[0][2] == "Account number" and len(rows) == 2
    assert rows[1][2] == "123456789012" and rows[1][3] == "EXMP0001234"
    assert Decimal(rows[1][4]) == Decimal(approved["total_net"])
    assert db.scalar(select(AuditLog).where(AuditLog.action == "bank_file.downloaded"))
    # Payroll payment status is untouched: generating a file is not paying.
    assert {
        i.payment_status for i in db.scalars(select(PayrollRunItem).where(PayrollRunItem.run_id == approved["id"]))
    } == {"unpaid"}

    # Cancelling releases the employees so a corrected file can be prepared.
    assert (
        client.post(
            f"{P}/bank-files/{f['id']}/cancel", json={"reason": "Bank rejected upload"}, headers=maker
        ).status_code
        == 200
    )
    assert client.post(f"{P}/bank-files", json=body, headers=maker).status_code == 201


def test_unverified_accounts_are_excluded_and_changes_block_approval(client, db, acme, setup, approved):
    me = acme.employees["me"]
    url = f"/api/v1/employees/{me.id}/bank-account"
    client.put(url, json=BANK, headers=h(acme, R.EMPLOYEE))  # pending verification
    fmt = make_format(client, acme)
    body = {"run_id": approved["id"], "format_id": fmt["id"], "value_date": value_date()}
    r = client.post(f"{P}/bank-files", json=body, headers=h(acme, R.PAYROLL_ADMIN))
    assert r.status_code == 409 and r.json()["error"]["code"] == "nothing_to_pay"

    client.post(f"{url}/verification", json={"approve": True}, headers=h(acme, R.PAYROLL_ADMIN))
    f = client.post(f"{P}/bank-files", json=body, headers=h(acme, R.PAYROLL_ADMIN)).json()
    # The employee changes their account after preparation: approval must refuse.
    client.put(url, json=dict(BANK, account_number="9999 8888 7777"), headers=h(acme, R.EMPLOYEE))
    r = client.post(f"{P}/bank-files/{f['id']}/decision", json={"approve": True}, headers=h(acme, R.FINANCE))
    assert r.status_code == 409 and r.json()["error"]["code"] == "bank_details_changed"
    # Rejection needs a reason, and releases the lines.
    assert (
        client.post(
            f"{P}/bank-files/{f['id']}/decision", json={"approve": False}, headers=h(acme, R.FINANCE)
        ).status_code
        == 422
    )
    r = client.post(
        f"{P}/bank-files/{f['id']}/decision",
        json={"approve": False, "comment": "Account changed"},
        headers=h(acme, R.FINANCE),
    )
    assert r.json()["status"] == "rejected" and all(not ln["active"] for ln in r.json()["lines"])


# --- GL ----------------------------------------------------------------------------------------


def map_all(client, acme, *, split="none"):
    cfg = h(acme, R.PAYROLL_ADMIN)
    for body in (
        {"line_type": "earning", "account_code": "6100", "account_name": "Salaries and wages", "split_by": split},
        {
            "line_type": "earning",
            "component_code": "HRA",
            "account_code": "6110",
            "account_name": "House rent allowance",
        },
        {"line_type": "deduction", "account_code": "2200", "account_name": "Payroll deductions payable"},
        {"line_type": "net_pay", "account_code": "2100", "account_name": "Salaries payable"},
        {"line_type": "employer_expense", "account_code": "6200", "account_name": "Employer contributions"},
        {"line_type": "employer_liability", "account_code": "2300", "account_name": "Contributions payable"},
    ):
        r = client.post(f"{P}/gl/mappings", json=body, headers=cfg)
        assert r.status_code == 201, r.text


def test_gl_refuses_unapproved_and_unmapped(client, acme, setup, clean_run):
    cfg = h(acme, R.PAYROLL_ADMIN)
    assert (
        client.post(f"{P}/gl/journals", json={"run_id": clean_run["id"]}, headers=cfg).json()["error"]["code"]
        == "run_not_approved"
    )


def test_gl_journal_balanced_split_and_duplicate_protected(client, db, acme, globex, setup, approved):
    cfg = h(acme, R.PAYROLL_ADMIN)
    # Unmapped lines refuse the export, and nothing is created.
    r = client.post(f"{P}/gl/journals", json={"run_id": approved["id"]}, headers=cfg)
    assert r.status_code == 409 and r.json()["error"]["code"] == "unmapped_lines"
    assert client.get(f"{P}/gl/journals", headers=cfg).json() == []
    # Mappings need payroll:configure; a duplicate default is refused.
    body = {"line_type": "net_pay", "account_code": "2100", "account_name": "Salaries payable"}
    assert client.post(f"{P}/gl/mappings", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    map_all(client, acme, split="department")
    assert client.post(f"{P}/gl/mappings", json=body, headers=cfg).status_code == 409

    preview = client.get(f"{P}/gl/preview/{approved['id']}", headers=cfg).json()
    assert preview["balanced"] and preview["unmapped"] == []
    r = client.post(f"{P}/gl/journals", json={"run_id": approved["id"]}, headers=cfg)
    assert r.status_code == 201, r.text
    j = r.json()
    assert Decimal(j["total_debit"]) == Decimal(j["total_credit"]) == Decimal(approved["total_gross"])
    accounts = {(ln["account_code"], ln["department"]) for ln in j["lines"]}
    assert ("6110", None) in accounts and ("2100", None) in accounts
    assert any(code == "6100" and dept for code, dept in accounts)  # split by department
    for ln in j["lines"]:
        assert (Decimal(ln["debit"]) == 0) != (Decimal(ln["credit"]) == 0)

    # One active journal per run.
    r = client.post(f"{P}/gl/journals", json={"run_id": approved["id"]}, headers=cfg)
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate_journal"
    # Another company cannot read it.
    assert client.get(f"{P}/gl/journals/{j['id']}", headers=h(globex, R.COMPANY_ADMIN)).status_code == 404

    dl = client.get(f"{P}/gl/journals/{j['id']}/download", headers=cfg)
    rows = list(csv.DictReader(io.StringIO(dl.text)))
    assert sum(Decimal(x["debit"]) for x in rows) == sum(Decimal(x["credit"]) for x in rows)

    assert client.post(f"{P}/gl/journals/{j['id']}/void", json={"reason": "x"}, headers=cfg).status_code == 422
    assert (
        client.post(
            f"{P}/gl/journals/{j['id']}/void", json={"reason": "Posted to wrong period"}, headers=cfg
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"{P}/gl/journals", json={"run_id": approved["id"], "posting_date": "2026-03-31"}, headers=cfg
        ).status_code
        == 201
    )
    assert db.scalar(select(AuditLog).where(AuditLog.action == "gl.journal_voided"))


def test_gl_journal_with_deductions_balances(client, acme, setup, clean_run):
    cfg = h(acme, R.PAYROLL_ADMIN)
    client.post(
        f"{P}/periods/{setup['period']['id']}/statutory",
        json={"external": True, "note": "Handled by our external payroll bureau."},
        headers=cfg,
    )
    r = client.post(
        f"{P}/adjustments",
        json={
            "employee_id": str(acme.employees["me"].id),
            "period_id": setup["period"]["id"],
            "kind": "deduction",
            "label": "Canteen",
            "amount": "1500",
            "reason": "Canteen recovery",
        },
        headers=cfg,
    )
    assert r.status_code == 201, r.text
    run = client.post(f"{P}/runs/{clean_run['id']}/calculate", json={}, headers=cfg).json()
    assert client.post(f"{P}/runs/{run['id']}/approve", json={}, headers=h(acme, R.FINANCE)).status_code == 200
    map_all(client, acme)
    j = client.post(f"{P}/gl/journals", json={"run_id": run["id"]}, headers=cfg).json()
    by_account = {ln["account_code"]: ln for ln in j["lines"]}
    assert Decimal(by_account["2200"]["credit"]) == Decimal("1500.00")
    assert Decimal(by_account["2100"]["credit"]) == Decimal(run["total_net"])
    assert Decimal(j["total_debit"]) == Decimal(j["total_credit"]) == Decimal(run["total_gross"])
