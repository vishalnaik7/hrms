import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import DB, Auth, AuthContext, require, require_any, require_feature
from app.billing.features import EMPLOYEE_DIRECTORY
from app.core.config import get_settings
from app.core.csv_safe import stream_csv
from app.core.errors import NotFoundError, PayloadTooLargeError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.employee import (
    ActivityEntry,
    EmployeeCreate,
    EmployeeFilters,
    EmployeeListItem,
    EmployeeOut,
    EmployeeSelfUpdate,
    EmployeeUpdate,
)
from app.services import employee_service

# Every endpoint needs the employee-directory feature; writes also need a subscription
# state that allows changes (not grace, cancelled or expired).
router = APIRouter(prefix="/employees", tags=["employees"], dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))])
WRITE = [Depends(require_feature(EMPLOYEE_DIRECTORY, write=True))]


@router.get("", response_model=Page[EmployeeListItem])
def list_employees(
    filters: Annotated[EmployeeFilters, Query()],
    db: DB,
    ctx: Annotated[AuthContext, Depends(require_any(Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_READ_TEAM))],
) -> Page[EmployeeListItem]:
    return employee_service.list_employees(db, ctx, filters)


@router.get("/export.csv", response_class=StreamingResponse)
def export_employees(
    filters: Annotated[EmployeeFilters, Query()],
    db: DB,
    ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_EXPORT))],
) -> StreamingResponse:
    """The caller's visible directory with the current filters, as CSV (directory fields only,
    formula-safe). Streamed in batches; nothing is stored on the server."""
    employee_service.record_export(db, ctx, filters)
    return StreamingResponse(
        stream_csv(employee_service.EXPORT_COLUMNS, employee_service.export_rows(db, ctx, filters)),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="employees.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/me", response_model=EmployeeOut)
def get_my_record(db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_READ_SELF))]) -> EmployeeOut:
    if ctx.employee_id is None:
        raise NotFoundError("Your account is not linked to an employee record")
    return employee_service.get_employee(db, ctx, ctx.employee_id)


@router.patch("/me", response_model=EmployeeOut, dependencies=WRITE)
def update_my_record(
    body: EmployeeSelfUpdate, db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_UPDATE_SELF))]
) -> EmployeeOut:
    return employee_service.update_self(db, ctx, body)


@router.get("/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: uuid.UUID, db: DB, ctx: Auth) -> EmployeeOut:
    return employee_service.get_employee(db, ctx, employee_id)


@router.post("", response_model=EmployeeOut, status_code=status.HTTP_201_CREATED, dependencies=WRITE)
def create_employee(
    body: EmployeeCreate, db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_CREATE))]
) -> EmployeeOut:
    return employee_service.create_employee(db, ctx, body)


@router.patch("/{employee_id}", response_model=EmployeeOut, dependencies=WRITE)
def update_employee(
    employee_id: uuid.UUID,
    body: EmployeeUpdate,
    db: DB,
    ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_UPDATE))],
) -> EmployeeOut:
    return employee_service.update_employee(db, ctx, employee_id, body)


@router.delete("/{employee_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=WRITE)
def archive_employee(
    employee_id: uuid.UUID, db: DB, ctx: Annotated[AuthContext, Depends(require(Perm.EMPLOYEES_DELETE))]
) -> Response:
    employee_service.archive_employee(db, ctx, employee_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{employee_id}/activity", response_model=list[ActivityEntry])
def employee_activity(employee_id: uuid.UUID, db: DB, ctx: Auth) -> list[ActivityEntry]:
    """Recent changes to this employee and their documents, onboarding and offboarding."""
    return employee_service.activity(db, ctx, employee_id)


@router.get("/{employee_id}/photo", response_class=Response)
def get_photo(employee_id: uuid.UUID, db: DB, ctx: Auth) -> Response:
    data, content_type = employee_service.read_photo(db, ctx, employee_id)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/{employee_id}/photo", response_model=EmployeeOut, dependencies=WRITE)
async def upload_photo(employee_id: uuid.UUID, db: DB, ctx: Auth, file: Annotated[UploadFile, File()]) -> EmployeeOut:
    """PNG, JPEG or WebP up to 2 MB (checked by content). HR for anyone; employees for themselves."""
    limit = get_settings().photo_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(f"The photo must be at most {limit // (1024 * 1024)} MB")
    return employee_service.upload_photo(db, ctx, employee_id, data, file.filename)


@router.delete("/{employee_id}/photo", response_model=EmployeeOut, dependencies=WRITE)
def remove_photo(employee_id: uuid.UUID, db: DB, ctx: Auth) -> EmployeeOut:
    return employee_service.remove_photo(db, ctx, employee_id)
