"""Employee personal records (Phase 9): emergency contacts, encrypted bank details (masking, audited
reveal, verification, change alerts), company-defined tax declarations (no built-in rules) and
versioned policy acknowledgements. Access rules and tenant isolation."""

from datetime import timedelta

from sqlalchemy import select, text

from app.core.permissions import RoleCode as R
from app.models import AuditLog, BankAccount, Notification
from app.services import workflow_service
from tests.conftest import auth_headers


def h(fx, role):
    return auth_headers(fx.users[role])


# --- Emergency contacts ----------------------------------------------------------------------


def contacts_url(emp):
    return f"/api/v1/employees/{emp.id}/emergency-contacts"


def test_emergency_contacts_self_and_hr(client, acme):
    me = acme.employees["me"]
    items = [
        {"name": "Asha Parent", "relationship": "Mother", "phone": "+91 98100 00000", "is_primary": True},
        {"name": "Ravi Sibling", "relationship": "Brother", "phone": "+91 98100 00001"},
    ]
    r = client.put(contacts_url(me), json={"items": items}, headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 200, r.text
    assert [c["name"] for c in r.json()] == ["Asha Parent", "Ravi Sibling"]
    assert client.get(contacts_url(me), headers=h(acme, R.HR_ADMIN)).status_code == 200
    # Managers and other employees do not see them; the answer does not reveal the record exists.
    assert client.get(contacts_url(me), headers=h(acme, R.MANAGER)).status_code == 404
    outsider = acme.employees["outsider"]
    assert client.get(contacts_url(outsider), headers=h(acme, R.EMPLOYEE)).status_code == 404
    # Exactly one primary; at most five.
    bad = [{**items[0], "is_primary": False}]
    assert client.put(contacts_url(me), json={"items": bad}, headers=h(acme, R.EMPLOYEE)).status_code == 422
    many = [{**items[1], "name": f"P{i}", "is_primary": i == 0} for i in range(6)]
    assert client.put(contacts_url(me), json={"items": many}, headers=h(acme, R.EMPLOYEE)).status_code == 422


def test_contacts_isolated_between_companies(client, acme, globex):
    me = acme.employees["me"]
    assert client.get(contacts_url(me), headers=h(globex, R.COMPANY_ADMIN)).status_code == 404


# --- Bank details ---------------------------------------------------------------------------


def bank_url(emp):
    return f"/api/v1/employees/{emp.id}/bank-account"


BANK = {
    "account_holder": "Esha Employee",
    "bank_name": "Example Bank",
    "routing_code": "EXMP0001234",
    "account_number": "1234 5678 9012",
}


def test_bank_account_encrypted_masked_and_alerted(client, db, acme):
    me = acme.employees["me"]
    r = client.put(bank_url(me), json=BANK, headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["account_number_masked"] == "••••9012" and out["account_number"] is None
    assert out["status"] == "pending_verification"
    # Stored encrypted: the raw number is nowhere in the row.
    raw = db.execute(text("SELECT account_number_encrypted, account_last4 FROM bank_accounts")).one()
    assert "123456789012" not in raw[0] and raw[1] == "9012"
    # The employee is told (in-app + e-mail) so an unexpected change is noticed.
    note = db.scalar(select(Notification).where(Notification.type == "employee.bank_account_changed"))
    assert note.recipient_user_id == acme.users[R.EMPLOYEE].id and note.email_status == "pending"
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "employee.bank_account_changed"))
    assert "123456789012" not in str(audit.meta)


def test_bank_reveal_and_verify_need_payroll_process(client, db, acme):
    me = acme.employees["me"]
    client.put(bank_url(me), json=BANK, headers=h(acme, R.EMPLOYEE))
    payroll = h(acme, R.PAYROLL_ADMIN)
    # HR (no payroll) cannot see it at all; payroll sees it masked in the overview.
    assert client.get(bank_url(me), headers=h(acme, R.HR_EXECUTIVE)).status_code == 404
    rows = client.get("/api/v1/payroll/bank-accounts", headers=payroll).json()
    row = next(r for r in rows if r["employee_id"] == str(me.id))
    assert row["account"]["account_number"] is None
    r = client.post(f"{bank_url(me)}/reveal", headers=payroll)
    assert r.status_code == 200 and r.json()["account_number"] == "123456789012"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "employee.bank_account_revealed")) is not None
    assert client.post(f"{bank_url(me)}/reveal", headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(f"{bank_url(me)}/verification", json={"approve": False}, headers=payroll).status_code == 422
    r = client.post(f"{bank_url(me)}/verification", json={"approve": True}, headers=payroll)
    assert r.json()["status"] == "verified"
    # Any later change needs verification again.
    r = client.put(bank_url(me), json={**BANK, "account_number": "999988887777"}, headers=h(acme, R.EMPLOYEE))
    assert r.json()["status"] == "pending_verification" and r.json()["account_number_masked"] == "••••7777"


def test_bank_validation_and_isolation(client, db, acme, globex):
    me = acme.employees["me"]
    bad = {**BANK, "account_number": "12"}
    assert client.put(bank_url(me), json=bad, headers=h(acme, R.EMPLOYEE)).status_code == 422
    client.put(bank_url(me), json=BANK, headers=h(acme, R.EMPLOYEE))
    assert client.post(f"{bank_url(me)}/reveal", headers=h(globex, R.COMPANY_ADMIN)).status_code in (403, 404)
    assert db.scalar(select(BankAccount.tenant_id)) == acme.org.id


# --- Tax declarations -------------------------------------------------------------------------

TAX = "/api/v1/tax-declarations"


def setup_tax(client, db, acme, opens=-1, closes=30):
    payroll = h(acme, R.PAYROLL_ADMIN)
    item = client.post(
        f"{TAX}/items", json={"code": "HOUSING", "label": "Housing rent paid", "max_amount": "100000"}, headers=payroll
    )
    assert item.status_code == 201, item.text
    today = workflow_service.company_today(db, acme.org.id)
    w = {
        "financial_year": "2026-27",
        "opens_on": str(today + timedelta(days=opens)),
        "closes_on": str(today + timedelta(days=closes)),
    }
    assert client.put(f"{TAX}/windows", json=w, headers=payroll).status_code == 200
    return item.json()


def test_no_items_or_rules_ship(client, acme):
    assert client.get(f"{TAX}/items", headers=h(acme, R.EMPLOYEE)).json() == []


def test_declare_submit_and_review(client, db, acme):
    item = setup_tax(client, db, acme)
    emp = h(acme, R.EMPLOYEE)
    over = {"financial_year": "2026-27", "lines": [{"item_id": item["id"], "amount": "150000"}]}
    r = client.put(f"{TAX}/mine", json=over, headers=emp)
    assert r.status_code == 422 and "limit" in r.json()["error"]["message"]  # the company's own limit
    body = {"financial_year": "2026-27", "lines": [{"item_id": item["id"], "amount": "84000", "note": "12 x 7000"}]}
    assert client.put(f"{TAX}/mine", json=body, headers=emp).json()["status"] == "draft"
    r = client.put(f"{TAX}/mine", json={**body, "submit": True}, headers=emp)
    assert r.json()["status"] == "submitted" and r.json()["total"] in ("84000.00", 84000)
    assert client.put(f"{TAX}/mine", json=body, headers=emp).status_code == 409  # locked once submitted
    payroll = h(acme, R.PAYROLL_ADMIN)
    pending = client.get(f"{TAX}?financial_year=2026-27&status=submitted", headers=payroll).json()
    assert len(pending) == 1
    assert client.get(f"{TAX}?financial_year=2026-27", headers=emp).status_code == 403
    assert client.post(f"{TAX}/{pending[0]['id']}/review", json={"approve": False}, headers=payroll).status_code == 422
    r = client.post(f"{TAX}/{pending[0]['id']}/review", json={"approve": True}, headers=payroll)
    assert r.json()["status"] == "approved"
    assert db.scalar(select(Notification).where(Notification.type == "tax_declaration.approved")) is not None


def test_declarations_only_inside_the_window(client, db, acme):
    item = setup_tax(client, db, acme, opens=5, closes=10)
    body = {"financial_year": "2026-27", "lines": [{"item_id": item["id"], "amount": "1000"}]}
    r = client.put(f"{TAX}/mine", json=body, headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 409 and r.json()["error"]["code"] == "window_closed"


def test_only_payroll_configures(client, acme):
    r = client.post(f"{TAX}/items", json={"code": "X1", "label": "Something"}, headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 403


# --- Policies ----------------------------------------------------------------------------------

POL = "/api/v1/policies"


def test_policy_versions_and_acknowledgements(client, db, acme):
    hr = h(acme, R.HR_ADMIN)
    p = client.post(POL, json={"title": "Code of conduct", "body": "Be kind."}, headers=hr)
    assert p.status_code == 201, p.text
    pid = p.json()["id"]
    emp = h(acme, R.EMPLOYEE)
    assert client.get(POL, headers=emp).json() == []  # drafts are not visible
    assert client.post(f"{POL}/{pid}/publish", headers=hr).json()["current_version"] == 1
    assert db.scalar(select(Notification).where(Notification.type == "policy.published")) is not None
    mine = client.get(POL, headers=emp).json()
    assert mine[0]["body"] == "Be kind." and mine[0]["my_acknowledged_at"] is None
    r = client.post(f"{POL}/{pid}/acknowledge", json={"version": 1}, headers=emp)
    assert r.status_code == 200 and r.json()["my_acknowledged_at"] is not None
    assert client.post(f"{POL}/{pid}/acknowledge", json={"version": 1}, headers=emp).status_code == 200  # idempotent
    # A new version needs a new acknowledgement; acknowledging the old one is refused.
    client.put(f"{POL}/{pid}", json={"title": "Code of conduct", "body": "Be kind. Be on time."}, headers=hr)
    client.post(f"{POL}/{pid}/publish", headers=hr)
    assert client.get(POL, headers=emp).json()[0]["my_acknowledged_at"] is None
    stale = client.post(f"{POL}/{pid}/acknowledge", json={"version": 1}, headers=emp)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_version"
    report = client.get(f"{POL}/{pid}/acknowledgements", headers=hr).json()
    me = next(r for r in report if r["email"] == acme.users[R.EMPLOYEE].email)
    assert me["acknowledged_at"] is None
    assert client.get(f"{POL}/{pid}/acknowledgements", headers=emp).status_code == 403
    assert client.post(POL, json={"title": "Mine", "body": "x"}, headers=emp).status_code == 403


def test_policies_isolated(client, acme, globex):
    pid = client.post(POL, json={"title": "Acme only", "body": "Text"}, headers=h(acme, R.HR_ADMIN)).json()["id"]
    client.post(f"{POL}/{pid}/publish", headers=h(acme, R.HR_ADMIN))
    assert client.get(POL, headers=h(globex, R.COMPANY_ADMIN)).json() == []
    r = client.post(f"{POL}/{pid}/acknowledge", json={"version": 1}, headers=h(globex, R.COMPANY_ADMIN))
    assert r.status_code == 404
