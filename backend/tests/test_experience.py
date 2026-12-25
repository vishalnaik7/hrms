"""Polls (eligibility, duplicates, anonymity, results visibility) and recognition (audience,
reporting, audited moderation), including entitlements and tenant isolation."""

import threading
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.main import app
from app.models import AuditLog, PollParticipation, PollResponse, RecognitionModeration
from tests.conftest import auth_headers
from tests.test_entitlements import override

P = "/api/v1/company/polls"
RC = "/api/v1/company/recognition"


def h(user):
    return auth_headers(user)


def make_poll(client, acme, **kw):
    body = {"question": "Where should the offsite be?", "options": ["Goa", "Coorg", "Online"], **kw}
    r = client.post(P, json=body, headers=h(acme.users[R.HR_ADMIN]))
    assert r.status_code == 201, r.text
    poll = r.json()
    r = client.post(f"{P}/{poll['id']}/publish", headers=h(acme.users[R.HR_ADMIN]))
    assert r.status_code == 200, r.text
    return r.json()


class TestPolls:
    def test_vote_once_and_results_after_vote(self, client, acme):
        poll = make_poll(client, acme)
        emp = h(acme.users[R.EMPLOYEE])
        seen = client.get(f"{P}/{poll['id']}", headers=emp).json()
        assert seen["open_for_voting"] and seen["results_visible"] is False and seen["options"][0]["votes"] is None
        r = client.post(f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][1]["id"]}, headers=emp)
        assert r.status_code == 200 and r.json()["has_voted"] and r.json()["results_visible"]
        assert r.json()["options"][1]["votes"] == 1 and r.json()["my_option_id"] == poll["options"][1]["id"]
        dup = client.post(f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][0]["id"]}, headers=emp)
        assert dup.status_code == 409 and dup.json()["error"]["code"] == "already_voted"
        rows = client.get(f"{P}/{poll['id']}/responses", headers=h(acme.users[R.HR_ADMIN])).json()
        assert rows[0]["option"] == "Coorg" and rows[0]["employee"]["full_name"] == "Esha Employee"
        assert client.get(f"{P}/{poll['id']}/responses", headers=emp).status_code == 403

    def test_anonymous_poll_stores_no_link(self, client, db, acme):
        poll = make_poll(client, acme, anonymous=True, results_visibility="always")
        emp = acme.users[R.EMPLOYEE]
        r = client.post(f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][0]["id"]}, headers=h(emp))
        assert r.status_code == 200 and r.json()["my_option_id"] is None
        assert db.scalar(select(func.count()).select_from(PollResponse).where(PollResponse.poll_id == poll["id"])) == 0
        assert (
            db.scalar(
                select(func.count()).select_from(PollParticipation).where(PollParticipation.poll_id == poll["id"])
            )
            == 1
        )
        r = client.get(f"{P}/{poll['id']}/responses", headers=h(acme.users[R.HR_ADMIN]))
        assert r.status_code == 409 and r.json()["error"]["code"] == "poll_anonymous"
        # The audit entry records that someone voted, never the answer.
        meta = db.scalar(select(AuditLog.meta).where(AuditLog.action == "poll.voted", AuditLog.actor_user_id == emp.id))
        assert not meta or "option" not in str(meta)
        assert (
            client.put(
                f"{P}/{poll['id']}",
                json={"question": "Changed?", "options": ["a", "b"]},
                headers=h(acme.users[R.HR_ADMIN]),
            ).status_code
            == 409
        )

    def test_audience_dates_and_closing(self, client, acme, factory):
        fin = str(acme.departments["FIN"].id)
        poll = make_poll(client, acme, audience={"all": False, "department_ids": [fin]})
        emp = h(acme.users[R.EMPLOYEE])  # Engineering
        assert client.get(f"{P}/{poll['id']}", headers=emp).status_code == 404
        assert (
            client.post(
                f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][0]["id"]}, headers=emp
            ).status_code
            == 404
        )
        assert poll["id"] not in {p["id"] for p in client.get(P, headers=emp).json()["items"]}
        outsider = factory.user(acme, R.EMPLOYEE, acme.employees["outsider"])  # Finance
        assert (
            client.post(
                f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][0]["id"]}, headers=h(outsider)
            ).status_code
            == 200
        )
        future = make_poll(
            client,
            acme,
            starts_at=(datetime.now(UTC) + timedelta(days=2)).isoformat(),
            results_visibility="after_close",
        )
        r = client.post(
            f"{P}/{future['id']}/responses", json={"option_id": future["options"][0]["id"]}, headers=h(outsider)
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "poll_closed"
        hr = h(acme.users[R.HR_ADMIN])
        assert client.post(f"{P}/{poll['id']}/close", headers=hr).json()["status"] == "closed"
        assert (
            client.post(
                f"{P}/{poll['id']}/responses",
                json={"option_id": poll["options"][0]["id"]},
                headers=h(acme.users[R.MANAGER]),
            ).status_code
            == 404
        )  # manager is Engineering too
        assert client.delete(f"{P}/{poll['id']}", headers=hr).status_code == 409
        client.post(f"{P}/{poll['id']}/archive", headers=hr)
        assert client.delete(f"{P}/{poll['id']}", headers=hr).status_code == 204

    def test_only_managers_create_and_drafts_are_hidden(self, client, acme):
        emp = h(acme.users[R.EMPLOYEE])
        assert client.post(P, json={"question": "Q?", "options": ["a", "b"]}, headers=emp).status_code == 403
        draft = client.post(
            P, json={"question": "Draft?", "options": ["a", "b"]}, headers=h(acme.users[R.HR_ADMIN])
        ).json()
        assert client.get(f"{P}/{draft['id']}", headers=emp).status_code == 404

    def test_isolation_and_entitlement(self, client, db, acme, globex):
        poll = make_poll(client, acme)
        other = h(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{P}/{poll['id']}", headers=other).status_code == 404
        assert (
            client.post(
                f"{P}/{poll['id']}/responses", json={"option_id": poll["options"][0]["id"]}, headers=other
            ).status_code
            == 404
        )
        override(db, acme, feature="ess.company_polls", enabled=False)
        r = client.get(P, headers=h(acme.users[R.EMPLOYEE]))
        assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"


class TestRecognition:
    def test_post_report_and_moderation_trail(self, client, db, acme):
        emp = acme.users[R.EMPLOYEE]
        manager_emp = acme.employees["manager"]
        hr = h(acme.users[R.HR_ADMIN])
        cat = client.post(f"{RC}/categories", json={"name": "Teamwork"}, headers=hr).json()
        assert client.post(f"{RC}/categories", json={"name": "Xyz"}, headers=h(emp)).status_code == 403
        r = client.post(
            RC,
            json={
                "recipient_employee_id": str(manager_emp.id),
                "category_id": cat["id"],
                "message": "Thanks for unblocking the release!",
            },
            headers=h(emp),
        )
        assert r.status_code == 201, r.text
        post = r.json()
        assert post["category"] == "Teamwork" and post["open_reports"] is None
        own = client.post(
            RC, json={"recipient_employee_id": str(acme.employees["me"].id), "message": "I am great"}, headers=h(emp)
        )
        assert own.status_code == 422
        feed = client.get(RC, headers=h(acme.users[R.FINANCE])).json()
        assert feed["items"][0]["message"].startswith("Thanks")
        # The recipient was notified.
        assert client.get("/api/v1/notifications/unread-count", headers=h(acme.users[R.MANAGER])).json()["unread"] >= 1

        fin = h(acme.users[R.FINANCE])
        assert (
            client.post(f"{RC}/{post['id']}/report", json={"reason": "Not appropriate"}, headers=fin).status_code == 200
        )
        assert client.post(f"{RC}/{post['id']}/report", json={"reason": "Again please"}, headers=fin).status_code == 409
        assert (
            client.post(f"{RC}/{post['id']}/report", json={"reason": "My own post"}, headers=h(emp)).status_code == 422
        )
        assert client.get(RC, params={"queue": True}, headers=fin).status_code == 403
        queue = client.get(RC, params={"queue": True}, headers=hr).json()
        assert queue["items"][0]["open_reports"] == 1
        assert (
            client.post(
                f"{RC}/{post['id']}/moderation", json={"action": "remove", "reason": "Spam"}, headers=fin
            ).status_code
            == 403
        )
        removed = client.post(
            f"{RC}/{post['id']}/moderation", json={"action": "remove", "reason": "Off-topic"}, headers=hr
        ).json()
        assert removed["status"] == "removed" and removed["message"] == "" and removed["open_reports"] == 0
        assert post["id"] not in {p["id"] for p in client.get(RC, headers=fin).json()["items"]}
        history = client.get(f"{RC}/{post['id']}/moderation", headers=hr).json()
        assert [x["action"] for x in history] == ["remove"] and history[0]["reason"] == "Off-topic"
        assert db.scalar(select(func.count()).select_from(RecognitionModeration)) == 1
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "recognition.remove"))

    def test_hidden_posts_and_isolation(self, client, acme, globex):
        emp = acme.users[R.EMPLOYEE]
        post = client.post(
            RC,
            json={"recipient_employee_id": str(acme.employees["manager"].id), "message": "Great mentoring this week"},
            headers=h(emp),
        ).json()
        hr = h(acme.users[R.HR_ADMIN])
        client.post(f"{RC}/{post['id']}/moderation", json={"action": "hide", "reason": "Checking"}, headers=hr)
        assert (
            client.post(
                f"{RC}/{post['id']}/report", json={"reason": "Hidden one"}, headers=h(acme.users[R.FINANCE])
            ).status_code
            == 404
        )
        restored = client.post(
            f"{RC}/{post['id']}/moderation", json={"action": "restore", "reason": "Fine"}, headers=hr
        )
        assert restored.json()["status"] == "published"
        other = h(globex.users[R.COMPANY_ADMIN])
        assert post["id"] not in {p["id"] for p in client.get(RC, headers=other).json()["items"]}
        r = client.post(
            RC, json={"recipient_employee_id": str(acme.employees["manager"].id), "message": "Cross"}, headers=other
        )
        assert r.status_code == 404


def test_parallel_votes_count_once(limited_tenant):
    """Committed data, parallel requests: one vote per person even when sent at once."""
    headers = auth_headers(limited_tenant)
    client = TestClient(app)
    poll = client.post(P, json={"question": "Lunch?", "options": ["Yes", "No"]}, headers=headers)
    assert poll.status_code == 201, poll.text
    pid = poll.json()["id"]
    client.post(f"{P}/{pid}/publish", headers=headers)
    option = poll.json()["options"][0]["id"]
    barrier = threading.Barrier(5)
    results: list[int] = []

    def worker():
        barrier.wait()
        results.append(client.post(f"{P}/{pid}/responses", json={"option_id": option}, headers=headers).status_code)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 409, 409, 409, 409]
    with rls.system_session("test") as db:
        assert (
            db.scalar(select(func.count()).select_from(PollParticipation).where(PollParticipation.poll_id == pid)) == 1
        )
