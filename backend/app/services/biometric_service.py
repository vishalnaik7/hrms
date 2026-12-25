"""Biometric device integration (Phase 19, module 3).

Devices are registered per company (``biometric:manage``) with a provider adapter from
``app.integrations.biometric``; only live adapters can be registered. Each device gets a random
shared secret, shown once and stored encrypted, used to verify HMAC-signed pushes.

Ingestion stores events first and processes them later:
1. ``ingest`` (device-authenticated, company host) verifies the signature and timestamp,
   rate-limits the device, rejects malformed events individually and inserts the rest. A device
   event id already stored for the device is a **duplicate** (idempotent retries).
2. ``process_pending`` (worker, also run inline after ingestion for small batches) maps the device
   user code to an employee (no mapping: ``unmapped``), flags a second event for the same
   employee within the device's duplicate window as ``duplicate``, works out the direction when
   the device does not know it, records an attendance punch (source ``biometric``) at the device
   time and recalculates that attendance day.
3. Failures are retried with back-off (1 min, 5 min, 30 min, 2 h, 12 h); after five attempts they
   wait for a manual retry. Adding a mapping re-queues that code's unmapped events.

Reconciliation compares, per device and day, events received with punches created; health shows
each device's last contact. Payloads and employee names are never written to logs.
"""

import json
import logging
import secrets
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import secrets as secret_box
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
from app.integrations import biometric as adapters
from app.models import (
    AttendancePunch,
    BiometricDevice,
    BiometricEnrollment,
    BiometricEvent,
    Employee,
    Location,
    Tenant,
)
from app.services import audit_service
from app.services.schedule_service import Resolver, tenant_zone

log = logging.getLogger(__name__)

BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12))
MAX_ATTEMPTS = len(BACKOFF)
INLINE_LIMIT = 100
DEVICE_RATE = 120  # requests per device per minute
ONLINE = timedelta(minutes=15)
STALE = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.BIOMETRIC_MANAGE):
        raise PermissionDeniedError("Managing biometric devices needs the biometric manage permission")


# --- Devices ------------------------------------------------------------------------------------


def providers() -> list[dict[str, Any]]:
    return [
        {"key": p.key, "name": p.name, "live": p.live, "description": p.description}
        for p in adapters.PROVIDERS.values()
    ]


def health_of(d: BiometricDevice, now: datetime | None = None) -> str:
    if d.status != "active":
        return "disabled"
    if d.last_seen_at is None:
        return "never_connected"
    age = (now or _now()) - d.last_seen_at
    if age <= ONLINE:
        return "online"
    return "stale" if age <= STALE else "offline"


def _device_out(d: BiometricDevice, location: str | None = None) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "serial_number": d.serial_number,
        "provider": d.provider,
        "location_id": d.location_id,
        "location": location,
        "status": d.status,
        "health": health_of(d),
        "secret_hint": f"…{d.secret_hint}",
        "duplicate_window_seconds": d.duplicate_window_seconds,
        "last_seen_at": d.last_seen_at,
        "last_event_at": d.last_event_at,
        "last_error": d.last_error,
        "created_at": d.created_at,
    }


def _device(db: Session, ctx: AuthContext, device_id: uuid.UUID, *, lock: bool = False) -> BiometricDevice:
    stmt = select(BiometricDevice).where(BiometricDevice.id == device_id, BiometricDevice.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    d = db.scalar(stmt)
    if d is None:
        raise NotFoundError("Device not found")
    return d


def list_devices(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx)
    rows = db.execute(
        select(BiometricDevice, Location.name)
        .outerjoin(Location, Location.id == BiometricDevice.location_id)
        .where(BiometricDevice.tenant_id == ctx.tenant_id)
        .order_by(BiometricDevice.name)
    ).all()
    return [_device_out(d, loc) for d, loc in rows]


def _check_location(db: Session, ctx: AuthContext, location_id: uuid.UUID | None) -> None:
    if (
        location_id
        and db.scalar(select(Location.id).where(Location.id == location_id, Location.tenant_id == ctx.tenant_id))
        is None
    ):
        raise ValidationFailedError("Location not found", code="unknown_location")


def create_device(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    provider = adapters.PROVIDERS.get(data["provider"])
    if provider is None:
        raise ValidationFailedError("Unknown provider", code="unknown_provider")
    if not provider.live:
        raise ValidationFailedError(
            f"{provider.name} is not connected yet: {provider.description}", code="provider_not_connected"
        )
    _check_location(db, ctx, data.get("location_id"))
    secret = secrets.token_urlsafe(32)
    d = BiometricDevice(
        tenant_id=ctx.tenant_id,
        name=data["name"].strip(),
        serial_number=data["serial_number"].strip(),
        provider=provider.key,
        location_id=data.get("location_id"),
        duplicate_window_seconds=data.get("duplicate_window_seconds", 60),
        secret_encrypted=secret_box.encrypt(secret),
        secret_hint=secret[-4:],
        created_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(d)
            db.flush()
    except IntegrityError:
        raise ConflictError("A device with this serial number is already registered", code="duplicate") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="biometric.device_registered",
        resource_type="biometric_device",
        resource_id=d.id,
        metadata={"provider": d.provider, "serial_number": d.serial_number},
    )
    db.commit()
    return {**_device_out(d), "secret": secret}


def update_device(db: Session, ctx: AuthContext, device_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require(ctx)
    d = _device(db, ctx, device_id, lock=True)
    changes: dict[str, Any] = {}
    if data.get("name"):
        d.name = data["name"].strip()
        changes["name"] = True
    if "location_id" in data:
        _check_location(db, ctx, data["location_id"])
        d.location_id = data["location_id"]
        changes["location"] = True
    if data.get("duplicate_window_seconds") is not None:
        d.duplicate_window_seconds = data["duplicate_window_seconds"]
        changes["duplicate_window_seconds"] = d.duplicate_window_seconds
    if data.get("status") and data["status"] != d.status:
        changes["status"] = {"from": d.status, "to": data["status"]}
        d.status = data["status"]
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="biometric.device_updated",
        resource_type="biometric_device",
        resource_id=d.id,
        metadata=changes,
    )
    db.commit()
    return _device_out(d)


def rotate_secret(db: Session, ctx: AuthContext, device_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    d = _device(db, ctx, device_id, lock=True)
    secret = secrets.token_urlsafe(32)
    d.secret_encrypted, d.secret_hint = secret_box.encrypt(secret), secret[-4:]
    audit_service.record(
        db, ctx=ctx, action="biometric.secret_rotated", resource_type="biometric_device", resource_id=d.id
    )
    db.commit()
    return {**_device_out(d), "secret": secret}


# --- Enrollments (device user code -> employee) -------------------------------------------------


def list_enrollments(db: Session, ctx: AuthContext, q: str | None, page: int, page_size: int) -> dict[str, Any]:
    _require(ctx)
    conds: list[Any] = [BiometricEnrollment.tenant_id == ctx.tenant_id]
    if q:
        like = f"%{q.strip()}%"
        conds.append(
            BiometricEnrollment.device_user_code.ilike(like)
            | Employee.first_name.ilike(like)
            | Employee.last_name.ilike(like)
            | Employee.employee_code.ilike(like)
        )
    base = (
        select(BiometricEnrollment, Employee)
        .join(Employee, Employee.id == BiometricEnrollment.employee_id)
        .where(*conds)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(BiometricEnrollment.device_user_code).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": e.id,
                "device_user_code": e.device_user_code,
                "employee_id": emp.id,
                "employee_name": emp.full_name,
                "employee_code": emp.employee_code,
                "created_at": e.created_at,
            }
            for e, emp in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def add_enrollment(db: Session, ctx: AuthContext, device_user_code: str, employee_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    code = device_user_code.strip()
    if not adapters.CODE.match(code):
        raise ValidationFailedError("Use 1-40 letters, digits or . _ : -", code="invalid_code")
    emp = db.scalar(
        select(Employee).where(
            Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None)
        )
    )
    if emp is None:
        raise ValidationFailedError("Employee not found", code="unknown_employee")
    e = BiometricEnrollment(tenant_id=ctx.tenant_id, device_user_code=code, employee_id=emp.id, created_by=ctx.user_id)
    try:
        with db.begin_nested():
            db.add(e)
            db.flush()
    except IntegrityError:
        raise ConflictError("This device user code is already mapped", code="duplicate") from None
    # Events that arrived before the mapping existed are processed again.
    requeued = db.execute(
        update(BiometricEvent)
        .where(
            BiometricEvent.tenant_id == ctx.tenant_id,
            BiometricEvent.device_user_code == code,
            BiometricEvent.status == "unmapped",
        )
        .values(status="received", next_attempt_at=None, last_error=None)
    ).rowcount  # type: ignore[attr-defined]
    audit_service.record(
        db,
        ctx=ctx,
        action="biometric.enrollment_added",
        resource_type="biometric_enrollment",
        resource_id=e.id,
        metadata={"employee_id": str(emp.id), "requeued_events": requeued},
    )
    db.commit()
    return {"id": e.id, "device_user_code": code, "employee_id": emp.id, "requeued_events": requeued}


def remove_enrollment(db: Session, ctx: AuthContext, enrollment_id: uuid.UUID) -> None:
    _require(ctx)
    e = db.scalar(
        select(BiometricEnrollment).where(
            BiometricEnrollment.id == enrollment_id, BiometricEnrollment.tenant_id == ctx.tenant_id
        )
    )
    if e is None:
        raise NotFoundError("Mapping not found")
    audit_service.record(
        db,
        ctx=ctx,
        action="biometric.enrollment_removed",
        resource_type="biometric_enrollment",
        resource_id=e.id,
        metadata={"employee_id": str(e.employee_id)},
    )
    db.delete(e)
    db.commit()


# --- Ingestion (device-authenticated) -----------------------------------------------------------


def _authenticate(db: Session, tenant_id: uuid.UUID, headers: dict[str, str], body: bytes) -> BiometricDevice:
    serial = headers.get("x-device-serial", "").strip()
    d = None
    if serial:
        d = db.scalar(
            select(BiometricDevice)
            .where(BiometricDevice.tenant_id == tenant_id, BiometricDevice.serial_number == serial)
            .with_for_update()
        )
    # One generic message for every failure: nothing reveals which part was wrong.
    if d is None or d.status != "active":
        raise AuthenticationError("Device authentication failed", code="device_auth_failed")
    count, retry = incr_window(f"rl:biometric:{d.id}", 60)
    if count > DEVICE_RATE:
        raise RateLimitedError("Too many requests from this device", retry_after=retry)
    secret = secret_box.decrypt(d.secret_encrypted)
    try:
        adapters.verify(secret or "", headers.get("x-chcrm-timestamp", ""), headers.get("x-chcrm-signature", ""), body)
    except adapters.InvalidRequest:
        d.last_error = "Rejected request: signature or timestamp invalid"
        db.commit()
        raise AuthenticationError("Device authentication failed", code="device_auth_failed") from None
    return d


def heartbeat(db: Session, tenant_id: uuid.UUID, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    d = _authenticate(db, tenant_id, headers, body)
    d.last_seen_at = _now()
    db.commit()
    return {"status": "ok", "server_time": d.last_seen_at}


def ingest(db: Session, tenant_id: uuid.UUID, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    d = _authenticate(db, tenant_id, headers, body)
    now = _now()
    d.last_seen_at = now
    try:
        payload = json.loads(body)
        events, rejected = adapters.parse(payload, now)
    except (ValueError, adapters.InvalidRequest) as exc:
        d.last_error = "Rejected request: malformed body"
        db.commit()
        raise ValidationFailedError(
            str(exc) if isinstance(exc, adapters.InvalidRequest) else "The body is not JSON"
        ) from None
    accepted = duplicates = 0
    for ev in events:
        row = BiometricEvent(
            tenant_id=tenant_id,
            device_id=d.id,
            device_event_id=ev.event_id,
            device_user_code=ev.user_code,
            occurred_at=ev.occurred_at,
            direction=ev.direction,
            status="received",
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            accepted += 1
        except IntegrityError:
            duplicates += 1
    if events:
        d.last_event_at = now
    d.last_error = f"{len(rejected)} event(s) rejected in the last request" if rejected else None
    db.flush()
    audit_service.record(
        db,
        action="biometric.events_received",
        resource_type="biometric_device",
        resource_id=d.id,
        tenant_id=tenant_id,
        metadata={"accepted": accepted, "duplicates": duplicates, "rejected": len(rejected)},
    )
    db.commit()
    processed: dict[str, int] = {}
    if accepted and accepted <= INLINE_LIMIT:
        processed = process_tenant(db, tenant_id, limit=INLINE_LIMIT)
    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected, "processed": processed}


# --- Processing ---------------------------------------------------------------------------------


def _last_punch_kind(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, work_date: date, before: datetime
) -> str | None:
    return db.scalar(
        select(AttendancePunch.kind)
        .where(
            AttendancePunch.tenant_id == tenant_id,
            AttendancePunch.employee_id == employee_id,
            AttendancePunch.work_date == work_date,
            AttendancePunch.voided_at.is_(None),
            AttendancePunch.occurred_at < before,
        )
        .order_by(AttendancePunch.occurred_at.desc(), AttendancePunch.id.desc())
        .limit(1)
    )


def _is_duplicate(db: Session, ev: BiometricEvent, employee_id: uuid.UUID, window: int) -> bool:
    if window <= 0:
        return False
    lo, hi = ev.occurred_at - timedelta(seconds=window), ev.occurred_at + timedelta(seconds=window)
    return (
        db.scalar(
            select(func.count())
            .select_from(BiometricEvent)
            .where(
                BiometricEvent.tenant_id == ev.tenant_id,
                BiometricEvent.employee_id == employee_id,
                BiometricEvent.status == "processed",
                BiometricEvent.id != ev.id,
                BiometricEvent.occurred_at.between(lo, hi),
            )
        )
        or 0
    ) > 0


def _process_one(
    db: Session, ev: BiometricEvent, device: BiometricDevice, resolver: Resolver, mapping: dict[str, uuid.UUID]
) -> None:
    from app.services import approval_service, attendance_service

    emp_id = mapping.get(ev.device_user_code)
    if emp_id is None:
        ev.status, ev.last_error, ev.next_attempt_at = (
            "unmapped",
            "No employee is mapped to this device user code",
            None,
        )
        return
    emp = db.get(Employee, emp_id)
    if emp is None or emp.archived_at is not None or emp.status == "exited":
        ev.employee_id = emp_id
        ev.status, ev.last_error, ev.next_attempt_at = "ignored", "The employee is not active", None
        return
    ev.employee_id = emp.id
    if _is_duplicate(db, ev, emp.id, device.duplicate_window_seconds):
        ev.status, ev.processed_at, ev.last_error = "duplicate", _now(), None
        return
    approval_service.lock(db, ev.tenant_id, emp.id, "punch")
    work_date = resolver.work_date_for(emp.id, ev.occurred_at)
    if work_date < emp.date_of_joining:
        ev.status, ev.last_error, ev.next_attempt_at = "ignored", "Before the employee's date of joining", None
        return
    kind = ev.direction
    if kind == "unknown":
        kind = "out" if _last_punch_kind(db, ev.tenant_id, emp.id, work_date, ev.occurred_at) == "in" else "in"
    punch = AttendancePunch(
        tenant_id=ev.tenant_id,
        employee_id=emp.id,
        kind=kind,
        occurred_at=ev.occurred_at,
        work_date=work_date,
        source="biometric",
        created_by=None,
    )
    db.add(punch)
    db.flush()
    attendance_service.recalculate(db, ev.tenant_id, emp.id, work_date, resolver=resolver)
    ev.punch_id, ev.status, ev.processed_at, ev.last_error, ev.next_attempt_at = (
        punch.id,
        "processed",
        _now(),
        None,
        None,
    )


def process_tenant(db: Session, tenant_id: uuid.UUID, *, limit: int = 500) -> dict[str, int]:
    now = _now()
    events = list(
        db.scalars(
            select(BiometricEvent)
            .where(
                BiometricEvent.tenant_id == tenant_id,
                (BiometricEvent.status == "received")
                | and_(
                    BiometricEvent.status == "failed",
                    BiometricEvent.next_attempt_at.is_not(None),
                    BiometricEvent.next_attempt_at <= now,
                ),
            )
            .order_by(BiometricEvent.occurred_at, BiometricEvent.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    result: dict[str, int] = defaultdict(int)
    if not events:
        return dict(result)
    codes = {e.device_user_code for e in events}
    mapping = dict(
        db.execute(
            select(BiometricEnrollment.device_user_code, BiometricEnrollment.employee_id).where(
                BiometricEnrollment.tenant_id == tenant_id, BiometricEnrollment.device_user_code.in_(codes)
            )
        )
        .tuples()
        .all()
    )
    devices = {
        d.id: d
        for d in db.scalars(select(BiometricDevice).where(BiometricDevice.id.in_({e.device_id for e in events})))
    }
    resolver = Resolver(db, tenant_id)
    resolver.preload(
        list(set(mapping.values())),
        min(e.occurred_at for e in events).date() - timedelta(days=1),
        max(e.occurred_at for e in events).date() + timedelta(days=1),
    )
    for ev in events:
        ev.attempts += 1
        try:
            with db.begin_nested():
                _process_one(db, ev, devices[ev.device_id], resolver, mapping)
        except Exception as exc:  # recorded on the event and retried; never the payload in logs
            log.warning("biometric event failed", extra={"event_id": ev.id, "error": type(exc).__name__})
            ev.status = "failed"
            ev.last_error = f"Processing failed ({type(exc).__name__})"
            ev.next_attempt_at = now + BACKOFF[ev.attempts - 1] if ev.attempts <= MAX_ATTEMPTS else None
        result[ev.status] += 1
    db.commit()
    return dict(result)


def process_pending(db: Session, *, limit: int = 500) -> dict[str, int]:
    """Worker (system scope): process received and due failed events of every active company."""
    now = _now()
    tenants = db.scalars(
        select(BiometricEvent.tenant_id)
        .join(Tenant, Tenant.id == BiometricEvent.tenant_id)
        .where(
            Tenant.status == "active",
            (BiometricEvent.status == "received")
            | and_(BiometricEvent.status == "failed", BiometricEvent.next_attempt_at <= now),
        )
        .distinct()
    ).all()
    total: dict[str, int] = defaultdict(int)
    for tenant_id in tenants:
        for k, v in process_tenant(db, tenant_id, limit=limit).items():
            total[k] += v
    return dict(total)


def retry(db: Session, ctx: AuthContext, event_ids: list[int] | None, status: str | None) -> dict[str, int]:
    _require(ctx)
    conds: list[Any] = [BiometricEvent.tenant_id == ctx.tenant_id, BiometricEvent.status.in_(("failed", "unmapped"))]
    if event_ids:
        conds.append(BiometricEvent.id.in_(event_ids))
    elif status in ("failed", "unmapped"):
        conds.append(BiometricEvent.status == status)
    else:
        raise ValidationFailedError("Choose events or a status to retry", code="nothing_selected")
    count = db.execute(
        update(BiometricEvent).where(*conds).values(status="received", next_attempt_at=None, attempts=0)
    ).rowcount  # type: ignore[attr-defined]
    audit_service.record(
        db,
        ctx=ctx,
        action="biometric.events_requeued",
        resource_type="biometric_event",
        metadata={"count": count, "status": status},
    )
    db.commit()
    processed = process_tenant(db, ctx.tenant_id, limit=500) if count else {}
    return {"requeued": count, **{f"now_{k}": v for k, v in processed.items()}}


# --- Monitoring ---------------------------------------------------------------------------------


def list_events(
    db: Session,
    ctx: AuthContext,
    *,
    status: str | None,
    device_id: uuid.UUID | None,
    start: date | None,
    end: date | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    _require(ctx)
    conds: list[Any] = [BiometricEvent.tenant_id == ctx.tenant_id]
    if status:
        conds.append(BiometricEvent.status == status)
    if device_id:
        conds.append(BiometricEvent.device_id == device_id)
    zone = tenant_zone(db, ctx.tenant_id)
    if start:
        conds.append(BiometricEvent.occurred_at >= datetime.combine(start, datetime.min.time(), zone))
    if end:
        conds.append(BiometricEvent.occurred_at < datetime.combine(end + timedelta(days=1), datetime.min.time(), zone))
    total = db.scalar(select(func.count()).select_from(BiometricEvent).where(*conds)) or 0
    rows = db.execute(
        select(BiometricEvent, BiometricDevice.name, Employee.first_name, Employee.last_name, Employee.display_name)
        .join(BiometricDevice, BiometricDevice.id == BiometricEvent.device_id)
        .outerjoin(Employee, Employee.id == BiometricEvent.employee_id)
        .where(*conds)
        .order_by(BiometricEvent.occurred_at.desc(), BiometricEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": ev.id,
                "device_id": ev.device_id,
                "device": device,
                "device_event_id": ev.device_event_id,
                "device_user_code": ev.device_user_code,
                "employee_id": ev.employee_id,
                "employee_name": (display or f"{first} {last}") if ev.employee_id and first else None,
                "occurred_at": ev.occurred_at,
                "direction": ev.direction,
                "status": ev.status,
                "attempts": ev.attempts,
                "last_error": ev.last_error,
                "next_attempt_at": ev.next_attempt_at,
                "punch_id": ev.punch_id,
                "received_at": ev.received_at,
            }
            for ev, device, first, last, display in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def reconciliation(db: Session, ctx: AuthContext, start: date, end: date) -> dict[str, Any]:
    """Per device and company-local day: events by status and the punches they created.
    ``unreconciled`` counts processed events whose punch no longer exists or was voided."""
    _require(ctx)
    if end < start or (end - start).days > 92:
        raise ValidationFailedError("Choose a range of at most 93 days", code="invalid_period")
    zone = tenant_zone(db, ctx.tenant_id)
    lo = datetime.combine(start, datetime.min.time(), zone)
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), zone)
    day = func.date(func.timezone(str(zone), BiometricEvent.occurred_at))
    rows = (
        db.execute(
            select(
                BiometricEvent.device_id,
                day.label("day"),
                func.count().label("received"),
                *[
                    func.count().filter(BiometricEvent.status == s).label(s)
                    for s in ("processed", "duplicate", "unmapped", "failed", "ignored")
                ],
                func.count().filter(BiometricEvent.status == "received").label("pending"),
                func.count(AttendancePunch.id).filter(AttendancePunch.voided_at.is_(None)).label("punches"),
                func.sum(
                    case(
                        (
                            and_(
                                BiometricEvent.status == "processed",
                                (AttendancePunch.id.is_(None)) | AttendancePunch.voided_at.is_not(None),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ).label("unreconciled"),
            )
            .outerjoin(AttendancePunch, AttendancePunch.id == BiometricEvent.punch_id)
            .where(
                BiometricEvent.tenant_id == ctx.tenant_id,
                BiometricEvent.occurred_at >= lo,
                BiometricEvent.occurred_at < hi,
            )
            .group_by(BiometricEvent.device_id, day)
            .order_by(day.desc())
        )
        .mappings()
        .all()
    )
    names = dict(
        db.execute(select(BiometricDevice.id, BiometricDevice.name).where(BiometricDevice.tenant_id == ctx.tenant_id))
        .tuples()
        .all()
    )
    items = [
        {**dict(r), "device": names.get(r["device_id"]), "unreconciled": int(r["unreconciled"] or 0)} for r in rows
    ]
    return {
        "items": items,
        "totals": {
            k: sum(int(i[k] or 0) for i in items)
            for k in (
                "received",
                "processed",
                "duplicate",
                "unmapped",
                "failed",
                "ignored",
                "pending",
                "punches",
                "unreconciled",
            )
        },
    }


def health(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _require(ctx)
    since = _now() - timedelta(hours=24)
    counts: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
    for device_id, status, n in db.execute(
        select(BiometricEvent.device_id, BiometricEvent.status, func.count())
        .where(BiometricEvent.tenant_id == ctx.tenant_id, BiometricEvent.received_at >= since)
        .group_by(BiometricEvent.device_id, BiometricEvent.status)
    ).tuples():
        counts[device_id][status] = n
    return [
        {**_device_out(d), "last_24h": counts.get(d.id, {})}
        for d in db.scalars(
            select(BiometricDevice).where(BiometricDevice.tenant_id == ctx.tenant_id).order_by(BiometricDevice.name)
        )
    ]
