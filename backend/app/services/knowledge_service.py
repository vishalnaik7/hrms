"""Policy knowledge for the assistant (Phase 10): approved documents, chunking and retrieval.

Sources: pasted text, uploaded PDF/DOCX/TXT (malware-scanned; extracted by the worker only after a
clean scan) and published company policies (Phase 9 policy versions). Replacing a document creates
a new version and archives the old one, so only current versions are retrieved. Retrieval is
PostgreSQL full-text search inside the caller's company, filtered by audience (everyone or chosen
roles) and effective date; nothing leaves the database at this step.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db.rows import as_dict
from app.integrations import resume_parser
from app.integrations.storage import get_storage
from app.models import (
    CompanyPolicy,
    KnowledgeChunk,
    KnowledgeDocument,
    PolicyVersion,
    Role,
    StoredFile,
    TenantMembership,
)
from app.services import audit_service, file_service

CHUNK_CHARS = 900
MIN_COVERAGE = 0.5
MAX_UPLOAD = 10 * 1024 * 1024


def _need(ctx: AuthContext) -> None:
    if not ctx.has(Perm.AI_KNOWLEDGE_MANAGE):
        raise PermissionDeniedError("You cannot manage the assistant's knowledge")


def chunk(source: str) -> list[tuple[str | None, str]]:
    """Paragraph-based chunks of about ``CHUNK_CHARS`` characters, each with the latest heading."""
    heading: str | None = None
    chunks: list[tuple[str | None, str]] = []
    buf: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        if buf:
            chunks.append((heading, "\n".join(buf)))
        buf, size = [], 0

    for para in re.split(r"\n\s*\n|\r\n\s*\r\n", source):
        para = para.strip()
        if not para:
            continue
        lines = para.splitlines()
        if len(lines) == 1 and len(para) <= 80 and not para.endswith((".", ":", ";", ",")):
            flush()
            heading = para
            continue
        if size + len(para) > CHUNK_CHARS and buf:
            flush()
        while len(para) > CHUNK_CHARS * 2:  # very long paragraph: split on sentence boundaries
            cut = para.rfind(". ", 0, CHUNK_CHARS) + 1 or CHUNK_CHARS
            buf.append(para[:cut].strip())
            flush()
            para = para[cut:].strip()
        buf.append(para)
        size += len(para)
    flush()
    return chunks


def _index(db: Session, d: KnowledgeDocument, source: str) -> None:
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == d.id))
    parts = chunk(source)
    if not parts:
        d.status, d.error = "failed", "No text found"
        return
    for i, (heading, body) in enumerate(parts):
        db.add(
            KnowledgeChunk(
                tenant_id=d.tenant_id, document_id=d.id, seq=i, heading=(heading or None) and heading[:200], text=body
            )
        )
    d.status, d.error = "active", None
    if d.replaces_id:
        db.execute(update(KnowledgeDocument).where(KnowledgeDocument.id == d.replaces_id).values(status="archived"))


def _check_roles(db: Session, ctx: AuthContext, audience: str, role_ids: list[int]) -> list[int]:
    if audience == "everyone":
        return []
    if not role_ids:
        raise ValidationFailedError("Choose at least one role")
    found = set(
        db.scalars(
            select(Role.id).where(
                Role.id.in_(role_ids),
                Role.scope == "tenant",
                or_(Role.tenant_id.is_(None), Role.tenant_id == ctx.tenant_id),
            )
        )
    )
    if found != set(role_ids):
        raise ValidationFailedError("Unknown role")
    return sorted(found)


def _out(d: KnowledgeDocument, chunks: int | None = None) -> dict:
    return {
        "id": d.id,
        "title": d.title,
        "version": d.version,
        "effective_from": d.effective_from,
        "status": d.status,
        "audience": d.audience,
        "role_ids": d.role_ids or [],
        "source": d.source,
        "error": d.error,
        "replaces_id": d.replaces_id,
        "chunks": chunks,
        "updated_at": d.updated_at,
    }


def _replacing(db: Session, ctx: AuthContext, replaces_id: uuid.UUID | None) -> tuple[int, uuid.UUID | None]:
    if replaces_id is None:
        return 1, None
    old = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == replaces_id, KnowledgeDocument.tenant_id == ctx.tenant_id
        )
    )
    if old is None or old.status == "archived":
        raise NotFoundError("Document to replace not found")
    return old.version + 1, old.id


def add_text(db: Session, ctx: AuthContext, data: dict) -> dict:
    _need(ctx)
    version, replaces = _replacing(db, ctx, data.get("replaces_id"))
    d = KnowledgeDocument(
        tenant_id=ctx.tenant_id,
        title=data["title"],
        version=version,
        replaces_id=replaces,
        effective_from=data.get("effective_from"),
        audience=data["audience"],
        role_ids=_check_roles(db, ctx, data["audience"], data.get("role_ids") or []),
        source="text",
        source_text=data["text"],
        created_by=ctx.user_id,
    )
    db.add(d)
    db.flush()
    _index(db, d, data["text"])
    audit_service.record(
        db,
        ctx=ctx,
        action="ai.knowledge_added",
        resource_type="knowledge_document",
        resource_id=d.id,
        metadata={"version": version},
    )
    db.commit()
    return _out(d)


def add_upload(db: Session, ctx: AuthContext, data: bytes, filename: str | None, meta: dict) -> dict:
    _need(ctx)
    version, replaces = _replacing(db, ctx, meta.get("replaces_id"))
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="knowledge_document",
        data=data,
        filename=filename,
        accept="document",
        max_bytes=MAX_UPLOAD,
        uploaded_by=ctx.user_id,
    )
    d = KnowledgeDocument(
        tenant_id=ctx.tenant_id,
        title=meta["title"],
        version=version,
        replaces_id=replaces,
        effective_from=meta.get("effective_from"),
        audience=meta["audience"],
        role_ids=_check_roles(db, ctx, meta["audience"], meta.get("role_ids") or []),
        source="upload",
        file_id=f.id,
        status="processing",
        created_by=ctx.user_id,
    )
    db.add(d)
    audit_service.record(
        db, ctx=ctx, action="ai.knowledge_uploaded", resource_type="knowledge_document", resource_id=d.id
    )
    db.commit()
    return _out(d)


def process_pending(db: Session, *, limit: int = 20) -> dict[str, int]:
    """Worker (system scope): extract uploaded documents whose file passed the scan."""
    report = {"indexed": 0, "failed": 0, "waiting": 0}
    rows = db.execute(
        select(KnowledgeDocument, StoredFile)
        .join(StoredFile, StoredFile.id == KnowledgeDocument.file_id)
        .where(KnowledgeDocument.status == "processing")
        .limit(limit)
        .with_for_update(of=KnowledgeDocument, skip_locked=True)
    ).all()
    for d, f in rows:
        if f.scan_status in ("infected", "quarantined", "scan_failed"):
            d.status, d.error = "failed", "The file did not pass the malware scan"
            report["failed"] += 1
            continue
        if not file_service.is_servable(f):
            report["waiting"] += 1
            continue
        data = get_storage().get(f.storage_key)
        try:
            if data is None:
                raise resume_parser.ParseError("unreadable")
            extracted = resume_parser.extract_text(data, f.content_type)
            _index(db, d, extracted.text)
            report["indexed" if d.status == "active" else "failed"] += 1
        except resume_parser.ParseError as exc:
            d.status, d.error = "failed", f"Could not read the document ({exc.code})"
            report["failed"] += 1
    db.commit()
    return report


def import_policies(db: Session, ctx: AuthContext) -> dict:
    """Index the current version of every published company policy (audience: everyone)."""
    _need(ctx)
    added = 0
    for p, v in db.execute(
        select(CompanyPolicy, PolicyVersion)
        .join(
            PolicyVersion,
            (PolicyVersion.policy_id == CompanyPolicy.id) & (PolicyVersion.version == CompanyPolicy.current_version),
        )
        .where(CompanyPolicy.tenant_id == ctx.tenant_id, CompanyPolicy.status == "published")
    ).all():
        if db.scalar(select(KnowledgeDocument.id).where(KnowledgeDocument.policy_version_id == v.id)):
            continue
        previous = db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.tenant_id == ctx.tenant_id,
                KnowledgeDocument.source == "company_policy",
                KnowledgeDocument.title == p.title,
                KnowledgeDocument.status == "active",
            )
        )
        d = KnowledgeDocument(
            tenant_id=ctx.tenant_id,
            title=p.title,
            version=v.version,
            effective_from=v.published_at.date(),
            audience="everyone",
            role_ids=[],
            source="company_policy",
            policy_version_id=v.id,
            replaces_id=previous.id if previous else None,
            created_by=ctx.user_id,
        )
        db.add(d)
        db.flush()
        _index(db, d, v.body)
        added += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="ai.policies_imported",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"added": added},
    )
    db.commit()
    return {"added": added}


def list_documents(db: Session, ctx: AuthContext, include_archived: bool) -> list[dict]:
    _need(ctx)
    stmt = select(KnowledgeDocument).where(KnowledgeDocument.tenant_id == ctx.tenant_id)
    if not include_archived:
        stmt = stmt.where(KnowledgeDocument.status != "archived")
    docs = db.scalars(stmt.order_by(KnowledgeDocument.title, KnowledgeDocument.version.desc())).all()
    counts = (
        as_dict(
            db.execute(
                select(KnowledgeChunk.document_id, func.count())
                .where(KnowledgeChunk.document_id.in_([d.id for d in docs]))
                .group_by(KnowledgeChunk.document_id)
            ).all()
        )
        if docs
        else {}
    )
    return [_out(d, counts.get(d.id, 0)) for d in docs]


def delete_document(db: Session, ctx: AuthContext, doc_id: uuid.UUID) -> None:
    _need(ctx)
    d = db.scalar(
        select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id, KnowledgeDocument.tenant_id == ctx.tenant_id)
    )
    if d is None:
        raise NotFoundError("Document not found")
    file_id = d.file_id
    db.delete(d)
    db.flush()
    if file_id:
        file_service.erase(db, file_id)
    audit_service.record(
        db, ctx=ctx, action="ai.knowledge_deleted", resource_type="knowledge_document", resource_id=doc_id
    )
    db.commit()


@dataclass
class Passage:
    index: int
    document_id: uuid.UUID
    title: str
    version: int
    heading: str | None
    text: str
    rank: float


def _role_id(db: Session, ctx: AuthContext) -> int | None:
    return db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))


def retrieve(db: Session, ctx: AuthContext, question: str, *, today: date, limit: int) -> list[Passage]:
    """Top passages the caller may read, best first; empty when nothing matches well enough.

    The question's stemmed terms (English stop words removed) are matched with OR and ranked; a
    passage counts only when it contains at least ``MIN_COVERAGE`` of those terms, so a passage
    sharing one common word ("leave") with the question is not offered as evidence."""
    if not question.strip():
        return []
    lexemes = list(db.scalar(select(func.tsvector_to_array(func.to_tsvector("english", question)))) or [])
    if not lexemes:
        return []
    query = func.to_tsquery("simple", " | ".join(f"'{lx}'" for lx in lexemes if "'" not in lx))
    rank = func.ts_rank_cd(KnowledgeChunk.tsv, query)
    role_id = _role_id(db, ctx)
    audience_ok = or_(
        KnowledgeDocument.audience == "everyone",
        KnowledgeDocument.role_ids.contains([role_id]) if role_id is not None else text("false"),
    )
    rows = db.execute(
        select(
            KnowledgeChunk,
            KnowledgeDocument,
            rank.label("rank"),
            func.tsvector_to_array(KnowledgeChunk.tsv).label("terms"),
        )
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(
            KnowledgeChunk.tenant_id == ctx.tenant_id,
            KnowledgeDocument.tenant_id == ctx.tenant_id,
            KnowledgeDocument.status == "active",
            or_(KnowledgeDocument.effective_from.is_(None), KnowledgeDocument.effective_from <= today),
            audience_ok,
            KnowledgeChunk.tsv.op("@@")(query),
        )
        .order_by(rank.desc())
        .limit(limit * 4)
    ).all()
    wanted = set(lexemes)
    scored = []
    for c, d, r, terms in rows:
        coverage = len(wanted & set(terms or [])) / len(wanted)
        if coverage >= MIN_COVERAGE:
            scored.append((coverage, float(r), c, d))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [
        Passage(i, d.id, d.title, d.version, c.heading, c.text, rank_)
        for i, (_cov, rank_, c, d) in enumerate(scored[:limit], start=1)
    ]
