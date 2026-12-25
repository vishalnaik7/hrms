"""Resume parsing and job matching (Phase 10).

Pipeline: upload → malware scan (stored file) → worker extracts text only from files that passed
the scan → deterministic section/field extraction with excerpts → recruiter reviews and applies
chosen fields → matching against the requisition.

Matching shows evidence, never a decision: required skills found in the confirmed profile,
skills only seen in the resume text (unverified), and skills not found; experience is compared only
when both sides state it. It uses skills, experience and certifications only — never names, age,
gender, photos, addresses or any other personal attribute — and does not move or reject anyone.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.core.permissions import Perm
from app.integrations import resume_parser
from app.integrations.storage import get_storage
from app.models import Candidate, CandidateDocument, JobRequisition, StoredFile
from app.services import audit_service, file_service, recruitment_service

BLOCKED_SCANS = ("infected", "quarantined", "scan_failed")


def _now() -> datetime:
    return datetime.now(UTC)


def parse_pending(db: Session, *, limit: int = 20) -> dict[str, int]:
    """Worker (system scope). Files still waiting for their scan are skipped until they pass."""
    report = {"parsed": 0, "failed": 0, "unsupported": 0, "waiting": 0}
    rows = db.execute(
        select(CandidateDocument, StoredFile)
        .join(StoredFile, StoredFile.id == CandidateDocument.file_id)
        .where(CandidateDocument.parse_status == "pending")
        .order_by(CandidateDocument.created_at)
        .limit(limit)
        .with_for_update(of=CandidateDocument, skip_locked=True)
    ).all()
    for doc, f in rows:
        if f.scan_status in BLOCKED_SCANS:
            doc.parse_status, doc.parse_error = "failed", "The file did not pass the malware scan"
            report["failed"] += 1
            continue
        if not file_service.is_servable(f):
            report["waiting"] += 1
            continue
        data = get_storage().get(f.storage_key)
        if data is None:
            doc.parse_status, doc.parse_error = "failed", "The file is missing from storage"
            report["failed"] += 1
            continue
        vocabulary = sorted(
            {
                s
                for skills in db.scalars(select(JobRequisition.skills).where(JobRequisition.tenant_id == doc.tenant_id))
                for s in (skills or [])
            }
        )
        try:
            extracted = resume_parser.extract_text(data, f.content_type)
            doc.parsed = resume_parser.parse(extracted.text, vocabulary)
            doc.parsed["text_excerpt_chars"] = len(extracted.text)
            doc.parse_status, doc.parse_error = "parsed", None
            report["parsed"] += 1
        except resume_parser.ParseError as exc:
            doc.parse_status = "unsupported" if exc.code == "unsupported" else "failed"
            doc.parse_error = {
                "unsupported": "Only PDF and Word (.docx) resumes can be read",
                "unreadable": "The document could not be read (damaged or protected)",
                "empty": "No text found (scanned images are not read)",
                "too_large": "The document is too large to read",
            }[exc.code]
            report["unsupported" if exc.code == "unsupported" else "failed"] += 1
        doc.parsed_at = _now()
    db.commit()
    return report


def _doc(db: Session, ctx: AuthContext, cid: uuid.UUID, doc_id: uuid.UUID) -> tuple[Candidate, CandidateDocument]:
    recruitment_service._require(ctx, Perm.RECRUITMENT_READ)
    c = recruitment_service._candidate(db, ctx, cid)
    d = db.scalar(
        select(CandidateDocument).where(CandidateDocument.id == doc_id, CandidateDocument.candidate_id == c.id)
    )
    if d is None:
        raise NotFoundError("Document not found")
    return c, d


def parsed_result(db: Session, ctx: AuthContext, cid: uuid.UUID, doc_id: uuid.UUID) -> dict:
    _c, d = _doc(db, ctx, cid, doc_id)
    return {"parse_status": d.parse_status, "parse_error": d.parse_error, "parsed_at": d.parsed_at, "result": d.parsed}


def reparse(db: Session, ctx: AuthContext, cid: uuid.UUID, doc_id: uuid.UUID) -> dict:
    recruitment_service._require(ctx, Perm.RECRUITMENT_MANAGE)
    _c, d = _doc(db, ctx, cid, doc_id)
    d.parse_status, d.parse_error = "pending", None
    db.commit()
    return parsed_result(db, ctx, cid, doc_id)


def apply_parsed(db: Session, ctx: AuthContext, cid: uuid.UUID, doc_id: uuid.UUID, choice: dict[str, Any]) -> dict:
    """Copy the values the recruiter selected (and possibly corrected) into the profile. Only
    values that exist in the parse result can be chosen, except corrected free text the recruiter
    typed, which is recorded as recruiter-entered."""
    recruitment_service._require(ctx, Perm.RECRUITMENT_MANAGE)
    c, d = _doc(db, ctx, cid, doc_id)
    if d.parse_status != "parsed" or not d.parsed:
        raise ConflictError("There is no parse result to apply", code="not_parsed")
    found = {s["value"].lower() for s in d.parsed.get("skills", [])}
    skills = choice.get("skills") or []
    unknown = [s for s in skills if s.lower() not in found]
    if unknown and not choice.get("recruiter_entered"):
        raise ValidationFailedError(
            "Some skills are not in the parse result", details=[{"field": "skills", "message": ", ".join(unknown)}]
        )
    applied: list[str] = []
    if skills:
        c.skills = sorted({*(c.skills or []), *skills}, key=str.lower)
        applied.append("skills")
    if choice.get("experience_years") is not None:
        c.experience_years = Decimal(str(choice["experience_years"]))
        applied.append("experience_years")
    if choice.get("education"):
        c.education = [*(c.education or []), *[{"institution": e[:200]} for e in choice["education"]]]
        applied.append("education")
    if choice.get("certifications"):
        c.certifications = sorted({*(c.certifications or []), *[x[:200] for x in choice["certifications"]]})
        applied.append("certifications")
    c.last_activity_at = _now()
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.resume_applied",
        resource_type="candidate",
        resource_id=c.id,
        metadata={"fields": applied, "recruiter_entered": bool(choice.get("recruiter_entered"))},
    )
    db.commit()
    return recruitment_service._cand_out(c, True)


def match(db: Session, ctx: AuthContext, aid: uuid.UUID) -> dict:
    a = recruitment_service._app(db, ctx, aid)
    r = db.get_one(JobRequisition, a.requisition_id)
    c = db.get_one(Candidate, a.candidate_id)
    profile = {s.lower(): s for s in (c.skills or [])}
    evidence: dict[str, str] = {}
    for d in db.scalars(
        select(CandidateDocument).where(
            CandidateDocument.candidate_id == c.id, CandidateDocument.parse_status == "parsed"
        )
    ):
        for s in (d.parsed or {}).get("skills", []):
            evidence.setdefault(s["value"].lower(), s["excerpt"])
    rows = []
    for skill in r.skills or []:
        key = skill.lower()
        if key in profile:
            status = "matched"
        elif key in evidence:
            status = "unverified"  # appears in the resume text but is not confirmed in the profile
        else:
            status = "missing"
        rows.append({"skill": skill, "status": status, "evidence": evidence.get(key)})
    required = len(rows)
    matched = sum(1 for x in rows if x["status"] == "matched")
    exp: dict[str, Any] = {"required": r.min_experience_years, "candidate": c.experience_years, "status": "unknown"}
    if r.min_experience_years is not None and c.experience_years is not None:
        exp["status"] = "meets" if c.experience_years >= r.min_experience_years else "below"
    return {
        "application_id": a.id,
        "skills": rows,
        "coverage": {"matched": matched, "required": required},
        "experience": exp,
        "certifications": c.certifications or [],
        "notice": (
            "Evidence to support a human review, not a decision. Only skills, stated experience and "
            "certifications are compared; no personal attributes are used."
        ),
    }
