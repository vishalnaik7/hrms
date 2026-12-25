"""Phase 18 features 7–8: continuous feedback (give, visibility shared / manager-only, requests,
summaries, moderation; never wired to pay, promotion or employment) and employee–manager 1:1
meetings (reporting-line pairs, agenda, shared and private notes with strict privacy, action
items, recurrence, reminders), with RBAC, audit, notifications and tenant isolation."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import (
    AuditLog,
    CompensationProposal,
    DomainEvent,
    FeedbackEntry,
    Notification,
    OneOnOneMeeting,
)
from app.services import one_on_one_service
from tests.conftest import auth_headers

F = "/api/v1/feedback"
O = "/api/v1/one-on-ones"  # noqa: E741


def h(fx, role):
    return auth_headers(fx.users[role])


def soon(days=1, hours=0):
    return (datetime.now(UTC) + timedelta(days=days, hours=hours)).isoformat()


# ------------------------------------------------------------------ feedback


def test_feedback_visibility_and_no_decision_side_effects(client, db, acme):
    emp, mgr, hr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER), h(acme, R.HR_ADMIN)
    me, report = acme.employees["me"], acme.employees["report_a"]
    events_before = db.scalar(select(func.count()).select_from(DomainEvent))
    # The manager praises Esha (shared) and leaves a manager-only note about her.
    r = client.post(F, json={"recipient_employee_id": str(me.id), "kind": "praise", "body": "Great demo"}, headers=mgr)
    assert r.status_code == 201 and r.json()["relationship"] == "manager"
    private = client.post(
        F,
        json={
            "recipient_employee_id": str(me.id),
            "kind": "constructive",
            "visibility": "manager_only",
            "body": "Coach on estimates",
        },
        headers=mgr,
    )
    assert private.status_code == 201
    # Esha gives feedback to her peer (same manager) and to her manager.
    r = client.post(
        F, json={"recipient_employee_id": str(report.id), "kind": "general", "body": "Thanks!"}, headers=emp
    )
    assert r.json()["relationship"] == "peer"
    r = client.post(
        F,
        json={"recipient_employee_id": str(acme.employees["manager"].id), "kind": "praise", "body": "Clear goals"},
        headers=emp,
    )
    assert r.json()["relationship"] == "direct_report"

    # Validation.
    assert (
        client.post(
            F, json={"recipient_employee_id": str(me.id), "kind": "praise", "body": "x"}, headers=mgr
        ).status_code
        == 422
    )
    assert (
        client.post(
            F, json={"recipient_employee_id": str(me.id), "kind": "rating", "body": "Good"}, headers=mgr
        ).status_code
        == 422
    )
    assert (
        client.post(
            F, json={"recipient_employee_id": str(me.id), "kind": "praise", "body": "Self praise"}, headers=emp
        ).status_code
        == 422
    )
    assert (
        client.post(
            F, json={"recipient_employee_id": str(me.id), "kind": "praise", "body": "Hi", "score": 5}, headers=mgr
        ).status_code
        == 422
    )

    # Esha sees the shared praise but never the manager-only note.
    received = client.get(F, headers=emp).json()
    assert [i["body"] for i in received["items"]] == ["Great demo"]
    assert "not used to decide pay" in received["notice"]
    assert client.get(F, params={"scope": "given"}, headers=emp).json()["total"] == 2
    # The manager sees both about the team; HR sees everything; employees cannot use scope=all.
    team = client.get(F, params={"scope": "team", "employee_id": str(me.id)}, headers=mgr).json()
    assert {i["visibility"] for i in team["items"]} == {"shared", "manager_only"}
    assert client.get(F, params={"scope": "all"}, headers=hr).json()["total"] == 4
    assert client.get(F, params={"scope": "all"}, headers=emp).status_code == 403
    # Summaries are counts; the employee's own excludes manager-only feedback.
    assert client.get(f"{F}/summary", headers=emp).json()["by_kind"] == {"praise": 1, "constructive": 0, "general": 0}
    assert client.get(f"{F}/summary", params={"employee_id": str(me.id)}, headers=mgr).json()["total"] == 2
    assert (
        client.get(f"{F}/summary", params={"employee_id": str(acme.employees["outsider"].id)}, headers=mgr).status_code
        == 404
    )

    # Nothing about decisions changed: no workflow events, no compensation proposals.
    assert db.scalar(select(func.count()).select_from(DomainEvent)) == events_before
    assert db.scalar(select(func.count()).select_from(CompensationProposal)) == 0
    # The recipient was notified of shared feedback only, without its content.
    notes = db.scalars(
        select(Notification).where(
            Notification.recipient_user_id == acme.users[R.EMPLOYEE].id, Notification.type == "feedback.received"
        )
    ).all()
    assert len(notes) == 1 and "Great demo" not in (notes[0].title + (notes[0].body or ""))
    # Audit has no feedback text.
    logs = db.scalars(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action == "feedback.given")
    ).all()
    assert len(logs) == 4 and not any("Coach" in str(getattr(a, "metadata_", "")) for a in logs)

    # Moderation: HR (performance:manage) only, with a reason.
    pid = private.json()["id"]
    assert client.request("DELETE", f"{F}/{pid}", json={"reason": "Inappropriate"}, headers=mgr).status_code == 403
    assert client.request("DELETE", f"{F}/{pid}", json={"reason": "Inappropriate"}, headers=hr).status_code == 204
    assert db.get(FeedbackEntry, pid) is None


def test_feedback_requests(client, db, acme):
    emp, mgr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER)
    me = acme.employees["me"]
    peer_user = acme.users[R.HR_EXECUTIVE]
    r = client.post(
        f"{F}/requests", json={"responder_user_id": str(peer_user.id), "message": "How was my demo?"}, headers=emp
    )
    assert r.status_code == 201
    req = r.json()
    assert client.post(f"{F}/requests", json={"responder_user_id": str(peer_user.id)}, headers=emp).status_code == 409
    assert (
        client.post(
            f"{F}/requests", json={"responder_user_id": str(acme.users[R.EMPLOYEE].id)}, headers=emp
        ).status_code
        == 422
    )
    # An employee cannot request feedback about someone else; the manager can about a report.
    other = {"responder_user_id": str(peer_user.id), "subject_employee_id": str(acme.employees["outsider"].id)}
    assert client.post(f"{F}/requests", json=other, headers=emp).status_code == 403
    r = client.post(
        f"{F}/requests", json={"responder_user_id": str(peer_user.id), "subject_employee_id": str(me.id)}, headers=mgr
    )
    assert r.status_code == 201
    peer = h(acme, R.HR_EXECUTIVE)
    incoming = client.get(f"{F}/requests", headers=peer).json()
    assert incoming["total"] == 2
    # Answering closes the request and tells the requester.
    r = client.post(
        F,
        json={"recipient_employee_id": str(me.id), "kind": "praise", "body": "Clear and calm", "request_id": req["id"]},
        headers=peer,
    )
    assert r.status_code == 201
    assert (
        client.get(f"{F}/requests", params={"direction": "outgoing"}, headers=emp).json()["items"][0]["status"]
        == "completed"
    )
    # A closed request cannot be answered again; a stranger cannot answer it.
    again = {"recipient_employee_id": str(me.id), "kind": "praise", "body": "Again", "request_id": req["id"]}
    assert client.post(F, json=again, headers=peer).status_code == 409
    assert client.post(F, json=again, headers=h(acme, R.FINANCE)).status_code == 404
    # Decline (responder only) and cancel (requester only).
    second = client.get(f"{F}/requests", params={"status": "open"}, headers=peer).json()["items"][0]
    assert client.post(f"{F}/requests/{second['id']}/cancel", headers=peer).status_code == 403
    assert client.post(f"{F}/requests/{second['id']}/decline", headers=peer).json()["status"] == "declined"
    assert client.post(f"{F}/requests/{second['id']}/decline", headers=peer).status_code == 409
    assert (
        db.scalar(
            select(func.count()).where(
                Notification.recipient_user_id == peer_user.id, Notification.type == "feedback.requested"
            )
        )
        == 2
    )


# ------------------------------------------------------------------ 1:1 meetings


def test_one_on_one_privacy_agenda_items_and_recurrence(client, db, acme):
    emp, mgr, hr = h(acme, R.EMPLOYEE), h(acme, R.MANAGER), h(acme, R.HR_ADMIN)
    me = acme.employees["me"]
    body = {
        "with_employee_id": str(me.id),
        "scheduled_at": soon(2),
        "recurrence": "weekly",
        "agenda": [{"text": "Project update"}],
    }
    # Only within the reporting line (or with one's own manager).
    assert (
        client.post(O, json={**body, "with_employee_id": str(acme.employees["outsider"].id)}, headers=mgr).status_code
        == 403
    )
    assert client.post(O, json={**body, "scheduled_at": "2020-01-01T10:00:00+00:00"}, headers=mgr).status_code == 422
    assert client.post(O, json={**body, "duration_minutes": 2}, headers=mgr).status_code == 422
    r = client.post(O, json=body, headers=mgr)
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["my_role"] == "manager" and m["agenda"][0]["text"] == "Project update"
    # Esha can also schedule with her own manager.
    r2 = client.post(
        O, json={"with_employee_id": str(acme.employees["manager"].id), "scheduled_at": soon(3)}, headers=emp
    )
    assert r2.status_code == 201 and r2.json()["my_role"] == "employee"

    # Shared notes and agenda for both; private notes for their author only.
    mid = m["id"]
    r = client.patch(
        f"{O}/{mid}", json={"shared_notes": "Agreed on scope", "agenda": [{"text": "Career"}]}, headers=emp
    )
    assert r.status_code == 200 and r.json()["shared_notes"] == "Agreed on scope"
    client.put(f"{O}/{mid}/private-note", json={"body": "Seems tired - check workload"}, headers=mgr)
    client.put(f"{O}/{mid}/private-note", json={"body": "Ask about training budget"}, headers=emp)
    assert client.get(f"{O}/{mid}", headers=mgr).json()["my_private_note"] == "Seems tired - check workload"
    seen_by_emp = client.get(f"{O}/{mid}", headers=emp)
    assert seen_by_emp.json()["my_private_note"] == "Ask about training budget"
    assert "Seems tired" not in seen_by_emp.text
    # HR sees that it happens, never what was said; others cannot see it at all.
    hr_view = client.get(f"{O}/{mid}", headers=hr)
    assert hr_view.status_code == 200
    assert "agenda" not in hr_view.json() and "Seems tired" not in hr_view.text and "Agreed" not in hr_view.text
    assert client.get(f"{O}/{mid}", headers=h(acme, R.FINANCE)).status_code == 404
    assert client.get(O, params={"scope": "company"}, headers=hr).json()["total"] == 2
    assert client.get(O, params={"scope": "company"}, headers=emp).status_code == 403
    assert client.patch(f"{O}/{mid}", json={"shared_notes": "hijack"}, headers=h(acme, R.FINANCE)).status_code == 404
    # Audit metadata never carries notes.
    logs = db.scalars(
        select(AuditLog).where(AuditLog.tenant_id == acme.org.id, AuditLog.action.like("one_on_one.%"))
    ).all()
    assert logs and not any("tired" in str(getattr(a, "metadata_", "")) for a in logs)

    # Action items: owner must be a participant; open ones carry over in the series.
    assert (
        client.post(
            f"{O}/{mid}/action-items",
            json={"title": "Share plan", "owner_employee_id": str(acme.employees["outsider"].id)},
            headers=mgr,
        ).status_code
        == 422
    )
    r = client.post(
        f"{O}/{mid}/action-items", json={"title": "Share plan", "owner_employee_id": str(me.id)}, headers=mgr
    )
    assert r.status_code == 201
    item = r.json()["action_items"][0]
    # Completing a weekly meeting schedules the next one in the series, once.
    done = client.post(f"{O}/{mid}/complete", json={"follow_up_date": "2027-01-15"}, headers=emp).json()
    assert done["status"] == "completed" and done["next_meeting_id"]
    assert client.post(f"{O}/{mid}/complete", json={}, headers=emp).status_code == 409
    nxt = client.get(f"{O}/{done['next_meeting_id']}", headers=emp).json()
    assert nxt["series_id"] == m["series_id"] and [i["title"] for i in nxt["action_items"]] == ["Share plan"]
    assert nxt["my_private_note"] is None  # private notes stay on their meeting
    client.post(f"{O}/action-items/{item['id']}", json={"done": True}, headers=emp)
    assert client.get(f"{O}/{done['next_meeting_id']}", headers=emp).json()["action_items"] == []
    # Cancelling the series.
    r = client.post(f"{O}/{done['next_meeting_id']}/cancel", json={"series": True}, headers=mgr)
    assert r.json()["status"] == "cancelled"
    assert client.get(O, headers=emp).json()["total"] == 1  # only the meeting Esha scheduled remains


def test_reminders_are_sent_once(client, db, acme):
    mgr = h(acme, R.MANAGER)
    r = client.post(O, json={"with_employee_id": str(acme.employees["me"].id), "scheduled_at": soon(0, 5)}, headers=mgr)
    assert r.status_code == 201
    client.post(O, json={"with_employee_id": str(acme.employees["me"].id), "scheduled_at": soon(5)}, headers=mgr)
    assert one_on_one_service.send_reminders(db) == 1
    assert one_on_one_service.send_reminders(db) == 0
    assert db.scalar(select(func.count()).where(Notification.type == "one_on_one.reminder")) == 2


def test_tenant_isolation(client, db, acme, globex):
    r = client.post(
        O, json={"with_employee_id": str(acme.employees["me"].id), "scheduled_at": soon(2)}, headers=h(acme, R.MANAGER)
    )
    mid = r.json()["id"]
    client.post(
        F,
        json={"recipient_employee_id": str(acme.employees["me"].id), "kind": "praise", "body": "Nice work"},
        headers=h(acme, R.MANAGER),
    )
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{O}/{mid}", headers=g).status_code == 404
    assert client.get(F, params={"scope": "all"}, headers=g).json()["total"] == 0
    assert (
        client.post(
            F,
            json={"recipient_employee_id": str(acme.employees["me"].id), "kind": "praise", "body": "Hello"},
            headers=g,
        ).status_code
        == 404
    )
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(OneOnOneMeeting)) == 0
        assert db.scalar(select(func.count()).select_from(FeedbackEntry)) == 0
