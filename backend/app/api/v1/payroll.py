"""Payroll configuration, salary configurations, pay periods, runs, payments, adjustments
and payslips. Salary and payroll data is restricted to payroll permissions; employees see
only their own payslips."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Response, status

from app.api.deps import DB, Auth, require, require_any, require_feature
from app.api.v1.attendance import csv_response
from app.billing.features import PAYROLL
from app.core.http import file_response
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.payroll import (
    AdjustmentOut,
    AdjustmentWrite,
    PayComponentOut,
    PayComponentUpdate,
    PayComponentWrite,
    PaymentRecord,
    PayrollSettingsOut,
    PayrollSettingsWrite,
    PayslipOut,
    PayslipSummary,
    PeriodCreate,
    PeriodOut,
    RunAction,
    RunItemDetail,
    RunItemOut,
    RunOut,
    SalaryConfigurationOut,
    SalaryConfigurationWrite,
    StatutoryDeclaration,
)
from app.schemas.time import ApprovalOut
from app.services import payroll_service as svc
from app.services import payslip_pdf as payslip_pdf_service

P = Perm
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]

router = APIRouter(
    prefix="/payroll",
    tags=["payroll"],
    dependencies=[Depends(require_feature(PAYROLL)), Depends(require(P.PAYROLL_READ))],
)
write = [Depends(require_feature(PAYROLL, write=True))]
configure = [Depends(require(P.PAYROLL_CONFIGURE)), *write]
process = [Depends(require(P.PAYROLL_PROCESS)), *write]


@router.get("/settings", response_model=PayrollSettingsOut)
def get_settings(db: DB, ctx: Auth):
    return svc.get_settings_out(db, ctx)


@router.put("/settings", response_model=PayrollSettingsOut, dependencies=configure)
def save_settings(body: PayrollSettingsWrite, db: DB, ctx: Auth):
    return svc.save_settings(db, ctx, body)


@router.get("/components", response_model=list[PayComponentOut])
def list_components(db: DB, ctx: Auth):
    return svc.list_components(db, ctx)


@router.post("/components", response_model=PayComponentOut, status_code=status.HTTP_201_CREATED, dependencies=configure)
def create_component(body: PayComponentWrite, db: DB, ctx: Auth):
    return svc.create_component(db, ctx, body)


@router.patch("/components/{component_id}", response_model=PayComponentOut, dependencies=configure)
def update_component(component_id: uuid.UUID, body: PayComponentUpdate, db: DB, ctx: Auth):
    return svc.update_component(db, ctx, component_id, body)


@router.get("/salaries/{employee_id}", response_model=list[SalaryConfigurationOut])
def list_salary(employee_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.list_salary(db, ctx, employee_id)


@router.post(
    "/salaries", response_model=SalaryConfigurationOut, status_code=status.HTTP_201_CREATED, dependencies=configure
)
def create_salary(body: SalaryConfigurationWrite, db: DB, ctx: Auth):
    return svc.create_salary(db, ctx, body)


@router.delete("/salaries/{config_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=configure)
def delete_salary(config_id: uuid.UUID, db: DB, ctx: Auth):
    svc.delete_salary(db, ctx, config_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/periods", response_model=list[PeriodOut])
def list_periods(db: DB, ctx: Auth):
    return svc.list_periods(db, ctx)


@router.post("/periods", response_model=PeriodOut, status_code=status.HTTP_201_CREATED, dependencies=process)
def create_period(body: PeriodCreate, db: DB, ctx: Auth):
    return svc.create_period(db, ctx, body)


@router.post("/periods/{period_id}/statutory", response_model=PeriodOut, dependencies=configure)
def declare_statutory(period_id: uuid.UUID, body: StatutoryDeclaration, db: DB, ctx: Auth):
    """Declare (audited) that statutory deductions for the period are handled outside ConnectHiveCRM."""
    return svc.declare_statutory(db, ctx, period_id, body)


@router.get("/runs", response_model=Page[RunOut])
def list_runs(db: DB, ctx: Auth, page: PageNo = 1, page_size: PageSize = 25):
    return svc.list_runs(db, ctx, page=page, page_size=page_size)


@router.post("/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED, dependencies=process)
def create_run(db: DB, ctx: Auth, period_id: Annotated[uuid.UUID, Body(embed=True)]):
    return svc.create_run(db, ctx, period_id)


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_run(db, ctx, run_id)


@router.post("/runs/{run_id}/calculate", response_model=RunOut, dependencies=process)
def calculate(run_id: uuid.UUID, db: DB, ctx: Auth, body: RunAction | None = None):
    return svc.start_calculation(db, ctx, run_id, body or RunAction())


@router.post("/runs/{run_id}/submit", response_model=RunOut, dependencies=process)
def submit(run_id: uuid.UUID, db: DB, ctx: Auth, body: RunAction | None = None):
    return svc.submit(db, ctx, run_id, body or RunAction())


@router.post(
    "/runs/{run_id}/approve", response_model=RunOut, dependencies=[Depends(require(P.PAYROLL_APPROVE)), *write]
)
def approve(run_id: uuid.UUID, db: DB, ctx: Auth, body: RunAction | None = None):
    return svc.approve(db, ctx, run_id, body or RunAction())


@router.post("/runs/{run_id}/cancel", response_model=RunOut, dependencies=process)
def cancel(run_id: uuid.UUID, db: DB, ctx: Auth, body: RunAction | None = None):
    return svc.cancel(db, ctx, run_id, body or RunAction())


@router.get("/runs/{run_id}/items", response_model=Page[RunItemOut])
def list_items(
    run_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    status: Annotated[str | None, Query(pattern=r"^(ok|warning|error)$")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    return svc.list_items(db, ctx, run_id, status=status, q=q, page=page, page_size=page_size)


@router.get("/runs/{run_id}/history", response_model=list[ApprovalOut])
def run_history(run_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.history(db, ctx, run_id)


@router.post("/runs/{run_id}/payments", response_model=RunOut, dependencies=process)
def record_payment(run_id: uuid.UUID, body: PaymentRecord, db: DB, ctx: Auth):
    """Record a payment outcome reported by the company's bank or provider (no money is moved)."""
    return svc.record_payment(db, ctx, run_id, body)


@router.get("/runs/{run_id}/export.csv")
def export_run(run_id: uuid.UUID, db: DB, ctx: Auth):
    rows = svc.export_run(db, ctx, run_id)
    response = csv_response(f"payroll-{run_id}.csv", rows)
    svc.record_export(db, ctx, run_id)
    return response


@router.get("/items/{item_id}", response_model=RunItemDetail)
def get_item(item_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_item(db, ctx, item_id)


@router.get("/adjustments", response_model=list[AdjustmentOut])
def list_adjustments(db: DB, ctx: Auth, period_id: uuid.UUID | None = None):
    return svc.list_adjustments(db, ctx, period_id)


@router.post("/adjustments", response_model=AdjustmentOut, status_code=status.HTTP_201_CREATED, dependencies=process)
def create_adjustment(body: AdjustmentWrite, db: DB, ctx: Auth):
    return svc.create_adjustment(db, ctx, body)


@router.post("/adjustments/{adjustment_id}/cancel", response_model=AdjustmentOut, dependencies=process)
def cancel_adjustment(adjustment_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.cancel_adjustment(db, ctx, adjustment_id)


# --- Payslips ---------------------------------------------------------------------------

payslips = APIRouter(
    prefix="/payslips",
    tags=["payslips"],
    dependencies=[Depends(require_feature(PAYROLL)), Depends(require_any(P.PAYSLIPS_READ_SELF, P.PAYSLIPS_READ_ALL))],
)


@payslips.get("/mine", response_model=list[PayslipSummary])
def my_payslips(db: DB, ctx: Auth, year: Annotated[int | None, Query(ge=2000, le=2100)] = None):
    return svc.list_payslips(db, ctx, mine=True, year=year)


@payslips.get("", response_model=list[PayslipSummary], dependencies=[Depends(require(P.PAYSLIPS_READ_ALL))])
def all_payslips(db: DB, ctx: Auth, run_id: uuid.UUID | None = None, employee_id: uuid.UUID | None = None):
    return svc.list_payslips(db, ctx, mine=False, run_id=run_id, employee_id=employee_id)


@payslips.get("/{payslip_id}", response_model=PayslipOut)
def get_payslip(payslip_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_payslip(db, ctx, payslip_id)


@payslips.get("/{payslip_id}/pdf")
def payslip_pdf(payslip_id: uuid.UUID, db: DB, ctx: Auth):
    """The issued payslip as a server-generated PDF (own payslip, or payslips:read:all — audited).
    Rendered from the frozen content of the approved run; never recalculated."""
    p = svc.get_payslip(db, ctx, payslip_id)
    data = payslip_pdf_service.render(p.number, p.content, p.statutory_note, p.payment_status)
    return file_response(data, "application/pdf", f"payslip-{p.number}.pdf")


@payslips.get("/{payslip_id}/download")
def download_payslip(payslip_id: uuid.UUID, db: DB, ctx: Auth):
    """A printable HTML copy of an issued payslip (own payslip, or payslips:read:all)."""
    html, filename = svc.payslip_html(db, ctx, payslip_id)
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )
