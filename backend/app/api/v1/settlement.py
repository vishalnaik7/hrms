"""Phase 3: employee loans, salary advances, arrears, exits and Full & Final settlement.

- ``/loans`` and ``/advances``: the same lifecycle over separate types, permissions and screens.
- ``/payroll/arrears``: arrears recalculated from approved payroll and paid through payroll.
- ``/exits`` and ``/clearances``: notice details on the offboarding record and no-dues clearance.
- ``/settlements``: Full & Final settlements, exit/settlement policies, gratuity and reports.
- ``/leave/encashment``: leave encashment policies and annual encashments.

Everything is under the payroll feature. Permissions are checked in the services; the routers
add the feature gates. The tenant always comes from the authenticated context, never the body.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import ValidationError

from app.api.deps import DB, Auth, require_feature
from app.billing.features import PAYROLL
from app.core.errors import PayloadTooLargeError, ValidationFailedError
from app.core.http import file_response
from app.schemas.settlement import (
    ArrearAction,
    ArrearBatchCreate,
    ArrearCreate,
    ArrearDecision,
    ArrearInclude,
    Cancellation,
    ClearanceDecision,
    Disbursement,
    EncashmentApprove,
    EncashmentPolicyWrite,
    EncashmentRequest,
    ExitDetails,
    GratuityApprove,
    GratuityRequest,
    ItemExemption,
    LoanApply,
    LoanDecision,
    LoanTypeWrite,
    LoanUpdate,
    ManualItem,
    PolicyDecision,
    Repayment,
    Restructure,
    Reversal,
    SchedulePreviewIn,
    SettlementAction,
    SettlementCalculate,
    SettlementCreate,
    SettlementPolicyWrite,
    SettlementReject,
)
from app.services import (
    arrears_service,
    encashment_service,
    exit_service,
    fnf_service,
    loan_service,
    report_exports,
    settlement_reports,
)

read_feature = [Depends(require_feature(PAYROLL))]
write_feature = [Depends(require_feature(PAYROLL, write=True))]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Fmt = Literal["csv", "xlsx", "pdf"]


# --- Loans and advances (one factory, two routers) -------------------------------------------


def _typed(data: LoanTypeWrite, kind: str) -> LoanTypeWrite:
    """The path decides the kind; validate again so an advance can never carry interest."""
    try:
        return LoanTypeWrite.model_validate({**data.model_dump(), "kind": kind})
    except ValidationError as e:
        raise ValidationFailedError(
            "; ".join(str(err["msg"]).removeprefix("Value error, ") for err in e.errors())
        ) from None


def _loan_router(kind: Literal["loan", "advance"], prefix: str, tag: str) -> APIRouter:
    r = APIRouter(prefix=prefix, tags=[tag], dependencies=read_feature)

    @r.get("/types")
    def list_types(db: DB, ctx: Auth, include_inactive: bool = False):
        return loan_service.list_types(db, ctx, kind, include_inactive=include_inactive)

    @r.post("/types", status_code=201, dependencies=write_feature)
    def create_type(data: LoanTypeWrite, db: DB, ctx: Auth):
        return loan_service.create_type(db, ctx, _typed(data, kind))

    @r.put("/types/{type_id}", dependencies=write_feature)
    def update_type(type_id: uuid.UUID, data: LoanTypeWrite, db: DB, ctx: Auth):
        return loan_service.update_type(db, ctx, type_id, _typed(data, kind))

    @r.post("/eligibility")
    def eligibility(data: LoanApply, db: DB, ctx: Auth):
        return loan_service.eligibility(db, ctx, kind, data)

    @r.post("/schedule-preview")
    def preview(data: SchedulePreviewIn, ctx: Auth):
        return loan_service.preview(data)

    @r.get("")
    def list_items(
        db: DB,
        ctx: Auth,
        status: str | None = None,
        employee_id: uuid.UUID | None = None,
        mine: bool = False,
        queue: bool = False,
        page: PageNo = 1,
        page_size: PageSize = 25,
    ):
        return loan_service.list_loans(
            db,
            ctx,
            kind,
            status=status,
            employee_id=employee_id,
            mine=mine,
            queue=queue,
            page=page,
            page_size=page_size,
        )

    @r.post("", status_code=201, dependencies=write_feature)
    def apply(data: LoanApply, db: DB, ctx: Auth):
        return loan_service.apply(db, ctx, kind, data)

    @r.get("/{loan_id}")
    def get(loan_id: uuid.UUID, db: DB, ctx: Auth):
        return loan_service.detail(db, ctx, kind, loan_id)

    @r.patch("/{loan_id}", dependencies=write_feature)
    def update(loan_id: uuid.UUID, data: LoanUpdate, db: DB, ctx: Auth):
        return loan_service.update(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/submit", dependencies=write_feature)
    def submit(loan_id: uuid.UUID, db: DB, ctx: Auth):
        return loan_service.submit(db, ctx, kind, loan_id)

    @r.post("/{loan_id}/decision", dependencies=write_feature)
    def decide(loan_id: uuid.UUID, data: LoanDecision, db: DB, ctx: Auth):
        return loan_service.decide(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/cancel", dependencies=write_feature)
    def cancel(loan_id: uuid.UUID, data: Cancellation, db: DB, ctx: Auth):
        return loan_service.cancel(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/documents", status_code=201, dependencies=write_feature)
    async def attach(
        loan_id: uuid.UUID,
        db: DB,
        ctx: Auth,
        file: Annotated[UploadFile, File()],
        note: Annotated[str | None, Form(max_length=500)] = None,
    ):
        """A PDF or image up to 5 MB, checked by content and virus-scanned."""
        data = await file.read(loan_service.MAX_DOC_BYTES + 1)
        if len(data) > loan_service.MAX_DOC_BYTES:
            raise PayloadTooLargeError("The file must be at most 5 MB")
        return loan_service.attach(db, ctx, kind, loan_id, data=data, filename=file.filename, note=note)

    @r.get("/{loan_id}/documents/{doc_id}")
    def document(loan_id: uuid.UUID, doc_id: uuid.UUID, db: DB, ctx: Auth):
        data, content_type, name = loan_service.document(db, ctx, kind, loan_id, doc_id)
        return file_response(data, content_type, name)

    @r.post("/{loan_id}/prepare", dependencies=write_feature)
    def prepare(loan_id: uuid.UUID, db: DB, ctx: Auth):
        return loan_service.prepare(db, ctx, kind, loan_id)

    @r.post("/{loan_id}/disbursement", dependencies=write_feature)
    def disburse(loan_id: uuid.UUID, data: Disbursement, db: DB, ctx: Auth):
        return loan_service.disburse(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/repayments", dependencies=write_feature)
    def repay(loan_id: uuid.UUID, data: Repayment, db: DB, ctx: Auth):
        return loan_service.repay(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/restructure", dependencies=write_feature)
    def restructure(loan_id: uuid.UUID, data: Restructure, db: DB, ctx: Auth):
        return loan_service.restructure(db, ctx, kind, loan_id, data)

    @r.post("/{loan_id}/reversals", dependencies=write_feature)
    def reverse(loan_id: uuid.UUID, data: Reversal, db: DB, ctx: Auth):
        return loan_service.reverse(db, ctx, kind, loan_id, data)

    return r


loans = _loan_router("loan", "/loans", "employee loans")
advances = _loan_router("advance", "/advances", "salary advances")


# --- Arrears ---------------------------------------------------------------------------------

arrears = APIRouter(prefix="/payroll/arrears", tags=["salary arrears"], dependencies=read_feature)


@arrears.get("")
def list_arrears(
    db: DB,
    ctx: Auth,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return arrears_service.list_arrears(
        db, ctx, status=status, employee_id=employee_id, batch_id=batch_id, page=page, page_size=page_size
    )


@arrears.post("", status_code=201, dependencies=write_feature)
def create_arrear(data: ArrearCreate, db: DB, ctx: Auth):
    return arrears_service.create(db, ctx, data)


@arrears.post("/batches", status_code=202, dependencies=write_feature)
def create_batch(data: ArrearBatchCreate, db: DB, ctx: Auth):
    return arrears_service.create_batch(db, ctx, data)


@arrears.get("/batches/{batch_id}")
def get_batch(batch_id: uuid.UUID, db: DB, ctx: Auth):
    return arrears_service.get_batch(db, ctx, batch_id)


@arrears.get("/{arrear_id}")
def get_arrear(arrear_id: uuid.UUID, db: DB, ctx: Auth):
    return arrears_service.get(db, ctx, arrear_id)


@arrears.post("/{arrear_id}/recalculate", dependencies=write_feature)
def recalculate_arrear(arrear_id: uuid.UUID, db: DB, ctx: Auth):
    return arrears_service.recalculate(db, ctx, arrear_id)


@arrears.post("/{arrear_id}/validate", dependencies=write_feature)
def validate_arrear(arrear_id: uuid.UUID, data: ArrearAction, db: DB, ctx: Auth):
    return arrears_service.validate(db, ctx, arrear_id, data)


@arrears.post("/{arrear_id}/submit", dependencies=write_feature)
def submit_arrear(arrear_id: uuid.UUID, data: ArrearAction, db: DB, ctx: Auth):
    return arrears_service.submit(db, ctx, arrear_id, data)


@arrears.post("/{arrear_id}/decision", dependencies=write_feature)
def decide_arrear(arrear_id: uuid.UUID, data: ArrearDecision, db: DB, ctx: Auth):
    return arrears_service.decide(db, ctx, arrear_id, data)


@arrears.post("/{arrear_id}/include", dependencies=write_feature)
def include_arrear(arrear_id: uuid.UUID, data: ArrearInclude, db: DB, ctx: Auth):
    return arrears_service.include(db, ctx, arrear_id, data)


@arrears.post("/{arrear_id}/cancel", dependencies=write_feature)
def cancel_arrear(arrear_id: uuid.UUID, data: ArrearAction, db: DB, ctx: Auth):
    return arrears_service.cancel(db, ctx, arrear_id, data)


# --- Exits and clearances --------------------------------------------------------------------

exits = APIRouter(prefix="/exits", tags=["exits"], dependencies=read_feature)


@exits.get("/{record_id}")
def get_exit(record_id: uuid.UUID, db: DB, ctx: Auth):
    return exit_service.get_exit(db, ctx, record_id)


@exits.patch("/{record_id}", dependencies=write_feature)
def update_exit(record_id: uuid.UUID, data: ExitDetails, db: DB, ctx: Auth):
    return exit_service.update_exit(db, ctx, record_id, data)


@exits.post("/{record_id}/clearances", dependencies=write_feature)
def generate_clearances(record_id: uuid.UUID, db: DB, ctx: Auth):
    return exit_service.generate_clearances(db, ctx, record_id)


clearances = APIRouter(prefix="/clearances", tags=["exits"], dependencies=read_feature)


@clearances.get("")
def list_clearances(
    db: DB, ctx: Auth, record_id: uuid.UUID | None = None, mine: bool = False, status: str | None = None
):
    return exit_service.list_clearances(db, ctx, record_id=record_id, mine=mine, status=status)


@clearances.post("/{clearance_id}/decision", dependencies=write_feature)
def decide_clearance(clearance_id: uuid.UUID, data: ClearanceDecision, db: DB, ctx: Auth):
    return exit_service.decide_clearance(db, ctx, clearance_id, data)


# --- Settlements -----------------------------------------------------------------------------

settlements = APIRouter(prefix="/settlements", tags=["full and final settlement"], dependencies=read_feature)


@settlements.get("/policies")
def list_policies(db: DB, ctx: Auth):
    return exit_service.list_policies(db, ctx)


@settlements.post("/policies", status_code=201, dependencies=write_feature)
def create_policy(data: SettlementPolicyWrite, db: DB, ctx: Auth):
    return exit_service.create_policy(db, ctx, data)


@settlements.put("/policies/{policy_id}", dependencies=write_feature)
def update_policy(policy_id: uuid.UUID, data: SettlementPolicyWrite, db: DB, ctx: Auth):
    return exit_service.update_policy(db, ctx, policy_id, data)


@settlements.post("/policies/{policy_id}/submit", dependencies=write_feature)
def submit_policy(policy_id: uuid.UUID, db: DB, ctx: Auth):
    return exit_service.submit_policy(db, ctx, policy_id)


@settlements.post("/policies/{policy_id}/decision", dependencies=write_feature)
def decide_policy(policy_id: uuid.UUID, data: PolicyDecision, db: DB, ctx: Auth):
    return exit_service.decide_policy(db, ctx, policy_id, data)


@settlements.post("/gratuity", status_code=201, dependencies=write_feature)
def calculate_gratuity(data: GratuityRequest, db: DB, ctx: Auth):
    return encashment_service.calculate_gratuity(db, ctx, data)


@settlements.get("/gratuity")
def list_gratuity(employee_id: uuid.UUID, db: DB, ctx: Auth):
    return encashment_service.list_gratuity(db, ctx, employee_id)


@settlements.post("/gratuity/{calc_id}/approve", dependencies=write_feature)
def approve_gratuity(calc_id: uuid.UUID, data: GratuityApprove, db: DB, ctx: Auth):
    return encashment_service.approve_gratuity(db, ctx, calc_id, data)


@settlements.get("/reports/{report}")
def report(
    report: settlement_reports.ReportName,
    db: DB,
    ctx: Auth,
    format: Fmt | None = None,
    overdue_days: Annotated[int, Query(ge=0, le=3650)] = 30,
):
    """Loan register and outstanding balances, recoveries, advances, arrears, pending and paid
    settlements, gratuity and leave encashment registers. ``format`` downloads the report."""
    columns, rows = settlement_reports.rows(db, ctx, report, overdue_days=overdue_days)
    if format is None:
        return {"columns": columns, "rows": rows[:1000], "total": len(rows)}
    data, _ = report_exports.write(format, settlement_reports.TITLES[report], columns, rows, 50000)
    return file_response(data, report_exports.CONTENT_TYPES[format], f"{report}.{format}")


@settlements.get("/mine")
def my_settlements(db: DB, ctx: Auth):
    return fnf_service.mine(db, ctx)


@settlements.get("")
def list_settlements(
    db: DB,
    ctx: Auth,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    overdue_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return fnf_service.list_settlements(
        db, ctx, status=status, employee_id=employee_id, overdue_days=overdue_days, page=page, page_size=page_size
    )


@settlements.post("", status_code=201, dependencies=write_feature)
def create_settlement(data: SettlementCreate, db: DB, ctx: Auth):
    return fnf_service.create(db, ctx, data)


@settlements.get("/{sid}")
def get_settlement(sid: uuid.UUID, db: DB, ctx: Auth):
    return fnf_service.get(db, ctx, sid)


@settlements.get("/{sid}/statement")
def statement(sid: uuid.UUID, db: DB, ctx: Auth):
    data, name = fnf_service.statement_pdf(db, ctx, sid)
    return file_response(data, "application/pdf", name)


@settlements.post("/{sid}/calculate", dependencies=write_feature)
def calculate_settlement(sid: uuid.UUID, data: SettlementCalculate, db: DB, ctx: Auth):
    return fnf_service.calculate(db, ctx, sid, data)


@settlements.post("/{sid}/items", status_code=201, dependencies=write_feature)
def add_item(sid: uuid.UUID, data: ManualItem, db: DB, ctx: Auth):
    return fnf_service.add_item(db, ctx, sid, data)


@settlements.delete("/{sid}/items/{item_id}", dependencies=write_feature)
def remove_item(sid: uuid.UUID, item_id: uuid.UUID, db: DB, ctx: Auth):
    return fnf_service.remove_item(db, ctx, sid, item_id)


@settlements.post("/{sid}/items/{item_id}/exemption", dependencies=write_feature)
def set_exemption(sid: uuid.UUID, item_id: uuid.UUID, data: ItemExemption, db: DB, ctx: Auth):
    return fnf_service.set_exemption(db, ctx, sid, item_id, data)


@settlements.post("/{sid}/hr-review", dependencies=write_feature)
def hr_review(sid: uuid.UUID, data: SettlementAction, db: DB, ctx: Auth):
    return fnf_service.hr_review(db, ctx, sid, data)


@settlements.post("/{sid}/finance-approval", dependencies=write_feature)
def finance_approve(sid: uuid.UUID, data: SettlementAction, db: DB, ctx: Auth):
    return fnf_service.finance_approve(db, ctx, sid, data)


@settlements.post("/{sid}/approve", dependencies=write_feature)
def approve_settlement(sid: uuid.UUID, data: SettlementAction, db: DB, ctx: Auth):
    return fnf_service.approve(db, ctx, sid, data)


@settlements.post("/{sid}/reject", dependencies=write_feature)
def reject_settlement(sid: uuid.UUID, data: SettlementReject, db: DB, ctx: Auth):
    return fnf_service.reject(db, ctx, sid, data)


@settlements.post("/{sid}/reopen", dependencies=write_feature)
def reopen_settlement(sid: uuid.UUID, data: SettlementReject, db: DB, ctx: Auth):
    return fnf_service.reopen(db, ctx, sid, data)


@settlements.post("/{sid}/cancel", dependencies=write_feature)
def cancel_settlement(sid: uuid.UUID, data: SettlementReject, db: DB, ctx: Auth):
    return fnf_service.cancel(db, ctx, sid, data)


@settlements.post("/{sid}/close", dependencies=write_feature)
def close_settlement(sid: uuid.UUID, data: SettlementAction, db: DB, ctx: Auth):
    return fnf_service.close(db, ctx, sid, data)


# --- Leave encashment ------------------------------------------------------------------------

encashment = APIRouter(prefix="/leave/encashment", tags=["leave encashment"], dependencies=read_feature)


@encashment.get("/policies")
def list_encashment_policies(db: DB, ctx: Auth):
    return encashment_service.list_policies(db, ctx)


@encashment.post("/policies", status_code=201, dependencies=write_feature)
def create_encashment_policy(data: EncashmentPolicyWrite, db: DB, ctx: Auth):
    return encashment_service.create_policy(db, ctx, data)


@encashment.post("/policies/{policy_id}/submit", dependencies=write_feature)
def submit_encashment_policy(policy_id: uuid.UUID, db: DB, ctx: Auth):
    return encashment_service.submit_policy(db, ctx, policy_id)


@encashment.post("/policies/{policy_id}/decision", dependencies=write_feature)
def decide_encashment_policy(policy_id: uuid.UUID, data: PolicyDecision, db: DB, ctx: Auth):
    return encashment_service.decide_policy(db, ctx, policy_id, data)


@encashment.get("")
def list_encashments(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None, status: str | None = None):
    return encashment_service.list_encashments(db, ctx, employee_id=employee_id, status=status)


@encashment.post("", status_code=201, dependencies=write_feature)
def request_encashment(data: EncashmentRequest, db: DB, ctx: Auth):
    return encashment_service.request(db, ctx, data)


@encashment.post("/{enc_id}/approve", dependencies=write_feature)
def approve_encashment(enc_id: uuid.UUID, data: EncashmentApprove, db: DB, ctx: Auth):
    return encashment_service.approve(db, ctx, enc_id, data)


@encashment.post("/{enc_id}/reverse", dependencies=write_feature)
def reverse_encashment(enc_id: uuid.UUID, data: SettlementReject, db: DB, ctx: Auth):
    return encashment_service.reverse(db, ctx, enc_id, data.reason)
