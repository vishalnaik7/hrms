"""Selfie and location checks at clock-in/out (Phase 7).

Features: ``strength.selfie_attendance`` (selfie) and ``attendance.geofencing`` (location). A
mode configured for a feature the plan no longer includes is treated as off.

Rules:
- Checks happen only during the explicit clock-in/out action. There is no background tracking,
  and the location pre-check stores nothing.
- Each kind of check needs the employee's informed consent to the current purpose text
  (a new purpose text needs new consent). Without consent the employee is told what to do;
  HR can grant an exemption (no camera, accessibility, field work), which is the alternative.
- Selfies are never analysed: no face recognition or biometric matching. A missing selfie never
  blocks attendance; the punch is recorded and flagged for a person to review.
- Location is a signal, not proof of identity: inaccurate or outside readings are flagged for
  review, or — only if the company chose "block" — refused with a clear message. Nothing is
  decided automatically beyond that; a review never changes attendance (corrections do).
- Selfies and precise coordinates are visible only with ``attendance:verification:review``
  (every selfie view is audited) and are erased after the retention periods; the outcome
  (inside/outside, reviewed) is kept.
"""

import math
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import GEOFENCING, SELFIE_ATTENDANCE
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    AttendancePunch,
    AttendanceVerification,
    AttendanceVerificationConsent,
    AttendanceVerificationExemption,
    AttendanceVerificationPolicy,
    Employee,
    Location,
    User,
    WorkLocationGeofence,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.verification import (
    ConsentIn,
    ExemptionIn,
    ExemptionOut,
    GeofenceOut,
    GeofenceWrite,
    LocationCheckIn,
    LocationCheckOut,
    MyVerificationPolicy,
    PolicyOut,
    PolicyWrite,
    ReviewIn,
    VerificationOut,
)
from app.services import audit_service, file_service

DEFAULT_PURPOSE = (
    "When you clock in or out, the company may ask for a photo and your device location to "
    "confirm attendance. The photo is not analysed by any software and is only seen by authorised "
    "HR reviewers. Your location is read only at that moment, never in the background, and only "
    "compared with approved work locations. Both are deleted after the retention period. If you "
    "cannot or prefer not to use these checks, ask HR for an exemption."
)
SELFIE_PURPOSE = "attendance_selfie"
LOCATION_ERRORS = ("permission_denied", "unavailable", "timeout", "unsupported")


def _now() -> datetime:
    return datetime.now(UTC)


# --- Policy -----------------------------------------------------------------------------


def _policy(db: Session, tenant_id: uuid.UUID) -> AttendanceVerificationPolicy:
    p = db.get(AttendanceVerificationPolicy, tenant_id)
    if p is None:
        p = AttendanceVerificationPolicy(
            tenant_id=tenant_id,
            selfie_mode="off",
            location_mode="off",
            outside_action="flag",
            max_accuracy_m=150,
            selfie_retention_days=30,
            location_retention_days=90,
            consent_version=1,
            purpose_text="",
        )
    return p


def effective_modes(db: Session, tenant_id: uuid.UUID, p: AttendanceVerificationPolicy) -> tuple[str, str]:
    selfie = p.selfie_mode if entitlements.allowed(db, tenant_id, SELFIE_ATTENDANCE) else "off"
    location = p.location_mode if entitlements.allowed(db, tenant_id, GEOFENCING) else "off"
    return selfie, location


def _policy_out(db: Session, tenant_id: uuid.UUID, p: AttendanceVerificationPolicy) -> PolicyOut:
    selfie, location = effective_modes(db, tenant_id, p)
    active = db.scalar(
        select(func.count())
        .select_from(WorkLocationGeofence)
        .where(WorkLocationGeofence.tenant_id == tenant_id, WorkLocationGeofence.status == "active")
    )
    return PolicyOut(
        selfie_mode=p.selfie_mode,
        location_mode=p.location_mode,
        effective_selfie_mode=selfie,
        effective_location_mode=location,
        selfie_available=entitlements.allowed(db, tenant_id, SELFIE_ATTENDANCE),
        location_available=entitlements.allowed(db, tenant_id, GEOFENCING),
        outside_action=p.outside_action,
        max_accuracy_m=p.max_accuracy_m,
        selfie_retention_days=p.selfie_retention_days,
        location_retention_days=p.location_retention_days,
        consent_version=p.consent_version,
        purpose_text=p.purpose_text or DEFAULT_PURPOSE,
        active_geofences=active or 0,
    )


def get_policy(db: Session, ctx: AuthContext) -> PolicyOut:
    if not ctx.has_any(Perm.ATTENDANCE_VERIFICATION_MANAGE, Perm.ATTENDANCE_VERIFICATION_REVIEW):
        raise PermissionDeniedError("You cannot view the attendance verification policy")
    return _policy_out(db, ctx.tenant_id, _policy(db, ctx.tenant_id))


def update_policy(db: Session, ctx: AuthContext, data: PolicyWrite) -> PolicyOut:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_MANAGE):
        raise PermissionDeniedError("You cannot change the attendance verification policy")
    if data.selfie_mode != "off":
        entitlements.ensure(db, ctx.tenant_id, SELFIE_ATTENDANCE, write=True)
    if data.location_mode != "off":
        entitlements.ensure(db, ctx.tenant_id, GEOFENCING, write=True)
        active = db.scalar(
            select(func.count())
            .select_from(WorkLocationGeofence)
            .where(WorkLocationGeofence.tenant_id == ctx.tenant_id, WorkLocationGeofence.status == "active")
        )
        if not active:
            raise ConflictError("Add at least one work-location geofence first", code="no_geofence")
    p = db.get(AttendanceVerificationPolicy, ctx.tenant_id, with_for_update=True)
    new = p is None
    p = p or _policy(db, ctx.tenant_id)
    purpose = (data.purpose_text or "").strip()
    if not new and purpose != (p.purpose_text or ""):
        p.consent_version += 1  # employees consent again to the new text
    before = {k: getattr(p, k) for k in data.model_dump()}
    for k, v in data.model_dump().items():
        setattr(p, k, v if k != "purpose_text" else purpose)
    p.updated_by = ctx.user_id
    if new:
        db.add(p)
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.verification_policy_updated",
        resource_type="attendance_verification_policy",
        resource_id=ctx.tenant_id,
        metadata={k: {"from": before[k], "to": getattr(p, k)} for k in before if before[k] != getattr(p, k)},
    )
    db.commit()
    return _policy_out(db, ctx.tenant_id, p)


def _consents(db: Session, ctx: AuthContext, version: int) -> dict[str, bool]:
    rows = db.scalars(
        select(AttendanceVerificationConsent).where(
            AttendanceVerificationConsent.tenant_id == ctx.tenant_id,
            AttendanceVerificationConsent.user_id == ctx.user_id,
            AttendanceVerificationConsent.withdrawn_at.is_(None),
        )
    ).all()
    return {kind: any(r.kind == kind and r.policy_version == version for r in rows) for kind in ("selfie", "location")}


def _exemption(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, today: date
) -> AttendanceVerificationExemption | None:
    return db.scalar(
        select(AttendanceVerificationExemption).where(
            AttendanceVerificationExemption.tenant_id == ctx.tenant_id,
            AttendanceVerificationExemption.employee_id == employee_id,
            AttendanceVerificationExemption.revoked_at.is_(None),
            (AttendanceVerificationExemption.valid_until.is_(None))
            | (AttendanceVerificationExemption.valid_until >= today),
        )
    )


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today

    return company_today(db, tenant_id)


def my_policy(db: Session, ctx: AuthContext) -> MyVerificationPolicy:
    if not ctx.has(Perm.ATTENDANCE_PUNCH):
        raise PermissionDeniedError("You cannot clock in")
    p = _policy(db, ctx.tenant_id)
    selfie, location = effective_modes(db, ctx.tenant_id, p)
    consents = _consents(db, ctx, p.consent_version)
    exempt = bool(ctx.employee_id and _exemption(db, ctx, ctx.employee_id, _today(db, ctx.tenant_id)))
    return MyVerificationPolicy(
        selfie_mode=selfie,
        location_mode=location,
        purpose_text=p.purpose_text or DEFAULT_PURPOSE,
        consent_version=p.consent_version,
        selfie_consent=consents["selfie"],
        location_consent=consents["location"],
        exempt=exempt,
        outside_action=p.outside_action,
        max_accuracy_m=p.max_accuracy_m,
        selfie_retention_days=p.selfie_retention_days,
        location_retention_days=p.location_retention_days,
        verified_punch_required=not exempt and "required" in (selfie, location),
    )


def give_consent(db: Session, ctx: AuthContext, data: ConsentIn) -> MyVerificationPolicy:
    if not ctx.has(Perm.ATTENDANCE_PUNCH):
        raise PermissionDeniedError("You cannot clock in")
    p = _policy(db, ctx.tenant_id)
    if data.version != p.consent_version:
        raise ConflictError("The purpose text has changed. Read it again before agreeing.", code="consent_version")
    C = AttendanceVerificationConsent
    db.execute(
        update(C)
        .where(C.tenant_id == ctx.tenant_id, C.user_id == ctx.user_id, C.kind == data.kind, C.withdrawn_at.is_(None))
        .values(withdrawn_at=_now())
    )
    db.add(C(tenant_id=ctx.tenant_id, user_id=ctx.user_id, kind=data.kind, policy_version=p.consent_version))
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.verification_consent_given",
        resource_type="attendance_verification_consent",
        resource_id=ctx.user_id,
        metadata={"kind": data.kind, "version": p.consent_version},
    )
    db.commit()
    return my_policy(db, ctx)


def withdraw_consent(db: Session, ctx: AuthContext, kind: str) -> MyVerificationPolicy:
    C = AttendanceVerificationConsent
    db.execute(
        update(C)
        .where(C.tenant_id == ctx.tenant_id, C.user_id == ctx.user_id, C.kind == kind, C.withdrawn_at.is_(None))
        .values(withdrawn_at=_now())
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.verification_consent_withdrawn",
        resource_type="attendance_verification_consent",
        resource_id=ctx.user_id,
        metadata={"kind": kind},
    )
    db.commit()
    return my_policy(db, ctx)


# --- Geofences --------------------------------------------------------------------------


def _geofence_out(g: WorkLocationGeofence, location: str | None, *, precise: bool) -> GeofenceOut:
    return GeofenceOut(
        id=g.id,
        name=g.name,
        location_id=g.location_id,
        location=location,
        latitude=g.latitude if precise else None,
        longitude=g.longitude if precise else None,
        radius_m=g.radius_m,
        status=g.status,
    )


def list_geofences(db: Session, ctx: AuthContext) -> list[GeofenceOut]:
    manage = ctx.has_any(Perm.ATTENDANCE_VERIFICATION_MANAGE, Perm.ATTENDANCE_VERIFICATION_REVIEW)
    if not (manage or ctx.has(Perm.ATTENDANCE_PUNCH)):
        raise PermissionDeniedError("You cannot view work locations")
    conditions = [WorkLocationGeofence.tenant_id == ctx.tenant_id]
    if not manage:
        conditions.append(WorkLocationGeofence.status == "active")
    rows = db.execute(
        select(WorkLocationGeofence, Location.name)
        .outerjoin(Location, Location.id == WorkLocationGeofence.location_id)
        .where(*conditions)
        .order_by(WorkLocationGeofence.name)
    ).all()
    return [_geofence_out(g, loc, precise=manage) for g, loc in rows]


def save_geofence(
    db: Session, ctx: AuthContext, data: GeofenceWrite, geofence_id: uuid.UUID | None = None
) -> GeofenceOut:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_MANAGE):
        raise PermissionDeniedError("You cannot manage work locations")
    entitlements.ensure(db, ctx.tenant_id, GEOFENCING, write=True)
    if data.location_id and not db.scalar(
        select(Location.id).where(Location.id == data.location_id, Location.tenant_id == ctx.tenant_id)
    ):
        raise ValidationFailedError(
            "Invalid geofence", details=[{"field": "location_id", "message": "Unknown location"}]
        )
    if geofence_id:
        g = db.scalar(
            select(WorkLocationGeofence).where(
                WorkLocationGeofence.id == geofence_id, WorkLocationGeofence.tenant_id == ctx.tenant_id
            )
        )
        if g is None:
            raise NotFoundError("Geofence not found")
    else:
        g = WorkLocationGeofence(tenant_id=ctx.tenant_id)
        db.add(g)
    for k, v in data.model_dump().items():
        setattr(g, k, v)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("A geofence with this name already exists", code="duplicate_name") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.geofence_saved",
        resource_type="geofence",
        resource_id=g.id,
        metadata={"name": g.name, "radius_m": g.radius_m, "status": g.status},
    )
    db.commit()
    loc = db.scalar(select(Location.name).where(Location.id == g.location_id)) if g.location_id else None
    return _geofence_out(g, loc, precise=True)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine), metres."""
    r = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _nearest(
    db: Session, tenant_id: uuid.UUID, lat: float, lon: float
) -> tuple[WorkLocationGeofence | None, float | None]:
    fences = db.scalars(
        select(WorkLocationGeofence).where(
            WorkLocationGeofence.tenant_id == tenant_id, WorkLocationGeofence.status == "active"
        )
    ).all()
    best: tuple[WorkLocationGeofence | None, float | None] = (None, None)
    for g in fences:
        d = distance_m(lat, lon, float(g.latitude), float(g.longitude)) - g.radius_m
        if best[1] is None or d < best[1]:
            best = (g, d)
    return best


def evaluate_location(
    db: Session, tenant_id: uuid.UUID, p: AttendanceVerificationPolicy, data: LocationCheckIn
) -> tuple[str, WorkLocationGeofence | None, int | None]:
    """inside / outside / low_accuracy / unavailable, the nearest geofence, and the distance to
    its boundary (0 when inside). Inside means within the radius, boundary included."""
    if data.latitude is None or data.longitude is None:
        return "unavailable", None, None
    g, beyond = _nearest(db, tenant_id, data.latitude, data.longitude)
    if g is None or beyond is None:
        return "unavailable", None, None
    distance = max(0, round(beyond))
    if data.accuracy_m is not None and data.accuracy_m > p.max_accuracy_m:
        return "low_accuracy", g, distance
    return ("inside" if beyond <= 0 else "outside"), g, distance


def location_check(db: Session, ctx: AuthContext, data: LocationCheckIn) -> LocationCheckOut:
    """Tell the employee whether a reading would be accepted. Nothing is stored."""
    if not ctx.has(Perm.ATTENDANCE_PUNCH):
        raise PermissionDeniedError("You cannot clock in")
    entitlements.ensure(db, ctx.tenant_id, GEOFENCING)
    p = _policy(db, ctx.tenant_id)
    if not _consents(db, ctx, p.consent_version)["location"]:
        raise ConflictError("Agree to the location check first", code="consent_required")
    result, g, distance = evaluate_location(db, ctx.tenant_id, p, data)
    return LocationCheckOut(
        result=result,
        geofence=g.name if g else None,
        distance_m=distance,
        max_accuracy_m=p.max_accuracy_m,
        accepted=result == "inside" or p.outside_action == "flag",
    )


# --- Punching ---------------------------------------------------------------------------


def check_plain_punch_allowed(db: Session, ctx: AuthContext, emp: Employee) -> None:
    """Called by the ordinary clock-in/out: refused when the company requires a check."""
    p = db.get(AttendanceVerificationPolicy, ctx.tenant_id)
    if p is None or (p.selfie_mode != "required" and p.location_mode != "required"):
        return
    selfie, location = effective_modes(db, ctx.tenant_id, p)
    if "required" not in (selfie, location) or _exemption(db, ctx, emp.id, _today(db, ctx.tenant_id)):
        return
    raise ConflictError(
        "Your company requires a photo or location check when clocking in or out", code="verification_required"
    )


def verified_punch(
    db: Session,
    ctx: AuthContext,
    kind: str,
    *,
    location: LocationCheckIn,
    location_error: str | None,
    selfie: bytes | None,
    selfie_error: str | None,
    source: str,
) -> Any:
    from app.services import attendance_service

    if not ctx.has(Perm.ATTENDANCE_PUNCH):
        raise PermissionDeniedError("You cannot clock in")
    emp = attendance_service._own_employee(db, ctx)
    p = _policy(db, ctx.tenant_id)
    selfie_mode, location_mode = effective_modes(db, ctx.tenant_id, p)
    exempt = _exemption(db, ctx, emp.id, _today(db, ctx.tenant_id)) is not None
    consents = _consents(db, ctx, p.consent_version)

    loc_result, fence, distance = "not_requested", None, None
    keep_location = False
    if exempt and location_mode != "off":
        loc_result = "exempt"
    elif location_mode != "off" and (location.latitude is not None or location_mode == "required"):
        if not consents["location"]:
            raise ConflictError("Agree to the location check before clocking in", code="consent_required")
        loc_result, fence, distance = evaluate_location(db, ctx.tenant_id, p, location)
        keep_location = location.latitude is not None
        if loc_result != "inside" and location_mode == "required" and p.outside_action == "block":
            messages = {
                "outside": "You are outside the approved work locations. "
                "Clock in at work, or ask for an attendance correction.",
                "low_accuracy": f"Your location is not accurate enough (more than {p.max_accuracy_m} m). "
                "Move to an open area and try again.",
                "unavailable": "Your location could not be read. Allow location access, or ask HR for an exemption.",
            }
            raise ValidationFailedError(messages[loc_result], code=f"location_{loc_result}")

    selfie_result, selfie_file = "not_requested", None
    if exempt and selfie_mode != "off":
        selfie_result = "exempt"
    elif selfie_mode != "off" and (selfie is not None or selfie_mode == "required"):
        if not consents["selfie"]:
            raise ConflictError("Agree to the photo check before clocking in", code="consent_required")
        if selfie:
            selfie_file = file_service.store(
                db,
                tenant_id=ctx.tenant_id,
                purpose=SELFIE_PURPOSE,
                data=selfie,
                filename=None,
                accept="image",
                max_bytes=get_settings().selfie_max_bytes,
                uploaded_by=ctx.user_id,
            )
            selfie_result = "captured"
        else:
            selfie_result = "unavailable"  # never blocks attendance; reviewed by a person

    punch = attendance_service.record_punch(db, ctx, emp, kind, source)
    needs_review = loc_result in ("outside", "low_accuracy", "unavailable") or selfie_result in (
        "captured",
        "unavailable",
    )
    if loc_result != "not_requested" or selfie_result != "not_requested":
        db.add(
            AttendanceVerification(
                tenant_id=ctx.tenant_id,
                punch_id=punch.id,
                employee_id=emp.id,
                location_result=loc_result,
                latitude=Decimal(str(round(location.latitude, 6)))
                if keep_location and location.latitude is not None
                else None,
                longitude=Decimal(str(round(location.longitude, 6)))
                if keep_location and location.longitude is not None
                else None,
                accuracy_m=location.accuracy_m if keep_location else None,
                distance_m=distance,
                geofence_id=fence.id if fence else None,
                location_error=location_error if loc_result == "unavailable" else None,
                selfie_result=selfie_result,
                selfie_file_id=selfie_file.id if selfie_file else None,
                review_status="pending" if needs_review else "not_needed",
                exempt=exempt,
            )
        )
        if selfie_error and selfie_result == "unavailable":
            audit_service.record(
                db,
                ctx=ctx,
                action="attendance.selfie_unavailable",
                resource_type="attendance",
                resource_id=punch.id,
                metadata={"reason": selfie_error[:60]},
            )
    db.commit()
    return attendance_service.today_status(db, ctx)


# --- Review -----------------------------------------------------------------------------


def _review_out(
    v: AttendanceVerification, emp: Employee, punch: AttendancePunch, fence: str | None, reviewer: str | None
) -> VerificationOut:
    return VerificationOut(
        id=v.id,
        employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
        punch_kind=punch.kind,
        occurred_at=punch.occurred_at,
        work_date=punch.work_date,
        location_result=v.location_result,
        geofence=fence,
        distance_m=v.distance_m,
        accuracy_m=v.accuracy_m,
        latitude=v.latitude,
        longitude=v.longitude,
        location_error=v.location_error,
        location_erased=v.location_erased_at is not None,
        selfie_result=v.selfie_result,
        has_selfie=v.selfie_file_id is not None,
        review_status=v.review_status,
        reviewed_by=reviewer,
        reviewed_at=v.reviewed_at,
        review_note=v.review_note,
        exempt=v.exempt,
    )


def list_verifications(
    db: Session,
    ctx: AuthContext,
    *,
    review_status: str | None,
    employee_id: uuid.UUID | None,
    start: date | None,
    end: date | None,
    page: int,
    page_size: int,
) -> Page[VerificationOut]:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_REVIEW):
        raise PermissionDeniedError("You cannot review attendance checks")
    V = AttendanceVerification
    conditions: list[Any] = [V.tenant_id == ctx.tenant_id]
    if review_status:
        conditions.append(V.review_status == review_status)
    if employee_id:
        conditions.append(V.employee_id == employee_id)
    if start:
        conditions.append(AttendancePunch.work_date >= start)
    if end:
        conditions.append(AttendancePunch.work_date <= end)
    base = (
        select(V, Employee, AttendancePunch, WorkLocationGeofence.name, User.full_name)
        .join(Employee, Employee.id == V.employee_id)
        .join(AttendancePunch, AttendancePunch.id == V.punch_id)
        .outerjoin(WorkLocationGeofence, WorkLocationGeofence.id == V.geofence_id)
        .outerjoin(User, User.id == V.reviewed_by)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(V.id).subquery())) or 0
    rows = db.execute(base.order_by(V.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return Page.build([_review_out(*r) for r in rows], total, page, page_size)


def _verification(
    db: Session, ctx: AuthContext, verification_id: uuid.UUID, *, lock: bool = False
) -> AttendanceVerification:
    stmt = select(AttendanceVerification).where(
        AttendanceVerification.id == verification_id, AttendanceVerification.tenant_id == ctx.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    v = db.scalar(stmt)
    if v is None:
        raise NotFoundError("Attendance check not found")
    return v


def read_selfie(db: Session, ctx: AuthContext, verification_id: uuid.UUID) -> tuple[bytes, str]:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_REVIEW):
        raise PermissionDeniedError("You cannot view attendance photos")
    v = _verification(db, ctx, verification_id)
    found = file_service.read(db, ctx.tenant_id, v.selfie_file_id) if v.selfie_file_id else None
    if found is None:
        raise NotFoundError("No photo (never taken, or erased after the retention period)")
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.selfie_viewed",
        resource_type="attendance_verification",
        resource_id=v.id,
        metadata={"employee_id": str(v.employee_id)},
    )
    db.commit()
    return found[0], found[1].content_type


def review(db: Session, ctx: AuthContext, verification_id: uuid.UUID, data: ReviewIn) -> VerificationOut:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_REVIEW):
        raise PermissionDeniedError("You cannot review attendance checks")
    v = _verification(db, ctx, verification_id, lock=True)
    if ctx.employee_id == v.employee_id:
        raise PermissionDeniedError("You cannot review your own attendance", code="self_review")
    if v.review_status != "pending":
        raise ConflictError("This check does not need a review", code="not_pending")
    v.review_status, v.reviewed_by, v.reviewed_at, v.review_note = data.status, ctx.user_id, _now(), data.note
    audit_service.record(
        db,
        ctx=ctx,
        action=f"attendance.verification_{data.status}",
        resource_type="attendance_verification",
        resource_id=v.id,
        metadata={"employee_id": str(v.employee_id)},
    )
    db.commit()
    row = db.execute(
        select(AttendanceVerification, Employee, AttendancePunch, WorkLocationGeofence.name, User.full_name)
        .join(Employee, Employee.id == AttendanceVerification.employee_id)
        .join(AttendancePunch, AttendancePunch.id == AttendanceVerification.punch_id)
        .outerjoin(WorkLocationGeofence, WorkLocationGeofence.id == AttendanceVerification.geofence_id)
        .outerjoin(User, User.id == AttendanceVerification.reviewed_by)
        .where(AttendanceVerification.id == v.id)
    ).one()
    return _review_out(*row)


# --- Exemptions -------------------------------------------------------------------------


def list_exemptions(db: Session, ctx: AuthContext) -> list[ExemptionOut]:
    if not ctx.has_any(Perm.ATTENDANCE_VERIFICATION_MANAGE, Perm.ATTENDANCE_VERIFICATION_REVIEW):
        raise PermissionDeniedError("You cannot view exemptions")
    X = AttendanceVerificationExemption
    rows = db.execute(
        select(X, Employee, User.full_name)
        .join(Employee, Employee.id == X.employee_id)
        .outerjoin(User, User.id == X.granted_by)
        .where(X.tenant_id == ctx.tenant_id, X.revoked_at.is_(None))
        .order_by(Employee.employee_code)
    ).all()
    return [
        ExemptionOut(
            id=x.id,
            employee=EmployeeRef(id=e.id, employee_code=e.employee_code, full_name=e.full_name),
            reason=x.reason,
            valid_until=x.valid_until,
            granted_by=name,
            granted_at=x.granted_at,
        )
        for x, e, name in rows
    ]


def grant_exemption(db: Session, ctx: AuthContext, data: ExemptionIn) -> list[ExemptionOut]:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_MANAGE):
        raise PermissionDeniedError("You cannot grant exemptions")
    if not db.scalar(select(Employee.id).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id)):
        raise NotFoundError("Employee not found")
    X = AttendanceVerificationExemption
    db.execute(
        update(X)
        .where(X.tenant_id == ctx.tenant_id, X.employee_id == data.employee_id, X.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_by=ctx.user_id)
    )
    db.execute(
        pg_insert(X).values(
            id=uuid.uuid4(),
            tenant_id=ctx.tenant_id,
            employee_id=data.employee_id,
            reason=data.reason,
            valid_until=data.valid_until,
            granted_by=ctx.user_id,
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.verification_exemption_granted",
        resource_type="employee",
        resource_id=data.employee_id,
        metadata={"valid_until": data.valid_until.isoformat() if data.valid_until else None},
    )
    db.commit()
    return list_exemptions(db, ctx)


def revoke_exemption(db: Session, ctx: AuthContext, exemption_id: uuid.UUID) -> None:
    if not ctx.has(Perm.ATTENDANCE_VERIFICATION_MANAGE):
        raise PermissionDeniedError("You cannot revoke exemptions")
    X = AttendanceVerificationExemption
    x = db.scalar(select(X).where(X.id == exemption_id, X.tenant_id == ctx.tenant_id, X.revoked_at.is_(None)))
    if x is None:
        raise NotFoundError("Exemption not found")
    x.revoked_at, x.revoked_by = _now(), ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="attendance.verification_exemption_revoked",
        resource_type="employee",
        resource_id=x.employee_id,
    )
    db.commit()


# --- Retention (worker) -----------------------------------------------------------------


def apply_retention(db: Session, now: datetime | None = None) -> int:
    """Erase selfies and precise coordinates older than each company's retention periods
    (Phase 17: never for employees under an active legal hold)."""
    from app.services.governance_service import not_held  # noqa: PLC0415 - import cycle

    now = now or _now()
    erased = 0
    for p in db.scalars(select(AttendanceVerificationPolicy)).all():
        V = AttendanceVerification
        old_selfies = db.scalars(
            select(V).where(
                V.tenant_id == p.tenant_id,
                V.selfie_file_id.is_not(None),
                V.created_at < now - timedelta(days=p.selfie_retention_days),
                not_held(p.tenant_id, V.employee_id),
            )
        ).all()
        for v in old_selfies:
            file_id = v.selfie_file_id
            v.selfie_file_id, v.selfie_result = None, "erased"
            db.flush()
            if file_id:
                file_service.erase(db, file_id)
            erased += 1
        result = db.execute(
            update(V)
            .where(
                V.tenant_id == p.tenant_id,
                V.latitude.is_not(None),
                V.created_at < now - timedelta(days=p.location_retention_days),
                not_held(p.tenant_id, V.employee_id),
            )
            .values(latitude=None, longitude=None, accuracy_m=None, location_erased_at=now)
        )
        erased += result.rowcount or 0  # type: ignore[attr-defined]
    db.commit()
    return erased
