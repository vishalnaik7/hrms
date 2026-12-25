"""Employee documents.

Access rules (all within the caller's company):
- **Read/download**: the employee themself (their own documents), or a caller who can see
  the employee in the directory *and* holds ``documents:read``. Documents in a sensitive
  category (e.g. identity papers) additionally need ``documents:read:sensitive`` unless
  they are the caller's own.
- **Upload**: ``documents:upload`` for employees the caller can see, or
  ``documents:upload:self`` for the caller's own record.
- **Rename / recategorise / review / archive**: ``documents:manage`` (plus the sensitive
  permission for sensitive categories).

Files are validated by content signature (PDF, PNG, JPEG, WebP, DOCX, XLSX), stored under
server-generated keys in private storage, and downloaded only through short-lived signed
links (HMAC, ``DOWNLOAD_LINK_TTL_SECONDS``) served by the API; storage locations are never
exposed. No virus scanner is integrated unless configured: documents say "not scanned".
Documents are archived, never deleted, so the history stays auditable.
"""

import base64
import hashlib
import hmac
import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    ValidationFailedError,
)
from app.core.permissions import Perm
from app.integrations.files import detect_document
from app.integrations.storage import get_storage, new_key
from app.models import (
    DocumentCategory,
    DocumentReview,
    EmployeeDocument,
    ScanStatus,
    StoredFile,
    TenantMembership,
    User,
)
from app.repositories import employee_repository as repo
from app.schemas.document import CategoryOut, CategoryUpdate, CategoryWrite, DocumentOut, DocumentUpdate, DownloadLink
from app.services import audit_service, file_service, notification_service

DOCUMENT_PURPOSE = "employee_document"

DEFAULT_CATEGORIES = [
    ("employment_agreement", "Employment agreement", False, True),
    ("offer_letter", "Offer letter", False, False),
    ("identity_document", "Identity document", True, True),
    ("address_proof", "Address proof", True, False),
    ("education_certificate", "Education certificate", False, False),
    ("experience_letter", "Experience letter", False, False),
    ("other", "Other", False, False),
]


# --- Categories -------------------------------------------------------------------------


def ensure_default_categories(db: Session, tenant_id: uuid.UUID) -> None:
    """Give a company the default categories the first time documents are used."""
    if db.scalar(select(DocumentCategory.id).where(DocumentCategory.tenant_id == tenant_id).limit(1)):
        return
    for code, name, sensitive, required in DEFAULT_CATEGORIES:
        db.add(
            DocumentCategory(tenant_id=tenant_id, code=code, name=name, is_sensitive=sensitive, is_required=required)
        )
    db.flush()


def _category_out(c: DocumentCategory) -> CategoryOut:
    return CategoryOut(
        id=c.id,
        name=c.name,
        code=c.code,
        description=c.description,
        is_sensitive=c.is_sensitive,
        is_required=c.is_required,
        status=c.status,
    )


def list_categories(db: Session, ctx: AuthContext) -> list[CategoryOut]:
    ensure_default_categories(db, ctx.tenant_id)
    db.commit()
    rows = db.scalars(
        select(DocumentCategory).where(DocumentCategory.tenant_id == ctx.tenant_id).order_by(DocumentCategory.name)
    )
    return [_category_out(c) for c in rows]


def create_category(db: Session, ctx: AuthContext, data: CategoryWrite) -> CategoryOut:
    ensure_default_categories(db, ctx.tenant_id)
    clash = db.scalar(
        select(DocumentCategory.id).where(
            DocumentCategory.tenant_id == ctx.tenant_id,
            (DocumentCategory.code == data.code) | (func.lower(DocumentCategory.name) == data.name.lower()),
        )
    )
    if clash:
        raise ConflictError("A category with this name or code already exists")
    c = DocumentCategory(tenant_id=ctx.tenant_id, **data.model_dump())
    db.add(c)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="document_category.created",
        resource_type="document_category",
        resource_id=c.id,
        metadata={"code": c.code, "is_sensitive": c.is_sensitive, "is_required": c.is_required},
    )
    db.commit()
    return _category_out(c)


def update_category(db: Session, ctx: AuthContext, category_id: uuid.UUID, data: CategoryUpdate) -> CategoryOut:
    c = db.scalar(
        select(DocumentCategory).where(DocumentCategory.id == category_id, DocumentCategory.tenant_id == ctx.tenant_id)
    )
    if c is None:
        raise NotFoundError("Category not found")
    values = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
    if "name" in values and db.scalar(
        select(DocumentCategory.id).where(
            DocumentCategory.tenant_id == ctx.tenant_id,
            func.lower(DocumentCategory.name) == values["name"].lower(),
            DocumentCategory.id != c.id,
        )
    ):
        raise ConflictError("A category with this name already exists")
    changes = {k: {"from": getattr(c, k), "to": v} for k, v in values.items() if getattr(c, k) != v}
    for k, v in values.items():
        setattr(c, k, v)
    if changes:
        audit_service.record(
            db,
            ctx=ctx,
            action="document_category.updated",
            resource_type="document_category",
            resource_id=c.id,
            metadata=changes,
        )
    db.commit()
    return _category_out(c)


# --- Access -----------------------------------------------------------------------------


def _can_read(ctx: AuthContext, employee_id: uuid.UUID, category: DocumentCategory, visible: bool) -> bool:
    if ctx.employee_id == employee_id:
        return True
    if not visible or not ctx.has(Perm.DOCUMENTS_READ):
        return False
    return not category.is_sensitive or ctx.has(Perm.DOCUMENTS_READ_SENSITIVE)


def _can_manage(ctx: AuthContext, category: DocumentCategory) -> bool:
    return ctx.has(Perm.DOCUMENTS_MANAGE) and (not category.is_sensitive or ctx.has(Perm.DOCUMENTS_READ_SENSITIVE))


def _visible_employee(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> bool:
    return repo.get_visible(db, ctx, employee_id) is not None


def _out(
    ctx: AuthContext, doc: EmployeeDocument, cat: DocumentCategory, stored: StoredFile, uploader: str | None
) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        employee_id=doc.employee_id,
        title=doc.title,
        category=_category_out(cat),
        original_name=stored.original_name,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        status=doc.status,
        review_status=doc.review_status,
        scan_status=stored.scan_status,
        notes=doc.notes,
        expires_on=doc.expires_on,
        uploaded_by=uploader,
        uploaded_at=doc.created_at,
        reviewed_at=doc.reviewed_at,
        archived_at=doc.archived_at,
        can_manage=_can_manage(ctx, cat),
    )


def list_documents(
    db: Session, ctx: AuthContext, employee_id: uuid.UUID, *, include_archived: bool = False
) -> list[DocumentOut]:
    visible = _visible_employee(db, ctx, employee_id)
    if not visible and ctx.employee_id != employee_id:
        raise NotFoundError("Employee not found")
    conditions = [EmployeeDocument.tenant_id == ctx.tenant_id, EmployeeDocument.employee_id == employee_id]
    if not include_archived:
        conditions.append(EmployeeDocument.status == "active")
    uploader = User.__table__.alias("uploader")
    rows = db.execute(
        select(EmployeeDocument, DocumentCategory, StoredFile, uploader.c.full_name)
        .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
        .join(StoredFile, StoredFile.id == EmployeeDocument.file_id)
        .outerjoin(uploader, uploader.c.id == EmployeeDocument.uploaded_by)
        .where(*conditions)
        .order_by(EmployeeDocument.created_at.desc())
    ).all()
    return [_out(ctx, d, c, f, u) for d, c, f, u in rows if _can_read(ctx, employee_id, c, visible)]


def _load(db: Session, ctx: AuthContext, document_id: uuid.UUID, *, lock: bool = False):
    stmt = (
        select(EmployeeDocument, DocumentCategory, StoredFile)
        .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
        .join(StoredFile, StoredFile.id == EmployeeDocument.file_id)
        .where(EmployeeDocument.id == document_id, EmployeeDocument.tenant_id == ctx.tenant_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=EmployeeDocument)
    row = db.execute(stmt).first()
    if row is None:
        raise NotFoundError("Document not found")
    doc, cat, stored = row
    if not _can_read(ctx, doc.employee_id, cat, _visible_employee(db, ctx, doc.employee_id)):
        # 404, not 403: callers cannot probe for documents they may not see.
        raise NotFoundError("Document not found")
    return doc, cat, stored


def get_document(db: Session, ctx: AuthContext, document_id: uuid.UUID) -> DocumentOut:
    doc, cat, stored = _load(db, ctx, document_id)
    uploader = db.scalar(select(User.full_name).where(User.id == doc.uploaded_by)) if doc.uploaded_by else None
    return _out(ctx, doc, cat, stored, uploader)


def _employee_user(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == tenant_id, TenantMembership.employee_id == employee_id
        )
    )


def _safe_title(filename: str | None) -> str:
    base = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", (filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    base = re.sub(r"[\x00-\x1f]", "", base).strip()
    return base[:200] or "Document"


# --- Upload / update / archive ----------------------------------------------------------


def upload(
    db: Session,
    ctx: AuthContext,
    employee_id: uuid.UUID,
    *,
    data: bytes,
    filename: str | None,
    category_id: uuid.UUID,
    title: str | None,
) -> DocumentOut:
    own = ctx.employee_id == employee_id
    if not (ctx.has(Perm.DOCUMENTS_UPLOAD) or (own and ctx.has(Perm.DOCUMENTS_UPLOAD_SELF))):
        raise PermissionDeniedError("You cannot upload documents for this employee")
    emp = repo.get_in_org(db, ctx.tenant_id, employee_id)
    if emp is None or (not own and not _visible_employee(db, ctx, employee_id)):
        raise NotFoundError("Employee not found")
    if emp.archived_at is not None:
        raise ConflictError("Documents cannot be added to an archived employee")
    ensure_default_categories(db, ctx.tenant_id)
    category = db.scalar(
        select(DocumentCategory).where(DocumentCategory.id == category_id, DocumentCategory.tenant_id == ctx.tenant_id)
    )
    if category is None or category.status != "active":
        raise ValidationFailedError(
            "Invalid document", details=[{"field": "category_id", "message": "Active category not found"}]
        )

    limit = get_settings().document_max_bytes
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    file_type = detect_document(data) if data else None
    if file_type is None:
        raise ValidationFailedError(
            "Upload a PDF, PNG, JPEG, WebP, Word (.docx) or Excel (.xlsx) file", code="unsupported_file_type"
        )
    scan = file_service.scan_upload(data, tenant_id=ctx.tenant_id, purpose=DOCUMENT_PURPOSE, actor=ctx.user_id)
    key = new_key(ctx.tenant_id, DOCUMENT_PURPOSE, file_type.extension)
    storage = get_storage()
    storage.put(key, data, file_type.content_type)
    try:
        stored = StoredFile(
            tenant_id=ctx.tenant_id,
            purpose=DOCUMENT_PURPOSE,
            storage_key=key,
            content_type=file_type.content_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            original_name=(filename or "")[:255] or None,
            uploaded_by=ctx.user_id,
            **scan,
        )
        db.add(stored)
        db.flush()
        doc = EmployeeDocument(
            tenant_id=ctx.tenant_id,
            employee_id=employee_id,
            category_id=category.id,
            title=(title or "").strip()[:200] or _safe_title(filename),
            file_id=stored.id,
            # Legacy column (Phase 4); the lifecycle lives on stored_files.scan_status.
            scan_status=ScanStatus.CLEAN if scan["scan_status"] == "clean" else ScanStatus.NOT_SCANNED,
            uploaded_by=ctx.user_id,
        )
        db.add(doc)
        db.flush()
        # Metadata only: never the file contents or its name for sensitive categories.
        audit_service.record(
            db,
            ctx=ctx,
            action="document.uploaded",
            resource_type="employee_document",
            resource_id=doc.id,
            metadata={"employee_id": str(employee_id), "category": category.code, "size_bytes": len(data)},
        )
        if not own:
            notification_service.notify(
                db,
                tenant_id=ctx.tenant_id,
                user_ids=[_employee_user(db, ctx.tenant_id, employee_id)],
                type="document.uploaded",
                title="A document was added to your profile",
                body=f"Category: {category.name}",
                resource_type="employee_document",
                resource_id=doc.id,
                link="/profile?tab=documents",
                exclude_user=ctx.user_id,
            )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    return get_document(db, ctx, doc.id)


def update(db: Session, ctx: AuthContext, document_id: uuid.UUID, data: DocumentUpdate) -> DocumentOut:
    doc, cat, _ = _load(db, ctx, document_id, lock=True)
    if not _can_manage(ctx, cat):
        raise PermissionDeniedError("You cannot change this document")
    if doc.status != "active":
        raise ConflictError("Archived documents cannot be changed")
    values = data.model_dump(exclude_unset=True)
    changes: dict[str, dict] = {}
    if "category_id" in values and values["category_id"] and values["category_id"] != doc.category_id:
        new_cat = db.scalar(
            select(DocumentCategory).where(
                DocumentCategory.id == values["category_id"], DocumentCategory.tenant_id == ctx.tenant_id
            )
        )
        if new_cat is None or new_cat.status != "active" or not _can_manage(ctx, new_cat):
            raise ValidationFailedError(
                "Invalid document", details=[{"field": "category_id", "message": "Category not available"}]
            )
        changes["category"] = {"from": cat.code, "to": new_cat.code}
        doc.category_id = new_cat.id
    for field in ("title", "notes", "expires_on"):
        if field in values and values[field] != getattr(doc, field) and not (field == "title" and not values[field]):
            changes[field] = {"from": str(getattr(doc, field)), "to": str(values[field])}
            setattr(doc, field, values[field])
    review = values.get("review_status")
    if review and review != doc.review_status:
        changes["review_status"] = {"from": doc.review_status, "to": review}
        doc.review_status = review
        doc.reviewed_by, doc.reviewed_at = ctx.user_id, datetime.now(UTC)
        if review in (DocumentReview.VERIFIED, DocumentReview.REJECTED):
            notification_service.notify(
                db,
                tenant_id=ctx.tenant_id,
                user_ids=[_employee_user(db, ctx.tenant_id, doc.employee_id)],
                type="document.reviewed",
                title=f"A document on your profile was {review}",
                resource_type="employee_document",
                resource_id=doc.id,
                link="/profile?tab=documents",
                exclude_user=ctx.user_id,
            )
    if changes:
        changes["employee_id"] = str(doc.employee_id)  # type: ignore[assignment]
        audit_service.record(
            db,
            ctx=ctx,
            action="document.updated",
            resource_type="employee_document",
            resource_id=doc.id,
            metadata=changes,
        )
        db.commit()
    return get_document(db, ctx, doc.id)


def archive(db: Session, ctx: AuthContext, document_id: uuid.UUID) -> DocumentOut:
    doc, cat, _ = _load(db, ctx, document_id, lock=True)
    if not _can_manage(ctx, cat):
        raise PermissionDeniedError("You cannot archive this document")
    if doc.status == "active":
        doc.status = "archived"
        doc.archived_at, doc.archived_by = datetime.now(UTC), ctx.user_id
        audit_service.record(
            db,
            ctx=ctx,
            action="document.archived",
            resource_type="employee_document",
            resource_id=doc.id,
            metadata={"employee_id": str(doc.employee_id), "category": cat.code},
        )
        db.commit()
    return get_document(db, ctx, doc.id)


# --- Signed downloads -------------------------------------------------------------------


def _sign(payload: bytes) -> str:
    key = hashlib.sha256(b"document-download:" + get_settings().jwt_secret.encode()).digest()
    return base64.urlsafe_b64encode(hmac.new(key, payload, hashlib.sha256).digest()).rstrip(b"=").decode()


def create_download_link(db: Session, ctx: AuthContext, document_id: uuid.UUID) -> DownloadLink:
    doc, cat, _ = _load(db, ctx, document_id)
    if doc.status != "active" and not _can_manage(ctx, cat):
        raise NotFoundError("Document not found")
    expires = datetime.now(UTC) + timedelta(seconds=get_settings().download_link_ttl_seconds)
    payload = json.dumps(
        {"d": str(doc.id), "t": str(ctx.tenant_id), "u": str(ctx.user_id), "e": int(expires.timestamp())},
        separators=(",", ":"),
    ).encode()
    token = base64.urlsafe_b64encode(payload).rstrip(b"=").decode() + "." + _sign(payload)
    return DownloadLink(url=f"/api/v1/documents/download/{token}", expires_at=expires)


def _decode(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
        payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        if not hmac.compare_digest(sig, _sign(payload)):
            raise ValueError
        data = json.loads(payload)
        if int(data["e"]) < int(datetime.now(UTC).timestamp()):
            raise ValueError
        return data
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise NotFoundError("This download link is invalid or has expired", code="invalid_link") from None


def resolve_download(db: Session, tenant_id: uuid.UUID, token: str) -> tuple[bytes, str, str]:
    """Serve a signed link on the company's own host: (bytes, content type, file name)."""
    data = _decode(token)
    if data["t"] != str(tenant_id):
        raise NotFoundError("This download link is invalid or has expired", code="invalid_link")
    row = db.execute(
        select(EmployeeDocument, StoredFile)
        .join(StoredFile, StoredFile.id == EmployeeDocument.file_id)
        .where(EmployeeDocument.id == uuid.UUID(data["d"]), EmployeeDocument.tenant_id == tenant_id)
    ).first()
    if row is not None:
        file_service.ensure_servable(row[1])
    content = get_storage().get(row[1].storage_key) if row else None
    if row is None or content is None:
        raise NotFoundError("This download link is invalid or has expired", code="invalid_link")
    doc, stored = row
    # The membership may have been deactivated since the link was issued.
    active = db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == uuid.UUID(data["u"]),
            TenantMembership.status == "active",
        )
    )
    if not active:
        raise NotFoundError("This download link is invalid or has expired", code="invalid_link")
    audit_service.record(
        db,
        action="document.downloaded",
        resource_type="employee_document",
        resource_id=doc.id,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(data["u"]),
        metadata={"employee_id": str(doc.employee_id)},
    )
    db.commit()
    ext = stored.storage_key.rsplit(".", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", doc.title)[:120] or "document"
    return content, stored.content_type, f"{name}.{ext}"
