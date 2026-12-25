"""Recruitment (Phase 10): requisitions, candidates, applications and the pipeline.

Access:
- ``recruitment:read`` sees all requisitions, candidates and applications (contact details included);
  ``recruitment:manage`` changes them; ``recruitment:approve`` approves requisitions (never one's
  own); ``recruitment:salary`` sees salary ranges; ``recruitment:notes`` sees private notes.
- A **hiring manager** (the requisition's ``hiring_manager_id``) sees that requisition and its
  applications, with candidate contact details hidden, and nothing else.
- Everyone else gets 404 (records are not revealed).

Rules: requisitions move through an explicit state machine with history; applications only to
approved/published/paused requisitions; stage moves keep an append-only history; "Hired" is set
only by an accepted offer (Increment 4), never by a manual move; rejection and withdrawal need a
reason. Nothing here creates an employee.
"""

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import String, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db.rows import as_dict
from app.models import (
    Application,
    ApplicationEvent,
    Candidate,
    CandidateDocument,
    CandidateNote,
    Department,
    Employee,
    JobRequisition,
    RecruitmentSettings,
    RecruitmentStage,
    RequisitionEvent,
    StoredFile,
)
from app.services import audit_service, file_service, workflow_service

DEFAULT_STAGES = [
    ("applied", "Applied", "active"),
    ("review", "Initial review", "active"),
    ("screening", "Screening", "active"),
    ("interview", "Interview", "active"),
    ("offer", "Offer", "active"),
    ("hired", "Hired", "hired"),
    ("rejected", "Rejected", "rejected"),
    ("withdrawn", "Withdrawn", "withdrawn"),
]

# action -> (allowed from, to, permission)
TRANSITIONS: dict[str, tuple[tuple[str, ...], str, Perm]] = {
    "submit": (("draft", "rejected"), "pending_approval", Perm.RECRUITMENT_MANAGE),
    "approve": (("pending_approval",), "approved", Perm.RECRUITMENT_APPROVE),
    "reject": (("pending_approval",), "rejected", Perm.RECRUITMENT_APPROVE),
    "publish": (("approved", "paused"), "published", Perm.RECRUITMENT_MANAGE),
    "pause": (("published",), "paused", Perm.RECRUITMENT_MANAGE),
    "close": (("approved", "published", "paused"), "closed", Perm.RECRUITMENT_MANAGE),
    "archive": (("draft", "rejected", "closed"), "archived", Perm.RECRUITMENT_MANAGE),
}
EDITABLE = ("draft", "rejected")
OPEN_FOR_APPLICATIONS = ("approved", "published", "paused")
MAX_DOC_BYTES = 10 * 1024 * 1024


def _now() -> datetime:
    return datetime.now(UTC)


def normalize_email(email: str | None) -> str | None:
    return email.strip().lower() if email and email.strip() else None


def phone_digits(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 7 else None


def _require(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You cannot do this in recruitment")


# --- Settings and stages ------------------------------------------------------------------------


def settings(db: Session, tenant_id: uuid.UUID) -> RecruitmentSettings:
    row = db.get(RecruitmentSettings, tenant_id)
    if row is None:
        row = RecruitmentSettings(tenant_id=tenant_id, match_on_email=True, match_on_phone=True, retention_days=None)
        db.add(row)
        db.flush()
    return row


def settings_out(db: Session, ctx: AuthContext) -> dict:
    _require(ctx, Perm.RECRUITMENT_READ)
    s = settings(db, ctx.tenant_id)
    db.commit()
    return {"match_on_email": s.match_on_email, "match_on_phone": s.match_on_phone, "retention_days": s.retention_days}


def save_settings(db: Session, ctx: AuthContext, data: dict) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    s = settings(db, ctx.tenant_id)
    for k, v in data.items():
        setattr(s, k, v)
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.settings_saved",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata=data,
    )
    db.commit()
    return settings_out(db, ctx)


def ensure_stages(db: Session, tenant_id: uuid.UUID) -> list[RecruitmentStage]:
    rows = list(
        db.scalars(
            select(RecruitmentStage).where(RecruitmentStage.tenant_id == tenant_id).order_by(RecruitmentStage.position)
        )
    )
    if rows:
        return rows
    for i, (key, label, kind) in enumerate(DEFAULT_STAGES):
        db.add(RecruitmentStage(tenant_id=tenant_id, key=key, label=label, kind=kind, position=i))
    db.flush()
    return ensure_stages(db, tenant_id)


def _stage_out(s: RecruitmentStage) -> dict:
    return {"id": s.id, "key": s.key, "label": s.label, "kind": s.kind, "position": s.position, "active": s.active}


def list_stages(db: Session, ctx: AuthContext) -> list[dict]:
    rows = ensure_stages(db, ctx.tenant_id)
    db.commit()
    return [_stage_out(s) for s in rows]


def save_stages(db: Session, ctx: AuthContext, items: list[dict]) -> list[dict]:
    """Rename, reorder, add or deactivate stages. Existing stages are never deleted (history keeps
    pointing at them); exactly one active stage of each terminal kind must remain."""
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    current = {s.key: s for s in ensure_stages(db, ctx.tenant_id)}
    seen: set[str] = set()
    for i, item in enumerate(items):
        key = item["key"]
        if key in seen:
            raise ValidationFailedError(f"Stage {key} appears twice")
        seen.add(key)
        s = current.get(key)
        if s is None:
            if item["kind"] != "active":
                raise ValidationFailedError("New stages must be ordinary (active) stages")
            s = RecruitmentStage(tenant_id=ctx.tenant_id, key=key, kind="active")
            db.add(s)
        elif s.kind != item["kind"]:
            raise ValidationFailedError(f"The type of stage {s.label} cannot change")
        s.label, s.position, s.active = item["label"], i, item.get("active", True)
    for key, s in current.items():
        if key not in seen:
            s.active = False
    db.flush()
    active = [s for s in ensure_stages(db, ctx.tenant_id) if s.active]
    for kind in ("hired", "rejected", "withdrawn"):
        if sum(1 for s in active if s.kind == kind) != 1:
            raise ValidationFailedError(f"Keep exactly one active '{kind}' stage")
    if not any(s.kind == "active" for s in active):
        raise ValidationFailedError("Keep at least one ordinary stage")
    audit_service.record(
        db, ctx=ctx, action="recruitment.stages_saved", resource_type="tenant", resource_id=ctx.tenant_id
    )
    db.commit()
    return list_stages(db, ctx)


def _stage(db: Session, tenant_id: uuid.UUID, kind: str) -> RecruitmentStage:
    for s in ensure_stages(db, tenant_id):
        if s.kind == kind and s.active:
            return s
    raise ConflictError(f"No active '{kind}' stage is configured")


def first_stage(db: Session, tenant_id: uuid.UUID) -> RecruitmentStage:
    return next(s for s in ensure_stages(db, tenant_id) if s.active and s.kind == "active")


# --- Requisitions ---------------------------------------------------------------------------------


def _is_hiring_manager(ctx: AuthContext, r: JobRequisition) -> bool:
    return ctx.employee_id is not None and r.hiring_manager_id == ctx.employee_id


def _visible_requisition(db: Session, ctx: AuthContext, rid: uuid.UUID, *, lock: bool = False) -> JobRequisition:
    stmt = select(JobRequisition).where(JobRequisition.id == rid, JobRequisition.tenant_id == ctx.tenant_id)
    r = db.scalar(stmt.with_for_update() if lock else stmt)
    if r is None or not (ctx.has(Perm.RECRUITMENT_READ) or _is_hiring_manager(ctx, r)):
        raise NotFoundError("Requisition not found")
    return r


def _req_out(db: Session, ctx: AuthContext, r: JobRequisition, counts: dict | None = None) -> dict:
    salary = ctx.has(Perm.RECRUITMENT_SALARY)
    dept = db.get(Department, r.department_id) if r.department_id else None
    hm = db.get(Employee, r.hiring_manager_id) if r.hiring_manager_id else None
    return {
        "id": r.id,
        "code": r.code,
        "title": r.title,
        "description": r.description,
        "department": {"id": dept.id, "name": dept.name} if dept else None,
        "hiring_manager": {"id": hm.id, "name": hm.full_name} if hm else None,
        "employment_type": r.employment_type,
        "workplace": r.workplace,
        "location": r.location,
        "skills": r.skills or [],
        "min_experience_years": r.min_experience_years,
        "vacancies": r.vacancies,
        "salary_min": r.salary_min if salary else None,
        "salary_max": r.salary_max if salary else None,
        "salary_currency": r.salary_currency if salary else None,
        "salary_visible": salary,
        "salary_public": r.salary_public,
        "priority": r.priority,
        "deadline": r.deadline,
        "status": r.status,
        "approved_at": r.approved_at,
        "published_at": r.published_at,
        "created_at": r.created_at,
        "applications": (counts or {}).get(r.id, 0),
    }


def _next_code(db: Session, tenant_id: uuid.UUID) -> str:
    n = db.scalar(select(func.count()).where(JobRequisition.tenant_id == tenant_id)) or 0
    return f"REQ-{n + 1:05d}"


def _check_refs(db: Session, ctx: AuthContext, data: dict) -> None:
    if (
        data.get("department_id")
        and db.scalar(
            select(Department.id).where(Department.id == data["department_id"], Department.tenant_id == ctx.tenant_id)
        )
        is None
    ):
        raise ValidationFailedError("Unknown department", details=[{"field": "department_id", "message": "Unknown"}])
    if (
        data.get("hiring_manager_id")
        and db.scalar(
            select(Employee.id).where(Employee.id == data["hiring_manager_id"], Employee.tenant_id == ctx.tenant_id)
        )
        is None
    ):
        raise ValidationFailedError("Unknown employee", details=[{"field": "hiring_manager_id", "message": "Unknown"}])
    if not ctx.has(Perm.RECRUITMENT_SALARY):
        for k in ("salary_min", "salary_max", "salary_currency", "salary_public"):
            if data.get(k) not in (None, False):
                raise PermissionDeniedError("You cannot set salary ranges")


def create_requisition(db: Session, ctx: AuthContext, data: dict) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    _check_refs(db, ctx, data)
    r = JobRequisition(tenant_id=ctx.tenant_id, created_by=ctx.user_id, status="draft", **data)
    for attempt in range(3):
        r.code = _next_code(db, ctx.tenant_id)
        try:
            with db.begin_nested():
                db.add(r)
                db.flush()
            break
        except IntegrityError:
            if attempt == 2:
                raise
    db.add(
        RequisitionEvent(
            tenant_id=ctx.tenant_id, requisition_id=r.id, from_status=None, to_status="draft", actor_id=ctx.user_id
        )
    )
    audit_service.record(
        db, ctx=ctx, action="recruitment.requisition_created", resource_type="job_requisition", resource_id=r.id
    )
    db.commit()
    return _req_out(db, ctx, r)


def update_requisition(db: Session, ctx: AuthContext, rid: uuid.UUID, data: dict) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    r = _visible_requisition(db, ctx, rid, lock=True)
    if r.status not in EDITABLE:
        raise ConflictError("Only draft or rejected requisitions can be edited", code="not_editable")
    _check_refs(db, ctx, data)
    for k, v in data.items():
        setattr(r, k, v)
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.requisition_updated",
        resource_type="job_requisition",
        resource_id=r.id,
        metadata={"fields": sorted(data)},
    )
    db.commit()
    return _req_out(db, ctx, r)


def transition(db: Session, ctx: AuthContext, rid: uuid.UUID, action: str, comment: str | None) -> dict:
    if action not in TRANSITIONS:
        raise NotFoundError("Unknown action")
    sources, target, perm = TRANSITIONS[action]
    _require(ctx, perm)
    r = _visible_requisition(db, ctx, rid, lock=True)
    if r.status not in sources:
        raise ConflictError(
            f"A {r.status.replace('_', ' ')} requisition cannot be {target.replace('_', ' ')}",
            code="invalid_transition",
        )
    if action in ("approve", "reject") and r.created_by == ctx.user_id:
        raise PermissionDeniedError("You cannot approve a requisition you created", code="self_approval")
    if action == "reject" and not (comment and comment.strip()):
        raise ValidationFailedError("Give a reason for the rejection")
    previous = r.status
    r.status = target
    if action == "approve":
        r.approved_by, r.approved_at = ctx.user_id, _now()
    if action == "publish" and r.published_at is None:
        r.published_at = _now()
    db.add(
        RequisitionEvent(
            tenant_id=ctx.tenant_id,
            requisition_id=r.id,
            from_status=previous,
            to_status=target,
            actor_id=ctx.user_id,
            comment=(comment or None),
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"recruitment.requisition_{action}",
        resource_type="job_requisition",
        resource_id=r.id,
        metadata={"from": previous, "to": target},
    )
    db.commit()
    return _req_out(db, ctx, r)


def list_requisitions(
    db: Session, ctx: AuthContext, *, status: str | None, q: str | None, page: int, page_size: int
) -> dict:
    stmt = select(JobRequisition).where(JobRequisition.tenant_id == ctx.tenant_id)
    if not ctx.has(Perm.RECRUITMENT_READ):
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        stmt = stmt.where(JobRequisition.hiring_manager_id == ctx.employee_id)
    stmt = stmt.where(JobRequisition.status == status if status else JobRequisition.status != "archived")
    if q:
        like = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(or_(JobRequisition.title.ilike(like), JobRequisition.code.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(JobRequisition.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    counts = (
        as_dict(
            db.execute(
                select(Application.requisition_id, func.count())
                .where(Application.requisition_id.in_([r.id for r in rows]))
                .group_by(Application.requisition_id)
            ).all()
        )
        if rows
        else {}
    )
    return {"items": [_req_out(db, ctx, r, counts) for r in rows], "total": total, "page": page, "page_size": page_size}


def get_requisition(db: Session, ctx: AuthContext, rid: uuid.UUID) -> dict:
    return _req_out(db, ctx, _visible_requisition(db, ctx, rid))


def requisition_history(db: Session, ctx: AuthContext, rid: uuid.UUID) -> list[dict]:
    _visible_requisition(db, ctx, rid)
    rows = db.scalars(
        select(RequisitionEvent).where(RequisitionEvent.requisition_id == rid).order_by(RequisitionEvent.created_at)
    ).all()
    return [
        {
            "from_status": e.from_status,
            "to_status": e.to_status,
            "actor_id": e.actor_id,
            "comment": e.comment,
            "at": e.created_at,
        }
        for e in rows
    ]


# --- Candidates -----------------------------------------------------------------------------------


def _candidate(db: Session, ctx: AuthContext, cid: uuid.UUID, *, lock: bool = False) -> Candidate:
    stmt = select(Candidate).where(Candidate.id == cid, Candidate.tenant_id == ctx.tenant_id)
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        raise NotFoundError("Candidate not found")
    return c


def _hiring_manager_candidate_ids(db: Session, ctx: AuthContext) -> set[uuid.UUID]:
    if ctx.employee_id is None:
        return set()
    return set(
        db.scalars(
            select(Application.candidate_id)
            .join(JobRequisition, JobRequisition.id == Application.requisition_id)
            .where(Application.tenant_id == ctx.tenant_id, JobRequisition.hiring_manager_id == ctx.employee_id)
        )
    )


def _visible_candidate(db: Session, ctx: AuthContext, cid: uuid.UUID) -> tuple[Candidate, bool]:
    """Returns (candidate, full_access). Hiring managers get a limited view of their candidates."""
    c = _candidate(db, ctx, cid)
    if ctx.has(Perm.RECRUITMENT_READ):
        return c, True
    if cid in _hiring_manager_candidate_ids(db, ctx):
        return c, False
    raise NotFoundError("Candidate not found")


def _cand_out(c: Candidate, full: bool) -> dict:
    return {
        "id": c.id,
        "first_name": c.first_name,
        "last_name": c.last_name,
        "full_name": f"{c.first_name} {c.last_name}".strip(),
        "email": c.email if full else None,
        "phone": c.phone if full else None,
        "location": c.location,
        "source": c.source,
        "skills": c.skills or [],
        "experience_years": c.experience_years,
        "education": c.education or [],
        "work_history": c.work_history or [],
        "certifications": c.certifications or [],
        "consent_at": c.consent_at,
        "consent_source": c.consent_source,
        "status": c.status,
        "merged_into_id": c.merged_into_id,
        "contact_visible": full,
        "created_at": c.created_at,
    }


def find_duplicates(
    db: Session, tenant_id: uuid.UUID, email: str | None, phone: str | None, *, exclude: uuid.UUID | None = None
) -> list[Candidate]:
    s = settings(db, tenant_id)
    conds = []
    if s.match_on_email and normalize_email(email):
        conds.append(Candidate.normalized_email == normalize_email(email))
    if s.match_on_phone and phone_digits(phone):
        conds.append(Candidate.phone_digits == phone_digits(phone))
    if not conds:
        return []
    stmt = select(Candidate).where(Candidate.tenant_id == tenant_id, Candidate.status == "active", or_(*conds))
    if exclude:
        stmt = stmt.where(Candidate.id != exclude)
    return list(db.scalars(stmt.limit(10)))


def create_candidate(db: Session, ctx: AuthContext, data: dict, *, force: bool = False) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    dupes = find_duplicates(db, ctx.tenant_id, data.get("email"), data.get("phone"))
    if dupes and not force:
        raise ConflictError(
            "A candidate with the same e-mail or phone exists",
            code="possible_duplicate",
            details=[{"candidate_id": str(d.id), "name": f"{d.first_name} {d.last_name}".strip()} for d in dupes],
        )
    c = Candidate(
        tenant_id=ctx.tenant_id,
        created_by=ctx.user_id,
        normalized_email=normalize_email(data.get("email")),
        phone_digits=phone_digits(data.get("phone")),
        **data,
    )
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.candidate_created",
        resource_type="candidate",
        resource_id=c.id,
        metadata={"forced_despite_duplicates": bool(dupes)},
    )
    db.commit()
    return _cand_out(c, True)


def update_candidate(db: Session, ctx: AuthContext, cid: uuid.UUID, data: dict) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    c = _candidate(db, ctx, cid, lock=True)
    if c.status != "active":
        raise ConflictError("This candidate record is closed", code="not_active")
    for k, v in data.items():
        setattr(c, k, v)
    if "email" in data:
        c.normalized_email = normalize_email(c.email)
    if "phone" in data:
        c.phone_digits = phone_digits(c.phone)
    c.last_activity_at = _now()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.candidate_updated",
        resource_type="candidate",
        resource_id=c.id,
        metadata={"fields": sorted(data)},
    )
    db.commit()
    return _cand_out(c, True)


def list_candidates(
    db: Session, ctx: AuthContext, *, q: str | None, skill: str | None, page: int, page_size: int
) -> dict:
    _require(ctx, Perm.RECRUITMENT_READ)
    stmt = select(Candidate).where(Candidate.tenant_id == ctx.tenant_id, Candidate.status == "active")
    if q:
        like = f"%{q.strip().lower().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(
            or_(
                func.lower(Candidate.first_name + " " + Candidate.last_name).like(like),
                Candidate.normalized_email.like(like),
            )
        )
    if skill:
        stmt = stmt.where(func.lower(func.cast(Candidate.skills, String)).contains(skill.lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Candidate.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [_cand_out(c, True) for c in rows], "total": total, "page": page, "page_size": page_size}


def get_candidate(db: Session, ctx: AuthContext, cid: uuid.UUID) -> dict:
    c, full = _visible_candidate(db, ctx, cid)
    out = _cand_out(c, full)
    out["documents"] = [
        {
            "id": d.id,
            "kind": d.kind,
            "file_name": f.original_name,
            "scan_status": f.scan_status,
            "parse_status": d.parse_status,
            "created_at": d.created_at,
        }
        for d, f in db.execute(
            select(CandidateDocument, StoredFile)
            .join(StoredFile, StoredFile.id == CandidateDocument.file_id)
            .where(CandidateDocument.candidate_id == c.id)
            .order_by(CandidateDocument.created_at.desc())
        ).all()
    ]
    return out


def merge_candidates(db: Session, ctx: AuthContext, source_id: uuid.UUID, target_id: uuid.UUID) -> dict:
    """Move applications, documents and notes of ``source`` to ``target``; the source is kept as a
    ``merged`` tombstone pointing at the target. Refused when both applied to the same requisition."""
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    if source_id == target_id:
        raise ValidationFailedError("Choose two different candidates")
    src = _candidate(db, ctx, source_id, lock=True)
    dst = _candidate(db, ctx, target_id, lock=True)
    if src.status != "active" or dst.status != "active":
        raise ConflictError("Only active candidates can be merged", code="not_active")
    clash = db.scalar(
        select(func.count()).where(
            Application.candidate_id == src.id,
            Application.requisition_id.in_(
                select(Application.requisition_id).where(Application.candidate_id == dst.id)
            ),
        )
    )
    if clash:
        raise ConflictError(
            "Both candidates applied to the same requisition; close one application first", code="merge_conflict"
        )
    moved = db.execute(
        update(Application).where(Application.candidate_id == src.id).values(candidate_id=dst.id)
    ).rowcount  # type: ignore[attr-defined]
    db.execute(update(CandidateDocument).where(CandidateDocument.candidate_id == src.id).values(candidate_id=dst.id))
    db.execute(update(CandidateNote).where(CandidateNote.candidate_id == src.id).values(candidate_id=dst.id))
    dst.skills = sorted(set(dst.skills or []) | set(src.skills or []))
    for field in ("email", "phone", "location"):
        if not getattr(dst, field) and getattr(src, field):
            setattr(dst, field, getattr(src, field))
    dst.normalized_email, dst.phone_digits = normalize_email(dst.email), phone_digits(dst.phone)
    src.status, src.merged_into_id = "merged", dst.id
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.candidates_merged",
        resource_type="candidate",
        resource_id=dst.id,
        metadata={"merged": str(src.id), "applications_moved": moved},
    )
    db.commit()
    return _cand_out(dst, True)


def anonymize_candidate(
    db: Session, ctx: AuthContext | None, cid: uuid.UUID, *, tenant_id: uuid.UUID | None = None, reason: str = "request"
) -> None:
    """Erase personal data (retention or request): names, contact, history, documents and notes.
    Applications and stage history stay for aggregate reporting without identity."""
    if ctx is not None:
        _require(ctx, Perm.RECRUITMENT_MANAGE)
        c = _candidate(db, ctx, cid, lock=True)
    else:
        c = db.get_one(Candidate, cid)
        assert c.tenant_id == tenant_id
    for d in db.scalars(select(CandidateDocument).where(CandidateDocument.candidate_id == c.id)).all():
        file_id = d.file_id
        db.delete(d)
        db.flush()
        file_service.erase(db, file_id)
    db.execute(delete(CandidateNote).where(CandidateNote.candidate_id == c.id))
    c.first_name, c.last_name = "Anonymized", "candidate"
    c.email = c.normalized_email = c.phone = c.phone_digits = c.location = None
    c.skills, c.education, c.work_history, c.certifications = [], [], [], []
    c.experience_years = None
    c.status = "anonymized"
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.candidate_anonymized",
        resource_type="candidate",
        resource_id=c.id,
        tenant_id=c.tenant_id,
        metadata={"reason": reason},
    )
    db.commit()


def apply_retention(db: Session, *, now: datetime | None = None) -> int:
    """Worker (system scope): anonymize candidates with no activity for the company's retention
    period. Companies without a retention period are skipped (nothing is deleted by default)."""
    from datetime import timedelta

    now = now or _now()
    done = 0
    for s in db.scalars(select(RecruitmentSettings).where(RecruitmentSettings.retention_days.is_not(None))).all():
        cutoff = now - timedelta(days=s.retention_days or 0)
        open_apps = select(Application.candidate_id).where(Application.status == "active")
        stale = db.scalars(
            select(Candidate.id)
            .where(
                Candidate.tenant_id == s.tenant_id,
                Candidate.status == "active",
                Candidate.last_activity_at < cutoff,
                Candidate.id.not_in(open_apps),
            )
            .limit(200)
        ).all()
        for cid in stale:
            anonymize_candidate(db, None, cid, tenant_id=s.tenant_id, reason="retention")
            done += 1
    return done


def add_document(db: Session, ctx: AuthContext, cid: uuid.UUID, data: bytes, filename: str | None, kind: str) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    c = _candidate(db, ctx, cid, lock=True)
    if c.status != "active":
        raise ConflictError("This candidate record is closed", code="not_active")
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="candidate_document",
        data=data,
        filename=filename,
        accept="document",
        max_bytes=MAX_DOC_BYTES,
        uploaded_by=ctx.user_id,
    )
    d = CandidateDocument(
        tenant_id=ctx.tenant_id,
        candidate_id=c.id,
        file_id=f.id,
        kind=kind,
        parse_status="pending" if kind == "resume" else "not_parsed",
    )
    db.add(d)
    c.last_activity_at = _now()
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.document_uploaded",
        resource_type="candidate",
        resource_id=c.id,
        metadata={"kind": kind, "scan_status": f.scan_status},
    )
    db.commit()
    return {
        "id": d.id,
        "kind": d.kind,
        "file_name": f.original_name,
        "scan_status": f.scan_status,
        "parse_status": d.parse_status,
        "created_at": d.created_at,
    }


def read_document(db: Session, ctx: AuthContext, cid: uuid.UUID, doc_id: uuid.UUID) -> tuple[bytes, StoredFile]:
    c, _full = _visible_candidate(db, ctx, cid)
    d = db.scalar(
        select(CandidateDocument).where(CandidateDocument.id == doc_id, CandidateDocument.candidate_id == c.id)
    )
    if d is None:
        raise NotFoundError("Document not found")
    res = file_service.read(db, ctx.tenant_id, d.file_id)  # refuses files that have not passed the scan
    if res is None:
        raise NotFoundError("Document not found")
    audit_service.record(
        db, ctx=ctx, action="recruitment.document_downloaded", resource_type="candidate", resource_id=c.id
    )
    db.commit()
    return res


def list_notes(db: Session, ctx: AuthContext, cid: uuid.UUID) -> list[dict]:
    _require(ctx, Perm.RECRUITMENT_NOTES)
    _candidate(db, ctx, cid)
    rows = db.scalars(
        select(CandidateNote).where(CandidateNote.candidate_id == cid).order_by(CandidateNote.created_at)
    ).all()
    return [{"id": n.id, "author_id": n.author_id, "body": n.body, "created_at": n.created_at} for n in rows]


def add_note(db: Session, ctx: AuthContext, cid: uuid.UUID, body: str) -> list[dict]:
    _require(ctx, Perm.RECRUITMENT_NOTES)
    c = _candidate(db, ctx, cid)
    db.add(CandidateNote(tenant_id=ctx.tenant_id, candidate_id=c.id, author_id=ctx.user_id, body=body))
    db.commit()
    return list_notes(db, ctx, cid)


# --- Applications ---------------------------------------------------------------------------------


def _app(db: Session, ctx: AuthContext, aid: uuid.UUID, *, lock: bool = False) -> Application:
    stmt = select(Application).where(Application.id == aid, Application.tenant_id == ctx.tenant_id)
    a = db.scalar(stmt.with_for_update() if lock else stmt)
    if a is None:
        raise NotFoundError("Application not found")
    if not ctx.has(Perm.RECRUITMENT_READ):
        r = db.get(JobRequisition, a.requisition_id)
        if r is None or not _is_hiring_manager(ctx, r):
            raise NotFoundError("Application not found")
    return a


def _app_out(
    db: Session, ctx: AuthContext, a: Application, cand: Candidate | None = None, stage: RecruitmentStage | None = None
) -> dict:
    cand = cand or db.get(Candidate, a.candidate_id)
    stage = stage or db.get(RecruitmentStage, a.stage_id)
    assert cand is not None and stage is not None
    return {
        "id": a.id,
        "requisition_id": a.requisition_id,
        "candidate": {
            "id": cand.id,
            "full_name": f"{cand.first_name} {cand.last_name}".strip(),
            "skills": cand.skills or [],
        },
        "stage": _stage_out(stage),
        "status": a.status,
        "assigned_to": a.assigned_to,
        "source": a.source,
        "rejection_reason": a.rejection_reason,
        "version": a.version,
        "created_at": a.created_at,
        "updated_at": a.updated_at,
    }


def create_application(
    db: Session,
    ctx: AuthContext | None,
    *,
    candidate_id: uuid.UUID,
    requisition_id: uuid.UUID,
    source: str = "manual",
    tenant_id: uuid.UUID | None = None,
) -> Application:
    tid = ctx.tenant_id if ctx else tenant_id
    assert tid is not None
    if ctx is not None:
        _require(ctx, Perm.RECRUITMENT_MANAGE)
    r = db.scalar(
        select(JobRequisition)
        .where(JobRequisition.id == requisition_id, JobRequisition.tenant_id == tid)
        .with_for_update()
    )
    if r is None:
        raise NotFoundError("Requisition not found")
    if r.status not in OPEN_FOR_APPLICATIONS:
        raise ConflictError("This requisition is not open for applications", code="requisition_not_open")
    c = db.scalar(select(Candidate).where(Candidate.id == candidate_id, Candidate.tenant_id == tid))
    if c is None or c.status != "active":
        raise NotFoundError("Candidate not found")
    stage = first_stage(db, tid)
    a = Application(
        tenant_id=tid,
        requisition_id=r.id,
        candidate_id=c.id,
        stage_id=stage.id,
        status="active",
        source=source,
        assigned_to=ctx.user_id if ctx else None,
    )
    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError:
        raise ConflictError(
            "This candidate already applied to this requisition", code="duplicate_application"
        ) from None
    db.add(
        ApplicationEvent(
            tenant_id=tid,
            application_id=a.id,
            from_stage_id=None,
            to_stage_id=stage.id,
            status="active",
            actor_id=ctx.user_id if ctx else None,
            comment=f"Application created ({source})",
        )
    )
    c.last_activity_at = _now()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.application_created",
        resource_type="application",
        resource_id=a.id,
        tenant_id=tid,
    )
    return a


def add_application(db: Session, ctx: AuthContext, candidate_id: uuid.UUID, requisition_id: uuid.UUID) -> dict:
    a = create_application(db, ctx, candidate_id=candidate_id, requisition_id=requisition_id)
    db.commit()
    return _app_out(db, ctx, a)


def list_applications(
    db: Session,
    ctx: AuthContext,
    *,
    requisition_id: uuid.UUID | None,
    stage_id: uuid.UUID | None,
    status: str | None,
    q: str | None,
    page: int,
    page_size: int,
) -> dict:
    stmt = (
        select(Application, Candidate, RecruitmentStage)
        .join(Candidate, Candidate.id == Application.candidate_id)
        .join(RecruitmentStage, RecruitmentStage.id == Application.stage_id)
        .where(Application.tenant_id == ctx.tenant_id)
    )
    if not ctx.has(Perm.RECRUITMENT_READ):
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        stmt = stmt.join(JobRequisition, JobRequisition.id == Application.requisition_id).where(
            JobRequisition.hiring_manager_id == ctx.employee_id
        )
    if requisition_id:
        stmt = stmt.where(Application.requisition_id == requisition_id)
    if stage_id:
        stmt = stmt.where(Application.stage_id == stage_id)
    if status:
        stmt = stmt.where(Application.status == status)
    if q:
        like = f"%{q.strip().lower().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(func.lower(Candidate.first_name + " " + Candidate.last_name).like(like))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(Application.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [_app_out(db, ctx, a, c, s) for a, c, s in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def pipeline(db: Session, ctx: AuthContext, requisition_id: uuid.UUID) -> list[dict]:
    """Counts per stage for the kanban columns (cards are paged per column)."""
    _visible_requisition(db, ctx, requisition_id)
    counts = as_dict(
        db.execute(
            select(Application.stage_id, func.count())
            .where(Application.requisition_id == requisition_id)
            .group_by(Application.stage_id)
        ).all()
    )
    return [
        {**_stage_out(s), "count": counts.get(s.id, 0)}
        for s in ensure_stages(db, ctx.tenant_id)
        if s.active or counts.get(s.id)
    ]


def move(
    db: Session, ctx: AuthContext, aid: uuid.UUID, stage_id: uuid.UUID, *, comment: str | None, version: int | None
) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    a = _app(db, ctx, aid, lock=True)
    if version is not None and version != a.version:
        raise ConflictError("Someone else changed this application; reload it", code="stale_version")
    if a.status != "active":
        raise ConflictError(f"A {a.status} application cannot move", code="invalid_transition")
    stage = db.scalar(
        select(RecruitmentStage).where(RecruitmentStage.id == stage_id, RecruitmentStage.tenant_id == ctx.tenant_id)
    )
    if stage is None or not stage.active:
        raise ValidationFailedError("Unknown stage")
    if stage.kind == "hired":
        raise ConflictError("Hired is set when an offer is accepted", code="hire_via_offer")
    if stage.kind in ("rejected", "withdrawn"):
        raise ConflictError("Use reject or withdraw (a reason is required)", code="use_close_action")
    if stage.id == a.stage_id:
        raise ConflictError("The application is already in this stage", code="same_stage")
    _record_move(db, ctx, a, stage, "active", None, comment)
    db.commit()
    return _app_out(db, ctx, a)


def _record_move(
    db: Session,
    ctx: AuthContext | None,
    a: Application,
    stage: RecruitmentStage,
    status: str,
    reason: str | None,
    comment: str | None,
) -> None:
    db.add(
        ApplicationEvent(
            tenant_id=a.tenant_id,
            application_id=a.id,
            from_stage_id=a.stage_id,
            to_stage_id=stage.id,
            status=status,
            actor_id=ctx.user_id if ctx else None,
            reason=reason,
            comment=comment,
        )
    )
    a.stage_id, a.status = stage.id, status
    a.version += 1
    if reason:
        a.rejection_reason = reason
    c = db.get(Candidate, a.candidate_id)
    if c is not None:
        c.last_activity_at = _now()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.application_moved",
        resource_type="application",
        resource_id=a.id,
        tenant_id=a.tenant_id,
        metadata={"stage": stage.key, "status": status},
    )
    req = db.get(JobRequisition, a.requisition_id)
    workflow_service.publish_event(
        db,
        tenant_id=a.tenant_id,
        event_type="recruitment.stage_changed",
        subject_type="application",
        subject_id=a.id,
        employee_id=None,
        payload={"department_id": req.department_id if req else None, "stage_key": stage.key, "stage_kind": stage.kind},
        actor_user_id=ctx.user_id if ctx else None,
    )


def close(db: Session, ctx: AuthContext, aid: uuid.UUID, kind: str, reason: str) -> dict:
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    if not reason.strip():
        raise ValidationFailedError("Give a reason")
    a = _app(db, ctx, aid, lock=True)
    if a.status != "active":
        raise ConflictError(f"A {a.status} application cannot be changed", code="invalid_transition")
    _record_move(db, ctx, a, _stage(db, ctx.tenant_id, kind), kind, reason.strip()[:300], None)
    db.commit()
    return _app_out(db, ctx, a)


def bulk_move(db: Session, ctx: AuthContext, ids: list[uuid.UUID], stage_id: uuid.UUID, comment: str | None) -> dict:
    """All or nothing: every application must be movable, or none moves."""
    _require(ctx, Perm.RECRUITMENT_MANAGE)
    moved = []
    try:
        for aid in ids:
            moved.append(move_no_commit(db, ctx, aid, stage_id, comment))
    except Exception:
        db.rollback()  # all or nothing
        raise
    db.commit()
    return {"moved": len(moved)}


def move_no_commit(
    db: Session, ctx: AuthContext, aid: uuid.UUID, stage_id: uuid.UUID, comment: str | None
) -> uuid.UUID:
    a = _app(db, ctx, aid, lock=True)
    stage = db.scalar(
        select(RecruitmentStage).where(RecruitmentStage.id == stage_id, RecruitmentStage.tenant_id == ctx.tenant_id)
    )
    if stage is None or not stage.active or stage.kind != "active":
        raise ValidationFailedError("Bulk moves are only to ordinary stages")
    if a.status != "active" or a.stage_id == stage.id:
        raise ConflictError(
            "One of the applications cannot move to this stage",
            code="invalid_transition",
            details=[{"application_id": str(aid)}],
        )
    _record_move(db, ctx, a, stage, "active", None, comment)
    return a.id


def application_history(db: Session, ctx: AuthContext, aid: uuid.UUID) -> list[dict]:
    _app(db, ctx, aid)
    stages = {s.id: s.label for s in ensure_stages(db, ctx.tenant_id)}
    rows = db.scalars(
        select(ApplicationEvent).where(ApplicationEvent.application_id == aid).order_by(ApplicationEvent.created_at)
    ).all()
    return [
        {
            "from_stage": stages.get(e.from_stage_id) if e.from_stage_id else None,
            "to_stage": stages.get(e.to_stage_id) if e.to_stage_id else None,
            "status": e.status,
            "reason": e.reason,
            "comment": e.comment,
            "actor_id": e.actor_id,
            "at": e.created_at,
        }
        for e in rows
    ]


def mark_hired(db: Session, ctx: AuthContext, a: Application) -> None:
    """Called by an accepted offer (Increment 4)."""
    _record_move(db, ctx, a, _stage(db, ctx.tenant_id, "hired"), "hired", None, "Offer accepted")
