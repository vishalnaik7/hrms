"""Phase 19 batch 3, module 14: HR helpdesk. Any employee raises tickets; categories (HR only) set
the targets and confidentiality; confidential tickets are visible only to the requester and holders
of helpdesk:confidential; agents never work their own tickets; internal notes and internal files
never reach the requester; resolving needs a note; the requester closes with a rating, reopens
within 7 days with a reason, or withdraws; breach notices are sent once; resolved tickets close
themselves; tenant isolation; audit."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.permissions import RoleCode as R
from app.models import AuditLog, HelpdeskTicket, Notification
from app.services import helpdesk_service
from tests.conftest import auth_headers

H = "/api/v1/helpdesk"
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def h(fx, role):
    return auth_headers(fx.users[role])


def category(client, fx, name="Payroll queries", confidential=False, first=4, resolution=24):
    r = client.post(
        f"{H}/categories",
        json={
            "name": name,
            "confidential": confidential,
            "first_response_hours": first,
            "resolution_hours": resolution,
        },
        headers=h(fx, R.HR_ADMIN),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ticket(client, fx, cat, who=R.EMPLOYEE, subject="Payslip shows wrong bank"):
    r = client.post(
        f"{H}/tickets",
        json={"category_id": cat, "subject": subject, "description": "Please check my payslip for May."},
        headers=h(fx, who),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_categories_are_hr_only(client, acme):
    body = {"name": "IT", "first_response_hours": 4, "resolution_hours": 24}
    assert client.post(f"{H}/categories", json=body, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(f"{H}/categories", json=body, headers=h(acme, R.HR_EXECUTIVE)).status_code == 403
    inverted = client.post(f"{H}/categories", json={**body, "first_response_hours": 48}, headers=h(acme, R.HR_ADMIN))
    assert inverted.status_code == 422 and inverted.json()["error"]["code"] == "invalid_targets"
    assert client.post(f"{H}/categories", json=body, headers=h(acme, R.HR_ADMIN)).status_code == 201
    assert client.post(f"{H}/categories", json=body, headers=h(acme, R.HR_ADMIN)).status_code == 409
    assert [c["name"] for c in client.get(f"{H}/categories", headers=h(acme, R.EMPLOYEE)).json()] == ["IT"]


def test_ticket_flow_internal_notes_and_rating(client, db, acme, globex):
    cat = category(client, acme)
    t = ticket(client, acme, cat)
    assert t["number"].startswith("HD-") and t["status"] == "open" and t["confidential"] is False
    # Agents see it in the queue; other employees and other companies do not.
    queue = client.get(f"{H}/queue", headers=h(acme, R.HR_EXECUTIVE)).json()
    assert [x["id"] for x in queue["items"]] == [t["id"]]
    assert client.get(f"{H}/queue", headers=h(acme, R.MANAGER)).status_code == 403
    assert client.get(f"{H}/tickets/{t['id']}", headers=h(acme, R.MANAGER)).status_code == 404
    assert client.get(f"{H}/tickets/{t['id']}", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404
    # The requester cannot write internal notes; agents can, and the requester never sees them.
    own_note = client.post(
        f"{H}/tickets/{t['id']}/messages", json={"body": "x", "internal": True}, headers=h(acme, R.EMPLOYEE)
    )
    assert own_note.status_code in (403, 422)
    client.post(
        f"{H}/tickets/{t['id']}/messages",
        json={"body": "Bank changed last month", "internal": True},
        headers=h(acme, R.HR_EXECUTIVE),
    )
    reply = client.post(
        f"{H}/tickets/{t['id']}/messages", json={"body": "We are checking it."}, headers=h(acme, R.HR_EXECUTIVE)
    )
    assert reply.status_code == 201 and reply.json()["first_responded_at"]
    up = client.post(
        f"{H}/tickets/{t['id']}/attachments",
        files={"file": ("bank.pdf", PDF, "application/pdf")},
        data={"internal": "true"},
        headers=h(acme, R.HR_EXECUTIVE),
    )
    assert up.status_code == 201, up.text
    file_msg = next(m for m in up.json()["messages"] if m["file"])
    seen = client.get(f"{H}/tickets/{t['id']}", headers=h(acme, R.EMPLOYEE)).json()
    assert all(not m["internal"] for m in seen["messages"])
    assert "Bank changed last month" not in str(seen)
    assert (
        client.get(f"{H}/tickets/{t['id']}/messages/{file_msg['id']}/file", headers=h(acme, R.EMPLOYEE)).status_code
        == 404
    )
    assert (
        client.get(f"{H}/tickets/{t['id']}/messages/{file_msg['id']}/file", headers=h(acme, R.HR_EXECUTIVE)).status_code
        == 200
    )
    # Assignment goes to agents only.
    me_user = str(acme.users[R.EMPLOYEE].id)
    assert client.post(
        f"{H}/tickets/{t['id']}/assign", json={"user_id": me_user}, headers=h(acme, R.HR_EXECUTIVE)
    ).status_code in (
        403,
        409,
        422,
    )
    agent = str(acme.users[R.HR_EXECUTIVE].id)
    assert (
        client.post(f"{H}/tickets/{t['id']}/assign", json={"user_id": agent}, headers=h(acme, R.HR_ADMIN)).status_code
        == 200
    )
    # Resolving needs a note; the requester cannot resolve.
    tr = f"{H}/tickets/{t['id']}/transition"
    assert (
        client.post(tr, json={"to": "resolved"}, headers=h(acme, R.HR_EXECUTIVE)).json()["error"]["code"]
        == "note_required"
    )
    assert client.post(tr, json={"to": "resolved", "note": "x"}, headers=h(acme, R.EMPLOYEE)).status_code == 409
    done = client.post(tr, json={"to": "resolved", "note": "Bank details corrected."}, headers=h(acme, R.HR_EXECUTIVE))
    assert done.status_code == 200 and done.json()["status"] == "resolved"
    # Reopen needs a reason; then close with a rating.
    assert client.post(tr, json={"to": "in_progress"}, headers=h(acme, R.EMPLOYEE)).status_code == 422
    again = client.post(tr, json={"to": "in_progress", "note": "Still wrong"}, headers=h(acme, R.EMPLOYEE))
    assert again.status_code == 200 and again.json()["status"] == "in_progress"
    client.post(tr, json={"to": "resolved", "note": "Fixed for real."}, headers=h(acme, R.HR_EXECUTIVE))
    closed = client.post(tr, json={"to": "closed", "satisfaction": 4, "comment": "Thanks"}, headers=h(acme, R.EMPLOYEE))
    assert closed.status_code == 200 and closed.json()["satisfaction"] == 4
    assert client.post(tr, json={"to": "in_progress", "note": "x"}, headers=h(acme, R.HR_EXECUTIVE)).status_code == 409
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("helpdesk.%"))))
    assert {"helpdesk.created", "helpdesk.assigned", "helpdesk.status_changed"} <= actions


def test_confidential_tickets(client, db, acme):
    cat = category(client, acme, name="Harassment (confidential)", confidential=True)
    t = ticket(client, acme, cat, subject="A confidential concern")
    assert t["confidential"] is True
    # A plain agent cannot see it anywhere; the confidential agent can.
    assert client.get(f"{H}/queue", headers=h(acme, R.HR_EXECUTIVE)).json()["items"] == []
    assert client.get(f"{H}/tickets/{t['id']}", headers=h(acme, R.HR_EXECUTIVE)).status_code == 404
    assert client.get(f"{H}/tickets/{t['id']}", headers=h(acme, R.HR_ADMIN)).status_code == 200
    # It cannot be assigned to an agent without confidential access, nor moved to an open category.
    agent = str(acme.users[R.HR_EXECUTIVE].id)
    assert (
        client.post(f"{H}/tickets/{t['id']}/assign", json={"user_id": agent}, headers=h(acme, R.HR_ADMIN)).status_code
        != 200
    )
    open_cat = category(client, acme, name="General")
    moved = client.patch(f"{H}/tickets/{t['id']}", json={"category_id": open_cat}, headers=h(acme, R.HR_ADMIN))
    assert moved.status_code == 409 and moved.json()["error"]["code"] == "confidential"
    # Notifications about it go to confidential agents only.
    db.expire_all()
    told = set(db.scalars(select(Notification.recipient_user_id).where(Notification.resource_id == str(t["id"]))))
    assert acme.users[R.HR_EXECUTIVE].id not in told
    # An agent never handles their own ticket: HR Admin's own ticket is out of their queue.
    own = ticket(client, acme, open_cat, who=R.HR_ADMIN, subject="My own question")
    assert own["id"] not in [x["id"] for x in client.get(f"{H}/queue", headers=h(acme, R.HR_ADMIN)).json()["items"]]
    assert client.get(f"{H}/tickets/{own['id']}", headers=h(acme, R.HR_EXECUTIVE)).status_code == 200


def test_breach_notice_once_and_auto_close(client, db, acme):
    cat = category(client, acme, first=1, resolution=2)
    t = ticket(client, acme, cat)
    later = datetime.now(UTC) + timedelta(hours=3)
    assert helpdesk_service.notify_breaches(db, now=later) == 1
    assert helpdesk_service.notify_breaches(db, now=later) == 0  # once only
    q = client.get(f"{H}/queue", params={"breached": "true"}, headers=h(acme, R.HR_EXECUTIVE)).json()
    assert q["items"] == []  # not yet past its target in real time
    res = client.post(
        f"{H}/tickets/{t['id']}/transition",
        json={"to": "resolved", "note": "Answered."},
        headers=h(acme, R.HR_EXECUTIVE),
    )
    assert res.status_code == 200, res.text
    assert helpdesk_service.auto_close(db, now=datetime.now(UTC) + timedelta(days=8)) == 1
    db.expire_all()
    row = db.get(HelpdeskTicket, t["id"])
    assert row.status == "closed" and row.closed_at is not None
    # A closed ticket stays closed.
    tr = f"{H}/tickets/{t['id']}/transition"
    shut = client.post(tr, json={"to": "in_progress", "note": "again"}, headers=h(acme, R.EMPLOYEE))
    assert shut.status_code == 409 and shut.json()["error"]["code"] == "invalid_transition"
    # A resolved ticket can be reopened for 7 days only.
    t2 = ticket(client, acme, cat, subject="Second question")
    tr2 = f"{H}/tickets/{t2['id']}/transition"
    ok = client.post(tr2, json={"to": "resolved", "note": "Answered."}, headers=h(acme, R.HR_EXECUTIVE))
    assert ok.status_code == 200, ok.text
    old = datetime.now(UTC) - timedelta(days=8)
    db.execute(update(HelpdeskTicket).where(HelpdeskTicket.id == t2["id"]).values(resolved_at=old))
    db.commit()
    late = client.post(tr2, json={"to": "in_progress", "note": "again"}, headers=h(acme, R.EMPLOYEE))
    assert late.status_code == 409 and late.json()["error"]["code"] == "reopen_expired"
    report = client.get(f"{H}/report", headers=h(acme, R.HR_ADMIN))
    assert report.status_code == 200
    assert client.get(f"{H}/report", headers=h(acme, R.HR_EXECUTIVE)).status_code == 403
