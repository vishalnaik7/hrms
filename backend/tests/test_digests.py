"""E-mail digests (Phase 9): opt-in frequency, once per period, counts only (no titles), generic
subject, respect for read state, failures recorded honestly."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import Notification, NotificationDigestRun
from app.services import digest_service
from tests.conftest import auth_headers

# A Monday, 10:00 UTC (15:30 in Asia/Kolkata).
MONDAY = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)


def notify(db, acme, user, ntype, title, *, read=False, ago=timedelta(hours=1)):
    db.add(
        Notification(
            tenant_id=acme.org.id,
            recipient_user_id=user.id,
            type=ntype,
            title=title,
            in_app=True,
            created_at=MONDAY - ago,
            read_at=MONDAY if read else None,
        )
    )
    db.flush()


def test_setting_endpoint(client, acme):
    h = auth_headers(acme.users[R.MANAGER])
    assert client.get("/api/v1/me/notification-digest", headers=h).json() == {"frequency": "off"}
    assert client.put("/api/v1/me/notification-digest", json={"frequency": "weekly"}, headers=h).json() == {
        "frequency": "weekly"
    }
    assert client.put("/api/v1/me/notification-digest", json={"frequency": "hourly"}, headers=h).status_code == 422


def test_daily_digest_counts_only_once_per_period(client, db, acme, outbox):
    user = acme.users[R.MANAGER]
    client.put("/api/v1/me/notification-digest", json={"frequency": "daily"}, headers=auth_headers(user))
    notify(db, acme, user, "workflow.approval_requested", "Approve laptop for Esha Employee")
    notify(db, acme, user, "leave.submitted", "Leave request from Ravi Report")
    notify(db, acme, user, "workflow.failed", "A run of the workflow “Payroll alerts” failed")
    notify(db, acme, user, "report.ready", "Your report is ready", read=True)  # already read
    outbox.clear()
    assert digest_service.send_due(db, now=MONDAY) == {"accepted": 1, "failed": 0, "empty": 0}
    (msg,) = [m for m in outbox if m.kind == "notification_digest"]
    assert msg.subject == "Your ConnectHiveCRM summary"
    assert "Waiting for your approval: 2" in msg.text and "Workflow failures: 1" in msg.text
    assert "Reports ready" not in msg.text  # read notifications are not counted
    for secret in ("Esha", "Ravi", "laptop", "Payroll alerts"):
        assert secret not in msg.text  # no titles, names or details
    # Same period again (another worker / retry): nothing more.
    assert digest_service.send_due(db, now=MONDAY + timedelta(hours=2)) == {"accepted": 0, "failed": 0, "empty": 0}
    run = db.scalar(select(NotificationDigestRun))
    assert run.status == "accepted" and run.item_count == 3


def test_weekly_digest_only_on_mondays_and_off_by_default(client, db, acme, outbox):
    user = acme.users[R.HR_ADMIN]
    notify(db, acme, user, "onboarding.task_overdue", "x")
    assert digest_service.send_due(db, now=MONDAY) == {"accepted": 0, "failed": 0, "empty": 0}  # off
    client.put("/api/v1/me/notification-digest", json={"frequency": "weekly"}, headers=auth_headers(user))
    assert digest_service.send_due(db, now=MONDAY + timedelta(days=1))["accepted"] == 0  # Tuesday
    assert digest_service.send_due(db, now=MONDAY)["accepted"] == 1


def test_failed_delivery_is_recorded(client, db, acme, monkeypatch):
    user = acme.users[R.MANAGER]
    client.put("/api/v1/me/notification-digest", json={"frequency": "daily"}, headers=auth_headers(user))
    notify(db, acme, user, "leave.submitted", "x")

    class Broken:
        def send(self, message):
            raise ConnectionError("smtp down")

    monkeypatch.setattr("app.services.digest_service.get_email_sender", lambda: Broken())
    assert digest_service.send_due(db, now=MONDAY) == {"accepted": 0, "failed": 1, "empty": 0}
    assert db.scalar(select(NotificationDigestRun)).status == "failed"
