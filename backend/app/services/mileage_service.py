"""Mileage claims (Phase 19).

Employees enter business trips themselves (start, end, distance, vehicle, purpose); there is no
GPS or location tracking. The amount is distance x the company's rate for the vehicle on the trip
date, computed by the server and frozen on the trip. Each trip is an expense item in the
company's mileage category on a draft claim, so it follows the normal expense approval
(manager, then reimbursement) and reports.
"""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, ExpenseCategory, ExpenseClaim, ExpenseItem, MileageRate, MileageSettings, MileageTrip
from app.models.finance_security import VEHICLE_TYPES
from app.services import audit_service, expense_service
from app.services.schedule_service import local_today

CENT = Decimal("0.01")


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.EXPENSES_MANAGE):
        raise PermissionDeniedError("You cannot manage mileage settings")


# --- settings and rates ------------------------------------------------------------------------


def _settings_out(db: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    s = db.get(MileageSettings, tenant_id)
    cat = db.get(ExpenseCategory, s.category_id) if s and s.category_id else None
    return {
        "category_id": cat.id if cat else None,
        "category_name": cat.name if cat else None,
        "evidence_required_above_km": s.evidence_required_above_km if s else None,
        "max_km_per_trip": s.max_km_per_trip if s else Decimal("1000"),
        "configured": bool(cat and cat.status == "active"),
        "vehicle_types": list(VEHICLE_TYPES),
    }


def get_settings(db: Session, ctx: AuthContext) -> dict[str, Any]:
    return _settings_out(db, ctx.tenant_id)


def save_settings(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    cat = db.get(ExpenseCategory, data["category_id"])
    if cat is None or cat.tenant_id != ctx.tenant_id or cat.status != "active":
        raise ValidationFailedError("Choose an active expense category", details=[{"field": "category_id"}])
    s = db.get(MileageSettings, ctx.tenant_id)
    if s is None:
        s = MileageSettings(tenant_id=ctx.tenant_id)
        db.add(s)
    s.category_id, s.evidence_required_above_km = cat.id, data.get("evidence_required_above_km")
    s.max_km_per_trip, s.updated_by = data.get("max_km_per_trip") or Decimal("1000"), ctx.user_id
    audit_service.record(
        db,
        ctx=ctx,
        action="mileage.settings_changed",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={
            "category_id": str(cat.id),
            "evidence_above_km": str(s.evidence_required_above_km),
            "max_km": str(s.max_km_per_trip),
        },
    )
    db.commit()
    return _settings_out(db, ctx.tenant_id)


def _rate_out(r: MileageRate) -> dict[str, Any]:
    return {
        "id": r.id,
        "vehicle_type": r.vehicle_type,
        "rate_per_km": r.rate_per_km,
        "currency": r.currency,
        "effective_from": r.effective_from,
        "effective_to": r.effective_to,
        "note": r.note,
    }


def list_rates(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(MileageRate)
        .where(MileageRate.tenant_id == ctx.tenant_id)
        .order_by(MileageRate.vehicle_type, MileageRate.effective_from.desc())
    )
    return [_rate_out(r) for r in rows]


def _overlaps(
    db: Session, tenant_id: uuid.UUID, vehicle: str, start: date, end: date | None, exclude: uuid.UUID | None
) -> bool:
    q = select(MileageRate.id).where(
        MileageRate.tenant_id == tenant_id,
        MileageRate.vehicle_type == vehicle,
        or_(MileageRate.effective_to.is_(None), MileageRate.effective_to >= start),
    )
    if end is not None:
        q = q.where(MileageRate.effective_from <= end)
    if exclude:
        q = q.where(MileageRate.id != exclude)
    return db.scalar(q.limit(1)) is not None


def create_rate(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    if data["vehicle_type"] not in VEHICLE_TYPES:
        raise ValidationFailedError("Unknown vehicle type", details=[{"field": "vehicle_type"}])
    if data.get("effective_to") and data["effective_to"] < data["effective_from"]:
        raise ValidationFailedError("The end date is before the start date", details=[{"field": "effective_to"}])
    if _overlaps(db, ctx.tenant_id, data["vehicle_type"], data["effective_from"], data.get("effective_to"), None):
        raise ConflictError("Another rate for this vehicle covers these dates; end it first", code="rate_overlap")
    r = MileageRate(
        tenant_id=ctx.tenant_id,
        created_by=ctx.user_id,
        **{
            k: data.get(k)
            for k in ("vehicle_type", "rate_per_km", "currency", "effective_from", "effective_to", "note")
        },
    )
    r.currency = r.currency.upper()
    db.add(r)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="mileage.rate_created",
        resource_type="mileage_rate",
        resource_id=r.id,
        metadata={"vehicle": r.vehicle_type, "rate": str(r.rate_per_km), "from": r.effective_from.isoformat()},
    )
    db.commit()
    return _rate_out(r)


def end_rate(db: Session, ctx: AuthContext, rate_id: uuid.UUID, effective_to: date) -> dict[str, Any]:
    """Rates are never edited (trips keep the rate they were computed with); a rate is ended and
    a new one created."""
    _manage(ctx)
    r = db.get(MileageRate, rate_id)
    if r is None or r.tenant_id != ctx.tenant_id:
        raise NotFoundError("Rate not found")
    if effective_to < r.effective_from:
        raise ValidationFailedError("The end date is before the start date", details=[{"field": "effective_to"}])
    r.effective_to = effective_to
    audit_service.record(
        db,
        ctx=ctx,
        action="mileage.rate_ended",
        resource_type="mileage_rate",
        resource_id=r.id,
        metadata={"to": effective_to.isoformat()},
    )
    db.commit()
    return _rate_out(r)


def rate_on(db: Session, tenant_id: uuid.UUID, vehicle: str, day: date) -> MileageRate | None:
    return db.scalar(
        select(MileageRate)
        .where(
            MileageRate.tenant_id == tenant_id,
            MileageRate.vehicle_type == vehicle,
            MileageRate.effective_from <= day,
            or_(MileageRate.effective_to.is_(None), MileageRate.effective_to >= day),
        )
        .order_by(MileageRate.effective_from.desc())
        .limit(1)
    )


# --- trips -------------------------------------------------------------------------------------


def billable_km(t: MileageTrip) -> Decimal:
    return t.distance_km * (2 if t.round_trip else 1)


def _trip_out(t: MileageTrip) -> dict[str, Any]:
    return {
        "id": t.id,
        "claim_id": t.claim_id,
        "expense_item_id": t.expense_item_id,
        "trip_date": t.trip_date,
        "purpose": t.purpose,
        "start_location": t.start_location,
        "end_location": t.end_location,
        "distance_km": t.distance_km,
        "round_trip": t.round_trip,
        "billable_km": billable_km(t),
        "vehicle_type": t.vehicle_type,
        "vehicle_registration": t.vehicle_registration,
        "rate_per_km": t.rate_per_km,
        "amount": t.amount,
        "currency": t.currency,
        "has_evidence": t.evidence_file_id is not None,
        "notes": t.notes,
    }


def add_trip(db: Session, ctx: AuthContext, claim_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    claim = expense_service._draft(db, ctx, claim_id)  # noqa: SLF001 - own draft claim only
    settings = db.get(MileageSettings, ctx.tenant_id)
    cat = db.get(ExpenseCategory, settings.category_id) if settings and settings.category_id else None
    if settings is None or cat is None or cat.status != "active":
        raise ConflictError("Mileage claims are not set up for your company yet", code="mileage_not_configured")
    if data["vehicle_type"] not in VEHICLE_TYPES:
        raise ValidationFailedError("Unknown vehicle type", details=[{"field": "vehicle_type"}])
    if data["trip_date"] > local_today(db, ctx.tenant_id):
        raise ValidationFailedError("Trips cannot be dated in the future", details=[{"field": "trip_date"}])
    distance = Decimal(data["distance_km"]).quantize(CENT)
    if distance <= 0 or distance > settings.max_km_per_trip:
        raise ValidationFailedError(
            f"Distance must be between 0 and {settings.max_km_per_trip} km", details=[{"field": "distance_km"}]
        )
    if data["start_location"].strip().lower() == data["end_location"].strip().lower():
        raise ValidationFailedError("Start and end are the same place", details=[{"field": "end_location"}])
    rate = rate_on(db, ctx.tenant_id, data["vehicle_type"], data["trip_date"])
    if rate is None:
        raise ConflictError("There is no mileage rate for this vehicle on that date", code="no_rate")
    if rate.currency != claim.currency:
        raise ConflictError(
            f"The mileage rate is in {rate.currency}; this claim is in {claim.currency}", code="currency_mismatch"
        )
    km = distance * (2 if data.get("round_trip") else 1)
    amount = (km * rate.rate_per_km).quantize(CENT, rounding=ROUND_HALF_UP)
    label = f"Mileage {data['start_location'].strip()} → {data['end_location'].strip()} ({km} km)"
    item = ExpenseItem(
        tenant_id=ctx.tenant_id,
        claim_id=claim.id,
        category_id=cat.id,
        expense_date=data["trip_date"],
        description=label[:300],
        merchant=None,
        amount=amount,
    )
    db.add(item)
    db.flush()
    t = MileageTrip(
        tenant_id=ctx.tenant_id,
        employee_id=claim.employee_id,
        claim_id=claim.id,
        expense_item_id=item.id,
        trip_date=data["trip_date"],
        purpose=data["purpose"].strip(),
        start_location=data["start_location"].strip(),
        end_location=data["end_location"].strip(),
        distance_km=distance,
        round_trip=bool(data.get("round_trip")),
        vehicle_type=data["vehicle_type"],
        vehicle_registration=(data.get("vehicle_registration") or "").strip().upper() or None,
        rate_id=rate.id,
        rate_per_km=rate.rate_per_km,
        amount=amount,
        currency=rate.currency,
        notes=data.get("notes"),
    )
    db.add(t)
    db.flush()
    expense_service._recompute_total(db, claim)  # noqa: SLF001
    audit_service.record(
        db,
        ctx=ctx,
        action="mileage.trip_added",
        resource_type="expense_claim",
        resource_id=claim.id,
        metadata={"trip_id": str(t.id), "km": str(km), "rate": str(rate.rate_per_km), "amount": str(amount)},
    )
    db.commit()
    return _trip_out(t)


def _own_trip(
    db: Session, ctx: AuthContext, claim_id: uuid.UUID, trip_id: uuid.UUID
) -> tuple[ExpenseClaim, MileageTrip]:
    claim = expense_service._draft(db, ctx, claim_id)  # noqa: SLF001
    t = db.scalar(select(MileageTrip).where(MileageTrip.id == trip_id, MileageTrip.claim_id == claim.id))
    if t is None:
        raise NotFoundError("Trip not found")
    return claim, t


def remove_trip(db: Session, ctx: AuthContext, claim_id: uuid.UUID, trip_id: uuid.UUID) -> None:
    claim, t = _own_trip(db, ctx, claim_id, trip_id)
    item = db.get(ExpenseItem, t.expense_item_id)
    db.delete(t)
    if item:
        db.delete(item)
    db.flush()
    expense_service._recompute_total(db, claim)  # noqa: SLF001
    db.commit()


def attach_evidence(
    db: Session, ctx: AuthContext, claim_id: uuid.UUID, trip_id: uuid.UUID, *, data: bytes, filename: str | None
) -> dict[str, Any]:
    """A map screenshot, toll or parking receipt, or odometer photo. It is also the expense's
    receipt, so approvers see it in the usual place."""
    claim, t = _own_trip(db, ctx, claim_id, trip_id)
    stored = expense_service.store_receipt(db, ctx, data, filename)
    t.evidence_file_id = stored.id
    item = db.get(ExpenseItem, t.expense_item_id)
    if item:
        item.receipt_file_id = stored.id
    audit_service.record(
        db,
        ctx=ctx,
        action="mileage.evidence_attached",
        resource_type="expense_claim",
        resource_id=claim.id,
        metadata={"trip_id": str(t.id)},
    )
    db.commit()
    return _trip_out(t)


def list_trips(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> list[dict[str, Any]]:
    claim = expense_service._claim(db, ctx, claim_id)  # noqa: SLF001 - claim visibility rules
    rows = db.scalars(select(MileageTrip).where(MileageTrip.claim_id == claim.id).order_by(MileageTrip.trip_date))
    return [_trip_out(t) for t in rows]


def claim_problems(db: Session, claim: ExpenseClaim) -> list[str]:
    settings = db.get(MileageSettings, claim.tenant_id)
    threshold = settings.evidence_required_above_km if settings else None
    if threshold is None:
        return []
    problems = []
    for t in db.scalars(select(MileageTrip).where(MileageTrip.claim_id == claim.id)):
        if billable_km(t) > threshold and t.evidence_file_id is None:
            problems.append(
                f"Trip {t.start_location} → {t.end_location} on {t.trip_date} needs evidence (over {threshold} km)"
            )
    return problems


def report(db: Session, ctx: AuthContext, *, start: date, end: date) -> list[dict[str, Any]]:
    """Kilometres and amounts per employee and month (``expenses:read:all``), counting trips on
    claims that are not drafts, cancelled or rejected."""
    if not ctx.has(Perm.EXPENSES_READ_ALL):
        raise PermissionDeniedError("You cannot view mileage reports")
    if end < start or (end - start).days > 366:
        raise ValidationFailedError("Choose a range of at most one year")
    month = func.to_char(MileageTrip.trip_date, "YYYY-MM")
    km = func.sum(case((MileageTrip.round_trip, MileageTrip.distance_km * 2), else_=MileageTrip.distance_km))
    rows = db.execute(
        select(
            Employee.employee_code,
            Employee.first_name,
            Employee.last_name,
            month.label("month"),
            MileageTrip.currency,
            func.count(MileageTrip.id),
            km,
            func.sum(MileageTrip.amount),
        )
        .join(Employee, Employee.id == MileageTrip.employee_id)
        .join(ExpenseClaim, ExpenseClaim.id == MileageTrip.claim_id)
        .where(
            and_(
                MileageTrip.tenant_id == ctx.tenant_id,
                MileageTrip.trip_date >= start,
                MileageTrip.trip_date <= end,
                ExpenseClaim.status.notin_(("draft", "cancelled", "rejected")),
            )
        )
        .group_by(Employee.employee_code, Employee.first_name, Employee.last_name, month, MileageTrip.currency)
        .order_by(month, Employee.employee_code)
    ).all()
    return [
        {
            "employee_code": code,
            "employee_name": f"{first} {last or ''}".strip(),
            "month": m,
            "currency": cur,
            "trips": n,
            "km": Decimal(k or 0).quantize(CENT),
            "amount": Decimal(a or 0).quantize(CENT),
        }
        for code, first, last, m, cur, n, k, a in rows
    ]
