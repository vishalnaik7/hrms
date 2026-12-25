"""Platform feature flags and incidents (Phase 15).

Flags are global kill switches for operators (for example during a provider outage). Each flag has a
code-defined meaning; no row means "on". Turning a flag off never deletes queued work: deliveries
and e-mails wait, AI answers fall back to the labelled no-AI templates, inbound webhooks get 503 so
the sender retries. Per-company feature control stays with entitlement overrides (billing).

Incidents are notices the platform team publishes; companies see title, severity, status,
components and the public message of incidents that are not resolved (or resolved within a day).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.context import PlatformContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import PlatformFeatureFlag, PlatformIncident, PlatformIncidentUpdate, User
from app.models.operations import INCIDENT_SEVERITIES, INCIDENT_STATUSES
from app.services import audit_service

FLAGS: dict[str, str] = {
    "ai_generation": "Calls to the external AI provider (assistant, chat, drafts). Off: labelled no-AI fallbacks only.",
    "outbound_deliveries": "Outbound webhook and Slack deliveries. Off: deliveries stay queued and are sent later.",
    "inbound_webhooks": "Inbound signed webhooks. Off: senders get 503 and retry later.",
    "email_delivery": "Notification e-mails. Off: e-mails stay queued and are sent later.",
}
COMPONENTS = ("api", "web_app", "workflows", "integrations", "notifications", "payroll", "reports", "ai", "billing")
RECENTLY_RESOLVED = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(UTC)


def enabled(db: Session, key: str) -> bool:
    if key not in FLAGS:
        raise KeyError(key)
    value = db.scalar(select(PlatformFeatureFlag.enabled).where(PlatformFeatureFlag.key == key))
    return True if value is None else bool(value)


def list_flags(db: Session, ctx: PlatformContext) -> list[dict[str, Any]]:
    if not (ctx.has(Perm.PLATFORM_FLAGS_MANAGE) or ctx.has(Perm.PLATFORM_OPERATIONS_READ)):
        raise PermissionDeniedError("You cannot view feature flags")
    rows = {
        f.key: (f, email)
        for f, email in db.execute(
            select(PlatformFeatureFlag, User.email).outerjoin(User, User.id == PlatformFeatureFlag.updated_by)
        ).all()
    }
    out = []
    for key, description in FLAGS.items():
        row = rows.get(key)
        f = row[0] if row else None
        out.append(
            {
                "key": key,
                "description": description,
                "enabled": True if f is None else f.enabled,
                "reason": f.reason if f else None,
                "updated_by": row[1] if row else None,
                "updated_at": f.updated_at if f else None,
            }
        )
    return out


def set_flag(db: Session, ctx: PlatformContext, key: str, value: bool, reason: str) -> list[dict[str, Any]]:
    if not ctx.has(Perm.PLATFORM_FLAGS_MANAGE):
        raise PermissionDeniedError("You cannot change feature flags")
    if key not in FLAGS:
        raise NotFoundError("Unknown feature flag")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValidationFailedError("Give a reason (at least 5 characters)", details=[{"field": "reason"}])
    before = enabled(db, key)
    stmt = pg_insert(PlatformFeatureFlag).values(key=key, enabled=value, reason=reason[:300], updated_by=ctx.user_id)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["key"],
            set_={"enabled": value, "reason": reason[:300], "updated_by": ctx.user_id, "updated_at": _now()},
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.flag_changed",
        resource_type="feature_flag",
        resource_id=key,
        metadata={"from": before, "to": value, "reason": reason[:300]},
    )
    db.commit()
    return list_flags(db, ctx)


# --- Incidents -----------------------------------------------------------------------------------


def _incident_out(db: Session, i: PlatformIncident, *, internal: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": i.id,
        "title": i.title,
        "severity": i.severity,
        "status": i.status,
        "components": list(i.components or []),
        "public_message": i.public_message,
        "started_at": i.started_at,
        "resolved_at": i.resolved_at,
        "updated_at": i.updated_at,
    }
    updates = db.execute(
        select(PlatformIncidentUpdate, User.email)
        .outerjoin(User, User.id == PlatformIncidentUpdate.created_by)
        .where(PlatformIncidentUpdate.incident_id == i.id)
        .order_by(PlatformIncidentUpdate.id.desc())
    ).all()
    out["updates"] = [
        {"status": u.status, "message": u.message, "at": u.created_at, **({"by": email} if internal else {})}
        for u, email in updates
    ]
    return out


def _clean(data: dict[str, Any], *, partial: bool) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if "title" in data or not partial:
        title = str(data.get("title") or "").strip()
        if not 3 <= len(title) <= 200:
            raise ValidationFailedError("Enter a title (3–200 characters)", details=[{"field": "title"}])
        clean["title"] = title
    if "severity" in data or not partial:
        if data.get("severity") not in INCIDENT_SEVERITIES:
            raise ValidationFailedError("Choose a severity", details=[{"field": "severity"}])
        clean["severity"] = data["severity"]
    if "components" in data or not partial:
        comps = data.get("components") or []
        if not isinstance(comps, list) or not comps or any(c not in COMPONENTS for c in comps):
            raise ValidationFailedError("Choose the affected components", details=[{"field": "components"}])
        clean["components"] = sorted(set(comps))
    if "public_message" in data or not partial:
        msg = str(data.get("public_message") or "").strip()
        if not 5 <= len(msg) <= 1000:
            raise ValidationFailedError(
                "Enter the message companies will see (5–1000 characters)", details=[{"field": "public_message"}]
            )
        clean["public_message"] = msg
    return clean


def _require_manage(ctx: PlatformContext) -> None:
    if not ctx.has(Perm.PLATFORM_INCIDENTS_MANAGE):
        raise PermissionDeniedError("You cannot manage incidents")


def list_incidents(db: Session, ctx: PlatformContext, *, include_resolved: bool = True) -> list[dict[str, Any]]:
    if not (ctx.has(Perm.PLATFORM_INCIDENTS_MANAGE) or ctx.has(Perm.PLATFORM_OPERATIONS_READ)):
        raise PermissionDeniedError("You cannot view incidents")
    stmt = select(PlatformIncident).order_by(PlatformIncident.started_at.desc()).limit(100)
    if not include_resolved:
        stmt = stmt.where(PlatformIncident.status != "resolved")
    return [_incident_out(db, i, internal=True) for i in db.scalars(stmt).all()]


def open_incident(db: Session, ctx: PlatformContext, data: dict[str, Any]) -> dict[str, Any]:
    _require_manage(ctx)
    clean = _clean(data, partial=False)
    status = data.get("status") or "investigating"
    if status not in INCIDENT_STATUSES or status == "resolved":
        raise ValidationFailedError("A new incident cannot start resolved", details=[{"field": "status"}])
    i = PlatformIncident(**clean, status=status, started_at=_now(), created_by=ctx.user_id)
    db.add(i)
    db.flush()
    db.add(
        PlatformIncidentUpdate(incident_id=i.id, status=status, message=clean["public_message"], created_by=ctx.user_id)
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.incident_opened",
        resource_type="incident",
        resource_id=i.id,
        metadata={"severity": i.severity, "components": i.components},
    )
    db.commit()
    return _incident_out(db, i, internal=True)


def update_incident(db: Session, ctx: PlatformContext, incident_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require_manage(ctx)
    i = db.scalar(select(PlatformIncident).where(PlatformIncident.id == incident_id).with_for_update())
    if i is None:
        raise NotFoundError("Incident not found")
    if i.status == "resolved":
        raise ConflictError("This incident is resolved", code="resolved")
    status = data.get("status") or i.status
    if status not in INCIDENT_STATUSES:
        raise ValidationFailedError("Choose a status", details=[{"field": "status"}])
    message = str(data.get("message") or "").strip()
    if not 5 <= len(message) <= 1000:
        raise ValidationFailedError("Describe the update (5–1000 characters)", details=[{"field": "message"}])
    for k, v in _clean(
        {k: v for k, v in data.items() if k in ("title", "severity", "components")}, partial=True
    ).items():
        setattr(i, k, v)
    i.status = status
    i.public_message = message
    if status == "resolved":
        i.resolved_at = _now()
    db.add(PlatformIncidentUpdate(incident_id=i.id, status=status, message=message, created_by=ctx.user_id))
    audit_service.record(
        db,
        ctx=ctx,
        action="platform.incident_updated",
        resource_type="incident",
        resource_id=i.id,
        metadata={"status": status},
    )
    db.commit()
    return _incident_out(db, i, internal=True)


def active_for_companies(db: Session) -> list[dict[str, Any]]:
    """Incidents shown to signed-in company users: open ones, and ones resolved in the last day."""
    since = _now() - RECENTLY_RESOLVED
    rows = db.scalars(
        select(PlatformIncident)
        .where((PlatformIncident.status != "resolved") | (PlatformIncident.resolved_at >= since))
        .order_by(PlatformIncident.started_at.desc())
        .limit(10)
    ).all()
    return [_incident_out(db, i, internal=False) for i in rows]
