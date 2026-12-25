"""Employee statutory profiles (Phase 2).

- PAN, UAN and ESI number are stored only encrypted (``app.core.secrets``); responses show them
  masked (last four characters). Revealing one needs ``payroll:statutory:manage``, takes a reason,
  and is audited (the value itself is never written to the audit log or application logs).
- Reading profiles needs ``payroll:statutory:read``; an employee sees their own profile, masked.
  Managers get nothing.
- Date of birth, gender, employment type and location stay on the employee record.
"""

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core import secrets as secret_store
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Employee, EmployeeStatutoryProfile, Location
from app.services import audit_service
from app.services.statutory_payroll import state_of
from app.statutory.rules import STATES

PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
UAN = re.compile(r"^[0-9]{12}$")
ESI = re.compile(r"^[0-9]{10,17}$")
IDENTIFIERS = {"pan": PAN, "uan": UAN, "esi_number": ESI}
FIELDS = (
    "pf_status",
    "eps",
    "pf_on_actual_wages",
    "vpf_percent",
    "pf_joined_on",
    "previous_pf_member",
    "previous_pf_exit_date",
    "esi_status",
    "esi_disability",
    "work_state",
    "pt_exempt",
    "pt_exempt_reason",
    "lwf_exempt",
    "tax_regime",
    "metro_city",
)


def mask(last4: str | None) -> str | None:
    return f"••••{last4}" if last4 else None


def _employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    return emp


def _can_read(ctx: AuthContext, employee_id: uuid.UUID) -> None:
    if not (ctx.has(Perm.STATUTORY_READ) or ctx.employee_id == employee_id):
        raise PermissionDeniedError("You cannot view statutory details")


def _out(emp: Employee, p: EmployeeStatutoryProfile | None, location_state: str | None) -> dict[str, Any]:
    base: dict[str, Any] = {
        "employee_id": emp.id,
        "employee_name": emp.full_name,
        "employee_code": emp.employee_code,
        "date_of_birth": emp.date_of_birth,
        "gender": emp.gender.value if emp.gender else None,
        "employment_type": emp.employment_type.value if emp.employment_type else None,
        "location_state": location_state,
        "exists": p is not None,
        "pan": mask(p.pan_last4) if p else None,
        "uan": mask(p.uan_last4) if p else None,
        "esi_number": mask(p.esi_last4) if p else None,
        "version": p.version if p else None,
        "updated_at": p.updated_at if p else None,
    }
    defaults = {
        "pf_status": "auto",
        "eps": "auto",
        "pf_on_actual_wages": False,
        "vpf_percent": Decimal("0"),
        "esi_status": "auto",
        "esi_disability": False,
        "pt_exempt": False,
        "lwf_exempt": False,
        "previous_pf_member": False,
        "metro_city": False,
    }
    for f in FIELDS:
        base[f] = getattr(p, f) if p else defaults.get(f)
    base["effective_state"] = (p.work_state if p and p.work_state else None) or location_state
    return base


def _location_state(db: Session, emp: Employee) -> str | None:
    if emp.location_id is None:
        return None
    return state_of(db.scalar(select(Location.region).where(Location.id == emp.location_id)))


def get_profile(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> dict[str, Any]:
    _can_read(ctx, employee_id)
    emp = _employee(db, ctx, employee_id)
    p = db.scalar(
        select(EmployeeStatutoryProfile).where(
            EmployeeStatutoryProfile.tenant_id == ctx.tenant_id, EmployeeStatutoryProfile.employee_id == emp.id
        )
    )
    return _out(emp, p, _location_state(db, emp))


def list_profiles(
    db: Session, ctx: AuthContext, *, q: str | None, missing: str | None, page: int, page_size: int
) -> dict[str, Any]:
    if not ctx.has(Perm.STATUTORY_READ):
        raise PermissionDeniedError("You cannot view statutory details")
    P = EmployeeStatutoryProfile
    stmt = (
        select(Employee, P)
        .outerjoin(P, (P.employee_id == Employee.id) & (P.tenant_id == ctx.tenant_id))
        .where(Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None))
    )
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(
            or_(func.lower(Employee.search_text).like(like), func.lower(Employee.employee_code).like(like))
        )
    if missing == "pan":
        stmt = stmt.where(P.pan_last4.is_(None))
    elif missing == "uan":
        stmt = stmt.where(P.uan_last4.is_(None))
    elif missing == "profile":
        stmt = stmt.where(P.id.is_(None))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(Employee.employee_code).offset((page - 1) * page_size).limit(page_size)).all()
    states = {
        lid: state_of(region)
        for lid, region in db.execute(select(Location.id, Location.region).where(Location.tenant_id == ctx.tenant_id))
    }
    items = [_out(e, p, states.get(e.location_id) if e.location_id else None) for e, p in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _clean_identifier(kind: str, value: str) -> str:
    v = re.sub(r"\s+", "", value).upper()
    if not IDENTIFIERS[kind].match(v):
        label = {"pan": "PAN (e.g. ABCDE1234F)", "uan": "UAN (12 digits)", "esi_number": "ESI number (10–17 digits)"}
        raise ValidationFailedError(
            f"Not a valid {label[kind]}", details=[{"field": kind, "message": "Invalid format"}]
        )
    return v


def save_profile(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, data: dict[str, Any], version: int | None
) -> dict[str, Any]:
    if not ctx.has(Perm.STATUTORY_MANAGE):
        raise PermissionDeniedError("You cannot change statutory details")
    emp = _employee(db, ctx, employee_id)
    p = db.scalar(
        select(EmployeeStatutoryProfile)
        .where(EmployeeStatutoryProfile.tenant_id == ctx.tenant_id, EmployeeStatutoryProfile.employee_id == emp.id)
        .with_for_update()
    )
    if p is not None and version is not None and version != p.version:
        raise ConflictError("This profile was changed by someone else. Reload.", code="stale_version")
    if p is None:
        p = EmployeeStatutoryProfile(tenant_id=ctx.tenant_id, employee_id=emp.id)
        db.add(p)
    if data.get("work_state") and data["work_state"] not in STATES:
        raise ValidationFailedError("Unknown state code", details=[{"field": "work_state", "message": "e.g. MH"}])
    if data.get("pt_exempt") and not (data.get("pt_exempt_reason") or "").strip():
        raise ValidationFailedError("Give the reason for the professional tax exemption")
    changed: list[str] = []
    for kind in IDENTIFIERS:
        if kind not in data:
            continue
        value = data[kind]
        enc_attr = "esi_number_encrypted" if kind == "esi_number" else f"{kind}_encrypted"
        last_attr = "esi_last4" if kind == "esi_number" else f"{kind}_last4"
        if value in (None, ""):
            if getattr(p, enc_attr) is not None:
                changed.append(kind)
            setattr(p, enc_attr, None)
            setattr(p, last_attr, None)
        else:
            clean = _clean_identifier(kind, value)
            setattr(p, enc_attr, secret_store.encrypt(clean))
            setattr(p, last_attr, clean[-4:])
            changed.append(kind)
    for f in FIELDS:
        if f in data:
            if getattr(p, f, None) != data[f]:
                changed.append(f)
            setattr(p, f, data[f])
    if not p.pt_exempt:
        p.pt_exempt_reason = None
    p.updated_by = ctx.user_id
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.profile_saved",
        resource_type="employee",
        resource_id=emp.id,
        # Field names only: identifier values never go to the audit log.
        metadata={"fields": sorted(set(changed))},
    )
    db.commit()
    return _out(emp, p, _location_state(db, emp))


def reveal(db: Session, ctx: AuthContext, employee_id: uuid.UUID, kind: str, reason: str) -> dict[str, str | None]:
    if not ctx.has(Perm.STATUTORY_MANAGE):
        raise PermissionDeniedError("You cannot reveal statutory identifiers")
    if kind not in IDENTIFIERS:
        raise ValidationFailedError("Unknown identifier")
    if len((reason or "").strip()) < 5:
        raise ValidationFailedError("Give a reason (at least 5 characters)")
    emp = _employee(db, ctx, employee_id)
    p = db.scalar(
        select(EmployeeStatutoryProfile).where(
            EmployeeStatutoryProfile.tenant_id == ctx.tenant_id, EmployeeStatutoryProfile.employee_id == emp.id
        )
    )
    enc = getattr(p, "esi_number_encrypted" if kind == "esi_number" else f"{kind}_encrypted", None) if p else None
    if not enc:
        raise NotFoundError("Not recorded")
    audit_service.record(
        db,
        ctx=ctx,
        action="statutory.identifier_revealed",
        resource_type="employee",
        resource_id=emp.id,
        metadata={"identifier": kind, "reason": reason.strip()[:300], "at": datetime.now(UTC).isoformat()},
    )
    db.commit()
    return {"identifier": kind, "value": secret_store.decrypt(enc)}


def decrypted_identifiers(db: Session, tenant_id: uuid.UUID, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """For filing-preparation exports only (callers check permissions and audit the export)."""
    out: dict[uuid.UUID, dict] = {}
    for p in db.scalars(
        select(EmployeeStatutoryProfile).where(
            EmployeeStatutoryProfile.tenant_id == tenant_id, EmployeeStatutoryProfile.employee_id.in_(employee_ids)
        )
    ):
        out[p.employee_id] = {
            "pan": secret_store.decrypt(p.pan_encrypted) if p.pan_encrypted else None,
            "uan": secret_store.decrypt(p.uan_encrypted) if p.uan_encrypted else None,
            "esi_number": secret_store.decrypt(p.esi_number_encrypted) if p.esi_number_encrypted else None,
        }
    return out
