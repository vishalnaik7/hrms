"""E-mail digests of unread notifications (Phase 9).

A person chooses ``daily`` or ``weekly`` (default off). The worker sends one summary per person and
period — the period key ("2026-10-29" / "2026-W44", company time) is unique per person, so a second
worker or a retry sends nothing twice. The e-mail lists only *counts* per group and a link; titles
(which can name people, amounts or decisions) stay in the application, and the subject is generic.
Digest e-mails respect the person's notification preferences (only notifications shown in the app are
counted). ``accepted`` means the mail server accepted the message — not that it was delivered.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.db import rls
from app.integrations.email import EmailMessage, get_email_sender
from app.models import (
    MembershipStatus,
    Notification,
    NotificationDigestRun,
    NotificationDigestSetting,
    Tenant,
    TenantDomain,
    TenantMembership,
    User,
)

# (group label, matcher on the notification type)
GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Waiting for your approval", ("approval_requested", ".submitted", "pending_approval")),
    ("Overdue tasks", ("overdue", "escalated")),
    ("Onboarding and pre-boarding", ("onboarding.", "offboarding.", "preboarding.")),
    ("Travel and assets", ("travel.", "asset.")),
    ("Workflow failures", ("workflow.failed",)),
    ("Reports ready", ("report.",)),
]
OTHER = "Other updates"
SUBJECT = "Your ConnectHiveCRM summary"


def group_of(notification_type: str) -> str:
    for label, needles in GROUPS:
        if any(n in notification_type for n in needles):
            return label
    return OTHER


def get_setting(db: Session, ctx: AuthContext) -> str:
    row = db.get(NotificationDigestSetting, (ctx.tenant_id, ctx.user_id))
    return row.frequency if row else "off"


def set_setting(db: Session, ctx: AuthContext, frequency: str) -> str:
    db.execute(
        pg_insert(NotificationDigestSetting)
        .values(tenant_id=ctx.tenant_id, user_id=ctx.user_id, frequency=frequency)
        .on_conflict_do_update(index_elements=["tenant_id", "user_id"], set_={"frequency": frequency})
    )
    db.commit()
    return frequency


def period_key(frequency: str, local_now: datetime) -> str | None:
    """The period a digest covers, or None when it is not due (weekly digests go out on Mondays)."""
    if frequency == "daily":
        return local_now.date().isoformat()
    if frequency == "weekly" and local_now.weekday() == 0:
        year, week, _ = local_now.isocalendar()
        return f"{year}-W{week:02d}"
    return None


def _local(tz: str | None, now: datetime) -> datetime:
    try:
        return now.astimezone(ZoneInfo(tz or "UTC"))
    except Exception:  # noqa: BLE001 - unknown zone: fall back to UTC
        return now.astimezone(UTC)


def send_due(db: Session, *, now: datetime | None = None, send_hour: int = 7) -> dict[str, int]:
    """Send digests that are due (after ``send_hour`` company time). Runs in system scope; each
    person's digest is built in their company's scope."""
    now = now or datetime.now(UTC)
    report = {"accepted": 0, "failed": 0, "empty": 0}
    sender = get_email_sender()
    s = get_settings()
    rows = db.execute(
        select(NotificationDigestSetting, User.email, Tenant.timezone, TenantMembership.status)
        .join(User, User.id == NotificationDigestSetting.user_id)
        .join(Tenant, Tenant.id == NotificationDigestSetting.tenant_id)
        .join(
            TenantMembership,
            (TenantMembership.tenant_id == NotificationDigestSetting.tenant_id)
            & (TenantMembership.user_id == NotificationDigestSetting.user_id),
        )
        .where(NotificationDigestSetting.frequency != "off")
    ).all()
    for setting, email, tz, membership_status in rows:
        if membership_status != MembershipStatus.ACTIVE:
            continue
        local = _local(tz, now)
        key = period_key(setting.frequency, local)
        if key is None or local.hour < send_hour:
            continue
        with rls.tenant_scope(db, setting.tenant_id):
            claimed = db.scalar(
                pg_insert(NotificationDigestRun)
                .values(tenant_id=setting.tenant_id, user_id=setting.user_id, period_key=key, status="empty")
                .on_conflict_do_nothing(index_elements=["tenant_id", "user_id", "period_key"])
                .returning(NotificationDigestRun.id)
            )
            if claimed is None:
                db.rollback()
                continue  # already sent for this period
            since = setting.last_sent_at or (now - timedelta(days=7 if setting.frequency == "weekly" else 1))
            counts: dict[str, int] = {}
            for ntype, n in db.execute(
                select(Notification.type, func.count())
                .where(
                    Notification.tenant_id == setting.tenant_id,
                    Notification.recipient_user_id == setting.user_id,
                    Notification.in_app.is_(True),
                    Notification.read_at.is_(None),
                    Notification.created_at > since,
                )
                .group_by(Notification.type)
            ).all():
                label = group_of(ntype)
                counts[label] = counts.get(label, 0) + n
            run = db.get_one(NotificationDigestRun, claimed)
            total = sum(counts.values())
            run.item_count = total
            setting_row = db.get_one(NotificationDigestSetting, (setting.tenant_id, setting.user_id))
            setting_row.last_sent_at = now
            if total == 0:
                report["empty"] += 1
                db.commit()
                continue
            host = db.scalar(
                select(TenantDomain.hostname).where(
                    TenantDomain.tenant_id == setting.tenant_id, TenantDomain.is_primary.is_(True)
                )
            )
            lines = [f"- {label}: {counts[label]}" for label, _ in GROUPS if label in counts]
            if OTHER in counts:
                lines.append(f"- {OTHER}: {counts[OTHER]}")
            text = "\n".join(
                [
                    f"You have {total} unread notification(s) since your last summary:",
                    "",
                    *lines,
                    "",
                    f"Open: {s.public_url(host, '/notifications')}" if host else "",
                    "",
                    "You receive this summary because you turned it on in your notification preferences.",
                ]
            )
            try:
                sender.send(EmailMessage(to=email, subject=SUBJECT, text=text, kind="notification_digest"))
                run.status = "accepted"
                report["accepted"] += 1
            except Exception:  # noqa: BLE001 - recorded; the next period sends a new summary
                run.status = "failed"
                setting_row.last_sent_at = setting.last_sent_at  # failed: count these again next time
                report["failed"] += 1
            db.commit()
    return report
