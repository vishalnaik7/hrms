"""In-app notifications.

Business services call ``notify`` in their own transaction; the rows are committed with the
change they describe. Recipients must be active members of the same company. Titles and
bodies are short and generic: no salaries, exit reasons, document contents or other
sensitive detail (the linked page shows details to those allowed to see them).

Preferences (Phase 6): notification types map to categories (attendance, leave, payroll,
expenses, documents, onboarding, announcements). Per category a user can mute the in-app copy
and/or ask for an e-mail copy (off by default). Types outside these categories are always
delivered in-app. Account-security e-mails (password reset, password changed, verification)
are sent by the auth flows directly and cannot be switched off here. E-mail copies are queued
(``email_status = 'pending'``) and sent by the worker; the status records what the e-mail
adapter reported (``sent`` / ``failed``), never more.
"""

import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.db.rows import as_dict
from app.integrations.email import EmailMessage, get_email_sender
from app.models import (
    MembershipStatus,
    Notification,
    NotificationCategorySetting,
    NotificationPreference,
    Tenant,
    TenantDomain,
    TenantMembership,
    User,
)
from app.models.ess import NOTIFICATION_CATEGORIES
from app.schemas.common import Page
from app.schemas.notification import ModuleCount, NotificationOut, PreferenceOut, PreferenceWrite
from app.services import audit_service, push_service

_PREFIX_CATEGORY = {
    "attendance": "attendance",
    "overtime": "attendance",
    "leave": "leave",
    "payroll": "payroll",
    "expense": "expenses",
    "document": "documents",
    "onboarding": "onboarding",
    "offboarding": "onboarding",
    "announcement": "announcements",
}


def category_of(notification_type: str) -> str | None:
    return _PREFIX_CATEGORY.get(notification_type.split(".", 1)[0])


def notify(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID | None],
    type: str,
    title: str,
    body: str | None = None,
    resource_type: str | None = None,
    resource_id: object = None,
    link: str | None = None,
    dedupe_key: str | None = None,
    exclude_user: uuid.UUID | None = None,
    force_email: bool = False,
) -> int:
    """Create one notification per active member among ``user_ids`` (duplicates by
    ``dedupe_key`` are skipped). Returns how many were created.

    ``force_email`` (a workflow's explicit e-mail step) also e-mails people who left e-mail at
    its default; someone who chose their own setting for the category keeps it."""
    wanted = {u for u in user_ids if u is not None and u != exclude_user}
    if not wanted:
        return 0
    active = db.scalars(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id.in_(wanted),
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    ).all()
    if not active:
        return 0
    category = category_of(type)
    prefs: dict[uuid.UUID, tuple[bool, bool]] = {}
    if category:
        prefs = {
            r.user_id: (r.in_app, r.email)
            for r in db.scalars(
                select(NotificationPreference).where(
                    NotificationPreference.tenant_id == tenant_id,
                    NotificationPreference.category == category,
                    NotificationPreference.user_id.in_(active),
                )
            )
        }
    delivery = {uid: prefs.get(uid, (True, False)) for uid in active}
    if force_email:
        delivery = {uid: (d[0], d[1] or uid not in prefs) for uid, d in delivery.items()}
    # Phase 15: the company can switch e-mail or push off for a category (in-app always stays).
    email_ok, push_ok = company_channels(db, tenant_id, category)
    if not email_ok:
        delivery = {uid: (d[0], False) for uid, d in delivery.items()}
    active = [uid for uid in active if any(delivery[uid])]
    if not active:
        return 0
    with_devices = (
        push_service.recipients_with_devices(db, tenant_id, [u for u in active if delivery[u][0]]) if push_ok else set()
    )
    rows = [
        {
            "tenant_id": tenant_id,
            "recipient_user_id": uid,
            "type": type,
            "title": title[:200],
            "body": (body or None) and body[:500],
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id is not None else None,
            "link": link,
            "dedupe_key": dedupe_key,
            "in_app": delivery[uid][0],
            "email_status": "pending" if delivery[uid][1] else None,
            "push_status": "pending" if uid in with_devices else None,
        }
        for uid in active
    ]
    created = db.execute(
        insert(Notification)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["recipient_user_id", "dedupe_key"])
        .returning(Notification.id)
    ).all()
    return len(created)


def list_notifications(
    db: Session,
    ctx: AuthContext,
    *,
    unread_only: bool,
    page: int,
    page_size: int,
    module: str | None = None,
    read: str = "all",
) -> Page[NotificationOut]:
    """The caller's inbox. Phase 11: filter by module (the type prefix, e.g. ``leave``,
    ``workflow``, ``project``) and read state."""
    conditions = [
        Notification.tenant_id == ctx.tenant_id,
        Notification.recipient_user_id == ctx.user_id,
        Notification.in_app.is_(True),
    ]
    if unread_only or read == "unread":
        conditions.append(Notification.read_at.is_(None))
    elif read == "read":
        conditions.append(Notification.read_at.is_not(None))
    if module:
        conditions.append(Notification.type.startswith(f"{module}.", autoescape=True))
    total = db.scalar(select(func.count()).select_from(Notification).where(*conditions)) or 0
    rows = db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page.build([NotificationOut.model_validate(n) for n in rows], total, page, page_size)


def modules(db: Session, ctx: AuthContext) -> list[ModuleCount]:
    """Modules present in the caller's inbox with totals (for the filter)."""
    prefix = func.split_part(Notification.type, ".", 1)
    rows = db.execute(
        select(prefix, func.count(), func.count().filter(Notification.read_at.is_(None)))
        .where(
            Notification.tenant_id == ctx.tenant_id,
            Notification.recipient_user_id == ctx.user_id,
            Notification.in_app.is_(True),
        )
        .group_by(prefix)
        .order_by(prefix)
    ).all()
    return [ModuleCount(module=m, total=t, unread=u) for m, t, u in rows]


def delivery_health(db: Session, ctx: AuthContext, days: int = 7) -> dict:
    """Company-wide delivery status per channel (``audit:read``): counts only — no titles,
    bodies or recipients. "Stuck" = still pending after an hour (the worker may be down)."""
    if not ctx.has(Perm.AUDIT_READ):
        raise PermissionDeniedError("You cannot view notification delivery")
    days = max(1, min(days, 90))
    now = datetime.now(UTC)
    base = (Notification.tenant_id == ctx.tenant_id, Notification.created_at >= now - timedelta(days=days))
    out: dict[str, Any] = {"period_days": days, "channels": {}}
    for channel, col in (("email", Notification.email_status), ("push", Notification.push_status)):
        counts = as_dict(db.execute(select(col, func.count()).where(*base, col.is_not(None)).group_by(col)).all())
        stuck = db.scalar(
            select(func.count()).where(*base, col == "pending", Notification.created_at < now - timedelta(hours=1))
        )
        out["channels"][channel] = {"by_status": counts, "stuck_pending": stuck or 0}
    out["in_app"] = {
        "created": db.scalar(select(func.count()).where(*base, Notification.in_app.is_(True))) or 0,
        "read": db.scalar(
            select(func.count()).where(*base, Notification.in_app.is_(True), Notification.read_at.is_not(None))
        )
        or 0,
    }
    failed = db.execute(
        select(Notification.type, func.count())
        .where(*base, (Notification.email_status == "failed") | (Notification.push_status == "failed"))
        .group_by(Notification.type)
        .order_by(func.count().desc())
        .limit(20)
    ).all()
    out["failed_by_type"] = [{"type": t, "count": n} for t, n in failed]
    return out


def retry_failed_emails(db: Session, ctx: AuthContext, days: int = 7) -> int:
    """Queue failed e-mail copies of the last ``days`` days again (``org:settings:manage``), for
    after a provider outage is fixed. Each copy gets the normal bounded retries again; nothing is
    sent twice because only failed copies are reset."""
    if not ctx.has(Perm.ORG_SETTINGS_MANAGE):
        raise PermissionDeniedError("You cannot retry notification delivery")
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 30)))
    result = db.execute(
        update(Notification)
        .where(
            Notification.tenant_id == ctx.tenant_id,
            Notification.email_status == "failed",
            Notification.created_at >= since,
        )
        .values(email_status="pending", email_attempts=0, email_next_attempt_at=None)
    )
    count = result.rowcount or 0  # type: ignore[attr-defined]
    audit_service.record(
        db,
        ctx=ctx,
        action="notifications.email_retry",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"count": count, "days": days},
    )
    db.commit()
    return count


def unread_count(db: Session, ctx: AuthContext) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.tenant_id == ctx.tenant_id,
                Notification.recipient_user_id == ctx.user_id,
                Notification.in_app.is_(True),
                Notification.read_at.is_(None),
            )
        )
        or 0
    )


def mark_read(db: Session, ctx: AuthContext, notification_id: int) -> NotificationOut:
    n = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.tenant_id == ctx.tenant_id,
            Notification.recipient_user_id == ctx.user_id,
        )
    )
    if n is None:
        raise NotFoundError("Notification not found")
    if n.read_at is None:
        n.read_at = datetime.now(UTC)
        db.commit()
    return NotificationOut.model_validate(n)


def mark_all_read(db: Session, ctx: AuthContext) -> int:
    result = db.execute(
        update(Notification)
        .where(
            Notification.tenant_id == ctx.tenant_id,
            Notification.recipient_user_id == ctx.user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(UTC))
    )
    db.commit()
    return result.rowcount or 0  # type: ignore[attr-defined]


# --- Preferences --------------------------------------------------------------------------


def preferences(db: Session, ctx: AuthContext) -> list[PreferenceOut]:
    stored = {
        p.category: p
        for p in db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.tenant_id == ctx.tenant_id, NotificationPreference.user_id == ctx.user_id
            )
        )
    }
    return [
        PreferenceOut(
            category=c,
            in_app=stored[c].in_app if c in stored else True,
            email=stored[c].email if c in stored else False,
        )
        for c in NOTIFICATION_CATEGORIES
    ]


def update_preferences(db: Session, ctx: AuthContext, items: list[PreferenceWrite]) -> list[PreferenceOut]:
    before = {p.category: (p.in_app, p.email) for p in preferences(db, ctx)}
    for item in items:
        stmt = insert(NotificationPreference).values(
            tenant_id=ctx.tenant_id, user_id=ctx.user_id, category=item.category, in_app=item.in_app, email=item.email
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "user_id", "category"],
                set_={"in_app": stmt.excluded.in_app, "email": stmt.excluded.email, "updated_at": func.now()},
            )
        )
    changes = {
        i.category: {"in_app": i.in_app, "email": i.email}
        for i in items
        if before.get(i.category) != (i.in_app, i.email)
    }
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="notification.preferences_updated",
            resource_type="user",
            resource_id=ctx.user_id,
            metadata={"changes": changes},
        )
    db.commit()
    return preferences(db, ctx)


# --- E-mail copies (worker) ---------------------------------------------------------------

EMAIL_FOOTER = "You receive this because you turned on e-mail for this kind of notification in ConnectHiveCRM."


CATEGORY_SUBJECTS = {
    "attendance": "Attendance update",
    "leave": "Leave update",
    "payroll": "Payroll update",
    "expenses": "Expense update",
    "documents": "Document update",
    "onboarding": "Onboarding update",
    "announcements": "New announcement",
}


def email_subject(notification_type: str) -> str:
    """A generic subject: the notification's title (which may name a person, an amount or a
    decision) goes in the body only, never in the subject line or preview."""
    category = category_of(notification_type)
    return f"{CATEGORY_SUBJECTS.get(category or '', 'New notification')} in ConnectHiveCRM"


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(60, 2 ** max(0, attempts - 1)))


def send_pending_emails(db: Session, *, batch_size: int = 200) -> dict[str, int]:
    """Send queued e-mail copies. Rows are claimed with SKIP LOCKED, so several workers can
    run; the stored status is what the e-mail adapter reported. A failure is retried with
    backoff (1, 2, 4 … minutes, at most an hour apart) up to ``EMAIL_MAX_ATTEMPTS`` attempts and
    then marked failed."""
    from app.services import platform_controls_service  # noqa: PLC0415 - avoid an import cycle

    settings = get_settings()
    if not platform_controls_service.enabled(db, "email_delivery"):
        return {"sent": 0, "failed": 0, "retrying": 0, "paused": 1}
    sender = get_email_sender()
    now = datetime.now(UTC)
    wording: dict[tuple[uuid.UUID, str], tuple[str, str | None]] = {}
    rows = db.execute(
        select(Notification, User.email, TenantDomain.hostname)
        .join(User, User.id == Notification.recipient_user_id)
        .outerjoin(TenantDomain, (TenantDomain.tenant_id == Notification.tenant_id) & TenantDomain.is_primary.is_(True))
        .where(
            Notification.email_status == "pending",
            (Notification.email_next_attempt_at.is_(None)) | (Notification.email_next_attempt_at <= now),
        )
        .order_by(Notification.id)
        .limit(batch_size)
        .with_for_update(of=Notification, skip_locked=True)
    ).all()
    result = {"sent": 0, "failed": 0, "retrying": 0}
    for n, email, hostname in rows:
        link = settings.public_url(hostname, n.link) if hostname and n.link else None
        key = (n.tenant_id, category_of(n.type) or "other")
        if key not in wording:
            wording[key] = company_wording(db, n.tenant_id, key[1], n.type)
        subject, intro = wording[key]
        parts = [intro, n.title, n.body, f"Open: {link}" if link else None, EMAIL_FOOTER]
        n.email_attempts += 1
        n.email_attempted_at = now
        try:
            sender.send(
                EmailMessage(
                    to=email,
                    subject=subject,
                    text="\n\n".join(x for x in parts if x),
                    kind=f"notification:{n.type}",
                )
            )
            n.email_status = "sent"
            n.email_next_attempt_at = None
            result["sent"] += 1
        except Exception:
            if n.email_attempts >= settings.email_max_attempts:
                n.email_status = "failed"
                n.email_next_attempt_at = None
                result["failed"] += 1
            else:
                n.email_next_attempt_at = now + _backoff(n.email_attempts)
                result["retrying"] += 1
    db.commit()
    return result


# --- Company notification settings (Phase 15) ----------------------------------------------------

COMPANY_CATEGORIES = (*NOTIFICATION_CATEGORIES, "other")
PLACEHOLDERS = ("{company}",)


def company_channels(db: Session, tenant_id: uuid.UUID, category: str | None) -> tuple[bool, bool]:
    row = db.execute(
        select(NotificationCategorySetting.email_enabled, NotificationCategorySetting.push_enabled).where(
            NotificationCategorySetting.tenant_id == tenant_id,
            NotificationCategorySetting.category == (category or "other"),
        )
    ).first()
    return (True, True) if row is None else (bool(row[0]), bool(row[1]))


def _render(template: str, company: str) -> str:
    return template.replace("{company}", company)


def company_wording(db: Session, tenant_id: uuid.UUID, category: str, notification_type: str) -> tuple[str, str | None]:
    """E-mail subject and optional intro paragraph for a company and category. The subject never
    contains the notification title (which may name a person or a decision)."""
    row = db.execute(
        select(NotificationCategorySetting.email_subject, NotificationCategorySetting.email_intro).where(
            NotificationCategorySetting.tenant_id == tenant_id, NotificationCategorySetting.category == category
        )
    ).first()
    if row is None or not (row[0] or row[1]):
        return email_subject(notification_type), None
    company = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id)) or ""
    subject = _render(row[0], company) if row[0] else email_subject(notification_type)
    subject = " ".join(subject.split())[:200]  # no line breaks in a header
    return subject, (_render(row[1], company) if row[1] else None)


def _require_manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.NOTIFICATIONS_MANAGE):
        raise PermissionDeniedError("You cannot change company notification settings")


def company_settings(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require_manage(ctx)
    rows = {
        r.category: r
        for r in db.scalars(
            select(NotificationCategorySetting).where(NotificationCategorySetting.tenant_id == ctx.tenant_id)
        )
    }
    out = []
    for c in COMPANY_CATEGORIES:
        r = rows.get(c)
        out.append(
            {
                "category": c,
                "email_enabled": True if r is None else r.email_enabled,
                "push_enabled": True if r is None else r.push_enabled,
                "email_subject": r.email_subject if r else None,
                "email_intro": r.email_intro if r else None,
                "default_subject": f"{CATEGORY_SUBJECTS.get(c, 'New notification')} in ConnectHiveCRM",
                "updated_at": r.updated_at if r else None,
            }
        )
    return out


def update_company_settings(db: Session, ctx: AuthContext, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.core.errors import ValidationFailedError  # noqa: PLC0415

    _require_manage(ctx)
    seen: set[str] = set()
    changes: dict[str, Any] = {}
    for i, item in enumerate(items):
        c = item.get("category")
        if c not in COMPANY_CATEGORIES or c in seen:
            raise ValidationFailedError("Unknown or repeated category", details=[{"field": f"items.{i}.category"}])
        seen.add(c)
        subject = (item.get("email_subject") or "").strip() or None
        intro = (item.get("email_intro") or "").strip() or None
        for field, value, limit in (("email_subject", subject, 200), ("email_intro", intro, 1000)):
            if value is None:
                continue
            if len(value) > limit:
                raise ValidationFailedError(f"At most {limit} characters", details=[{"field": f"items.{i}.{field}"}])
            braces = [m for m in re.findall(r"\{[^}]*\}", value) if m not in PLACEHOLDERS]
            if braces:
                raise ValidationFailedError(
                    "Only {company} can be used as a placeholder", details=[{"field": f"items.{i}.{field}"}]
                )
        if subject and ("\n" in subject or "\r" in subject):
            raise ValidationFailedError("The subject must be one line", details=[{"field": f"items.{i}.email_subject"}])
        values = {
            "email_enabled": bool(item.get("email_enabled", True)),
            "push_enabled": bool(item.get("push_enabled", True)),
            "email_subject": subject,
            "email_intro": intro,
        }
        stmt = insert(NotificationCategorySetting).values(
            tenant_id=ctx.tenant_id, category=c, updated_by=ctx.user_id, **values
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "category"],
                set_={**values, "updated_by": ctx.user_id, "updated_at": func.now()},
            )
        )
        changes[c] = {
            "email_enabled": values["email_enabled"],
            "push_enabled": values["push_enabled"],
            "wording": bool(subject or intro),
        }
    audit_service.record(
        db,
        ctx=ctx,
        action="notification_settings.updated",
        resource_type="company",
        resource_id=ctx.tenant_id,
        metadata=changes,
    )
    db.commit()
    return company_settings(db, ctx)
