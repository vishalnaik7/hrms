"""Phase 19, batch 4: bank salary files and GL journal export (payroll feature).

Permission checks are in the services: ``payroll:configure`` for formats and mappings,
``payroll:process`` to prepare files and export journals, ``payroll:approve`` to approve files
(maker and checker must differ).
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_any, require_feature
from app.billing.features import PAYROLL
from app.core.http import file_response, plain_json
from app.core.permissions import Perm
from app.services import bank_file_service as bank
from app.services import gl_journal_service as gl

router = APIRouter(
    prefix="/payroll",
    tags=["payroll exports"],
    dependencies=[
        Depends(require_feature(PAYROLL)),
        Depends(require_any(Perm.PAYROLL_PROCESS, Perm.PAYROLL_APPROVE, Perm.PAYROLL_CONFIGURE)),
    ],
)
write = [Depends(require_feature(PAYROLL, write=True))]


class FormatIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    columns: list[str] = Field(min_length=1, max_length=20)
    delimiter: str = Field(min_length=1, max_length=2)
    header: bool = True
    date_format: str = "%Y-%m-%d"
    decimals: int = Field(default=2, ge=0, le=3)
    debit_account_hint: str | None = Field(default=None, max_length=4)
    status: Literal["active", "archived"] = "active"


class PrepareIn(BaseModel):
    run_id: uuid.UUID
    format_id: uuid.UUID
    value_date: date


class DecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class MappingIn(BaseModel):
    line_type: Literal["earning", "deduction", "employer_expense", "employer_liability", "net_pay"]
    component_code: str | None = Field(default=None, max_length=40)
    account_code: str = Field(min_length=1, max_length=40)
    account_name: str = Field(min_length=2, max_length=120)
    split_by: Literal["none", "department", "cost_center"] = "none"


class ExportIn(BaseModel):
    run_id: uuid.UUID
    posting_date: date | None = None


RunFilter = Annotated[uuid.UUID | None, Query()]


# --- bank files --------------------------------------------------------------------------------


@router.get("/bank-file-formats/fields")
def format_fields(ctx: Auth):
    return plain_json(bank.fields())


@router.get("/bank-file-formats")
def list_formats(db: DB, ctx: Auth):
    return plain_json(bank.list_formats(db, ctx))


@router.post("/bank-file-formats", status_code=status.HTTP_201_CREATED, dependencies=write)
def create_format(body: FormatIn, db: DB, ctx: Auth):
    return plain_json(bank.save_format(db, ctx, body.model_dump()))


@router.put("/bank-file-formats/{format_id}", dependencies=write)
def update_format(format_id: uuid.UUID, body: FormatIn, db: DB, ctx: Auth):
    return plain_json(bank.save_format(db, ctx, body.model_dump(), format_id))


@router.get("/bank-files")
def list_files(db: DB, ctx: Auth, run_id: RunFilter = None):
    return plain_json(bank.list_files(db, ctx, run_id))


@router.post("/bank-files", status_code=status.HTTP_201_CREATED, dependencies=write)
def prepare_file(body: PrepareIn, db: DB, ctx: Auth):
    return plain_json(bank.prepare(db, ctx, run_id=body.run_id, format_id=body.format_id, value_date=body.value_date))


@router.get("/bank-files/{file_id}")
def get_file(file_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(bank.get(db, ctx, file_id))


@router.post("/bank-files/{file_id}/decision", dependencies=write)
def decide_file(file_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return plain_json(bank.decide(db, ctx, file_id, approve=body.approve, comment=body.comment))


@router.post("/bank-files/{file_id}/cancel", dependencies=write)
def cancel_file(file_id: uuid.UUID, body: ReasonIn, db: DB, ctx: Auth):
    return plain_json(bank.cancel(db, ctx, file_id, body.reason))


@router.get("/bank-files/{file_id}/download")
def download_file(file_id: uuid.UUID, db: DB, ctx: Auth):
    content, name = bank.download(db, ctx, file_id)
    return file_response(content, "text/csv; charset=utf-8", name)


# --- GL ----------------------------------------------------------------------------------------


@router.get("/gl/mappings")
def list_mappings(db: DB, ctx: Auth):
    return plain_json(gl.list_mappings(db, ctx))


@router.post("/gl/mappings", status_code=status.HTTP_201_CREATED, dependencies=write)
def create_mapping(body: MappingIn, db: DB, ctx: Auth):
    return plain_json(gl.save_mapping(db, ctx, body.model_dump()))


@router.put("/gl/mappings/{mapping_id}", dependencies=write)
def update_mapping(mapping_id: uuid.UUID, body: MappingIn, db: DB, ctx: Auth):
    return plain_json(gl.save_mapping(db, ctx, body.model_dump(), mapping_id))


@router.delete("/gl/mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=write)
def delete_mapping(mapping_id: uuid.UUID, db: DB, ctx: Auth) -> None:
    gl.delete_mapping(db, ctx, mapping_id)


@router.get("/gl/preview/{run_id}")
def preview_journal(run_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(gl.preview(db, ctx, run_id))


@router.get("/gl/journals")
def list_journals(db: DB, ctx: Auth, run_id: RunFilter = None):
    return plain_json(gl.list_journals(db, ctx, run_id))


@router.post("/gl/journals", status_code=status.HTTP_201_CREATED, dependencies=write)
def export_journal(body: ExportIn, db: DB, ctx: Auth):
    return plain_json(gl.export(db, ctx, body.run_id, body.posting_date))


@router.get("/gl/journals/{journal_id}")
def get_journal(journal_id: uuid.UUID, db: DB, ctx: Auth):
    return plain_json(gl.get(db, ctx, journal_id))


@router.get("/gl/journals/{journal_id}/download")
def download_journal(journal_id: uuid.UUID, db: DB, ctx: Auth):
    content, name = gl.download(db, ctx, journal_id)
    return file_response(content, "text/csv; charset=utf-8", name)


@router.post("/gl/journals/{journal_id}/void", dependencies=write)
def void_journal(journal_id: uuid.UUID, body: ReasonIn, db: DB, ctx: Auth):
    return plain_json(gl.void(db, ctx, journal_id, body.reason))
