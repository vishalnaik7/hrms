"""Payroll: settings, pay components, salary configurations, pay periods, runs, approval,
locking, adjustments, payment recording and payslips.

Run lifecycle::

    draft ──calculate──▶ processing ──▶ needs_review ──submit──▶ pending_approval ──approve──▶ approved
                              │              ▲  (warnings acknowledged; errors block)          │
                              ▼              └── recalculate ◀──────────────┘                     ▼
                           failed                                                     payment_processing ─▶ paid
    draft / needs_review / pending_approval / failed ──cancel──▶ cancelled

Rules:
- One live run per period (partial unique index); a new run needs the previous one cancelled
  or failed. Processing takes an advisory lock per run and works in bounded batches (the
  worker continues large runs), committing per batch so it can resume.
- Amounts come only from ``payroll_engine`` (Decimal, deterministic). Each item stores its
  inputs and their hash. Nothing is estimated by an LLM.
- Approval requires ``payroll:approve`` and a different user from the one who calculated or
  submitted the run, zero errors, unchanged inputs since calculation, and — because
  ConnectHiveCRM calculates no statutory deductions — an explicit, audited declaration on
  the pay period that statutory deductions are calculated and filed outside the product.
  Statutory components always make an item an error, so they block approval.
- Approved runs are locked: items are never edited; later changes are adjustments applied in
  a later period. Approval does not mean payment: payment outcomes are recorded manually
  (ConnectHiveCRM moves no money) and a run is ``paid`` only when every item is recorded paid.
- Payslips are issued only for approved runs and state that statutory deductions were not
  calculated by ConnectHiveCRM.
"""

import calendar
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.billing import entitlements
from app.billing.features import TAX_MANAGEMENT
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CompanyProfile,
    DailyAttendance,
    Department,
    Designation,
    Employee,
    EmployeeStatus,
    ExpenseClaim,
    LeaveRequest,
    LeaveType,
    OffboardingRecord,
    OvertimeRequest,
    PayComponent,
    PayrollAdjustment,
    PayrollPayment,
    PayrollPeriod,
    PayrollRun,
    PayrollRunApproval,
    PayrollRunItem,
    PayrollSettings,
    Payslip,
    SalaryComponentLine,
    SalaryConfiguration,
    StatutoryContribution,
    TenantMembership,
    User,
)
from app.models.payroll import RunStatus
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.payroll import (
    AdjustmentOut,
    AdjustmentWrite,
    ComponentRef,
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
    SalaryLineOut,
    StageApprovalOut,
    StatutoryDeclaration,
    UserRef,
)
from app.services import (
    approval_service,
    audit_service,
    notification_service,
    settlement_payroll,
    statutory_payroll,
    statutory_validation_service,
)
from app.services.attendance_service import leave_fraction
from app.services.payroll_engine import CALC_VERSION, Adjustment, ComponentLine, PayInputs, Segment, calculate
from app.services.schedule_service import Resolver

STATUTORY_NOTE = (
    "Statutory deductions (for example income tax, social security or provident fund contributions) were not "
    "calculated by ConnectHiveCRM. They are calculated, deducted where applicable and filed by the employer "
    "outside this product."
)
STATUTORY_CALCULATED_NOTE = (
    "Statutory deductions (provident fund, ESI, professional tax, labour welfare fund and income tax) were "
    "calculated by ConnectHiveCRM from the company's approved statutory rule versions. Employer contributions "
    "are shown separately and are not deducted from pay. Filing and payment remain the employer's responsibility."
)
RECALCULABLE = (RunStatus.DRAFT, RunStatus.NEEDS_REVIEW, RunStatus.PENDING_APPROVAL)
CANCELLABLE = (RunStatus.DRAFT, RunStatus.NEEDS_REVIEW, RunStatus.PENDING_APPROVAL, RunStatus.FAILED)
LOCKED = (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING, RunStatus.PAID)


def _now() -> datetime:
    return datetime.now(UTC)


def _jsonable(values: dict[str, Any]) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, Decimal | date | uuid.UUID) else v) for k, v in values.items()}


# --- Settings ---------------------------------------------------------------------------


def settings_for(db: Session, tenant_id: uuid.UUID) -> PayrollSettings:
    s = db.scalar(select(PayrollSettings).where(PayrollSettings.tenant_id == tenant_id))
    if s is None:
        currency = db.scalar(select(CompanyProfile.default_currency).where(CompanyProfile.tenant_id == tenant_id))
        s = PayrollSettings(
            tenant_id=tenant_id,
            currency=currency or "INR",
            pay_frequency="monthly",
            pay_day=28,
            approval_stages=[],
            statutory_mode="external",
            proration_basis="calendar_days",
            rounding="half_up",
            deduct_unpaid_absence=True,
            pay_overtime=True,
            standard_monthly_hours=208,
            statutory_production_enabled=False,
        )
    return s


def get_settings_out(db: Session, ctx: AuthContext) -> PayrollSettingsOut:
    return PayrollSettingsOut.model_validate(settings_for(db, ctx.tenant_id))


def _check_stage_roles(db: Session, ctx: AuthContext, data: PayrollSettingsWrite) -> None:
    """Every stage role must be a company role whose holders may approve payroll."""
    from app.models import Permission, Role, role_permissions  # noqa: PLC0415

    ids = {r for stage in data.approval_stages for r in stage.role_ids}
    if not ids:
        return
    approvers = set(
        db.scalars(
            select(Role.id)
            .join(role_permissions, role_permissions.c.role_id == Role.id)
            .join(Permission, Permission.id == role_permissions.c.permission_id)
            .where(
                Role.id.in_(ids),
                Role.scope == "tenant",
                or_(Role.tenant_id.is_(None), Role.tenant_id == ctx.tenant_id),
                Permission.code == Perm.PAYROLL_APPROVE.value,
            )
        )
    )
    if approvers != ids:
        raise ValidationFailedError(
            "Each approval stage needs company roles that hold the payroll approval permission",
            details=[{"field": "approval_stages", "message": "Unknown role or role without payroll:approve"}],
        )


def save_settings(db: Session, ctx: AuthContext, data: PayrollSettingsWrite) -> PayrollSettingsOut:
    s = settings_for(db, ctx.tenant_id)
    live = db.scalar(
        select(PayrollRun.id)
        .where(
            PayrollRun.tenant_id == ctx.tenant_id,
            PayrollRun.status.in_((RunStatus.PROCESSING, RunStatus.NEEDS_REVIEW, RunStatus.PENDING_APPROVAL)),
        )
        .limit(1)
    )
    values = data.model_dump()
    _check_stage_roles(db, ctx, data)
    if live and values["approval_stages"] != (s.approval_stages or []):
        raise ConflictError("Finish or cancel open payroll runs before changing the approval stages", code="runs_open")
    if live and values["currency"] != s.currency:
        raise ConflictError("Finish or cancel open payroll runs before changing the payroll currency")
    if values["statutory_mode"] != (s.statutory_mode or "external"):
        if live:
            raise ConflictError(
                "Finish or cancel open payroll runs before changing the statutory mode", code="runs_open"
            )
        if values["statutory_mode"] == "calculated":
            entitlements.ensure(db, ctx.tenant_id, TAX_MANAGEMENT, write=True)
            if values["currency"] != "INR":
                raise ValidationFailedError("Indian statutory calculation needs the payroll currency INR")
    before = {k: getattr(s, k, None) for k in values}
    for k, v in values.items():
        setattr(s, k, v)
    s.updated_by = ctx.user_id
    if s.id is None:
        db.add(s)
    db.flush()
    audit_service.record(
        db,
        action="payroll.settings_updated",
        resource_type="payroll_settings",
        resource_id=s.id,
        ctx=ctx,
        metadata={"changes": audit_service.diff(_jsonable(before), _jsonable(values))},
    )
    db.commit()
    return PayrollSettingsOut.model_validate(s)


# --- Components -------------------------------------------------------------------------


def list_components(db: Session, ctx: AuthContext, *, include_inactive: bool = True) -> list[PayComponentOut]:
    stmt = select(PayComponent).where(PayComponent.tenant_id == ctx.tenant_id)
    if not include_inactive:
        stmt = stmt.where(PayComponent.status == "active")
    return [
        PayComponentOut.model_validate(c)
        for c in db.scalars(stmt.order_by(PayComponent.display_order, PayComponent.code))
    ]


def create_component(db: Session, ctx: AuthContext, data: PayComponentWrite) -> PayComponentOut:
    if db.scalar(
        select(PayComponent.id).where(PayComponent.tenant_id == ctx.tenant_id, PayComponent.code == data.code)
    ):
        raise ConflictError("A component with this code already exists")
    if data.is_basic and db.scalar(
        select(PayComponent.id).where(
            PayComponent.tenant_id == ctx.tenant_id, PayComponent.is_basic, PayComponent.status == "active"
        )
    ):
        raise ConflictError("The company already has a basic component")
    if data.calculation != "fixed" and data.default_percent is None:
        raise ValidationFailedError("Give the default percentage for a percentage component")
    c = PayComponent(tenant_id=ctx.tenant_id, **data.model_dump())
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise ConflictError("A component with this code already exists") from None
    audit_service.record(
        db,
        action="payroll.component_created",
        resource_type="pay_component",
        resource_id=c.id,
        ctx=ctx,
        metadata=_jsonable(data.model_dump()),
    )
    db.commit()
    return PayComponentOut.model_validate(c)


def update_component(
    db: Session, ctx: AuthContext, component_id: uuid.UUID, data: PayComponentUpdate
) -> PayComponentOut:
    c = db.scalar(select(PayComponent).where(PayComponent.tenant_id == ctx.tenant_id, PayComponent.id == component_id))
    if c is None:
        raise NotFoundError("Component not found")
    values = data.model_dump(exclude_unset=True)
    before = {k: getattr(c, k) for k in values}
    for k, v in values.items():
        setattr(c, k, v)
    audit_service.record(
        db,
        action="payroll.component_updated",
        resource_type="pay_component",
        resource_id=c.id,
        ctx=ctx,
        metadata={"changes": audit_service.diff(_jsonable(before), _jsonable(values))},
    )
    db.commit()
    return PayComponentOut.model_validate(c)


# --- Salary configurations --------------------------------------------------------------


def _used_in_approved(db: Session, config_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(PayrollRunItem.id)
            .join(PayrollRun, PayrollRun.id == PayrollRunItem.run_id)
            .where(PayrollRunItem.salary_configuration_id == config_id, PayrollRun.status.in_(LOCKED))
            .limit(1)
        )
        is not None
    )


def _config_out(db: Session, cfg: SalaryConfiguration) -> SalaryConfigurationOut:
    rows = db.execute(
        select(SalaryComponentLine, PayComponent)
        .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
        .where(SalaryComponentLine.salary_configuration_id == cfg.id)
        .order_by(PayComponent.display_order, PayComponent.code)
    ).all()
    emp = db.get(Employee, cfg.employee_id)
    fixed = sum(
        (ln.amount or Decimal("0") for ln, c in rows if c.kind == "earning" and c.calculation == "fixed"), Decimal("0")
    )
    return SalaryConfigurationOut(
        id=cfg.id,
        employee=EmployeeRef.model_validate(emp),
        effective_from=cfg.effective_from,
        currency=cfg.currency,
        note=cfg.note,
        monthly_fixed_earnings=fixed,
        used_in_approved_run=_used_in_approved(db, cfg.id),
        created_at=cfg.created_at,
        lines=[
            SalaryLineOut(
                component=ComponentRef(
                    id=c.id,
                    code=c.code,
                    name=c.name,
                    kind=c.kind,
                    calculation=c.calculation,
                    is_statutory=c.is_statutory,
                ),
                amount=ln.amount,
                percent=ln.percent,
            )
            for ln, c in rows
        ],
    )


def list_salary(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> list[SalaryConfigurationOut]:
    approval_service.employee_or_404(db, ctx.tenant_id, employee_id)
    rows = db.scalars(
        select(SalaryConfiguration)
        .where(SalaryConfiguration.tenant_id == ctx.tenant_id, SalaryConfiguration.employee_id == employee_id)
        .order_by(SalaryConfiguration.effective_from.desc())
    )
    return [_config_out(db, c) for c in rows]


def _locked_period_covering(db: Session, tenant_id: uuid.UUID, day: date) -> PayrollPeriod | None:
    return db.scalar(
        select(PayrollPeriod)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .where(PayrollPeriod.tenant_id == tenant_id, PayrollPeriod.end_date >= day, PayrollRun.status.in_(LOCKED))
        .order_by(PayrollPeriod.end_date.desc())
        .limit(1)
    )


def create_salary(db: Session, ctx: AuthContext, data: SalaryConfigurationWrite) -> SalaryConfigurationOut:
    emp = approval_service.employee_or_404(db, ctx.tenant_id, data.employee_id)
    locked = _locked_period_covering(db, ctx.tenant_id, data.effective_from)
    if locked is not None:
        raise ConflictError(
            f"Payroll for {locked.name} is approved. A salary change cannot start before "
            f"{locked.end_date + timedelta(1)}; record a payroll adjustment for earlier differences.",
            code="period_locked",
        )
    if db.scalar(
        select(SalaryConfiguration.id).where(
            SalaryConfiguration.employee_id == emp.id, SalaryConfiguration.effective_from == data.effective_from
        )
    ):
        raise ConflictError("A salary configuration already starts on this date")
    ids = [ln.component_id for ln in data.lines]
    if len(set(ids)) != len(ids):
        raise ValidationFailedError("Each component can appear once")
    comps = {
        c.id: c
        for c in db.scalars(
            select(PayComponent).where(PayComponent.tenant_id == ctx.tenant_id, PayComponent.id.in_(ids))
        )
    }
    for ln in data.lines:
        c = comps.get(ln.component_id)
        if c is None or c.status != "active":
            raise ValidationFailedError("Unknown or inactive pay component")
        if c.calculation == "fixed" and ln.amount is None:
            raise ValidationFailedError(f"Give a monthly amount for {c.name}")
        if c.calculation != "fixed" and ln.percent is None and c.default_percent is None:
            raise ValidationFailedError(f"Give a percentage for {c.name}")
    settings = settings_for(db, ctx.tenant_id)
    cfg = SalaryConfiguration(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        effective_from=data.effective_from,
        currency=data.currency or settings.currency,
        note=data.note,
        created_by=ctx.user_id,
    )
    db.add(cfg)
    db.flush()
    for ln in data.lines:
        c = comps[ln.component_id]
        db.add(
            SalaryComponentLine(
                tenant_id=ctx.tenant_id,
                salary_configuration_id=cfg.id,
                component_id=c.id,
                amount=ln.amount if c.calculation == "fixed" else None,
                percent=None
                if c.calculation == "fixed"
                else (ln.percent if ln.percent is not None else c.default_percent),
            )
        )
    db.flush()
    # Amounts are not written to the audit log: only that pay changed and from when.
    audit_service.record(
        db,
        action="payroll.salary_configured",
        resource_type="salary_configuration",
        resource_id=cfg.id,
        ctx=ctx,
        metadata={
            "employee_id": str(emp.id),
            "effective_from": data.effective_from.isoformat(),
            "components": [comps[i].code for i in ids],
        },
    )
    db.commit()
    return _config_out(db, cfg)


def delete_salary(db: Session, ctx: AuthContext, config_id: uuid.UUID) -> None:
    cfg = db.scalar(
        select(SalaryConfiguration).where(
            SalaryConfiguration.tenant_id == ctx.tenant_id, SalaryConfiguration.id == config_id
        )
    )
    if cfg is None:
        raise NotFoundError("Salary configuration not found")
    if db.scalar(select(PayrollRunItem.id).where(PayrollRunItem.salary_configuration_id == cfg.id).limit(1)):
        raise ConflictError(
            "This configuration was used by a payroll run and is kept as history. Add a new one.", code="salary_in_use"
        )
    audit_service.record(
        db,
        action="payroll.salary_removed",
        resource_type="salary_configuration",
        resource_id=cfg.id,
        ctx=ctx,
        metadata={"employee_id": str(cfg.employee_id)},
    )
    db.execute(delete(SalaryComponentLine).where(SalaryComponentLine.salary_configuration_id == cfg.id))
    db.delete(cfg)
    db.commit()


# --- Periods ----------------------------------------------------------------------------


def _period_out(db: Session, p: PayrollPeriod) -> PeriodOut:
    out = PeriodOut.model_validate(p)
    run = db.scalar(
        select(PayrollRun).where(PayrollRun.period_id == p.id).order_by(PayrollRun.created_at.desc()).limit(1)
    )
    if run:
        out.run_id, out.run_status = run.id, run.status
    return out


def _period(db: Session, tenant_id: uuid.UUID, period_id: uuid.UUID) -> PayrollPeriod:
    p = db.scalar(select(PayrollPeriod).where(PayrollPeriod.tenant_id == tenant_id, PayrollPeriod.id == period_id))
    if p is None:
        raise NotFoundError("Pay period not found")
    return p


def list_periods(db: Session, ctx: AuthContext) -> list[PeriodOut]:
    rows = db.scalars(
        select(PayrollPeriod)
        .where(PayrollPeriod.tenant_id == ctx.tenant_id)
        .order_by(PayrollPeriod.start_date.desc())
        .limit(60)
    )
    return [_period_out(db, p) for p in rows]


def create_period(db: Session, ctx: AuthContext, data: PeriodCreate) -> PeriodOut:
    start = date(data.year, data.month, 1)
    end = date(data.year, data.month, calendar.monthrange(data.year, data.month)[1])
    settings = settings_for(db, ctx.tenant_id)
    pay_date = date(data.year, data.month, min(settings.pay_day, end.day))
    if db.scalar(
        select(PayrollPeriod.id).where(PayrollPeriod.tenant_id == ctx.tenant_id, PayrollPeriod.start_date == start)
    ):
        raise ConflictError("This pay period already exists")
    p = PayrollPeriod(
        tenant_id=ctx.tenant_id, name=start.strftime("%B %Y"), start_date=start, end_date=end, pay_date=pay_date
    )
    try:
        with db.begin_nested():
            db.add(p)
            db.flush()
    except IntegrityError:
        raise ConflictError("This pay period already exists") from None
    audit_service.record(
        db,
        action="payroll.period_created",
        resource_type="payroll_period",
        resource_id=p.id,
        ctx=ctx,
        metadata={"name": p.name},
    )
    db.commit()
    return _period_out(db, p)


def declare_statutory(db: Session, ctx: AuthContext, period_id: uuid.UUID, data: StatutoryDeclaration) -> PeriodOut:
    p = _period(db, ctx.tenant_id, period_id)
    if db.scalar(select(PayrollRun.id).where(PayrollRun.period_id == p.id, PayrollRun.status.in_(LOCKED))):
        raise ConflictError("Payroll for this period is approved; the declaration is locked", code="period_locked")
    p.statutory_external = data.external
    p.statutory_note = data.note.strip() if data.external and data.note else None
    p.statutory_declared_by = ctx.user_id if data.external else None
    p.statutory_declared_at = _now() if data.external else None
    audit_service.record(
        db,
        action="payroll.statutory_declared" if data.external else "payroll.statutory_declaration_withdrawn",
        resource_type="payroll_period",
        resource_id=p.id,
        ctx=ctx,
        metadata={"period": p.name, "external": data.external, "note": p.statutory_note},
    )
    db.commit()
    return _period_out(db, p)


# --- Runs -------------------------------------------------------------------------------


def _user_ref(db: Session, user_id: uuid.UUID | None) -> UserRef | None:
    if user_id is None:
        return None
    email = db.scalar(select(User.email).where(User.id == user_id))
    return UserRef(id=user_id, email=email or "")


def _blockers(db: Session, run: PayrollRun, period: PayrollPeriod) -> list[str]:
    out = []
    if run.status != RunStatus.PENDING_APPROVAL:
        out.append("The run is not waiting for approval")
    if run.error_count:
        out.append(f"{run.error_count} employee(s) have calculation errors")
    if run.statutory_mode != "calculated" and not period.statutory_external:
        out.append(
            "Statutory deductions are not calculated by ConnectHiveCRM. Declare on the pay period that they "
            "are calculated and filed outside the product."
        )
    return out


def _run_out(db: Session, run: PayrollRun) -> RunOut:
    period = db.get(PayrollPeriod, run.period_id)
    assert period is not None
    return RunOut(
        id=run.id,
        period=_period_out(db, period),
        status=run.status,
        currency=run.currency,
        calc_version=run.calc_version,
        employee_count=run.employee_count,
        processed_count=run.processed_count,
        error_count=run.error_count,
        warning_count=run.warning_count,
        total_gross=run.total_gross,
        total_deductions=run.total_deductions,
        total_net=run.total_net,
        statutory_mode=run.statutory_mode,
        statutory_validation=run.statutory_validation,
        failure_reason=run.failure_reason,
        created_by=_user_ref(db, run.created_by),
        processed_by=_user_ref(db, run.processed_by),
        submitted_by=_user_ref(db, run.submitted_by),
        approved_by=_user_ref(db, run.approved_by),
        processed_at=run.processed_at,
        approved_at=run.approved_at,
        locked_at=run.locked_at,
        paid_at=run.paid_at,
        created_at=run.created_at,
        approval_blockers=_blockers(db, run, period),
        version=run.version,
        **_stage_info(db, run),
    )


def _stages(db: Session, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    return list(settings_for(db, tenant_id).approval_stages or [])


def _stage_info(db: Session, run: PayrollRun) -> dict[str, Any]:
    stages = _stages(db, run.tenant_id)
    done = db.execute(
        select(PayrollRunApproval, User.full_name)
        .outerjoin(User, User.id == PayrollRunApproval.approver_user_id)
        .where(PayrollRunApproval.run_id == run.id)
        .order_by(PayrollRunApproval.stage_index)
    ).all()
    awaiting = (
        stages[len(done)]["name"]
        if stages and run.status == RunStatus.PENDING_APPROVAL and len(done) < len(stages)
        else None
    )
    return {
        "stage_approvals": [
            StageApprovalOut(
                stage_index=a.stage_index,
                stage_name=a.stage_name,
                approved_by=n,
                approved_at=a.approved_at,
                comment=a.comment,
            )
            for a, n in done
        ],
        "awaiting_stage": awaiting,
        "stages_total": len(stages),
    }


def _run(db: Session, tenant_id: uuid.UUID, run_id: uuid.UUID) -> PayrollRun:
    run = db.scalar(select(PayrollRun).where(PayrollRun.tenant_id == tenant_id, PayrollRun.id == run_id))
    if run is None:
        raise NotFoundError("Payroll run not found")
    return run


def list_runs(db: Session, ctx: AuthContext, *, page: int = 1, page_size: int = 25) -> Page[RunOut]:
    total = db.scalar(select(func.count()).select_from(PayrollRun).where(PayrollRun.tenant_id == ctx.tenant_id)) or 0
    rows = db.scalars(
        select(PayrollRun)
        .where(PayrollRun.tenant_id == ctx.tenant_id)
        .order_by(PayrollRun.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page.build([_run_out(db, r) for r in rows], total, page, page_size)


def get_run(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> RunOut:
    return _run_out(db, _run(db, ctx.tenant_id, run_id))


def create_run(db: Session, ctx: AuthContext, period_id: uuid.UUID) -> RunOut:
    period = _period(db, ctx.tenant_id, period_id)
    if period.status != "open":
        raise ConflictError("This pay period is closed")
    approval_service.lock(db, ctx.tenant_id, period.id, "payroll-run")
    live = db.scalar(
        select(PayrollRun).where(
            PayrollRun.period_id == period.id, PayrollRun.status.not_in((RunStatus.CANCELLED, RunStatus.FAILED))
        )
    )
    if live is not None:
        raise ConflictError(
            "This period already has a payroll run. Cancel it before starting another.",
            code="run_exists",
            details={"run_id": str(live.id)},
        )
    settings = settings_for(db, ctx.tenant_id)
    run = PayrollRun(
        tenant_id=ctx.tenant_id,
        period_id=period.id,
        currency=settings.currency,
        calc_version=CALC_VERSION,
        created_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        raise ConflictError("This period already has a payroll run", code="run_exists") from None
    approval_service.record(
        db, ctx, tenant_id=ctx.tenant_id, subject_type="payroll_run", subject_id=run.id, action="created"
    )
    audit_service.record(
        db,
        action="payroll.run_created",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"period": period.name},
    )
    db.commit()
    return _run_out(db, run)


def _check_version(run: PayrollRun, data: RunAction) -> None:
    if data.version is not None and data.version != run.version:
        raise ConflictError("This payroll run was changed by someone else. Reload and try again.", code="stale_version")


def start_calculation(db: Session, ctx: AuthContext, run_id: uuid.UUID, data: RunAction) -> RunOut:
    run = _run(db, ctx.tenant_id, run_id)
    approval_service.lock(db, ctx.tenant_id, run.id, "payroll-process")
    db.refresh(run, with_for_update=True)
    _check_version(run, data)
    if run.status not in RECALCULABLE:
        raise ConflictError(
            f"A run that is {run.status.replace('_', ' ')} cannot be recalculated", code="run_not_editable"
        )
    period = db.get(PayrollPeriod, run.period_id)
    assert period is not None
    ids = _employee_ids(db, ctx.tenant_id, period)
    db.execute(delete(PayrollRunItem).where(PayrollRunItem.run_id == run.id))
    settings = settings_for(db, ctx.tenant_id)
    run.currency = settings.currency
    calculated = settings.statutory_mode == "calculated"
    run.statutory_mode = "calculated" if calculated else None
    # Phase 18: labelled when calculated; never changed afterwards (history is not relabelled).
    run.statutory_validation = (
        statutory_validation_service.label_for_period(db, ctx.tenant_id, period.start_date, period.end_date)
        if calculated
        else None
    )
    run.calc_version = f"{CALC_VERSION}+st{statutory_payroll.STATUTORY_VERSION}" if calculated else CALC_VERSION
    run.status = RunStatus.PROCESSING
    run.employee_count, run.processed_count, run.error_count, run.warning_count = len(ids), 0, 0, 0
    run.total_gross = run.total_deductions = run.total_net = Decimal("0")
    run.processed_by, run.processing_started_at, run.processed_at = ctx.user_id, _now(), None
    run.submitted_by, run.failure_reason = None, None
    run.inputs_fingerprint = inputs_fingerprint(db, ctx.tenant_id, period, statutory=calculated)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action="calculation_started",
        data={"employees": len(ids)},
    )
    audit_service.record(
        db,
        action="payroll.run_calculation_started",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"employees": len(ids), "period": period.name},
    )
    db.commit()
    if len(ids) <= get_settings().payroll_sync_limit:
        process_run(db, run.id)
        db.refresh(run)
    return _run_out(db, run)


def _employee_ids(db: Session, tenant_id: uuid.UUID, period: PayrollPeriod) -> list[uuid.UUID]:
    exited = select(OffboardingRecord.employee_id).where(
        OffboardingRecord.tenant_id == tenant_id, OffboardingRecord.exit_date >= period.start_date
    )
    ids = set(
        db.scalars(
            select(Employee.id).where(
                Employee.tenant_id == tenant_id,
                Employee.archived_at.is_(None),
                Employee.date_of_joining <= period.end_date,
                or_(Employee.status != EmployeeStatus.EXITED, Employee.id.in_(exited)),
            )
        )
    )
    # Phase 3: leavers with a settlement, arrears, encashment or final loan recovery in this period.
    ids |= settlement_payroll.extra_employee_ids(db, tenant_id, period)
    return sorted(ids)


# --- Building inputs --------------------------------------------------------------------


def build_inputs(
    db: Session,
    tenant_id: uuid.UUID,
    run: PayrollRun,
    period: PayrollPeriod,
    emp: Employee,
    settings: PayrollSettings,
    resolver: Resolver,
) -> tuple[PayInputs, uuid.UUID | None]:
    days = [period.start_date + timedelta(days=i) for i in range((period.end_date - period.start_date).days + 1)]
    if settings.proration_basis == "working_days":
        weights = {d: Decimal(1) if resolver.for_day(emp.id, d).is_working_day else Decimal(0) for d in days}
    elif settings.proration_basis == "fixed_days":
        per_day = Decimal(settings.fixed_days or 30) / Decimal(len(days))
        weights = {d: per_day for d in days}
    else:
        weights = {d: Decimal(1) for d in days}

    exit_date = (
        db.scalar(
            select(OffboardingRecord.exit_date)
            .where(
                OffboardingRecord.tenant_id == tenant_id,
                OffboardingRecord.employee_id == emp.id,
                OffboardingRecord.status != "cancelled",
                OffboardingRecord.exit_date <= period.end_date,
            )
            .order_by(OffboardingRecord.exit_date.desc())
            .limit(1)
        )
        if emp.status in (EmployeeStatus.EXITED, EmployeeStatus.ON_NOTICE)
        else None
    )
    employment_start = max(period.start_date, emp.date_of_joining)
    employment_end = min(period.end_date, exit_date) if exit_date else period.end_date

    configs = list(
        db.scalars(
            select(SalaryConfiguration)
            .where(SalaryConfiguration.employee_id == emp.id, SalaryConfiguration.effective_from <= period.end_date)
            .order_by(SalaryConfiguration.effective_from)
        )
    )
    # Keep the configuration in force at the period start plus any starting inside it.
    in_force = [c for c in configs if c.effective_from <= period.start_date][-1:] + [
        c for c in configs if c.effective_from > period.start_date
    ]
    segments: list[Segment] = []
    warnings: list[str] = []
    for i, cfg in enumerate(in_force):
        seg_start = max(cfg.effective_from, period.start_date)
        seg_end = in_force[i + 1].effective_from - timedelta(days=1) if i + 1 < len(in_force) else period.end_date
        if cfg.currency != settings.currency:
            warnings.append(f"Salary currency {cfg.currency} differs from payroll currency {settings.currency}")
        rows = db.execute(
            select(SalaryComponentLine, PayComponent)
            .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
            .where(SalaryComponentLine.salary_configuration_id == cfg.id)
        ).all()
        lines = tuple(
            ComponentLine(
                code=c.code,
                name=c.name,
                kind=c.kind,
                calculation=c.calculation,
                amount=ln.amount,
                percent=ln.percent,
                prorated=c.prorated,
                is_basic=c.is_basic,
                is_statutory=c.is_statutory,
                order=c.display_order,
            )
            for ln, c in sorted(rows, key=lambda r: (r[1].display_order, r[1].code))
        )
        segments.append(Segment(start=seg_start, end=seg_end, salary_configuration_id=str(cfg.id), lines=lines))

    unpaid: dict[date, Decimal] = {}
    unpaid_leave = (
        db.execute(
            select(LeaveRequest)
            .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
            .where(
                LeaveRequest.employee_id == emp.id,
                LeaveRequest.status == "approved",
                LeaveType.is_paid.is_(False),
                LeaveRequest.start_date <= period.end_date,
                LeaveRequest.end_date >= period.start_date,
            )
        )
        .scalars()
        .all()
    )
    for req in unpaid_leave:
        d = max(req.start_date, period.start_date)
        while d <= min(req.end_date, period.end_date):
            if resolver.for_day(emp.id, d).is_working_day:
                unpaid[d] = unpaid.get(d, Decimal(0)) + leave_fraction(req, d)
            d += timedelta(days=1)
    summaries = db.scalars(
        select(DailyAttendance).where(
            DailyAttendance.employee_id == emp.id, DailyAttendance.work_date.between(period.start_date, period.end_date)
        )
    ).all()
    missing = pending_corr = 0
    for s in summaries:
        if settings.deduct_unpaid_absence and s.is_working_day:
            if s.status == "absent":
                unpaid[s.work_date] = Decimal(1) - Decimal(s.leave_days or 0)
            elif s.status == "half_day" and Decimal(s.leave_days or 0) == 0:
                unpaid[s.work_date] = Decimal("0.5")
        if s.status == "missing_punch":
            missing += 1
        elif s.status == "pending_correction":
            pending_corr += 1
    unpaid = {d: min(v, Decimal(1)) for d, v in unpaid.items() if v > 0}
    if missing:
        warnings.append(f"{missing} day(s) with a missing punch (not deducted)")
    if pending_corr:
        warnings.append(f"{pending_corr} day(s) with an attendance correction waiting for review")
    pending_leave = db.scalar(
        select(func.count())
        .select_from(LeaveRequest)
        .where(
            LeaveRequest.employee_id == emp.id,
            LeaveRequest.status == "pending",
            LeaveRequest.start_date <= period.end_date,
            LeaveRequest.end_date >= period.start_date,
        )
    )
    if pending_leave:
        warnings.append(f"{pending_leave} leave request(s) in this period are waiting for a decision")
    pending_ot = db.scalar(
        select(func.count())
        .select_from(OvertimeRequest)
        .where(
            OvertimeRequest.employee_id == emp.id,
            OvertimeRequest.status == "pending",
            OvertimeRequest.work_date.between(period.start_date, period.end_date),
        )
    )
    if pending_ot:
        warnings.append(f"{pending_ot} overtime claim(s) in this period are waiting for a decision")

    overtime = int(
        db.scalar(
            select(func.coalesce(func.sum(OvertimeRequest.approved_minutes), 0)).where(
                OvertimeRequest.employee_id == emp.id,
                OvertimeRequest.status == "approved",
                OvertimeRequest.payroll_run_id.is_(None),
                OvertimeRequest.work_date.between(period.start_date, period.end_date),
            )
        )
        or 0
    )
    policy = resolver.policy_on(period.end_date)
    adjustments = tuple(
        Adjustment(id=str(a.id), kind=a.kind, label=a.label, amount=a.amount)
        for a in db.scalars(
            select(PayrollAdjustment)
            .where(
                PayrollAdjustment.employee_id == emp.id,
                PayrollAdjustment.period_id == period.id,
                PayrollAdjustment.status == "pending",
            )
            .order_by(PayrollAdjustment.created_at)
        )
    )
    inputs = PayInputs(
        employee_id=str(emp.id),
        currency=settings.currency,
        rounding=settings.rounding,
        period_start=period.start_date,
        period_end=period.end_date,
        day_weights=weights,
        employment_start=employment_start,
        employment_end=employment_end,
        segments=tuple(segments),
        unpaid_days=unpaid,
        overtime_minutes=overtime,
        overtime_multiplier=Decimal(policy.overtime_rate_multiplier),
        standard_monthly_hours=settings.standard_monthly_hours,
        pay_overtime=settings.pay_overtime,
        adjustments=adjustments,
        warnings=tuple(warnings),
    )
    last_cfg = uuid.UUID(segments[-1].salary_configuration_id) if segments else None
    return inputs, last_cfg


def process_run(db: Session, run_id: uuid.UUID, *, batch_size: int = 200) -> bool:
    """Calculate a run in batches (resumable). Returns False if another worker holds it."""
    run = db.get(PayrollRun, run_id)
    if run is None or run.status != RunStatus.PROCESSING:
        return False
    key = int.from_bytes(run.id.bytes[:8], "big", signed=True)
    if not db.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}):
        return False
    try:
        period = db.get(PayrollPeriod, run.period_id)
        assert period is not None
        settings = settings_for(db, run.tenant_id)
        ids = _employee_ids(db, run.tenant_id, period)
        done = set(db.scalars(select(PayrollRunItem.employee_id).where(PayrollRunItem.run_id == run.id)))
        todo = [i for i in ids if i not in done]
        statutory = run.statutory_mode == "calculated"
        rc = statutory_payroll.load_run_context(db, run.tenant_id, period, settings) if statutory else None
        for start in range(0, len(todo), batch_size):
            chunk = todo[start : start + batch_size]
            resolver = Resolver(db, run.tenant_id)
            resolver.preload(chunk, period.start_date, period.end_date)
            chunk_data = statutory_payroll.load_chunk(db, rc, chunk) if rc is not None else None
            phase3 = settlement_payroll.load_chunk(db, run.tenant_id, period, chunk)
            contributions: list[StatutoryContribution] = []
            for emp in db.scalars(select(Employee).where(Employee.id.in_(chunk))):
                inputs, cfg_id = build_inputs(db, run.tenant_id, run, period, emp, settings, resolver)
                result = calculate(inputs)
                snapshot, input_hash = inputs.snapshot(), inputs.hash()
                employer_lines: list[dict[str, Any]] = []
                breakdown: dict[str, Any] = {}
                item_id = uuid.uuid4()
                if rc is not None and chunk_data is not None:
                    applied = statutory_payroll.apply(
                        rc, chunk_data, emp, inputs, result,
                        final_month=settlement_payroll.final_month(phase3, emp.id, period),
                    )  # fmt: skip
                    employer_lines, breakdown = applied.employer, applied.statutory
                    snapshot = {**snapshot, "statutory": applied.snapshot}
                    input_hash = statutory_payroll.snapshot_hash(input_hash, applied.snapshot)
                    contributions.extend(
                        StatutoryContribution(
                            tenant_id=run.tenant_id,
                            run_id=run.id,
                            run_item_id=item_id,
                            employee_id=emp.id,
                            period_id=period.id,
                            financial_year=rc.fy,
                            **c,
                        )
                        for c in applied.contributions
                    )
                # Phase 3: loan and advance recoveries, after statutory deductions, within the protected net.
                recoveries = settlement_payroll.apply(phase3, emp.id, result, period.start_date)
                if recoveries:
                    snapshot = {**snapshot, "recoveries": recoveries}
                    input_hash = statutory_payroll.snapshot_hash(input_hash, {"recoveries": recoveries})
                db.add(
                    PayrollRunItem(
                        id=item_id,
                        tenant_id=run.tenant_id,
                        run_id=run.id,
                        employee_id=emp.id,
                        salary_configuration_id=cfg_id,
                        status=result.status,
                        currency=inputs.currency,
                        period_days=result.period_days,
                        payable_days=result.payable_days,
                        unpaid_days=result.unpaid_days,
                        overtime_minutes=inputs.overtime_minutes if settings.pay_overtime else 0,
                        gross=result.gross,
                        deductions=result.deductions,
                        net=result.net,
                        lines=result.lines,
                        messages=result.messages,
                        input_snapshot=snapshot,
                        input_hash=input_hash,
                        employer_contributions=employer_lines,
                        statutory=breakdown,
                    )
                )
            db.flush()
            db.add_all(contributions)
            db.flush()
            run.processed_count = len(done) + start + len(chunk)
            db.commit()
        _finish(db, run)
        return True
    except Exception as exc:  # recorded on the run; the worker logs the traceback
        db.rollback()
        run = db.get(PayrollRun, run_id)
        if run is not None:
            run.status, run.failure_reason = RunStatus.FAILED, f"Calculation failed: {type(exc).__name__}"
            audit_service.record(
                db,
                action="payroll.run_failed",
                resource_type="payroll_run",
                resource_id=run.id,
                tenant_id=run.tenant_id,
                metadata={"error": type(exc).__name__},
            )
            db.commit()
        raise
    finally:
        db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
        db.commit()


def _finish(db: Session, run: PayrollRun) -> None:
    agg = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(PayrollRunItem.gross), 0),
            func.coalesce(func.sum(PayrollRunItem.deductions), 0),
            func.coalesce(func.sum(PayrollRunItem.net), 0),
            func.count().filter(PayrollRunItem.status == "error"),
            func.count().filter(PayrollRunItem.status == "warning"),
        ).where(PayrollRunItem.run_id == run.id)
    ).one()
    count, gross, deductions, net, errors, warnings = agg
    run.processed_count, run.error_count, run.warning_count = count, errors, warnings
    run.total_gross, run.total_deductions, run.total_net = gross, deductions, net
    run.status = RunStatus.NEEDS_REVIEW if (errors or warnings) else RunStatus.PENDING_APPROVAL
    run.processed_at = _now()
    approval_service.record(
        db,
        None,
        tenant_id=run.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action="calculated",
        actor_user_id=run.processed_by,
        data={"employees": count, "errors": errors, "warnings": warnings, "net": str(net)},
    )
    audit_service.record(
        db,
        action="payroll.run_calculated",
        resource_type="payroll_run",
        resource_id=run.id,
        tenant_id=run.tenant_id,
        actor_user_id=run.processed_by,
        metadata={"employees": count, "errors": errors, "warnings": warnings},
    )
    db.commit()


def process_pending_runs(db: Session) -> int:
    """Worker job: continue runs left in ``processing`` (large runs, or interrupted ones)."""
    count = 0
    for run_id in db.scalars(select(PayrollRun.id).where(PayrollRun.status == RunStatus.PROCESSING)).all():
        if process_run(db, run_id):
            count += 1
    return count


def submit(db: Session, ctx: AuthContext, run_id: uuid.UUID, data: RunAction) -> RunOut:
    run = _run(db, ctx.tenant_id, run_id)
    db.refresh(run, with_for_update=True)
    _check_version(run, data)
    if run.status not in (RunStatus.NEEDS_REVIEW, RunStatus.PENDING_APPROVAL):
        raise ConflictError("Only a calculated run can be submitted", code="run_not_editable")
    if run.error_count:
        raise ConflictError("Resolve the calculation errors and recalculate before submitting", code="run_has_errors")
    run.status, run.submitted_by = RunStatus.PENDING_APPROVAL, ctx.user_id
    # A (re)submission starts the approval stages again.
    db.execute(delete(PayrollRunApproval).where(PayrollRunApproval.run_id == run.id))
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action="submitted",
        comment=data.comment,
        data={"warnings": run.warning_count},
    )
    audit_service.record(
        db,
        action="payroll.run_submitted",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"warnings_acknowledged": run.warning_count},
    )
    db.commit()
    return _run_out(db, run)


_FINGERPRINTS = {
    "employees": """
        SELECT count(*), coalesce(sum(hashtextextended(
            e.id::text || e.status || e.date_of_joining::text || coalesce(e.archived_at::text, ''), 0)::numeric), 0)
        FROM employees e WHERE e.tenant_id = :t""",
    "exits": """
        SELECT count(*), coalesce(sum(hashtextextended(o.id::text || o.status || o.exit_date::text, 0)::numeric), 0)
        FROM offboarding_records o WHERE o.tenant_id = :t AND o.exit_date >= :start""",
    "salary configurations": """
        SELECT count(*), coalesce(sum(hashtextextended(c.id::text || l.component_id::text
            || coalesce(l.amount::text, '') || coalesce(l.percent::text, '') || c.currency, 0)::numeric), 0)
        FROM salary_configurations c JOIN salary_component_lines l ON l.salary_configuration_id = c.id
        WHERE c.tenant_id = :t AND c.effective_from <= :end""",
    "pay components": """
        SELECT count(*), coalesce(sum(hashtextextended(p.id::text || p.code || p.name || p.kind || p.calculation
            || coalesce(p.default_percent::text, '') || p.prorated::text || p.is_basic::text
            || p.is_statutory::text || p.status || p.display_order::text, 0)::numeric), 0)
        FROM pay_components p WHERE p.tenant_id = :t""",
    "payroll settings": """
        SELECT count(*), coalesce(sum(hashtextextended(s.currency || s.proration_basis
            || coalesce(s.fixed_days::text, '') || s.rounding || s.deduct_unpaid_absence::text
            || s.pay_overtime::text || s.standard_monthly_hours::text, 0)::numeric), 0)
        FROM payroll_settings s WHERE s.tenant_id = :t""",
    "attendance policy": """
        SELECT count(*), coalesce(sum(hashtextextended(a.id::text || a.overtime_rate_multiplier::text
            || a.effective_from::text, 0)::numeric), 0)
        FROM attendance_policies a WHERE a.tenant_id = :t""",
    "leave": """
        SELECT count(*), coalesce(sum(hashtextextended(r.id::text || r.status || r.days::text
            || r.start_date::text || r.end_date::text, 0)::numeric), 0)
        FROM leave_requests r WHERE r.tenant_id = :t AND r.start_date <= :end AND r.end_date >= :start""",
    "overtime": """
        SELECT count(*), coalesce(sum(hashtextextended(o.id::text || o.status
            || coalesce(o.approved_minutes, -1)::text || coalesce(o.payroll_run_id::text, ''), 0)::numeric), 0)
        FROM overtime_requests o WHERE o.tenant_id = :t AND o.work_date BETWEEN :start AND :end""",
    "attendance": """
        SELECT count(*), coalesce(sum(hashtextextended(d.id::text || d.status || d.leave_days::text
            || d.is_working_day::text, 0)::numeric), 0)
        FROM daily_attendance_summaries d WHERE d.tenant_id = :t AND d.work_date BETWEEN :start AND :end""",
    "adjustments": """
        SELECT count(*), coalesce(sum(hashtextextended(
            a.id::text || a.status || a.kind || a.amount::text, 0)::numeric), 0)
        FROM payroll_adjustments a WHERE a.tenant_id = :t AND a.period_id = :period""",
    "loans": settlement_payroll.LOANS_FINGERPRINT,
    "calendars": """
        SELECT count(*), coalesce(sum(hashtextextended(h.id::text || h.holiday_date::text, 0)::numeric), 0)
        FROM company_holidays h WHERE h.tenant_id = :t AND h.holiday_date BETWEEN :start AND :end""",
}


_STATUTORY_FINGERPRINTS = {
    "statutory rules": """
        SELECT count(*), coalesce(sum(hashtextextended(r.id::text || r.status || r.version::text, 0)::numeric), 0)
        FROM statutory_rule_sets r WHERE r.tenant_id = :t""",
    "statutory profiles": """
        SELECT count(*), coalesce(sum(hashtextextended(p.id::text || p.version::text, 0)::numeric), 0)
        FROM employee_statutory_profiles p WHERE p.tenant_id = :t""",
    "employee statutory details": """
        SELECT count(*), coalesce(sum(hashtextextended(e.id::text || coalesce(e.gender::text, '')
            || coalesce(e.date_of_birth::text, '') || coalesce(e.location_id::text, ''), 0)::numeric), 0)
        FROM employees e WHERE e.tenant_id = :t""",
    "locations": """
        SELECT count(*), coalesce(sum(hashtextextended(l.id::text || coalesce(l.region, ''), 0)::numeric), 0)
        FROM locations l WHERE l.tenant_id = :t""",
    "component tags": """
        SELECT count(*), coalesce(sum(hashtextextended(p.id::text || p.statutory_bases::text
            || p.taxable::text, 0)::numeric), 0)
        FROM pay_components p WHERE p.tenant_id = :t""",
    "tax declarations": """
        SELECT count(*), coalesce(sum(hashtextextended(d.id::text || d.status || coalesce(d.regime, '')
            || d.rent::text || coalesce(d.home_loan::text, '') || coalesce(d.previous_employer::text, '')
            || coalesce(l.id::text, '') || coalesce(l.approved_amount::text, ''), 0)::numeric), 0)
        FROM tax_declarations d LEFT JOIN tax_declaration_lines l ON l.declaration_id = d.id
        WHERE d.tenant_id = :t AND d.financial_year = :fy""",
    "earlier statutory payroll": """
        SELECT count(*), coalesce(sum(hashtextextended(c.id::text, 0)::numeric), 0)
        FROM statutory_contributions c JOIN payroll_runs r ON r.id = c.run_id
        WHERE c.tenant_id = :t AND c.financial_year = :fy AND c.period_id <> :period
          AND r.status IN ('approved', 'payment_processing', 'paid')""",
}


def inputs_fingerprint(
    db: Session, tenant_id: uuid.UUID, period: PayrollPeriod, *, statutory: bool = False
) -> dict[str, str]:
    """Order-independent fingerprints (row count and hash sum) of each input section,
    computed in the database so it scales to large companies and needs no clock. With statutory
    calculation, the statutory inputs (rules, profiles, declarations, earlier approved months of
    the year...) are fingerprinted too."""
    db.flush()
    fy = f"{period.start_date.year if period.start_date.month >= 4 else period.start_date.year - 1}"
    fy = f"{fy}-{str(int(fy) + 1)[-2:]}"
    params = {"t": tenant_id, "start": period.start_date, "end": period.end_date, "period": period.id, "fy": fy}
    out = {}
    sections = {**_FINGERPRINTS, **(_STATUTORY_FINGERPRINTS if statutory else {})}
    for name, sql in sections.items():
        count, total = db.execute(text(sql), params).one()
        out[name] = f"{count}:{total}"
    return out


def _inputs_changed(db: Session, run: PayrollRun, period: PayrollPeriod) -> list[str]:
    if not run.inputs_fingerprint:
        return ["The run has not been calculated"]
    now = inputs_fingerprint(db, run.tenant_id, period, statutory=run.statutory_mode == "calculated")
    changed = [name for name, value in now.items() if run.inputs_fingerprint.get(name) != value]
    if (settings_for(db, run.tenant_id).statutory_mode == "calculated") != (run.statutory_mode == "calculated"):
        changed.append("statutory mode")
    return changed


def approve(db: Session, ctx: AuthContext, run_id: uuid.UUID, data: RunAction) -> RunOut:
    run = _run(db, ctx.tenant_id, run_id)
    approval_service.lock(db, ctx.tenant_id, run.id, "payroll-process")
    db.refresh(run, with_for_update=True)
    _check_version(run, data)
    if ctx.user_id in {run.processed_by, run.submitted_by}:
        raise PermissionDeniedError(
            "Payroll must be approved by someone other than the person who calculated or submitted it",
            code="self_approval",
        )
    period = db.get(PayrollPeriod, run.period_id)
    assert period is not None
    blockers = _blockers(db, run, period)
    if blockers:
        code = (
            "statutory_unsupported"
            if not period.statutory_external and run.status == RunStatus.PENDING_APPROVAL and not run.error_count
            else "approval_blocked"
        )
        raise ConflictError(blockers[0], code=code, details={"blockers": blockers})
    changed = _inputs_changed(db, run, period)
    if changed:
        raise ConflictError(
            "Payroll inputs changed after the run was calculated (" + ", ".join(changed) + "). Recalculate the run.",
            code="inputs_changed",
            details={"changed": changed},
        )
    stages = _stages(db, ctx.tenant_id)
    if stages and not _approve_stage(db, ctx, run, stages, data):
        return _run_out(db, run)  # an intermediate stage: the run stays pending approval
    now = _now()
    run.status, run.approved_by, run.approved_at, run.locked_at = RunStatus.APPROVED, ctx.user_id, now, now
    mode = "calculated" if run.statutory_mode == "calculated" else "external"
    run.statutory_mode = mode
    items = db.scalars(select(PayrollRunItem).where(PayrollRunItem.run_id == run.id)).all()
    emp_ids = [i.employee_id for i in items]
    db.execute(
        update(OvertimeRequest)
        .where(
            OvertimeRequest.tenant_id == ctx.tenant_id,
            OvertimeRequest.employee_id.in_(emp_ids),
            OvertimeRequest.status == "approved",
            OvertimeRequest.payroll_run_id.is_(None),
            OvertimeRequest.work_date.between(period.start_date, period.end_date),
        )
        .values(payroll_run_id=run.id)
    )
    adj_ids = [line["adjustment_id"] for i in items for line in i.lines if line.get("adjustment_id")]
    if adj_ids:
        for adj in db.scalars(select(PayrollAdjustment).where(PayrollAdjustment.id.in_(adj_ids))):
            adj.status, adj.applied_run_id = "applied", run.id
            if adj.expense_claim_id:
                claim = db.get(ExpenseClaim, adj.expense_claim_id)
                if claim is not None and claim.status == "approved":
                    claim.status = "reimbursement_processing"
    settlement_payroll.on_run_approved(db, ctx, run, period, items)
    _issue_payslips(db, run, period, items)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action="approved",
        comment=data.comment,
        data={"statutory_mode": mode, "net": str(run.total_net)},
    )
    audit_service.record(
        db,
        action="payroll.run_approved",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"period": period.name, "employees": len(items), "statutory_mode": mode},
    )
    users = [approval_service.user_for_employee(db, ctx.tenant_id, e) for e in emp_ids]
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=users,
        type="payroll.payslip_issued",
        title=f"Your payslip for {period.name} is available",
        resource_type="payroll_run",
        resource_id=run.id,
        link="/payslips",
        dedupe_key=f"payslip:{run.id}",
    )
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise ConflictError(
            "This payroll run was changed by someone else. Reload and try again.", code="stale_version"
        ) from None
    return _run_out(db, run)


def _approve_stage(
    db: Session, ctx: AuthContext, run: PayrollRun, stages: list[dict[str, Any]], data: RunAction
) -> bool:
    """Record the approval of the next stage. Returns True when it was the last stage (the run
    is then approved and locked by the caller)."""
    done = db.scalars(select(PayrollRunApproval).where(PayrollRunApproval.run_id == run.id)).all()
    index = len(done)
    if index >= len(stages):
        raise ConflictError("All approval stages are already recorded", code="already_approved")
    stage = stages[index]
    role_id = db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))
    if role_id not in stage.get("role_ids", []):
        raise PermissionDeniedError(f'This run is waiting for the "{stage["name"]}" approval', code="wrong_stage")
    if any(a.approver_user_id == ctx.user_id for a in done):
        raise PermissionDeniedError("Each approval stage needs a different person", code="self_approval")
    try:
        with db.begin_nested():
            db.add(
                PayrollRunApproval(
                    tenant_id=ctx.tenant_id,
                    run_id=run.id,
                    stage_index=index,
                    stage_name=stage["name"],
                    approver_user_id=ctx.user_id,
                    comment=data.comment,
                )
            )
            db.flush()
    except IntegrityError:
        raise ConflictError("This stage was just approved by someone else. Reload.", code="stale_version") from None
    final = index == len(stages) - 1
    if not final:
        approval_service.record(
            db,
            ctx,
            tenant_id=ctx.tenant_id,
            subject_type="payroll_run",
            subject_id=run.id,
            action="stage_approved",
            comment=data.comment,
            data={"stage": stage["name"]},
        )
        audit_service.record(
            db,
            action="payroll.run_stage_approved",
            resource_type="payroll_run",
            resource_id=run.id,
            ctx=ctx,
            metadata={"stage": stage["name"], "stage_index": index},
        )
        db.commit()
    return final


def _issue_payslips(db: Session, run: PayrollRun, period: PayrollPeriod, items: Any) -> None:
    profile = db.scalar(select(CompanyProfile).where(CompanyProfile.tenant_id == run.tenant_id))
    for item in items:
        emp = db.get(Employee, item.employee_id)
        assert emp is not None
        dept = (
            db.scalar(select(Department.name).where(Department.id == emp.department_id)) if emp.department_id else None
        )
        desig = (
            db.scalar(select(Designation.title).where(Designation.id == emp.designation_id))
            if emp.designation_id
            else None
        )
        content = {
            "company": {
                "name": profile.display_name if profile else "",
                "legal_name": profile.legal_name if profile else None,
            },
            "employee": {"name": emp.full_name, "code": emp.employee_code, "department": dept, "designation": desig},
            "period": {
                "name": period.name,
                "start": period.start_date.isoformat(),
                "end": period.end_date.isoformat(),
                "pay_date": period.pay_date.isoformat(),
            },
            "currency": item.currency,
            "days": {
                "period": str(item.period_days),
                "payable": str(item.payable_days),
                "unpaid": str(item.unpaid_days),
            },
            "overtime_minutes": item.overtime_minutes,
            "earnings": [ln for ln in item.lines if ln["kind"] == "earning"],
            "deductions": [ln for ln in item.lines if ln["kind"] == "deduction"],
            "gross": str(item.gross),
            "total_deductions": str(item.deductions),
            "net": str(item.net),
            "calc_version": run.calc_version,
            "input_hash": item.input_hash,
        }
        if run.statutory_mode == "calculated":
            content["employer_contributions"] = item.employer_contributions or []
            content["statutory"] = {
                k: v
                for k, v in (item.statutory or {}).items()
                if k in ("state", "employer_total", "pf", "esi", "pt", "lwf")
            }
            tds = (item.statutory or {}).get("tds")
            if tds:
                content["statutory"]["tds"] = {
                    k: tds.get(k) for k in ("financial_year", "regime", "legal_framework", "projected_salary")
                } | {"annual_tax": (tds.get("annual") or {}).get("total")}
        db.add(
            Payslip(
                tenant_id=run.tenant_id,
                run_item_id=item.id,
                run_id=run.id,
                period_id=period.id,
                employee_id=emp.id,
                number=f"PS-{period.start_date:%Y%m}-{emp.employee_code}",
                content=content,
                statutory_note=STATUTORY_CALCULATED_NOTE if run.statutory_mode == "calculated" else STATUTORY_NOTE,
            )
        )
    db.flush()


def cancel(db: Session, ctx: AuthContext, run_id: uuid.UUID, data: RunAction) -> RunOut:
    run = _run(db, ctx.tenant_id, run_id)
    db.refresh(run, with_for_update=True)
    _check_version(run, data)
    stale = (
        run.status == RunStatus.PROCESSING
        and run.processing_started_at is not None
        and _now() - run.processing_started_at > timedelta(hours=1)
    )
    if run.status not in CANCELLABLE and not stale:
        raise ConflictError(
            f"A run that is {run.status.replace('_', ' ')} cannot be cancelled", code="run_not_cancellable"
        )
    run.status = RunStatus.CANCELLED
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action="cancelled",
        comment=data.comment,
    )
    audit_service.record(
        db,
        action="payroll.run_cancelled",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"reason": data.comment},
    )
    db.commit()
    return _run_out(db, run)


def list_items(
    db: Session,
    ctx: AuthContext,
    run_id: uuid.UUID,
    *,
    status: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> Page[RunItemOut]:
    _run(db, ctx.tenant_id, run_id)
    stmt = (
        select(PayrollRunItem, Employee)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .where(PayrollRunItem.run_id == run_id, PayrollRunItem.tenant_id == ctx.tenant_id)
    )
    if status:
        stmt = stmt.where(PayrollRunItem.status == status)
    if q:
        stmt = stmt.where(Employee.search_text.contains(q.strip().lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(Employee.employee_code).offset((page - 1) * page_size).limit(page_size)).all()
    return Page.build([_item_out(i, e) for i, e in rows], total, page, page_size)


def _item_out(i: PayrollRunItem, e: Employee, cls: type[RunItemOut] = RunItemOut) -> Any:
    data = {k: getattr(i, k) for k in cls.model_fields if k != "employee"}
    return cls(employee=EmployeeRef.model_validate(e), **data)


def get_item(db: Session, ctx: AuthContext, item_id: uuid.UUID) -> RunItemDetail:
    row = db.execute(
        select(PayrollRunItem, Employee)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .where(PayrollRunItem.tenant_id == ctx.tenant_id, PayrollRunItem.id == item_id)
    ).first()
    if row is None:
        raise NotFoundError("Payroll item not found")
    return _item_out(row[0], row[1], RunItemDetail)


def history(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> list[Any]:
    _run(db, ctx.tenant_id, run_id)
    return approval_service.history(db, ctx.tenant_id, "payroll_run", run_id)


# --- Payments ---------------------------------------------------------------------------


def record_payment(db: Session, ctx: AuthContext, run_id: uuid.UUID, data: PaymentRecord) -> RunOut:
    run = _run(db, ctx.tenant_id, run_id)
    approval_service.lock(db, ctx.tenant_id, run.id, "payroll-payment")
    db.refresh(run, with_for_update=True)
    if run.status not in (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING):
        raise ConflictError("Payments can be recorded only for approved payroll", code="run_not_approved")
    stmt = select(PayrollRunItem).where(PayrollRunItem.run_id == run.id)
    if data.item_ids is not None:
        stmt = stmt.where(PayrollRunItem.id.in_(data.item_ids))
    else:
        stmt = stmt.where(PayrollRunItem.payment_status != "paid")
    items = db.scalars(stmt).all()
    if data.item_ids is not None and len(items) != len(set(data.item_ids)):
        raise ValidationFailedError("Some items do not belong to this run")
    now = _now()
    for item in items:
        if item.payment_status == "paid" and data.status != "paid":
            raise ConflictError(
                "A payment recorded as paid cannot be changed; record an adjustment instead", code="already_paid"
            )
        if data.status == "paid":
            item.payment_status, item.payment_reference, item.paid_at = "paid", data.reference, now
        elif data.status == "failed":
            item.payment_status = "failed"
    db.add(
        PayrollPayment(
            tenant_id=ctx.tenant_id,
            run_id=run.id,
            run_item_id=items[0].id if len(items) == 1 else None,
            status=data.status,
            reference=data.reference,
            note=data.note,
            recorded_by=ctx.user_id,
        )
    )
    db.flush()
    remaining = (
        db.scalar(
            select(func.count())
            .select_from(PayrollRunItem)
            .where(PayrollRunItem.run_id == run.id, PayrollRunItem.payment_status != "paid")
        )
        or 0
    )
    if remaining == 0:
        run.status, run.paid_at = RunStatus.PAID, now
    else:
        run.status = RunStatus.PAYMENT_PROCESSING
    if data.status == "paid":
        _settle_expenses(db, ctx, run, items, now, data.reference)
    settlement_payroll.on_payment(db, ctx, run, items, data.status, data.reference)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="payroll_run",
        subject_id=run.id,
        action=f"payment_{data.status}",
        comment=data.note,
        data={"items": len(items), "reference": data.reference},
    )
    audit_service.record(
        db,
        action=f"payroll.payment_{data.status}",
        resource_type="payroll_run",
        resource_id=run.id,
        ctx=ctx,
        metadata={"items": len(items), "reference": data.reference, "run_status": run.status},
    )
    db.commit()
    return _run_out(db, run)


def _settle_expenses(
    db: Session, ctx: AuthContext, run: PayrollRun, items: Any, now: datetime, reference: str | None
) -> None:
    paid_employees = {i.employee_id for i in items}
    for adj in db.scalars(
        select(PayrollAdjustment).where(
            PayrollAdjustment.applied_run_id == run.id, PayrollAdjustment.expense_claim_id.is_not(None)
        )
    ):
        if adj.employee_id not in paid_employees:
            continue
        claim = db.get(ExpenseClaim, adj.expense_claim_id)
        if claim is not None and claim.status == "reimbursement_processing":
            claim.status, claim.reimbursed_at, claim.reimbursed_by = "reimbursed", now, ctx.user_id
            claim.reimbursement_reference = f"Payroll {reference}" if reference else "Payroll"
            approval_service.record(
                db,
                ctx,
                tenant_id=ctx.tenant_id,
                subject_type="expense_claim",
                subject_id=claim.id,
                action="reimbursed",
                data={"payroll_run_id": str(run.id)},
            )


# --- Adjustments ------------------------------------------------------------------------


def _adjustment_out(db: Session, a: PayrollAdjustment) -> AdjustmentOut:
    out = AdjustmentOut.model_validate(a)
    emp = db.get(Employee, a.employee_id)
    out.employee = EmployeeRef.model_validate(emp) if emp else None
    return out


def list_adjustments(db: Session, ctx: AuthContext, period_id: uuid.UUID | None = None) -> list[AdjustmentOut]:
    stmt = select(PayrollAdjustment).where(PayrollAdjustment.tenant_id == ctx.tenant_id)
    if period_id:
        stmt = stmt.where(PayrollAdjustment.period_id == period_id)
    return [_adjustment_out(db, a) for a in db.scalars(stmt.order_by(PayrollAdjustment.created_at.desc()).limit(500))]


def _open_period(db: Session, tenant_id: uuid.UUID, period_id: uuid.UUID) -> PayrollPeriod:
    period = _period(db, tenant_id, period_id)
    if db.scalar(select(PayrollRun.id).where(PayrollRun.period_id == period.id, PayrollRun.status.in_(LOCKED))):
        raise ConflictError("Payroll for this period is approved. Choose a later period.", code="period_locked")
    return period


def create_adjustment(db: Session, ctx: AuthContext, data: AdjustmentWrite) -> AdjustmentOut:
    emp = approval_service.employee_or_404(db, ctx.tenant_id, data.employee_id)
    _open_period(db, ctx.tenant_id, data.period_id)
    if data.related_run_item_id:
        item = db.scalar(
            select(PayrollRunItem).where(
                PayrollRunItem.tenant_id == ctx.tenant_id, PayrollRunItem.id == data.related_run_item_id
            )
        )
        if item is None or item.employee_id != emp.id:
            raise ValidationFailedError("The related payroll item is not this employee's")
    a = PayrollAdjustment(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data.model_dump())
    db.add(a)
    db.flush()
    audit_service.record(
        db,
        action="payroll.adjustment_created",
        resource_type="payroll_adjustment",
        resource_id=a.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "kind": a.kind, "source": a.source, "period_id": str(a.period_id)},
    )
    db.commit()
    return _adjustment_out(db, a)


def cancel_adjustment(db: Session, ctx: AuthContext, adjustment_id: uuid.UUID) -> AdjustmentOut:
    a = db.scalar(
        select(PayrollAdjustment).where(
            PayrollAdjustment.tenant_id == ctx.tenant_id, PayrollAdjustment.id == adjustment_id
        )
    )
    if a is None:
        raise NotFoundError("Adjustment not found")
    if a.status != "pending":
        raise ConflictError("Only pending adjustments can be cancelled", code="adjustment_applied")
    if a.source in ("arrears", "settlement", "leave_encashment", "loan"):
        raise ConflictError(
            "This amount comes from arrears, a settlement, an encashment or a loan refund: cancel or reverse it there",
            code="managed_adjustment",
        )
    a.status = "cancelled"
    audit_service.record(
        db,
        action="payroll.adjustment_cancelled",
        resource_type="payroll_adjustment",
        resource_id=a.id,
        ctx=ctx,
        metadata={"employee_id": str(a.employee_id)},
    )
    db.commit()
    return _adjustment_out(db, a)


def add_expense_adjustment(db: Session, ctx: AuthContext, claim: ExpenseClaim, period_id: uuid.UUID) -> None:
    _open_period(db, ctx.tenant_id, period_id)
    db.add(
        PayrollAdjustment(
            tenant_id=ctx.tenant_id,
            employee_id=claim.employee_id,
            period_id=period_id,
            kind="earning",
            source="expense",
            label=f"Expense reimbursement {claim.number}",
            amount=claim.total_amount,
            reason=claim.title,
            expense_claim_id=claim.id,
            taxable=False,  # a reimbursement, not salary
            created_by=ctx.user_id,
        )
    )
    db.flush()


# --- Payslips ---------------------------------------------------------------------------


def _payslip_summary(p: Payslip, emp: Employee, item: PayrollRunItem, period: PayrollPeriod) -> PayslipSummary:
    return PayslipSummary(
        id=p.id,
        number=p.number,
        employee=EmployeeRef.model_validate(emp),
        period_name=period.name,
        pay_date=period.pay_date,
        currency=item.currency,
        net=item.net,
        issued_at=p.issued_at,
        payment_status=item.payment_status,
    )


def list_payslips(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool,
    run_id: uuid.UUID | None = None,
    employee_id: uuid.UUID | None = None,
    year: int | None = None,
) -> list[PayslipSummary]:
    stmt = (
        select(Payslip, Employee, PayrollRunItem, PayrollPeriod)
        .join(Employee, Employee.id == Payslip.employee_id)
        .join(PayrollRunItem, PayrollRunItem.id == Payslip.run_item_id)
        .join(PayrollPeriod, PayrollPeriod.id == Payslip.period_id)
        .where(Payslip.tenant_id == ctx.tenant_id)
    )
    if mine:
        if ctx.employee_id is None or not ctx.has(Perm.PAYSLIPS_READ_SELF):
            return []
        stmt = stmt.where(Payslip.employee_id == ctx.employee_id)
    else:
        if not ctx.has(Perm.PAYSLIPS_READ_ALL):
            raise PermissionDeniedError("You cannot view other employees' payslips")
        if run_id:
            stmt = stmt.where(Payslip.run_id == run_id)
        if employee_id:
            stmt = stmt.where(Payslip.employee_id == employee_id)
    if year:
        stmt = stmt.where(PayrollPeriod.start_date >= date(year, 1, 1), PayrollPeriod.start_date <= date(year, 12, 31))
    rows = db.execute(stmt.order_by(PayrollPeriod.start_date.desc(), Employee.employee_code).limit(1000)).all()
    return [_payslip_summary(p, e, i, per) for p, e, i, per in rows]


def get_payslip(db: Session, ctx: AuthContext, payslip_id: uuid.UUID) -> PayslipOut:
    row = db.execute(
        select(Payslip, Employee, PayrollRunItem)
        .join(Employee, Employee.id == Payslip.employee_id)
        .join(PayrollRunItem, PayrollRunItem.id == Payslip.run_item_id)
        .where(Payslip.tenant_id == ctx.tenant_id, Payslip.id == payslip_id)
    ).first()
    if row is None:
        raise NotFoundError("Payslip not found")
    p, emp, item = row
    own = ctx.employee_id == p.employee_id and ctx.has(Perm.PAYSLIPS_READ_SELF)
    if not own and not ctx.has(Perm.PAYSLIPS_READ_ALL):
        raise NotFoundError("Payslip not found")
    if not own:
        audit_service.record(
            db,
            action="payroll.payslip_viewed",
            resource_type="payslip",
            resource_id=p.id,
            ctx=ctx,
            metadata={"employee_id": str(p.employee_id)},
        )
        db.commit()
    return PayslipOut(
        id=p.id,
        number=p.number,
        employee=EmployeeRef.model_validate(emp),
        issued_at=p.issued_at,
        content=p.content,
        statutory_note=p.statutory_note,
        payment_status=item.payment_status,
    )


# --- Exports ----------------------------------------------------------------------------


def export_run(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> Iterator[list[Any]]:
    run = _run(db, ctx.tenant_id, run_id)
    codes: list[str] = []
    for lines in db.scalars(select(PayrollRunItem.lines).where(PayrollRunItem.run_id == run.id)):
        for ln in lines:
            if ln["code"] not in codes:
                codes.append(ln["code"])
    yield [
        "Employee code",
        "Employee",
        "Status",
        "Currency",
        "Period days",
        "Payable days",
        "Unpaid days",
        "Overtime minutes",
        *codes,
        "Gross",
        "Deductions",
        "Net",
        "Payment status",
        "Payment reference",
    ]
    stmt = (
        select(PayrollRunItem, Employee)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .where(PayrollRunItem.run_id == run.id)
        .order_by(Employee.employee_code)
        .execution_options(yield_per=500)
    )
    for item, emp in db.execute(stmt):
        amounts = {ln["code"]: ln["amount"] for ln in item.lines}
        yield [
            emp.employee_code,
            emp.full_name,
            item.status,
            item.currency,
            str(item.period_days),
            str(item.payable_days),
            str(item.unpaid_days),
            item.overtime_minutes,
            *[amounts.get(c, "") for c in codes],
            str(item.gross),
            str(item.deductions),
            str(item.net),
            item.payment_status,
            item.payment_reference or "",
        ]


def record_export(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> None:
    audit_service.record(db, action="payroll.run_exported", resource_type="payroll_run", resource_id=run_id, ctx=ctx)
    db.commit()


def payslip_html(db: Session, ctx: AuthContext, payslip_id: uuid.UUID) -> tuple[str, str]:
    """A self-contained, printable HTML copy of an issued payslip (same access rules as viewing)."""
    from html import escape

    p = get_payslip(db, ctx, payslip_id)
    c = p.content
    cur = c.get("currency", "")

    def rows(lines: list[dict[str, Any]]) -> str:
        return (
            "".join(
                f"<tr><td>{escape(str(ln['name']))}</td><td class=r>{escape(cur)} {escape(str(ln['amount']))}</td></tr>"
                for ln in lines
            )
            or "<tr><td>None</td><td></td></tr>"
        )

    company = escape(str(c["company"].get("legal_name") or c["company"].get("name") or ""))
    emp, period = c["employee"], c["period"]
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Payslip {escape(p.number)}</title>
<style>body{{font-family:system-ui,sans-serif;color:#171717;max-width:720px;margin:24px auto;padding:0 16px}}
h1{{font-size:20px}}table{{width:100%;border-collapse:collapse;margin:12px 0}}
td{{padding:4px 0;border-bottom:1px solid #e8e8e8}}
.r{{text-align:right}}.net{{background:#fff1e5;padding:12px;font-size:18px;font-weight:600}}
.note{{background:#fffbeb;color:#b45309;padding:10px;font-size:13px}}small{{color:#5b5b5b}}</style></head><body>
<h1>{company}</h1><p>Payslip {escape(p.number)} · {escape(str(period["name"]))} ·
pay date {escape(str(period["pay_date"]))}</p>
<p>{escape(str(emp["name"]))} ({escape(str(emp["code"]))}) · {escape(str(c["days"]["payable"]))} payable of
{escape(str(c["days"]["period"]))} days</p>
<h2>Earnings</h2><table>{rows(c.get("earnings", []))}<tr><td><b>Gross</b></td><td class=r><b>{escape(cur)}
{escape(str(c["gross"]))}</b></td></tr></table>
<h2>Deductions</h2><table>{rows(c.get("deductions", []))}<tr><td><b>Total deductions</b></td><td class=r><b>
{escape(cur)} {escape(str(c["total_deductions"]))}</b></td></tr></table>
<p class=net>Net pay {escape(cur)} {escape(str(c["net"]))}</p>
<p class=note>{escape(p.statutory_note or "")}</p>
<small>Payment: {"recorded as paid" if p.payment_status == "paid" else "not yet recorded as paid"}.
Calculation {escape(str(c.get("calc_version", "")))}; inputs hash {escape(str(c.get("input_hash", "")))}.</small>
</body></html>"""
    return html, f"payslip-{p.number}.html"
