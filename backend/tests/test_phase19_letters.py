"""Phase 19 batch 3, module 15: HR letters. Templates use a fixed list of placeholders (unknown ones
are refused); salary/exit data and salary or relieving letters are sensitive; a letter with missing
data is refused, never filled with blanks; a sensitive letter needs approval by someone other than
its preparer, requester and employee before it is issued; the issued PDF carries its SHA-256 and is
downloadable by the employee and HR only; employees request requestable letters; isolation; audit."""

import hashlib

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog
from tests.conftest import auth_headers

L = "/api/v1/letters"
EMPLOYMENT = (
    "This is to certify that {{employee.full_name}} ({{employee.employee_code}}) has worked with "
    "{{company.name}} since {{employee.date_of_joining}}."
)
SALARY = "{{employee.full_name}} draws an annual CTC of {{salary.currency}} {{salary.annual_ctc}}."


def h(fx, role):
    return auth_headers(fx.users[role])


def template(client, fx, name, body, kind="employment_verification", **kw):
    r = client.post(
        f"{L}/templates",
        json={"name": name, "kind": kind, "subject": "To whom it may concern", "body": body, **kw},
        headers=h(fx, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_templates_validate_placeholders_and_sensitivity(client, acme, globex):
    bad = client.post(
        f"{L}/templates",
        json={"name": "Bad", "kind": "custom", "subject": "Hi", "body": "Dear {{employee.bank_account}}, hello."},
        headers=h(acme, R.HR_ADMIN),
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unknown_placeholder"
    unclosed = client.post(
        f"{L}/templates",
        json={"name": "Bad2", "kind": "custom", "subject": "Hi", "body": "Dear {{employee.full_name, hello."},
        headers=h(acme, R.HR_ADMIN),
    )
    assert unclosed.status_code == 422
    body = {"name": "Xy", "kind": "custom", "subject": "Hi", "body": EMPLOYMENT}
    assert client.post(f"{L}/templates", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(f"{L}/templates", json=body, headers=h(acme, R.MANAGER)).status_code == 403
    plain = template(client, acme, "Employment verification", EMPLOYMENT, employee_requestable=True)
    assert plain["sensitive"] is False
    assert template(client, acme, "Salary", SALARY, kind="custom")["sensitive"] is True  # salary placeholder
    assert template(client, acme, "Relieving", EMPLOYMENT, kind="relieving")["sensitive"] is True  # kind
    # Employees see requestable templates only, without the text.
    seen = client.get(f"{L}/templates", headers=h(acme, R.EMPLOYEE)).json()
    assert [t["name"] for t in seen] == ["Employment verification"] and "body" not in seen[0]
    assert client.get(f"{L}/templates", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json() == []


def test_sensitive_letter_needs_independent_approval(client, db, acme, globex):
    tpl = template(client, acme, "Salary certificate", SALARY, kind="salary_certificate")
    me = str(acme.employees["me"].id)
    prep = client.post(
        f"{L}/prepare", json={"template_id": tpl["id"], "employee_id": me}, headers=h(acme, R.HR_EXECUTIVE)
    )
    assert prep.status_code == 201, prep.text
    letter = prep.json()
    assert letter["status"] == "pending_approval" and letter["sensitive"] is True
    assert "900,000.00" in letter["body"] and "{{" not in letter["body"]
    # Cannot be issued before approval; the preparer cannot approve (no permission here) and
    # an approver who prepared it is refused.
    issue = client.post(f"{L}/{letter['id']}/issue", headers=h(acme, R.HR_EXECUTIVE))
    assert issue.status_code == 409 and issue.json()["error"]["code"] == "approval_required"
    assert (
        client.post(f"{L}/{letter['id']}/decision", json={"approve": True}, headers=h(acme, R.HR_EXECUTIVE)).status_code
        == 403
    )
    own = client.post(
        f"{L}/prepare", json={"template_id": tpl["id"], "employee_id": me}, headers=h(acme, R.HR_ADMIN)
    ).json()
    self_ok = client.post(f"{L}/{own['id']}/decision", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert self_ok.status_code == 403 and self_ok.json()["error"]["code"] == "self_approval"
    # Rejection needs a reason.
    assert (
        client.post(f"{L}/{letter['id']}/decision", json={"approve": False}, headers=h(acme, R.HR_ADMIN)).status_code
        == 422
    )
    ok = client.post(f"{L}/{letter['id']}/decision", json={"approve": True}, headers=h(acme, R.HR_ADMIN))
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    # The employee does not see the text before it is issued.
    mine = client.get(f"{L}/{letter['id']}", headers=h(acme, R.EMPLOYEE)).json()
    assert mine["body"] is None
    out = client.post(f"{L}/{letter['id']}/issue", headers=h(acme, R.HR_EXECUTIVE))
    assert out.status_code == 200 and out.json()["status"] == "issued" and len(out.json()["sha256"]) == 64
    pdf = client.get(f"{L}/{letter['id']}/pdf", headers=h(acme, R.EMPLOYEE))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert hashlib.sha256(pdf.content).hexdigest() == out.json()["sha256"]
    # Nobody else outside HR can see it.
    assert client.get(f"{L}/{letter['id']}", headers=h(acme, R.MANAGER)).status_code == 404
    assert client.get(f"{L}/{letter['id']}/pdf", headers=h(acme, R.MANAGER)).status_code == 404
    assert client.get(f"{L}/{letter['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404
    assert client.get(L, params={"scope": "all"}, headers=h(acme, R.EMPLOYEE)).status_code == 403
    # An issued letter cannot be issued again or cancelled.
    assert client.post(f"{L}/{letter['id']}/issue", headers=h(acme, R.HR_EXECUTIVE)).status_code == 409
    assert (
        client.post(f"{L}/{letter['id']}/cancel", json={"reason": "no longer"}, headers=h(acme, R.HR_ADMIN)).status_code
        == 409
    )
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("letters.%"))))
    assert {"letters.prepared", "letters.approved", "letters.issued", "letters.downloaded"} <= actions


def test_missing_data_is_refused_and_no_self_letters(client, acme):
    tpl = template(
        client,
        acme,
        "Relieving letter",
        "{{employee.full_name}} was relieved on {{exit.last_working_day}}.",
        kind="relieving",
    )
    r = client.post(
        f"{L}/prepare",
        json={"template_id": tpl["id"], "employee_id": str(acme.employees["me"].id)},
        headers=h(acme, R.HR_ADMIN),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "missing_data"
    assert r.json()["error"]["details"]["missing"] == ["exit.last_working_day"]
    plain = template(client, acme, "Employment", EMPLOYMENT)
    hr_emp = str(acme.users[R.HR_ADMIN].membership.employee_id)
    own = client.post(
        f"{L}/prepare", json={"template_id": plain["id"], "employee_id": hr_emp}, headers=h(acme, R.HR_ADMIN)
    )
    assert own.status_code == 403 and own.json()["error"]["code"] == "self_letter"


def test_employee_request_flow(client, acme):
    tpl = template(client, acme, "Employment verification", EMPLOYMENT, employee_requestable=True)
    hidden = template(client, acme, "Internal only", EMPLOYMENT)
    no = client.post(f"{L}/requests", json={"template_id": hidden["id"]}, headers=h(acme, R.EMPLOYEE))
    assert no.status_code == 404
    req = client.post(
        f"{L}/requests",
        json={"template_id": tpl["id"], "purpose": "Visa application", "addressee": "The Consul"},
        headers=h(acme, R.EMPLOYEE),
    )
    assert req.status_code == 201 and req.json()["status"] == "requested"
    queue = client.get(L, params={"scope": "all", "status": "requested"}, headers=h(acme, R.HR_EXECUTIVE)).json()
    assert [x["id"] for x in queue["items"]] == [req.json()["id"]]
    prep = client.post(f"{L}/prepare", json={"letter_id": req.json()["id"]}, headers=h(acme, R.HR_EXECUTIVE))
    assert prep.status_code == 201, prep.text
    assert prep.json()["status"] == "approved"  # not sensitive: ready to issue
    assert "Esha Employee" in prep.json()["body"]
    issued = client.post(f"{L}/{req.json()['id']}/issue", headers=h(acme, R.HR_EXECUTIVE))
    assert issued.status_code == 200 and issued.json()["status"] == "issued"
    mine = client.get(L, headers=h(acme, R.EMPLOYEE)).json()["items"]
    assert mine[0]["status"] == "issued" and mine[0]["body"]
    # Withdrawing: only the employee's own pending request.
    req2 = client.post(f"{L}/requests", json={"template_id": tpl["id"]}, headers=h(acme, R.EMPLOYEE)).json()
    assert (
        client.post(f"{L}/{req2['id']}/cancel", json={"reason": "Not needed"}, headers=h(acme, R.EMPLOYEE)).json()[
            "status"
        ]
        == "cancelled"
    )
