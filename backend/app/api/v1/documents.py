"""Employee documents and document categories."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status

from app.api.deps import DB, Auth, AuthContext, require, require_feature
from app.billing.features import EMPLOYEE_DOCUMENTS
from app.core.config import get_settings
from app.core.errors import PayloadTooLargeError
from app.core.permissions import Perm
from app.schemas.document import CategoryOut, CategoryUpdate, CategoryWrite, DocumentOut, DocumentUpdate, DownloadLink
from app.services import document_service
from app.tenancy.resolver import TenantHost

router = APIRouter(tags=["documents"])
FEATURE = [Depends(require_feature(EMPLOYEE_DOCUMENTS))]
WRITE = [Depends(require_feature(EMPLOYEE_DOCUMENTS, write=True))]
Manager = Annotated[AuthContext, Depends(require(Perm.DOCUMENTS_MANAGE))]


@router.get("/documents/categories", response_model=list[CategoryOut], dependencies=FEATURE)
def list_categories(db: DB, ctx: Auth):
    return document_service.list_categories(db, ctx)


@router.post(
    "/documents/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE
)
def create_category(body: CategoryWrite, db: DB, ctx: Manager):
    return document_service.create_category(db, ctx, body)


@router.patch("/documents/categories/{category_id}", response_model=CategoryOut, dependencies=WRITE)
def update_category(category_id: uuid.UUID, body: CategoryUpdate, db: DB, ctx: Manager):
    return document_service.update_category(db, ctx, category_id, body)


@router.get("/employees/{employee_id}/documents", response_model=list[DocumentOut], dependencies=FEATURE)
def list_documents(employee_id: uuid.UUID, db: DB, ctx: Auth, include_archived: bool = False):
    return document_service.list_documents(db, ctx, employee_id, include_archived=include_archived)


@router.post(
    "/employees/{employee_id}/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
)
async def upload_document(
    employee_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    file: Annotated[UploadFile, File()],
    category_id: Annotated[uuid.UUID, Form()],
    title: Annotated[str | None, Form(max_length=200)] = None,
):
    """PDF, PNG, JPEG, WebP, DOCX or XLSX up to 10 MB, checked by content."""
    limit = get_settings().document_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The file must be at most {limit // (1024 * 1024)} MB")
    return document_service.upload(
        db, ctx, employee_id, data=data, filename=file.filename, category_id=category_id, title=title
    )


@router.get("/documents/{document_id}", response_model=DocumentOut, dependencies=FEATURE)
def get_document(document_id: uuid.UUID, db: DB, ctx: Auth):
    return document_service.get_document(db, ctx, document_id)


@router.patch("/documents/{document_id}", response_model=DocumentOut, dependencies=WRITE)
def update_document(document_id: uuid.UUID, body: DocumentUpdate, db: DB, ctx: Auth):
    """Rename, recategorise, add notes or an expiry date, or record a review."""
    return document_service.update(db, ctx, document_id, body)


@router.post("/documents/{document_id}/archive", response_model=DocumentOut, dependencies=WRITE)
def archive_document(document_id: uuid.UUID, db: DB, ctx: Auth):
    return document_service.archive(db, ctx, document_id)


@router.post("/documents/{document_id}/download", response_model=DownloadLink, dependencies=FEATURE)
def download_link(document_id: uuid.UUID, db: DB, ctx: Auth):
    """A signed link valid for a few minutes. The file itself is never publicly addressable."""
    return document_service.create_download_link(db, ctx, document_id)


@router.get("/documents/download/{token}", response_class=Response)
def download(token: str, db: DB, host: TenantHost) -> Response:
    """Serve a signed link (opened by the browser, so it carries no bearer token)."""
    assert host.tenant_id is not None
    content, content_type, filename = document_service.resolve_download(db, host.tenant_id, token)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
