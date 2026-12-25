"""Course content (Phase 19, module 13).

HR (``learning:manage``) adds ordered modules to a course: an uploaded document (PDF, Word or Excel,
stored through the configured storage and malware-scanned like every upload), an external link or
an external video link (hosted elsewhere and shown as such: this system does not host or stream
video), or text. Learners with an enrolment open the modules and mark them done; the enrolment's
progress follows the required modules, and a learner cannot complete a course until they are done.
Files are served only to enrolled learners and learning staff, and only once their scan passed.
"""

import uuid
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Course, CourseModule, Enrolment, ModuleProgress, StoredFile
from app.services import audit_service, file_service

MAX_FILE = 20 * 1024 * 1024


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You cannot manage course content")


def _course(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> Course:
    c = db.scalar(select(Course).where(Course.id == course_id, Course.tenant_id == ctx.tenant_id))
    if c is None or (c.status != "published" and not ctx.has(Perm.LEARNING_MANAGE)):
        raise NotFoundError("Course not found")
    return c


def _modules(db: Session, course_id: uuid.UUID, *, active_only: bool = True) -> list[CourseModule]:
    conds: list[Any] = [CourseModule.course_id == course_id]
    if active_only:
        conds.append(CourseModule.status == "active")
    return list(db.scalars(select(CourseModule).where(*conds).order_by(CourseModule.position, CourseModule.created_at)))


def _module_out(m: CourseModule, f: StoredFile | None, done: bool | None) -> dict[str, Any]:
    return {
        "id": m.id,
        "title": m.title,
        "kind": m.kind,
        "url": m.url,
        "body": m.body,
        "duration_minutes": m.duration_minutes,
        "required": m.required,
        "status": m.status,
        "position": m.position,
        "file": {
            "name": f.original_name,
            "content_type": f.content_type,
            "size_bytes": f.size_bytes,
            "available": file_service.is_servable(f),
            "scan_status": f.scan_status,
        }
        if f
        else None,
        "external": m.kind in ("link", "video_link"),
        "done": done,
    }


def _check_url(url: str | None) -> str:
    u = (url or "").strip()
    parsed = urlparse(u)
    if parsed.scheme != "https" or not parsed.netloc or len(u) > 500:
        raise ValidationFailedError("Use a full https:// address", code="invalid_url")
    return u


def _learner_enrolment(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> Enrolment | None:
    if ctx.employee_id is None:
        return None
    return db.scalar(
        select(Enrolment)
        .where(
            Enrolment.tenant_id == ctx.tenant_id,
            Enrolment.course_id == course_id,
            Enrolment.employee_id == ctx.employee_id,
        )
        .order_by(Enrolment.created_at.desc())
        .limit(1)
    )


def list_modules(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> dict[str, Any]:
    c = _course(db, ctx, course_id)
    manager = ctx.has(Perm.LEARNING_MANAGE)
    mods = _modules(db, c.id, active_only=not manager)
    files = {
        f.id: f for f in db.scalars(select(StoredFile).where(StoredFile.id.in_({m.file_id for m in mods if m.file_id})))
    }
    e = _learner_enrolment(db, ctx, c.id)
    done: set[uuid.UUID] = set()
    if e is not None:
        done = set(db.scalars(select(ModuleProgress.module_id).where(ModuleProgress.enrolment_id == e.id)))
    open_ = e is not None and e.status in ("enrolled", "in_progress", "completed")
    out = [_module_out(m, files.get(m.file_id) if m.file_id else None, (m.id in done) if e else None) for m in mods]
    if not (open_ or manager):
        # The outline is visible before enrolling; the content itself is not.
        for x in out:
            x["url"] = x["body"] = None
    return {
        "course_id": c.id,
        "enrolment_id": e.id if e else None,
        "enrolment_status": e.status if e else None,
        "can_open": open_ or manager,
        "modules": out,
    }


def _next_position(db: Session, course_id: uuid.UUID) -> int:
    return (db.scalar(select(func.max(CourseModule.position)).where(CourseModule.course_id == course_id)) or 0) + 1


def add_module(db: Session, ctx: AuthContext, course_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """A link, video link or text module (documents are uploaded with ``upload_module``)."""
    _manage(ctx)
    c = _course(db, ctx, course_id)
    kind = data["kind"]
    m = CourseModule(
        tenant_id=ctx.tenant_id,
        course_id=c.id,
        title=data["title"].strip(),
        kind=kind,
        position=_next_position(db, c.id),
        duration_minutes=data.get("duration_minutes"),
        required=bool(data.get("required", True)),
        created_by=ctx.user_id,
    )
    if kind in ("link", "video_link"):
        m.url = _check_url(data.get("url"))
    elif kind == "text":
        body = (data.get("body") or "").strip()
        if not body:
            raise ValidationFailedError("Write the text", code="empty_body")
        m.body = body
    else:
        raise ValidationFailedError("Upload documents as files", code="invalid_kind")
    db.add(m)
    db.flush()
    _audit(db, ctx, c.id, "learning.module_added", m)
    db.commit()
    return _module_out(m, None, None)


def upload_module(
    db: Session,
    ctx: AuthContext,
    course_id: uuid.UUID,
    *,
    title: str,
    required: bool,
    duration_minutes: int | None,
    data: bytes,
    filename: str | None,
) -> dict[str, Any]:
    _manage(ctx)
    c = _course(db, ctx, course_id)
    if not title.strip():
        raise ValidationFailedError("Give the module a title", code="empty_title")
    f = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="course_content",
        data=data,
        filename=filename,
        accept="document",
        max_bytes=MAX_FILE,
        uploaded_by=ctx.user_id,
    )
    m = CourseModule(
        tenant_id=ctx.tenant_id,
        course_id=c.id,
        title=title.strip()[:200],
        kind="document",
        file_id=f.id,
        position=_next_position(db, c.id),
        duration_minutes=duration_minutes,
        required=required,
        created_by=ctx.user_id,
    )
    db.add(m)
    db.flush()
    _audit(db, ctx, c.id, "learning.module_added", m, file_id=str(f.id), scan_status=f.scan_status)
    db.commit()
    return _module_out(m, f, None)


def _module(db: Session, ctx: AuthContext, course_id: uuid.UUID, module_id: uuid.UUID) -> CourseModule:
    m = db.scalar(
        select(CourseModule).where(
            CourseModule.id == module_id, CourseModule.course_id == course_id, CourseModule.tenant_id == ctx.tenant_id
        )
    )
    if m is None:
        raise NotFoundError("Module not found")
    return m


def update_module(
    db: Session, ctx: AuthContext, course_id: uuid.UUID, module_id: uuid.UUID, data: dict[str, Any]
) -> dict[str, Any]:
    _manage(ctx)
    _course(db, ctx, course_id)
    m = _module(db, ctx, course_id, module_id)
    if data.get("title") is not None:
        m.title = data["title"].strip()
    for key in ("required", "duration_minutes", "status", "position"):
        if key in data and data[key] is not None:
            setattr(m, key, data[key])
    if data.get("url") is not None and m.kind in ("link", "video_link"):
        m.url = _check_url(data["url"])
    if data.get("body") is not None and m.kind == "text":
        m.body = data["body"].strip()
    _audit(db, ctx, course_id, "learning.module_updated", m)
    db.commit()
    f = db.get(StoredFile, m.file_id) if m.file_id else None
    return _module_out(m, f, None)


def _audit(db: Session, ctx: AuthContext, course_id: uuid.UUID, action: str, m: CourseModule, **meta: Any) -> None:
    audit_service.record(
        db,
        ctx=ctx,
        action=action,
        resource_type="course",
        resource_id=course_id,
        metadata={"module_id": str(m.id), "kind": m.kind, "status": m.status, **meta},
    )


def _can_open(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> Enrolment | None:
    if ctx.has_any(Perm.LEARNING_MANAGE, Perm.LEARNING_READ_ALL):
        return _learner_enrolment(db, ctx, course_id)
    e = _learner_enrolment(db, ctx, course_id)
    if e is None or e.status == "cancelled":
        raise PermissionDeniedError("Enrol in the course to open its content", code="not_enrolled")
    return e


def download(db: Session, ctx: AuthContext, course_id: uuid.UUID, module_id: uuid.UUID) -> tuple[bytes, StoredFile]:
    _course(db, ctx, course_id)
    m = _module(db, ctx, course_id, module_id)
    if m.status != "active" and not ctx.has(Perm.LEARNING_MANAGE):
        raise NotFoundError("Module not found")
    _can_open(db, ctx, course_id)
    if m.kind != "document" or m.file_id is None:
        raise NotFoundError("This module has no file")
    found = file_service.read(db, ctx.tenant_id, m.file_id)
    if found is None:
        raise NotFoundError("File not found")
    return found


def mark_done(db: Session, ctx: AuthContext, course_id: uuid.UUID, module_id: uuid.UUID) -> dict[str, Any]:
    _course(db, ctx, course_id)
    m = _module(db, ctx, course_id, module_id)
    if m.status != "active":
        raise NotFoundError("Module not found")
    e = _learner_enrolment(db, ctx, course_id)
    if e is None or e.status not in ("enrolled", "in_progress"):
        raise ConflictError("Enrol in the course to record progress", code="not_enrolled")
    try:
        with db.begin_nested():
            db.add(ModuleProgress(tenant_id=ctx.tenant_id, enrolment_id=e.id, module_id=m.id))
            db.flush()
    except IntegrityError:
        pass  # already done: idempotent
    sync_progress(db, e)
    db.commit()
    return list_modules(db, ctx, course_id)


def sync_progress(db: Session, e: Enrolment) -> None:
    """Enrolment progress = share of required modules done (only when the course has modules)."""
    required = [m.id for m in _modules(db, e.course_id) if m.required]
    if not required:
        return
    done = (
        db.scalar(
            select(func.count())
            .select_from(ModuleProgress)
            .where(ModuleProgress.enrolment_id == e.id, ModuleProgress.module_id.in_(required))
        )
        or 0
    )
    pct = round(100 * done / len(required))
    if e.status in ("enrolled", "in_progress"):
        # 100 is reserved for completion, which needs the explicit step (or a passed assessment).
        e.progress = min(pct, 99)
        if pct > 0:
            e.status = "in_progress"


def missing_required(db: Session, e: Enrolment) -> int:
    required = [m.id for m in _modules(db, e.course_id) if m.required]
    if not required:
        return 0
    done = (
        db.scalar(
            select(func.count())
            .select_from(ModuleProgress)
            .where(ModuleProgress.enrolment_id == e.id, ModuleProgress.module_id.in_(required))
        )
        or 0
    )
    return len(required) - done
