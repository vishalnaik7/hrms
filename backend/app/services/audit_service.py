import re
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, String, cast, func, insert, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext, PlatformContext
from app.core.logging import request_id_var
from app.models import AuditLog, User
from app.schemas.common import Page
from app.schemas.dashboard import AuditLogOut

# Values of these fields never enter the audit trail; only the fact they changed.
REDACTED_FIELDS = {"annual_ctc", "password", "password_hash", "token"}
# Phase 15: any metadata key that looks like a credential or a personal identifier is masked, both
# when it is written and when old entries are read or exported.
SENSITIVE_KEY = re.compile(
    r"^(?:.*_)?(?:password|passwd|password_hash|secret|client_secret|api_key|apikey|private_key|token|"
    r"access_token|refresh_token|otp|otp_code|code_hash|cvv|card_number|account_number|pan|pan_number|"
    r"aadhaar|aadhaar_number|passport_number|annual_ctc|ctc|authorization|cookie)$",
    re.IGNORECASE,
)
MASK = "•••"

# Audit categories (Phase 15): action prefixes, plus suffix rules for approvals and exports.
CATEGORIES: dict[str, tuple[str, ...]] = {
    "authentication": ("auth.", "otp.", "sso.", "security."),
    "access": ("role.", "user.", "invitation.", "membership."),
    "employees": ("employee.", "document.", "onboarding.", "offboarding.", "profile.", "exit."),
    "payroll": (
        "payroll.",
        "statutory.",
        "tax.",
        "loan.",
        "advance.",
        "arrears.",
        "settlement.",
        "gratuity.",
        "encashment.",
        "salary.",
    ),
    "workflows": ("workflow.",),
    "integrations": ("integration.", "esignature.", "webhook.", "domain."),
    "administration": ("company.", "billing.", "subscription.", "ai.", "audit.", "notification_settings."),
}
APPROVAL_SUFFIXES = ("approved", "rejected", "decided", "_approve", "_reject")
EXPORT_MARKERS = ("export", "download")
EXPORT_LIMIT = 50_000


def mask(value: Any, key: str | None = None) -> Any:
    """Mask sensitive keys at any depth."""
    if key is not None and SENSITIVE_KEY.search(key):
        if isinstance(value, dict) and set(value) <= {"from", "to", "redacted"}:
            return {"redacted": True}
        return MASK
    if isinstance(value, dict):
        return {k: mask(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key, new in after.items():
        old = before.get(key)
        if old != new:
            sensitive = key in REDACTED_FIELDS or SENSITIVE_KEY.search(key)
            changes[key] = {"redacted": True} if sensitive else {"from": old, "to": new}
    return changes


def record(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: Any = None,
    metadata: dict[str, Any] | None = None,
    ctx: AuthContext | PlatformContext | None = None,
    tenant_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
) -> None:
    """Add an audit entry to the current transaction (committed with the change it describes).

    The tenant comes from ``tenant_id`` or, for tenant requests, from ``ctx``; platform
    events (platform-console actions) are stored with no tenant. Sensitive metadata keys are
    masked before they are stored.
    """
    if tenant_id is None and isinstance(ctx, AuthContext):
        tenant_id = ctx.tenant_id
    values = {
        "tenant_id": tenant_id,
        "actor_user_id": actor_user_id or (ctx.user_id if ctx else None),
        "action": action,
        "resource_type": resource_type,
        "resource_id": str(resource_id) if resource_id is not None else None,
        "meta": mask(metadata) if metadata else None,
        "ip_address": ip_address or (ctx.ip_address if ctx else None),
        "request_id": request_id_var.get(),
    }
    if tenant_id is not None:
        db.add(AuditLog(**values))
        return
    # Platform/account-level entries are written from any request, but row-level security lets a
    # company scope insert them without reading them back: no RETURNING (pending ORM rows are
    # flushed first so references such as the actor exist).
    db.flush()
    db.execute(insert(AuditLog).inline().values(**values))  # inline: no implicit RETURNING


def category_condition(category: str) -> ColumnElement[bool]:
    if category == "approvals":
        return or_(*(AuditLog.action.endswith(s) for s in APPROVAL_SUFFIXES))
    if category == "exports":
        return or_(*(AuditLog.action.contains(m) for m in EXPORT_MARKERS))
    return or_(*(AuditLog.action.startswith(p) for p in CATEGORIES[category]))


def category_names() -> list[str]:
    return [*CATEGORIES, "approvals", "exports"]


def _conditions(
    tenant_id: uuid.UUID | None,
    *,
    resource_type: str | None = None,
    resource_id: str | None = None,
    action: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    category: str | None = None,
    q: str | None = None,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        AuditLog.tenant_id == tenant_id if tenant_id else AuditLog.tenant_id.is_(None)
    ]
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)
    if resource_id:
        conditions.append(AuditLog.resource_id == resource_id)
    if action:
        conditions.append(AuditLog.action == action)
    if actor_user_id:
        conditions.append(AuditLog.actor_user_id == actor_user_id)
    if created_from:
        conditions.append(AuditLog.created_at >= created_from)
    if created_to:
        conditions.append(AuditLog.created_at < created_to)
    if category:
        conditions.append(category_condition(category))
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        actor = select(User.id).where(User.email.ilike(like)).scalar_subquery()
        conditions.append(
            or_(
                AuditLog.action.ilike(like),
                AuditLog.resource_type.ilike(like),
                AuditLog.resource_id.ilike(like),
                cast(AuditLog.ip_address, String).ilike(like),
                AuditLog.actor_user_id.in_(actor),
            )
        )
    return conditions


def _out(log: AuditLog, email: str | None) -> AuditLogOut:
    return AuditLogOut(
        id=log.id,
        actor_user_id=log.actor_user_id,
        actor_email=email,
        action=log.action,
        resource_type=log.resource_type,
        resource_id=log.resource_id,
        metadata=mask(log.meta) if log.meta else log.meta,
        ip_address=log.ip_address,
        created_at=log.created_at,
    )


def list_logs(
    db: Session,
    *,
    tenant_id: uuid.UUID | None,
    resource_type: str | None,
    resource_id: str | None,
    page: int,
    page_size: int,
    action: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    category: str | None = None,
    q: str | None = None,
) -> Page[AuditLogOut]:
    """A tenant's audit trail, or platform-level events when ``tenant_id`` is None."""
    conditions = _conditions(
        tenant_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        actor_user_id=actor_user_id,
        created_from=created_from,
        created_to=created_to,
        category=category,
        q=q,
    )
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conditions)) or 0
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page.build([_out(log, email) for log, email in rows], total, page, page_size)


EXPORT_HEADER = ["id", "time", "actor", "action", "resource_type", "resource_id", "ip_address", "details"]


def export_rows(db: Session, ctx: AuthContext, filters: dict[str, Any]) -> tuple[int, Iterator[list[Any]]]:
    """Rows for a CSV export of the caller's company trail (masked; at most ``EXPORT_LIMIT``).
    The export itself is audited, with the filters used, before any row is produced."""
    import json  # noqa: PLC0415

    conditions = _conditions(ctx.tenant_id, **filters)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conditions)) or 0
    record(
        db,
        ctx=ctx,
        action="audit.exported",
        resource_type="audit_log",
        metadata={
            "rows": min(total, EXPORT_LIMIT),
            "filters": {k: str(v) for k, v in filters.items() if v is not None},
        },
    )
    db.commit()
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(EXPORT_LIMIT)
        .execution_options(yield_per=1000)
    )

    def gen() -> Iterator[list[Any]]:
        for log, email in rows:
            details = json.dumps(mask(log.meta), default=str, ensure_ascii=False) if log.meta else ""
            yield [
                log.id,
                log.created_at.isoformat(),
                email or "",
                log.action,
                log.resource_type,
                log.resource_id or "",
                log.ip_address or "",
                details,
            ]

    return total, gen()
