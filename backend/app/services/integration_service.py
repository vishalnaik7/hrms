"""Integration framework (Phase 11): company connections through provider adapters
(``app.integrations.hub``), encrypted credentials, connection tests, outbound event delivery with
retries and a delivery log, inbound signed webhooks, and one status view of every integration.

Rules:
- Managing connections needs ``integrations:manage``; connections are part of workflow
  automation (plan feature ``workflows.workflow_automation``).
- Secrets are encrypted (``app.core.secrets``) and never returned; generated signing secrets are
  shown once, at creation or rotation.
- A connection's status is ``ok`` only after a real successful test or delivery.
- Events come from the existing outbox (``domain_events``) and carry the same allowlisted
  identifiers as workflow triggers. Each event-connection pair is delivered at most once
  (unique ``event_key``); failures are retried with backoff up to ``INTEGRATION_MAX_ATTEMPTS``.
- Installation-level integrations (e-mail, SMS, storage, scanner, AI, payments, push) are shown
  read-only; their configuration lives in the deployment, not in the database.

Phase 15: provider categories and a catalogue; per-connection timeout (2-30 s); a circuit breaker
that suspends a connection after ``INTEGRATION_CIRCUIT_THRESHOLD`` consecutive failed deliveries
(an administrator re-enables it); stricter inbound payload validation; a company-wide delivery log;
the iCalendar feed adapter; and the platform kill switches ``outbound_deliveries`` and
``inbound_webhooks``.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import WORKFLOWS
from app.core import secrets as secret_store
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.integrations import hub, safe_http
from app.models import (
    CompanyHoliday,
    Department,
    DomainEvent,
    Employee,
    ESignatureConfig,
    IntegrationConnection,
    IntegrationDelivery,
    IntegrationWebhookEvent,
    LeaveRequest,
    SsoConfig,
    Tenant,
)
from app.schemas.common import Page
from app.services import audit_service, notification_service
from app.services.workflow_catalog import TRIGGERS

EVENTS = {k: t.label for k, t in TRIGGERS.items() if not k.startswith(("schedule.", "workflow."))}
MAX_EVENTS = 30


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.INTEGRATIONS_MANAGE):
        raise PermissionDeniedError("You cannot manage integrations")


def _load(db: Session, ctx: AuthContext, cid: uuid.UUID, *, lock: bool = False) -> IntegrationConnection:
    stmt = select(IntegrationConnection).where(
        IntegrationConnection.id == cid, IntegrationConnection.tenant_id == ctx.tenant_id
    )
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Integration not found")
    return c


def _out(c: IntegrationConnection, secret: str | None = None) -> dict[str, Any]:
    p = hub.PROVIDERS[c.provider]
    out: dict[str, Any] = {
        "id": c.id,
        "provider": c.provider,
        "provider_label": p.label,
        "direction": p.direction,
        "name": c.name,
        "enabled": c.enabled,
        "config": c.config,
        "secret_set": bool(c.secret_encrypted),
        "status": c.status,
        "last_check_at": c.last_check_at,
        "last_check_message": c.last_check_message,
        "consecutive_failures": c.consecutive_failures,
        "created_at": c.created_at,
    }
    out["category"] = p.category
    if p.direction == "inbound":
        out["endpoint"] = f"/api/v1/integrations/inbound/{c.id}"
    if p.direction == "feed":
        out["endpoint"] = f"/api/v1/integrations/calendar/{c.id}.ics"
    if secret is not None:
        out["secret"] = secret  # shown once
        if p.direction == "feed":
            out["feed_path"] = f"/api/v1/integrations/calendar/{c.id}.ics?token={secret}"
    return out


FEED_PARTS = ("holidays", "leave")


def _clean_config(
    provider: hub.Provider, config: dict[str, Any], db: Session | None = None, tenant_id: uuid.UUID | None = None
) -> dict[str, Any]:
    unknown = set(config) - set(provider.config_fields)
    if unknown:
        raise ValidationFailedError("Unknown settings: " + ", ".join(sorted(unknown)))
    clean: dict[str, Any] = {}
    if "url" in provider.config_fields:
        url = str(config.get("url") or "").strip()
        try:
            safe_http.check_url(url)
        except safe_http.UnsafeDestination as exc:
            raise ValidationFailedError(exc.reason, details=[{"field": "config.url"}]) from None
        clean["url"] = url[:500]
    if "events" in provider.config_fields:
        events = config.get("events") or []
        if not isinstance(events, list) or not events or len(events) > MAX_EVENTS:
            raise ValidationFailedError("Choose between 1 and 30 events", details=[{"field": "config.events"}])
        bad = [e for e in events if e not in EVENTS]
        if bad:
            raise ValidationFailedError(
                "Unknown events: " + ", ".join(map(str, bad)), details=[{"field": "config.events"}]
            )
        clean["events"] = sorted(set(events))
    if "timeout_seconds" in provider.config_fields and config.get("timeout_seconds") is not None:
        t = config["timeout_seconds"]
        lo, hi = hub.TIMEOUT_RANGE
        if not isinstance(t, int) or isinstance(t, bool) or not lo <= t <= hi:
            raise ValidationFailedError(
                f"The timeout must be {lo}-{hi} seconds", details=[{"field": "config.timeout_seconds"}]
            )
        clean["timeout_seconds"] = t
    if "include" in provider.config_fields:
        parts = config.get("include") or ["holidays"]
        if not isinstance(parts, list) or not parts or any(x not in FEED_PARTS for x in parts):
            raise ValidationFailedError("Choose holidays and/or leave", details=[{"field": "config.include"}])
        clean["include"] = sorted(set(parts))
    if "department_id" in provider.config_fields and config.get("department_id"):
        try:
            dept = uuid.UUID(str(config["department_id"]))
        except ValueError:
            raise ValidationFailedError("Unknown department", details=[{"field": "config.department_id"}]) from None
        if db is None or not db.scalar(
            select(Department.id).where(Department.id == dept, Department.tenant_id == tenant_id)
        ):
            raise ValidationFailedError("Unknown department", details=[{"field": "config.department_id"}])
        clean["department_id"] = str(dept)
    return clean


def _system(db: Session, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    """Installation integrations: shown, not edited here. "configured" is the deployment setting;
    it is not a claim that the provider accepted anything."""
    from app.integrations import ai  # noqa: PLC0415
    from app.integrations.sms import get_sms_sender  # noqa: PLC0415

    s = get_settings()
    esig = db.scalar(select(ESignatureConfig.status).where(ESignatureConfig.tenant_id == tenant_id))
    sso = db.scalar(select(SsoConfig.status).where(SsoConfig.tenant_id == tenant_id))
    return [
        {
            "key": "email",
            "label": "E-mail",
            "status": "configured" if s.email_backend == "smtp" else "development_only",
            "detail": f"backend: {s.email_backend}",
            "managed_by": "installation",
            "category": "email",
        },
        {
            "key": "sms",
            "label": "SMS",
            "status": "configured"
            if get_sms_sender() is not None and s.sms_backend == "twilio"
            else ("development_only" if s.sms_backend == "console" else "not_configured"),
            "detail": f"backend: {s.sms_backend}",
            "managed_by": "installation",
            "category": "messaging",
        },
        {
            "key": "storage",
            "label": "File storage",
            "status": "configured" if s.storage_backend == "s3" else "development_only",
            "detail": f"backend: {s.storage_backend}",
            "managed_by": "installation",
            "category": "storage",
        },
        {
            "key": "scanner",
            "label": "Malware scanning",
            "status": "configured" if s.document_scanner == "clamav" else "not_configured",
            "detail": f"scanner: {s.document_scanner}",
            "managed_by": "installation",
            "category": "storage",
        },
        {
            "key": "ai",
            "label": "AI provider",
            "status": "configured" if ai.configured() else "not_configured",
            "detail": f"provider: {s.ai_provider}",
            "managed_by": "installation",
            "category": "ai",
        },
        {
            "key": "payments",
            "label": "Payments",
            "status": "configured" if s.billing_provider == "razorpay" else "development_only",
            "detail": f"provider: {s.billing_provider or 'none'}",
            "managed_by": "installation",
            "category": "billing",
        },
        {
            "key": "push",
            "label": "Web push",
            "status": "configured" if s.webpush_vapid_public_key else "not_configured",
            "detail": "VAPID keys" if s.webpush_vapid_public_key else "no VAPID keys",
            "managed_by": "installation",
            "category": "messaging",
        },
        {
            "key": "esignature",
            "label": "E-signature",
            "status": esig or "not_configured",
            "detail": None,
            "managed_by": "company (Signatures settings)",
            "category": "documents",
        },
        {
            "key": "sso",
            "label": "Single sign-on",
            "status": sso or "not_configured",
            "detail": None,
            "managed_by": "company (Security settings)",
            "category": "identity",
        },
    ]


def _catalogue(system: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every category with what serves it: company adapters, installation integrations, or nothing
    yet (then the signed webhook is the documented route). Never claims a vendor connector."""
    out = []
    for key, label in hub.CATEGORIES.items():
        adapters = [p.key for p in hub.PROVIDERS.values() if p.category == key or key in p.serves]
        installed = [x["key"] for x in system if x.get("category") == key]
        if installed:
            availability = "installation"
        elif any(hub.PROVIDERS[a].category == key for a in adapters):
            availability = "available"
        elif adapters:
            availability = "via_webhook"
        else:
            availability = "not_available"
        out.append(
            {"key": key, "label": label, "adapters": adapters, "installation": installed, "availability": availability}
        )
    return out


def overview(db: Session, ctx: AuthContext) -> dict[str, Any]:
    _require(ctx)
    connections = db.scalars(
        select(IntegrationConnection)
        .where(IntegrationConnection.tenant_id == ctx.tenant_id)
        .order_by(IntegrationConnection.created_at)
    ).all()
    system = _system(db, ctx.tenant_id)
    return {
        "system": system,
        "categories": _catalogue(system),
        "providers": [
            {
                "key": p.key,
                "label": p.label,
                "direction": p.direction,
                "description": p.description,
                "secret": p.secret,
                "config_fields": list(p.config_fields),
                "category": p.category,
                "serves": list(p.serves),
            }
            for p in hub.PROVIDERS.values()
        ],
        "events": [{"key": k, "label": v} for k, v in EVENTS.items()],
        "connections_available": entitlements.allowed(db, ctx.tenant_id, WORKFLOWS),
        "connections": [_out(c) for c in connections],
    }


def create(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    provider = hub.PROVIDERS.get(data["provider"])
    if provider is None:
        raise ValidationFailedError("Unknown provider", details=[{"field": "provider"}])
    config = _clean_config(provider, data.get("config") or {}, db, ctx.tenant_id)
    shown: str | None = None
    if provider.secret == "generated":
        shown = secrets.token_urlsafe(32)
        stored = shown
    elif provider.secret == "entered":
        stored = (data.get("secret") or "").strip()
        if provider.key == "slack" and not stored.startswith("https://hooks.slack.com/"):
            raise ValidationFailedError("Enter a Slack incoming-webhook URL", details=[{"field": "secret"}])
    else:
        stored = ""
    if db.scalar(
        select(IntegrationConnection.id).where(
            IntegrationConnection.tenant_id == ctx.tenant_id,
            IntegrationConnection.provider == provider.key,
            IntegrationConnection.name == data["name"],
        )
    ):
        raise ConflictError("An integration with this name already exists", code="duplicate_name")
    c = IntegrationConnection(
        tenant_id=ctx.tenant_id,
        provider=provider.key,
        name=data["name"],
        config=config,
        secret_encrypted=secret_store.encrypt(stored) if stored else None,
        created_by=ctx.user_id,
        updated_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:  # a concurrent request created the same name first
        raise ConflictError("An integration with this name already exists", code="duplicate_name") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="integration.created",
        resource_type="integration",
        resource_id=c.id,
        metadata={"provider": provider.key, "events": config.get("events", [])},
    )
    db.commit()
    return _out(c, shown)


def update(db: Session, ctx: AuthContext, cid: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    c = _load(db, ctx, cid, lock=True)
    provider = hub.PROVIDERS[c.provider]
    changed = sorted(data)
    if "name" in data:
        c.name = data["name"]
    if "config" in data:
        c.config = _clean_config(provider, data["config"] or {}, db, ctx.tenant_id)
        c.status, c.last_check_message = "unverified", None
    if "enabled" in data:
        c.enabled = bool(data["enabled"])
        if c.enabled and c.status == "suspended":  # re-enabled after the circuit breaker
            c.status, c.consecutive_failures, c.last_check_message = "unverified", 0, None
    if "secret" in data:
        if provider.secret != "entered":
            raise ValidationFailedError("This provider's secret is generated; rotate it instead")
        value = (data["secret"] or "").strip()
        if provider.key == "slack" and not value.startswith("https://hooks.slack.com/"):
            raise ValidationFailedError("Enter a Slack incoming-webhook URL", details=[{"field": "secret"}])
        c.secret_encrypted = secret_store.encrypt(value)
        c.status, c.last_check_message = "unverified", None
    c.updated_by = ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="integration.updated",
        resource_type="integration",
        resource_id=c.id,
        metadata={"fields": changed},  # never the secret
    )
    db.commit()
    return _out(c)


def rotate_secret(db: Session, ctx: AuthContext, cid: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    c = _load(db, ctx, cid, lock=True)
    if hub.PROVIDERS[c.provider].secret != "generated":
        raise ValidationFailedError("Enter the new secret instead")
    shown = secrets.token_urlsafe(32)
    c.secret_encrypted = secret_store.encrypt(shown)
    c.updated_by = ctx.user_id
    audit_service.record(
        db, ctx=ctx, action="integration.secret_rotated", resource_type="integration", resource_id=c.id
    )
    db.commit()
    return _out(c, shown)


def delete(db: Session, ctx: AuthContext, cid: uuid.UUID) -> None:
    _require(ctx)
    c = _load(db, ctx, cid, lock=True)
    audit_service.record(
        db,
        ctx=ctx,
        action="integration.deleted",
        resource_type="integration",
        resource_id=c.id,
        metadata={"provider": c.provider, "name": c.name},
    )
    db.delete(c)
    db.commit()


def _mark(c: IntegrationConnection, result: hub.SendResult) -> None:
    c.last_check_at, c.last_check_message = _now(), result.message[:300]
    if result.ok:
        c.status, c.consecutive_failures = "ok", 0
    elif not result.retry:
        c.status, c.consecutive_failures = "failing", c.consecutive_failures + 1


def test(db: Session, ctx: AuthContext, cid: uuid.UUID) -> dict[str, Any]:
    """Send a real test event now. The result is exactly what the endpoint answered."""
    _require(ctx)
    entitlements.ensure(db, ctx.tenant_id, WORKFLOWS, write=True)
    c = _load(db, ctx, cid, lock=True)
    provider = hub.PROVIDERS[c.provider]
    if provider.direction == "feed":
        raise ConflictError("Open the feed link in a calendar app to check it", code="not_testable")
    if provider.direction != "outbound":
        raise ConflictError(
            "Inbound endpoints are verified when the sender delivers a signed event", code="not_testable"
        )
    key = f"test:{uuid.uuid4()}"
    event = _event_body(db, c, key, "integration.test", None, {})
    result = hub.send(c.provider, c.config, secret_store.decrypt(c.secret_encrypted), event)
    if result.retry:  # a test is not retried; treat a temporary error as a failed check
        c.status, c.consecutive_failures = "failing", c.consecutive_failures + 1
        c.last_check_at, c.last_check_message = _now(), result.message[:300]
    else:
        _mark(c, result)
    db.add(
        IntegrationDelivery(
            tenant_id=c.tenant_id,
            connection_id=c.id,
            event_type="integration.test",
            event_key=key,
            payload=event,
            status="succeeded" if result.ok else "failed",
            attempts=1,
            response_status=result.status,
            error=None if result.ok else result.message[:300],
            finished_at=_now(),
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="integration.tested",
        resource_type="integration",
        resource_id=c.id,
        metadata={"ok": result.ok, "status": result.status},
    )
    db.commit()
    return {"ok": result.ok, "status": result.status, "message": result.message, "integration": _out(c)}


def deliveries(
    db: Session, ctx: AuthContext, cid: uuid.UUID, *, status: str | None, page: int, page_size: int
) -> Page[dict]:
    _require(ctx)
    _load(db, ctx, cid)
    cond = [IntegrationDelivery.connection_id == cid, IntegrationDelivery.tenant_id == ctx.tenant_id]
    if status:
        cond.append(IntegrationDelivery.status == status)
    total = db.scalar(select(func.count()).select_from(IntegrationDelivery).where(*cond)) or 0
    rows = db.scalars(
        select(IntegrationDelivery)
        .where(*cond)
        .order_by(IntegrationDelivery.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "id": d.id,
            "direction": d.direction,
            "event_type": d.event_type,
            "status": d.status,
            "attempts": d.attempts,
            "response_status": d.response_status,
            "error": d.error,
            "next_attempt_at": d.next_attempt_at,
            "created_at": d.created_at,
            "finished_at": d.finished_at,
        }
        for d in rows
    ]
    return Page.build(items, total, page, page_size)


def retry_delivery(db: Session, ctx: AuthContext, delivery_id: int) -> dict[str, Any]:
    _require(ctx)
    d = db.scalar(
        select(IntegrationDelivery)
        .where(IntegrationDelivery.id == delivery_id, IntegrationDelivery.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if d is None:
        raise NotFoundError("Delivery not found")
    if d.status != "failed" or d.direction != "outbound" or d.event_type == "integration.test":
        raise ConflictError("Only failed outbound event deliveries can be retried", code="not_failed")
    d.status, d.attempts, d.next_attempt_at, d.error, d.finished_at = "pending", 0, None, None, None
    audit_service.record(
        db, ctx=ctx, action="integration.delivery_retried", resource_type="integration", resource_id=d.connection_id
    )
    db.commit()
    return {"id": d.id, "status": d.status}


# --- Event fan-out and delivery (worker) --------------------------------------------------


def listening(db: Session, tenant_id: uuid.UUID, event_type: str) -> bool:
    """Whether an enabled outbound connection subscribes to ``event_type`` (used by the outbox)."""
    return (
        db.scalar(
            select(IntegrationConnection.id)
            .where(
                IntegrationConnection.tenant_id == tenant_id,
                IntegrationConnection.enabled.is_(True),
                IntegrationConnection.config["events"].contains([event_type]),
            )
            .limit(1)
        )
        is not None
    )


def _event_body(
    db: Session, c: IntegrationConnection, key: str, event_type: str, ev: DomainEvent | None, data: dict[str, Any]
) -> dict[str, Any]:
    company = db.scalar(select(Tenant.name).where(Tenant.id == c.tenant_id))
    return {
        "delivery_id": key,
        "event": event_type,
        "event_label": EVENTS.get(event_type, "Connection test"),
        "company": company,
        "occurred_at": (ev.occurred_at if ev else _now()).isoformat(),
        "subject": {"type": ev.subject_type, "id": ev.subject_id} if ev else None,
        "employee_id": str(ev.employee_id) if ev and ev.employee_id else None,
        "data": data,
    }


def enqueue_for_event(db: Session, ev: DomainEvent) -> int:
    """Create one pending delivery per subscribed, enabled outbound connection (idempotent)."""
    if ev.event_type not in EVENTS or ev.target_workflow_id is not None:
        return 0
    conns = db.scalars(
        select(IntegrationConnection).where(
            IntegrationConnection.tenant_id == ev.tenant_id,
            IntegrationConnection.enabled.is_(True),
            IntegrationConnection.config["events"].contains([ev.event_type]),
        )
    ).all()
    created = 0
    for c in conns:
        if hub.PROVIDERS[c.provider].direction != "outbound":
            continue
        key = f"evt:{ev.id}:{c.id}"
        inserted = db.scalar(
            pg_insert(IntegrationDelivery)
            .values(
                tenant_id=ev.tenant_id,
                connection_id=c.id,
                direction="outbound",
                event_type=ev.event_type,
                event_key=key,
                payload=_event_body(db, c, key, ev.event_type, ev, dict(ev.payload or {})),
                status="pending",
            )
            .on_conflict_do_nothing(index_elements=["connection_id", "event_key"])
            .returning(IntegrationDelivery.id)
        )
        created += 1 if inserted else 0
    return created


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(60, 2 ** max(0, attempts - 1)))


def deliver_pending(db: Session, *, limit: int = 100) -> dict[str, int]:
    """Send due outbound deliveries (claimed with SKIP LOCKED, one company scope at a time)."""
    from app.services import platform_controls_service  # noqa: PLC0415 - avoid an import cycle

    settings = get_settings()
    max_attempts = settings.integration_max_attempts
    result = {"sent": 0, "retrying": 0, "failed": 0, "suspended": 0}
    if not platform_controls_service.enabled(db, "outbound_deliveries"):
        result["paused"] = 1
        return result
    now = _now()
    rows = db.scalars(
        select(IntegrationDelivery)
        .where(
            IntegrationDelivery.status == "pending",
            IntegrationDelivery.direction == "outbound",
            (IntegrationDelivery.next_attempt_at.is_(None)) | (IntegrationDelivery.next_attempt_at <= now),
        )
        .order_by(IntegrationDelivery.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for d in rows:
        with rls.tenant_scope(db, d.tenant_id):
            c = db.get(IntegrationConnection, d.connection_id)
            if c is None or not c.enabled or not entitlements.allowed(db, d.tenant_id, WORKFLOWS):
                d.status, d.error, d.finished_at = "failed", "The integration is disabled or not in the plan", now
                result["failed"] += 1
                continue
            d.attempts += 1
            r = hub.send(c.provider, c.config, secret_store.decrypt(c.secret_encrypted), d.payload)
            d.response_status = r.status
            if r.ok:
                d.status, d.error, d.finished_at, d.next_attempt_at = "succeeded", None, now, None
                result["sent"] += 1
            elif r.retry and d.attempts < max_attempts:
                d.next_attempt_at, d.error = now + _backoff(d.attempts), r.message[:300]
                result["retrying"] += 1
                continue
            else:
                d.status, d.error, d.finished_at, d.next_attempt_at = "failed", r.message[:300], now, None
                result["failed"] += 1
                notification_service.notify(
                    db,
                    tenant_id=c.tenant_id,
                    user_ids=[c.created_by, c.updated_by],
                    type="integration.delivery_failed",
                    title=f"An event could not be delivered to the integration “{c.name}”",
                    resource_type="integration",
                    resource_id=c.id,
                    link="/admin/integrations",
                    dedupe_key=f"intfail:{c.id}:{now:%Y-%m-%d}",
                )
            _mark(c, hub.SendResult(r.ok, False, r.status, r.message))
            threshold = settings.integration_circuit_threshold
            if not r.ok and threshold and c.consecutive_failures >= threshold and c.enabled:
                c.enabled, c.status = False, "suspended"
                c.last_check_message = (
                    f"Suspended after {c.consecutive_failures} failed deliveries in a row; fix the endpoint and "
                    "enable the integration again"
                )[:300]
                result["suspended"] += 1
                audit_service.record(
                    db,
                    action="integration.suspended",
                    resource_type="integration",
                    resource_id=c.id,
                    tenant_id=c.tenant_id,
                    metadata={"consecutive_failures": c.consecutive_failures},
                )
                notification_service.notify(
                    db,
                    tenant_id=c.tenant_id,
                    user_ids=[c.created_by, c.updated_by],
                    type="integration.suspended",
                    title=f"The integration “{c.name}” was suspended after repeated failures",
                    resource_type="integration",
                    resource_id=c.id,
                    link="/admin/integrations",
                    dedupe_key=f"intsusp:{c.id}:{now:%Y-%m-%d-%H}",
                )
    db.commit()
    return result


# --- Inbound -----------------------------------------------------------------------------


class InboundRejected(Exception):
    pass


def receive_inbound(db: Session, tenant_id: uuid.UUID, cid: uuid.UUID, headers: dict[str, str], body: bytes) -> str:
    """Verify and record an inbound delivery for a connection of the host's company. Returns
    "accepted" or "duplicate"; raises ``InboundRejected`` (no detail is leaked to the sender)."""
    c = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.id == cid,
            IntegrationConnection.tenant_id == tenant_id,
            IntegrationConnection.provider == "inbound",
        )
    )
    secret = secret_store.decrypt(c.secret_encrypted) if c else None
    if c is None or not c.enabled or not secret or not entitlements.allowed(db, tenant_id, WORKFLOWS):
        raise InboundRejected("unknown endpoint")
    try:
        data = hub.verify_inbound(secret, headers, body)
    except hub.InvalidPayload as exc:
        c.last_check_at, c.last_check_message = _now(), f"Rejected payload: {exc}"[:300]
        db.commit()
        raise InboundRejected(str(exc)) from None
    except hub.InvalidSignature as exc:
        c.status, c.last_check_at, c.last_check_message = "failing", _now(), f"Rejected: {exc}"[:300]
        db.commit()
        raise InboundRejected(str(exc)) from None
    event_id = str(data["event_id"])[:200]
    event_type = str(data["event"])[:60]
    inserted = db.scalar(
        pg_insert(IntegrationWebhookEvent)
        .values(
            integration="inbound",
            provider=str(c.id),
            event_id=event_id,
            tenant_id=tenant_id,
            event_type=event_type,
            outcome="recorded",
        )
        .on_conflict_do_nothing(index_elements=["integration", "provider", "event_id"])
        .returning(IntegrationWebhookEvent.id)
    )
    if inserted is None:
        db.commit()
        return "duplicate"
    db.add(
        IntegrationDelivery(
            tenant_id=tenant_id,
            connection_id=c.id,
            direction="inbound",
            event_type=event_type,
            event_key=f"in:{event_id}",
            payload={"event_id": event_id, "event": event_type, "bytes": len(body)},
            status="succeeded",
            attempts=1,
            finished_at=_now(),
        )
    )
    c.status, c.last_check_at, c.last_check_message, c.consecutive_failures = "ok", _now(), "Signed event received", 0
    audit_service.record(
        db,
        action="integration.inbound_received",
        resource_type="integration",
        resource_id=c.id,
        tenant_id=tenant_id,
        metadata={"event": event_type},
    )
    db.commit()
    return "accepted"


# --- Company-wide delivery log (Phase 15) --------------------------------------------------------


def all_deliveries(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None,
    direction: str | None,
    connection_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> Page[dict]:
    _require(ctx)
    cond = [IntegrationDelivery.tenant_id == ctx.tenant_id]
    if status:
        cond.append(IntegrationDelivery.status == status)
    if direction:
        cond.append(IntegrationDelivery.direction == direction)
    if connection_id:
        cond.append(IntegrationDelivery.connection_id == connection_id)
    total = db.scalar(select(func.count()).select_from(IntegrationDelivery).where(*cond)) or 0
    rows = db.execute(
        select(IntegrationDelivery, IntegrationConnection.name, IntegrationConnection.provider)
        .join(IntegrationConnection, IntegrationConnection.id == IntegrationDelivery.connection_id)
        .where(*cond)
        .order_by(IntegrationDelivery.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "id": d.id,
            "connection_id": d.connection_id,
            "connection_name": name,
            "provider": provider,
            "direction": d.direction,
            "event_type": d.event_type,
            "status": d.status,
            "attempts": d.attempts,
            "response_status": d.response_status,
            "error": d.error,
            "next_attempt_at": d.next_attempt_at,
            "created_at": d.created_at,
            "finished_at": d.finished_at,
        }
        for d, name, provider in rows
    ]
    return Page.build(items, total, page, page_size)


# --- Calendar feed (Phase 15) --------------------------------------------------------------------

FEED_PAST = timedelta(days=30)
FEED_AHEAD = timedelta(days=365)


def calendar_feed(db: Session, tenant_id: uuid.UUID, cid: uuid.UUID, token: str, *, today: date | None = None) -> str:
    """The .ics document of a feed connection. ``InboundRejected`` for an unknown connection or a
    wrong token (the caller answers 404 either way)."""
    import hmac  # noqa: PLC0415

    c = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.id == cid,
            IntegrationConnection.tenant_id == tenant_id,
            IntegrationConnection.provider == "calendar_feed",
        )
    )
    secret = secret_store.decrypt(c.secret_encrypted) if c else None
    if c is None or not c.enabled or not secret or not hmac.compare_digest(secret, token or ""):
        raise InboundRejected("unknown feed")
    today = today or _now().date()
    start, end = today - FEED_PAST, today + FEED_AHEAD
    include = set(c.config.get("include") or ["holidays"])
    events: list[dict[str, Any]] = []
    if "holidays" in include:
        seen: set[tuple[date, str]] = set()
        for d, name in db.execute(
            select(CompanyHoliday.holiday_date, CompanyHoliday.name)
            .where(
                CompanyHoliday.tenant_id == tenant_id,
                CompanyHoliday.holiday_date >= start,
                CompanyHoliday.holiday_date <= end,
            )
            .order_by(CompanyHoliday.holiday_date)
        ).all():
            if (d, name) in seen:
                continue
            seen.add((d, name))
            events.append(
                {
                    "uid": f"holiday-{d:%Y%m%d}-{hashlib.sha256(name.encode()).hexdigest()[:12]}@{cid}",
                    "summary": f"Holiday: {name}",
                    "start": d,
                    "end": d + timedelta(days=1),
                }
            )
    if "leave" in include:
        cond = [
            LeaveRequest.tenant_id == tenant_id,
            LeaveRequest.status == "approved",
            LeaveRequest.end_date >= start,
            LeaveRequest.start_date <= end,
        ]
        if c.config.get("department_id"):
            cond.append(Employee.department_id == uuid.UUID(c.config["department_id"]))
        for lr, emp in db.execute(
            select(LeaveRequest, Employee)
            .join(Employee, Employee.id == LeaveRequest.employee_id)
            .where(*cond)
            .order_by(LeaveRequest.start_date)
            .limit(5000)
        ).all():
            events.append(
                {
                    "uid": f"leave-{lr.id}@{cid}",
                    "summary": f"{emp.full_name}: on leave",
                    "start": lr.start_date,
                    "end": lr.end_date + timedelta(days=1),
                }
            )
    company = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id)) or "Company"
    c.last_check_at, c.status, c.last_check_message = _now(), "ok", "Feed read by a calendar app"
    db.commit()
    return hub.ics(f"{company} – {c.name}", events, _now().strftime("%Y%m%dT%H%M%SZ"))
