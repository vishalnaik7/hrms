"""Notification center, Phase 11 (increment 7): module and read-state filters on the caller's own
inbox, the recipient's delivery status, company delivery health without content (audit:read),
bounded retry of failed e-mails (org:settings:manage), duplicate-free delivery on retries."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, Notification
from app.services import notification_service
from tests.conftest import auth_headers

URL = "/api/v1/notifications"


def h(fx, role):
    return auth_headers(fx.users[role])


def seed(db, fx):
    me = fx.users[R.EMPLOYEE].id
    for t, title, key in (
        ("leave.approved", "Leave approved", "a"),
        ("workflow.notification", "Welcome", "b"),
        ("project.member_added", "Added to WEB", "c"),
    ):
        notification_service.notify(db, tenant_id=fx.org.id, user_ids=[me], type=t, title=title, dedupe_key=key)
    db.commit()


def test_filters_by_module_and_read_state(client, db, acme):
    seed(db, acme)
    hdr = h(acme, R.EMPLOYEE)
    leave = client.get(URL, params={"module": "leave"}, headers=hdr).json()["items"]
    assert [n["title"] for n in leave] == ["Leave approved"]
    client.post(f"{URL}/{leave[0]['id']}/read", headers=hdr)
    assert {n["title"] for n in client.get(URL, params={"read": "unread"}, headers=hdr).json()["items"]} == {
        "Welcome",
        "Added to WEB",
    }
    assert [n["title"] for n in client.get(URL, params={"read": "read"}, headers=hdr).json()["items"]] == [
        "Leave approved"
    ]
    mods = {m["module"]: m for m in client.get(f"{URL}/modules", headers=hdr).json()}
    assert mods["leave"] == {"module": "leave", "total": 1, "unread": 0} and mods["project"]["unread"] == 1
    assert client.get(URL, params={"module": "le%"}, headers=hdr).status_code == 422  # no wildcards
    # Someone else's inbox is never visible.
    assert client.get(URL, params={"module": "leave"}, headers=h(acme, R.MANAGER)).json()["items"] == []


def test_recipient_sees_delivery_status(client, db, acme):
    me = acme.users[R.EMPLOYEE].id
    notification_service.notify(
        db, tenant_id=acme.org.id, user_ids=[me], type="workflow.notification", title="Hi", force_email=True
    )
    db.commit()
    item = client.get(URL, headers=h(acme, R.EMPLOYEE)).json()["items"][0]
    assert item["email_status"] == "pending" and item["push_status"] is None
    notification_service.send_pending_emails(db)
    item = client.get(URL, headers=h(acme, R.EMPLOYEE)).json()["items"][0]
    assert item["email_status"] == "sent"


def test_delivery_health_counts_only_and_retry(client, db, acme):
    seed(db, acme)
    n = db.scalar(select(Notification).where(Notification.title == "Welcome"))
    n.email_status, n.email_attempts = "failed", 5
    stuck = db.scalar(select(Notification).where(Notification.title == "Added to WEB"))
    stuck.email_status, stuck.created_at = "pending", datetime.now(UTC) - timedelta(hours=2)
    db.commit()
    assert client.get(f"{URL}/delivery", headers=h(acme, R.EMPLOYEE)).status_code == 403
    r = client.get(f"{URL}/delivery", headers=h(acme, R.COMPANY_ADMIN))
    assert r.status_code == 200
    body = r.json()
    assert body["channels"]["email"]["by_status"] == {"failed": 1, "pending": 1}
    assert body["channels"]["email"]["stuck_pending"] == 1
    assert body["failed_by_type"] == [{"type": "workflow.notification", "count": 1}]
    assert "Welcome" not in r.text and str(acme.users[R.EMPLOYEE].id) not in r.text
    assert client.post(f"{URL}/delivery/retry-failed", headers=h(acme, R.EMPLOYEE)).status_code == 403
    r = client.post(f"{URL}/delivery/retry-failed", headers=h(acme, R.COMPANY_ADMIN))
    assert r.json() == {"queued": 1}
    db.refresh(n)
    assert n.email_status == "pending" and n.email_attempts == 0
    assert db.scalar(select(AuditLog).where(AuditLog.action == "notifications.email_retry"))
    # A second retry has nothing to do: only failed copies are reset, so nothing is sent twice.
    assert client.post(f"{URL}/delivery/retry-failed", headers=h(acme, R.COMPANY_ADMIN)).json() == {"queued": 0}


def test_delivery_health_is_per_company(client, db, acme, globex):
    seed(db, acme)
    db.execute(Notification.__table__.update().values(email_status="failed"))
    db.commit()
    body = client.get(f"{URL}/delivery", headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert body["channels"]["email"]["by_status"] == {} and body["failed_by_type"] == []
