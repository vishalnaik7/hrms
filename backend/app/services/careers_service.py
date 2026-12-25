"""Public career portal (Phase 19, module 6).

Public endpoints run on the company's own host (tenant-scoped RLS) and need no sign-in. They
expose **only** published requisitions (``status = published``, deadline not passed) and only
explicit public fields: no hiring manager, internal notes, pipeline, counts or other candidates.
The salary range is shown only when the requisition marks it public.

Applications go into the existing ATS: the candidate is matched by e-mail (an existing active
candidate is reused, never overwritten, so there are no duplicates), an application with source
``careers`` is created (one per candidate and job; a second one is refused) and the resume is
stored through the file service (type detection, size limit, malware scanning).

Spam protection, in layers: a signed form token (the form must be fetched first and is valid
for two hours, and submissions faster than the company's minimum fill time are refused), a
honeypot field, per-IP and per-e-mail rate limits, and file checks. The applicant receives a
reference and a status token (only its SHA-256 is stored) to check a coarse status later.
"""

import hashlib
import hmac
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import RECRUITMENT
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, RateLimitedError, ValidationFailedError
from app.core.permissions import Perm
from app.core.redis import incr_window
from app.integrations.email import EmailMessage
from app.models import (
    Application,
    Candidate,
    CandidateDocument,
    CareerSite,
    CareerSubmission,
    Department,
    JobRequisition,
    RecruitmentStage,
    Tenant,
)
from app.services import audit_service, file_service, job_board_service, recruitment_service
from app.services.schedule_service import local_today

TOKEN_MAX_AGE = 2 * 3600
MAX_RESUME_BYTES = 5 * 1024 * 1024
IP_LIMIT_HOUR = 10
EMAIL_LIMIT_HOUR = 3


def _now() -> datetime:
    return datetime.now(UTC)


def _key() -> bytes:
    return hashlib.sha256(f"careers-form:{get_settings().jwt_secret}".encode()).digest()


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# --- Admin settings -----------------------------------------------------------------------------


def _site_out(s: CareerSite | None) -> dict[str, Any]:
    return {
        "enabled": bool(s and s.enabled),
        "headline": s.headline if s else None,
        "intro": s.intro if s else None,
        "privacy_notice": s.privacy_notice if s else None,
        "min_fill_seconds": s.min_fill_seconds if s else 3,
        "updated_at": s.updated_at if s else None,
    }


def get_settings_admin(db: Session, ctx: AuthContext) -> dict[str, Any]:
    if not ctx.has_any(Perm.RECRUITMENT_MANAGE, Perm.RECRUITMENT_READ):
        raise PermissionDeniedError("You cannot view the career portal settings")
    s = db.get(CareerSite, ctx.tenant_id)
    since = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    recent = db.scalar(
        select(func.count())
        .select_from(CareerSubmission)
        .where(
            CareerSubmission.tenant_id == ctx.tenant_id,
            CareerSubmission.created_at >= since.replace(day=1),
        )
    )
    published = db.scalar(
        select(func.count())
        .select_from(JobRequisition)
        .where(JobRequisition.tenant_id == ctx.tenant_id, JobRequisition.status == "published")
    )
    return {**_site_out(s), "applications_this_month": recent or 0, "published_jobs": published or 0}


def save_settings_admin(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    if not ctx.has(Perm.RECRUITMENT_MANAGE):
        raise PermissionDeniedError("You cannot change the career portal settings")
    if data["enabled"] and not (data.get("privacy_notice") or "").strip():
        raise ValidationFailedError(
            "Add a privacy notice before enabling the career portal; applicants must see how their data is used",
            code="privacy_notice_required",
        )
    s = db.get(CareerSite, ctx.tenant_id)
    if s is None:
        s = CareerSite(tenant_id=ctx.tenant_id)
        db.add(s)
    was = bool(s.enabled)
    s.enabled = data["enabled"]
    s.headline, s.intro, s.privacy_notice = data.get("headline"), data.get("intro"), data.get("privacy_notice")
    s.min_fill_seconds = data.get("min_fill_seconds", 3)
    s.updated_by, s.updated_at = ctx.user_id, _now()
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="careers.settings_saved",
        resource_type="career_site",
        resource_id=ctx.tenant_id,
        metadata={"enabled": {"from": was, "to": s.enabled}},
    )
    db.commit()
    return get_settings_admin(db, ctx)


# --- Public -------------------------------------------------------------------------------------


def _site(db: Session, tenant_id: uuid.UUID, *, write: bool = False) -> CareerSite:
    s = db.get(CareerSite, tenant_id)
    decision = entitlements.check_entitlement(db, tenant_id, RECRUITMENT, write=write)
    # One answer for "disabled", "not on the plan" and "no such page": nothing to probe.
    if s is None or not s.enabled or not decision.allowed:
        raise NotFoundError("This company has no public careers page")
    return s


def public_site(db: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    s = _site(db, tenant_id)
    company = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id))
    return {
        "company": company,
        "headline": s.headline,
        "intro": s.intro,
        "privacy_notice": s.privacy_notice,
    }


def _public_conds(db: Session, tenant_id: uuid.UUID) -> list[Any]:
    today = local_today(db, tenant_id)
    return [
        JobRequisition.tenant_id == tenant_id,
        JobRequisition.status == "published",
        or_(JobRequisition.deadline.is_(None), JobRequisition.deadline >= today),
    ]


def _job_out(r: JobRequisition, dept: str | None, *, full: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id,
        "title": r.title,
        "department": dept,
        "location": r.location,
        "employment_type": r.employment_type,
        "workplace": r.workplace,
        "published_at": r.published_at,
        "deadline": r.deadline,
    }
    if r.salary_public and r.salary_min is not None:
        out["salary"] = {"min": r.salary_min, "max": r.salary_max, "currency": r.salary_currency}
    if full:
        out["description"] = r.description
        out["skills"] = list(r.skills or [])
        out["min_experience_years"] = r.min_experience_years
    return out


def public_jobs(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    q: str | None,
    department: str | None,
    location: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    _site(db, tenant_id)
    conds = _public_conds(db, tenant_id)
    if q:
        conds.append(JobRequisition.title.ilike(f"%{q.strip()}%"))
    if location:
        conds.append(JobRequisition.location.ilike(f"%{location.strip()}%"))
    base = select(JobRequisition, Department.name).outerjoin(Department, Department.id == JobRequisition.department_id)
    if department:
        conds.append(Department.name == department)
    total = db.scalar(select(func.count()).select_from(base.where(*conds).subquery())) or 0
    rows = db.execute(
        base.where(*conds)
        .order_by(JobRequisition.published_at.desc().nulls_last(), JobRequisition.title)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    departments = sorted(
        {
            d
            for d in db.scalars(
                select(Department.name)
                .join(JobRequisition, JobRequisition.department_id == Department.id)
                .where(*_public_conds(db, tenant_id))
                .distinct()
            )
            if d
        }
    )
    return {
        "items": [_job_out(r, d, full=False) for r, d in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "departments": departments,
    }


def _public_job(db: Session, tenant_id: uuid.UUID, job_id: uuid.UUID) -> tuple[JobRequisition, str | None]:
    row = db.execute(
        select(JobRequisition, Department.name)
        .outerjoin(Department, Department.id == JobRequisition.department_id)
        .where(JobRequisition.id == job_id, *_public_conds(db, tenant_id))
    ).first()
    if row is None:
        raise NotFoundError("This job is not open")
    return row[0], row[1]


def public_job(db: Session, tenant_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
    _site(db, tenant_id)
    r, dept = _public_job(db, tenant_id, job_id)
    return _job_out(r, dept, full=True)


def form_token(db: Session, tenant_id: uuid.UUID, job_id: uuid.UUID, now: float | None = None) -> dict[str, Any]:
    _site(db, tenant_id)
    _public_job(db, tenant_id, job_id)
    issued = int(now or time.time())
    mac = hmac.new(_key(), f"{tenant_id}:{job_id}:{issued}".encode(), hashlib.sha256).hexdigest()
    return {"token": f"{issued}.{mac}", "expires_in": TOKEN_MAX_AGE}


def _check_token(s: CareerSite, tenant_id: uuid.UUID, job_id: uuid.UUID, token: str, now: float | None = None) -> None:
    issued_s, _, mac = (token or "").partition(".")
    if not issued_s.isdigit():
        raise ValidationFailedError("Reload the page and try again", code="form_expired")
    issued = int(issued_s)
    expected = hmac.new(_key(), f"{tenant_id}:{job_id}:{issued}".encode(), hashlib.sha256).hexdigest()
    age = (now or time.time()) - issued
    if not hmac.compare_digest(expected, mac) or age > TOKEN_MAX_AGE or age < 0:
        raise ValidationFailedError("Reload the page and try again", code="form_expired")
    if age < s.min_fill_seconds:
        raise ValidationFailedError("The form was submitted too quickly; please try again", code="too_fast")


def _limit(key: str, limit: int, window: int) -> None:
    count, retry = incr_window(key, window)
    if count > limit:
        raise RateLimitedError("Too many applications; please try again later", retry_after=retry)


def apply(
    db: Session,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    data: dict[str, Any],
    resume: bytes,
    filename: str | None,
    *,
    ip: str | None,
) -> tuple[dict[str, Any], EmailMessage | None]:
    s = _site(db, tenant_id, write=True)
    if data.get("website"):
        # Honeypot: people never see this field.
        raise ValidationFailedError("The application could not be accepted", code="rejected")
    _check_token(s, tenant_id, job_id, data.get("form_token") or "")
    if not data.get("consent"):
        raise ValidationFailedError("Please accept the privacy notice to apply", code="consent_required")
    email = recruitment_service.normalize_email(data["email"])
    assert email is not None
    _limit(f"rl:careers:ip:{tenant_id}:{ip or 'unknown'}", IP_LIMIT_HOUR, 3600)
    _limit(f"rl:careers:email:{tenant_id}:{_sha(email)}", EMAIL_LIMIT_HOUR, 3600)
    r, _ = _public_job(db, tenant_id, job_id)

    candidate = db.scalar(
        select(Candidate)
        .where(Candidate.tenant_id == tenant_id, Candidate.normalized_email == email, Candidate.status == "active")
        .order_by(Candidate.created_at)
        .limit(1)
        .with_for_update()
    )
    reused = candidate is not None
    if candidate is None:
        candidate = Candidate(
            tenant_id=tenant_id,
            first_name=data["first_name"].strip(),
            last_name=data["last_name"].strip(),
            email=data["email"].strip(),
            normalized_email=email,
            phone=(data.get("phone") or "").strip() or None,
            phone_digits=recruitment_service.phone_digits(data.get("phone")),
            location=(data.get("location") or "").strip() or None,
            source="careers",
            consent_at=_now(),
            consent_source="career_portal",
        )
        db.add(candidate)
        db.flush()
    else:
        if candidate.consent_at is None:
            candidate.consent_at, candidate.consent_source = _now(), "career_portal"
        if not candidate.phone and data.get("phone"):
            candidate.phone = data["phone"].strip()
            candidate.phone_digits = recruitment_service.phone_digits(data["phone"])
    try:
        application = recruitment_service.create_application(
            db, None, candidate_id=candidate.id, requisition_id=r.id, source="careers", tenant_id=tenant_id
        )
    except ConflictError as exc:
        if exc.code == "duplicate_application":
            raise ConflictError("You have already applied for this job", code="already_applied") from None
        raise
    stored = file_service.store(
        db,
        tenant_id=tenant_id,
        purpose="candidate_document",
        data=resume,
        filename=filename,
        accept="document",
        max_bytes=MAX_RESUME_BYTES,
        uploaded_by=None,
    )
    db.add(
        CandidateDocument(
            tenant_id=tenant_id, candidate_id=candidate.id, file_id=stored.id, kind="resume", parse_status="pending"
        )
    )
    if data.get("cover_note"):
        from app.models import CandidateNote

        db.add(
            CandidateNote(
                tenant_id=tenant_id,
                candidate_id=candidate.id,
                author_id=None,
                body=f"Cover note (career portal): {data['cover_note'].strip()[:2000]}",
            )
        )
    reference = "CH-" + secrets.token_hex(5).upper()
    status_token = secrets.token_urlsafe(24)
    sub = CareerSubmission(
        tenant_id=tenant_id,
        reference=reference,
        status_token_hash=_sha(status_token),
        requisition_id=r.id,
        candidate_id=candidate.id,
        application_id=application.id,
        channel_id=job_board_service.channel_for_application(db, tenant_id, data.get("channel")),
    )
    db.add(sub)
    db.flush()
    audit_service.record(
        db,
        action="careers.application_received",
        resource_type="application",
        resource_id=application.id,
        tenant_id=tenant_id,
        metadata={
            "requisition_id": str(r.id),
            "existing_candidate": reused,
            "scan_status": stored.scan_status,
            "channel_id": str(sub.channel_id) if sub.channel_id else None,
        },
    )
    company = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id))
    db.commit()
    message = EmailMessage(
        to=data["email"].strip(),
        subject=f"Application received: {r.title} at {company}",
        text=(
            f"Thank you for applying for {r.title} at {company}.\n\n"
            f"Your reference: {reference}\nYour status code: {status_token}\n\n"
            "Keep the status code private; you can use it with the reference on the careers page to "
            "see where your application stands."
        ),
        kind="career_application_received",
    )
    return {
        "reference": reference,
        "status_token": status_token,
        "job_title": r.title,
        "message": "Your application has been received.",
    }, message


def public_status(db: Session, tenant_id: uuid.UUID, reference: str, token: str, ip: str | None) -> dict[str, Any]:
    _site(db, tenant_id)
    _limit(f"rl:careers:status:{tenant_id}:{ip or 'unknown'}", 30, 3600)
    row = db.execute(
        select(CareerSubmission, Application, JobRequisition.title, RecruitmentStage.kind, RecruitmentStage.position)
        .join(Application, Application.id == CareerSubmission.application_id)
        .join(JobRequisition, JobRequisition.id == CareerSubmission.requisition_id)
        .join(RecruitmentStage, RecruitmentStage.id == Application.stage_id)
        .where(CareerSubmission.tenant_id == tenant_id, CareerSubmission.reference == reference.strip().upper())
    ).first()
    if row is None or not hmac.compare_digest(row[0].status_token_hash, _sha(token or "")):
        raise NotFoundError("No application matches this reference and code")
    sub, app_, title, kind, position = row
    first = db.scalar(
        select(func.min(RecruitmentStage.position)).where(
            RecruitmentStage.tenant_id == tenant_id, RecruitmentStage.kind == "active"
        )
    )
    if app_.status == "hired":
        status = "offer_accepted"
    elif app_.status in ("rejected", "withdrawn"):
        status = "closed"
    elif position == first:
        status = "received"
    else:
        status = "in_review"
    return {"reference": sub.reference, "job_title": title, "submitted_at": sub.created_at, "status": status}
