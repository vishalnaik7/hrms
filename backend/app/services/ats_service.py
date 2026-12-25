"""ATS connections (Phase 19, module 7).

An external applicant-tracking system sends candidates and applications through a signed webhook.
Each delivery is verified (signature, five-minute window), stored once per sender event id
(idempotent), validated and imported into the company's own recruitment records: candidates are
matched by e-mail, applications go to the requisition mapped from the sender's job id. Failures
retry with backoff; an event whose job is not mapped waits until a mapping exists. Credentials are
generated here, stored encrypted, shown once and can be rotated.
"""

import json
import secrets
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.core.redis import incr_window
from app.core.secrets import decrypt, encrypt
from app.integrations import ats as adapters
from app.integrations import hub
from app.models import (
    AtsConnection,
    AtsInboundEvent,
    AtsJobMapping,
    Candidate,
    JobRequisition,
    Tenant,
)
from app.services import audit_service, recruitment_service

BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12))
MAX_ATTEMPTS = len(BACKOFF)
INLINE_LIMIT = 50


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.ATS_MANAGE):
        raise PermissionDeniedError("You cannot manage ATS connections")


def providers() -> list[dict[str, Any]]:
    return [
        {"key": p.key, "name": p.name, "live": p.live, "description": p.description}
        for p in adapters.PROVIDERS.values()
    ]


def _out(db: Session, c: AtsConnection) -> dict[str, Any]:
    counts = dict(
        db.execute(
            select(AtsInboundEvent.status, func.count())
            .where(AtsInboundEvent.connection_id == c.id)
            .group_by(AtsInboundEvent.status)
        )
        .tuples()
        .all()
    )
    mappings = db.scalar(select(func.count()).select_from(AtsJobMapping).where(AtsJobMapping.connection_id == c.id))
    return {
        "id": c.id,
        "name": c.name,
        "provider": c.provider,
        "status": c.status,
        "secret_hint": f"…{c.secret_hint}",
        "source_label": c.source_label,
        "endpoint_path": f"/api/v1/ats/inbound/{c.id}",
        "last_received_at": c.last_received_at,
        "last_error": c.last_error,
        "events": counts,
        "mappings": mappings or 0,
        "created_at": c.created_at,
    }


def _connection(db: Session, ctx: AuthContext, cid: uuid.UUID) -> AtsConnection:
    c = db.scalar(select(AtsConnection).where(AtsConnection.id == cid, AtsConnection.tenant_id == ctx.tenant_id))
    if c is None:
        raise NotFoundError("Connection not found")
    return c


def list_connections(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx)
    rows = db.scalars(
        select(AtsConnection).where(AtsConnection.tenant_id == ctx.tenant_id).order_by(AtsConnection.name)
    )
    return [_out(db, c) for c in rows]


def create_connection(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    p = adapters.PROVIDERS.get(data["provider"])
    if p is None:
        raise ValidationFailedError("Unknown ATS", code="unknown_provider")
    if not p.live:
        raise ConflictError(f"{p.name} is not connected yet; use the signed webhook", code="provider_not_connected")
    name = data["name"].strip()
    if db.scalar(select(AtsConnection.id).where(AtsConnection.tenant_id == ctx.tenant_id, AtsConnection.name == name)):
        raise ConflictError("A connection with this name already exists", code="duplicate_name")
    secret = secrets.token_urlsafe(32)
    c = AtsConnection(
        tenant_id=ctx.tenant_id,
        provider=p.key,
        name=name,
        secret_encrypted=encrypt(secret),
        secret_hint=secret[-4:],
        source_label=(data.get("source_label") or "").strip() or None,
        created_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="ats.connection_created",
        resource_type="ats_connection",
        resource_id=c.id,
        metadata={"provider": p.key},
    )
    db.commit()
    return {**_out(db, c), "secret": secret}


def update_connection(db: Session, ctx: AuthContext, cid: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    changes = {}
    if data.get("status") and data["status"] != c.status:
        changes["status"] = {"from": c.status, "to": data["status"]}
        c.status = data["status"]
    if "source_label" in data and data["source_label"] is not None:
        label = data["source_label"].strip() or None
        if label != c.source_label:
            changes["source_label"] = {"from": c.source_label, "to": label}
            c.source_label = label
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="ats.connection_updated",
            resource_type="ats_connection",
            resource_id=c.id,
            metadata=changes,
        )
    db.commit()
    return _out(db, c)


def rotate_secret(db: Session, ctx: AuthContext, cid: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    secret = secrets.token_urlsafe(32)
    c.secret_encrypted, c.secret_hint = encrypt(secret), secret[-4:]
    audit_service.record(
        db, ctx=ctx, action="ats.secret_rotated", resource_type="ats_connection", resource_id=c.id, metadata={}
    )
    db.commit()
    return {**_out(db, c), "secret": secret}


# --- Job mappings -------------------------------------------------------------------------------


def list_mappings(db: Session, ctx: AuthContext, cid: uuid.UUID) -> list[dict[str, Any]]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    rows = db.execute(
        select(AtsJobMapping, JobRequisition.title, JobRequisition.code, JobRequisition.status)
        .join(JobRequisition, JobRequisition.id == AtsJobMapping.requisition_id)
        .where(AtsJobMapping.connection_id == c.id)
        .order_by(AtsJobMapping.external_job_id)
    ).all()
    return [
        {
            "id": m.id,
            "external_job_id": m.external_job_id,
            "requisition_id": m.requisition_id,
            "requisition": f"{code} · {title}",
            "requisition_status": status,
        }
        for m, title, code, status in rows
    ]


def add_mapping(
    db: Session, ctx: AuthContext, cid: uuid.UUID, external_job_id: str, requisition_id: uuid.UUID
) -> dict[str, Any]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    if not adapters.JOB_ID.match(external_job_id):
        raise ValidationFailedError("Job ids are 1-120 letters, digits or . _ : -", code="invalid_job_id")
    if (
        db.scalar(
            select(JobRequisition.id).where(
                JobRequisition.id == requisition_id, JobRequisition.tenant_id == ctx.tenant_id
            )
        )
        is None
    ):
        raise NotFoundError("Requisition not found")
    try:
        with db.begin_nested():
            m = AtsJobMapping(
                tenant_id=ctx.tenant_id,
                connection_id=c.id,
                external_job_id=external_job_id,
                requisition_id=requisition_id,
            )
            db.add(m)
            db.flush()
    except IntegrityError:
        raise ConflictError("This job id is already mapped", code="duplicate_mapping") from None
    # Events that waited for this job are tried again.
    requeued = db.execute(
        update(AtsInboundEvent)
        .where(
            AtsInboundEvent.connection_id == c.id,
            AtsInboundEvent.status == "failed",
            AtsInboundEvent.payload["job_id"].astext == external_job_id,
        )
        .values(status="received", attempts=0, next_attempt_at=None)
    ).rowcount  # type: ignore[attr-defined]
    audit_service.record(
        db,
        ctx=ctx,
        action="ats.mapping_added",
        resource_type="ats_connection",
        resource_id=c.id,
        metadata={"external_job_id": external_job_id, "requisition_id": str(requisition_id), "requeued": requeued},
    )
    db.commit()
    if requeued:
        process_connection(db, c.tenant_id, c.id)
    return {"id": m.id, "requeued_events": requeued}


def remove_mapping(db: Session, ctx: AuthContext, cid: uuid.UUID, mapping_id: uuid.UUID) -> None:
    _require(ctx)
    c = _connection(db, ctx, cid)
    m = db.scalar(select(AtsJobMapping).where(AtsJobMapping.id == mapping_id, AtsJobMapping.connection_id == c.id))
    if m is None:
        raise NotFoundError("Mapping not found")
    audit_service.record(
        db,
        ctx=ctx,
        action="ats.mapping_removed",
        resource_type="ats_connection",
        resource_id=c.id,
        metadata={"external_job_id": m.external_job_id},
    )
    db.delete(m)
    db.commit()


# --- Inbound ------------------------------------------------------------------------------------


def receive(db: Session, tenant_id: uuid.UUID, cid: uuid.UUID, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    """Verify, store once and (for small loads) process an inbound delivery."""
    c = db.scalar(select(AtsConnection).where(AtsConnection.id == cid, AtsConnection.tenant_id == tenant_id))
    # One answer for an unknown connection, a disabled one and a bad signature.
    if c is None or c.status != "active":
        raise AuthenticationError("Delivery not accepted", code="ats_auth_failed")
    count, retry = incr_window(f"rl:ats:{c.id}", 60)
    if count > 120:
        raise RateLimitedError("Too many deliveries", retry_after=retry)
    secret = decrypt(c.secret_encrypted)
    if not secret:
        # Never verify against an empty key.
        raise AuthenticationError("Delivery not accepted", code="ats_auth_failed")
    try:
        data = hub.verify_inbound(secret, headers, body)
    except hub.InvalidPayload as exc:
        raise ValidationFailedError(str(exc), code="invalid_payload") from None
    except hub.InvalidSignature:
        raise AuthenticationError("Delivery not accepted", code="ats_auth_failed") from None
    event = data["event"]
    try:
        cleaned = adapters.clean(event, data.get("data") or {})
    except adapters.InvalidEvent as exc:
        raise ValidationFailedError(str(exc), code="invalid_payload") from None
    status = "received" if event in adapters.EVENTS else "ignored"
    c.last_received_at = _now()
    try:
        with db.begin_nested():
            ev = AtsInboundEvent(
                tenant_id=tenant_id,
                connection_id=c.id,
                external_event_id=data["event_id"],
                event_type=event[:40],
                payload=cleaned,
                status=status,
                processed_at=_now() if status == "ignored" else None,
            )
            db.add(ev)
            db.flush()
    except IntegrityError:
        db.commit()
        return {"status": "duplicate"}
    audit_service.record(
        db,
        action="ats.event_received",
        resource_type="ats_connection",
        resource_id=c.id,
        tenant_id=tenant_id,
        metadata={"event": event[:40], "event_id": data["event_id"], "status": status},
    )
    db.commit()
    if status == "received":
        process_connection(db, tenant_id, c.id, limit=INLINE_LIMIT)
        db.refresh(ev)
    return {"status": ev.status, "id": ev.id}


def _import(db: Session, c: AtsConnection, ev: AtsInboundEvent) -> None:
    data = ev.payload
    cand = data["candidate"]
    email = recruitment_service.normalize_email(cand["email"])
    label = (c.source_label or f"ats:{c.name}")[:40]
    candidate = db.scalar(
        select(Candidate)
        .where(Candidate.tenant_id == c.tenant_id, Candidate.normalized_email == email, Candidate.status == "active")
        .order_by(Candidate.created_at)
        .limit(1)
        .with_for_update()
    )
    if candidate is None:
        candidate = Candidate(
            tenant_id=c.tenant_id,
            first_name=cand["first_name"],
            last_name=cand["last_name"],
            email=cand["email"],
            normalized_email=email,
            phone=cand.get("phone"),
            phone_digits=recruitment_service.phone_digits(cand.get("phone")),
            location=cand.get("location"),
            source=label,
            # Consent is collected by the sending ATS; it is recorded as such, never assumed here.
            consent_source=f"ats:{c.name}"[:60],
        )
        db.add(candidate)
        db.flush()
    else:
        if not candidate.phone and cand.get("phone"):
            candidate.phone = cand["phone"]
            candidate.phone_digits = recruitment_service.phone_digits(cand["phone"])
        if not candidate.location and cand.get("location"):
            candidate.location = cand["location"]
    ev.candidate_id = candidate.id
    if ev.event_type != "application.created":
        return
    req_id = db.scalar(
        select(AtsJobMapping.requisition_id).where(
            AtsJobMapping.connection_id == c.id, AtsJobMapping.external_job_id == data["job_id"]
        )
    )
    if req_id is None:
        raise _Wait(f"job {data['job_id']} is not mapped")
    req_status = db.scalar(select(JobRequisition.status).where(JobRequisition.id == req_id))
    if req_status not in recruitment_service.OPEN_FOR_APPLICATIONS:
        raise _Permanent("the mapped requisition is not open for applications")
    try:
        with db.begin_nested():
            application = recruitment_service.create_application(
                db, None, candidate_id=candidate.id, requisition_id=req_id, source=label, tenant_id=c.tenant_id
            )
        ev.application_id = application.id
    except ConflictError as exc:
        if exc.code != "duplicate_application":
            raise
        # Already applied: the import is complete; nothing is created twice.
        from app.models import Application

        ev.application_id = db.scalar(
            select(Application.id).where(Application.candidate_id == candidate.id, Application.requisition_id == req_id)
        )


class _Wait(Exception):
    """Cannot be processed until an administrator acts (e.g. maps the job)."""


class _Permanent(Exception):
    """Will never succeed as sent."""


def process_connection(db: Session, tenant_id: uuid.UUID, cid: uuid.UUID, *, limit: int = 500) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    now = _now()
    c = db.get(AtsConnection, cid)
    if c is None:
        return dict(out)
    ids = list(
        db.scalars(
            select(AtsInboundEvent.id)
            .where(
                AtsInboundEvent.connection_id == cid,
                (AtsInboundEvent.status == "received")
                | and_(AtsInboundEvent.status == "failed", AtsInboundEvent.next_attempt_at <= now),
            )
            .order_by(AtsInboundEvent.id)
            .limit(limit)
        )
    )
    for eid in ids:
        ev = db.scalar(select(AtsInboundEvent).where(AtsInboundEvent.id == eid).with_for_update(skip_locked=True))
        if ev is None or ev.status not in ("received", "failed"):
            continue
        ev.attempts += 1
        try:
            with db.begin_nested():
                _import(db, c, ev)
            ev.status, ev.processed_at, ev.last_error, ev.next_attempt_at = "processed", _now(), None, None
            out["processed"] += 1
            audit_service.record(
                db,
                action="ats.event_imported",
                resource_type="ats_connection",
                resource_id=c.id,
                tenant_id=tenant_id,
                metadata={
                    "event_id": ev.external_event_id,
                    "candidate_id": str(ev.candidate_id) if ev.candidate_id else None,
                    "application_id": str(ev.application_id) if ev.application_id else None,
                },
            )
        except _Wait as exc:
            ev.status, ev.last_error, ev.next_attempt_at = "failed", str(exc)[:300], None
            out["waiting"] += 1
        except _Permanent as exc:
            ev.status, ev.last_error, ev.next_attempt_at = "failed", str(exc)[:300], None
            out["failed"] += 1
        except Exception as exc:  # noqa: BLE001 - recorded and retried with backoff
            ev.status = "failed"
            ev.last_error = type(exc).__name__
            ev.next_attempt_at = _now() + BACKOFF[ev.attempts - 1] if ev.attempts < MAX_ATTEMPTS else None
            out["failed"] += 1
        c.last_error = ev.last_error if ev.status == "failed" else c.last_error
        db.commit()
    return dict(out)


def process_pending(db: Session) -> dict[str, int]:
    """Worker (system scope): received and due failed events of active connections."""
    now = _now()
    rows = db.execute(
        select(AtsInboundEvent.tenant_id, AtsInboundEvent.connection_id)
        .join(AtsConnection, AtsConnection.id == AtsInboundEvent.connection_id)
        .join(Tenant, Tenant.id == AtsInboundEvent.tenant_id)
        .where(
            Tenant.status == "active",
            AtsConnection.status == "active",
            (AtsInboundEvent.status == "received")
            | and_(AtsInboundEvent.status == "failed", AtsInboundEvent.next_attempt_at <= now),
        )
        .distinct()
    ).all()
    total: dict[str, int] = defaultdict(int)
    for tenant_id, cid in rows:
        for k, v in process_connection(db, tenant_id, cid).items():
            total[k] += v
    return dict(total)


def list_events(
    db: Session, ctx: AuthContext, cid: uuid.UUID, *, status: str | None, page: int, page_size: int
) -> dict[str, Any]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    conds: list[Any] = [AtsInboundEvent.connection_id == c.id]
    if status:
        conds.append(AtsInboundEvent.status == status)
    total = db.scalar(select(func.count()).select_from(AtsInboundEvent).where(*conds)) or 0
    rows = db.scalars(
        select(AtsInboundEvent)
        .where(*conds)
        .order_by(AtsInboundEvent.received_at.desc(), AtsInboundEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {
        "items": [
            {
                "id": e.id,
                "external_event_id": e.external_event_id,
                "event_type": e.event_type,
                "job_id": (e.payload or {}).get("job_id"),
                "email": ((e.payload or {}).get("candidate") or {}).get("email"),
                "status": e.status,
                "attempts": e.attempts,
                "last_error": e.last_error,
                "next_attempt_at": e.next_attempt_at,
                "candidate_id": e.candidate_id,
                "application_id": e.application_id,
                "received_at": e.received_at,
                "processed_at": e.processed_at,
            }
            for e in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def retry(db: Session, ctx: AuthContext, cid: uuid.UUID, event_ids: list[int] | None) -> dict[str, int]:
    _require(ctx)
    c = _connection(db, ctx, cid)
    conds: list[Any] = [AtsInboundEvent.connection_id == c.id, AtsInboundEvent.status == "failed"]
    if event_ids:
        conds.append(AtsInboundEvent.id.in_(event_ids))
    count = db.execute(
        update(AtsInboundEvent).where(*conds).values(status="received", attempts=0, next_attempt_at=None)
    ).rowcount  # type: ignore[attr-defined]
    audit_service.record(
        db,
        ctx=ctx,
        action="ats.events_requeued",
        resource_type="ats_connection",
        resource_id=c.id,
        metadata={"count": count},
    )
    db.commit()
    result = process_connection(db, ctx.tenant_id, c.id) if count else {}
    return {"requeued": count, **{f"now_{k}": v for k, v in result.items()}}


def payload_example() -> str:
    return json.dumps(
        {
            "event_id": "evt-981",
            "event": "application.created",
            "data": {
                "job_id": "R-204",
                "candidate": {"first_name": "Asha", "last_name": "Rao", "email": "asha@example.org"},
            },
        },
        indent=2,
    )
