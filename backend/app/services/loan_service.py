"""Employee loans and salary advances (Phase 3).

Two products with separate types, permissions, endpoints and screens (``kind`` = ``loan`` |
``advance``) over one recovery ledger, so that payroll has exactly one deduction path.

Lifecycle: draft → submitted → under_approval (after the first of several stages) → approved →
(ready_for_disbursement) → disbursed (recovering) → closed; rejected and cancelled end it early.

- Eligibility is evaluated against the loan type's policy and explained check by check; an
  ineligible application cannot be submitted. The policy is copied onto the application when it
  is submitted, so later policy changes apply to new applications only.
- Approval follows the type's configured stages: the employee's manager (or the manager's active
  delegate), holders of given roles, or any holder of the approve permission within their reach.
  Nobody decides their own application or two stages of the same one.
- A loan is disbursed only when a disbursement with a reference is recorded; the repayment
  schedule is generated then from the disbursed amount.
- Recoveries: payroll (``settlement_payroll``) records them when the run is approved; manual
  repayments, early closure, restructuring and reversals are recorded here. The ledger is
  insert-only; outstanding balances are recomputed from it.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.sql.elements import ColumnElement

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    ApprovalDelegation,
    EmployeeLoan,
    LoanInstallment,
    LoanTransaction,
    LoanType,
    PayrollCaseFile,
    StoredFile,
    TenantMembership,
)
from app.models.employee import Employee, EmployeeStatus
from app.repositories.employee_repository import reporting_line_ids
from app.schemas.common import Page
from app.schemas.settlement import (
    Cancellation,
    Disbursement,
    EligibilityOut,
    LoanApply,
    LoanDecision,
    LoanDetail,
    LoanOut,
    LoanTypeOut,
    LoanTypeWrite,
    LoanUpdate,
    Repayment,
    Restructure,
    Reversal,
    SchedulePreviewIn,
)
from app.services import approval_service, audit_service, file_service, notification_service
from app.services import settlement_common as common
from app.settlement import loans as engine

P = Perm
ZERO = Decimal("0")
OPEN = ("draft", "submitted", "under_approval", "approved", "ready_for_disbursement", "disbursed")
PENDING = ("submitted", "under_approval")
BEFORE_DISBURSEMENT = ("draft", "submitted", "under_approval", "approved", "ready_for_disbursement")
ACTIVE_INSTALLMENT = ("due", "partially_recovered", "deferred")
DEFAULT_STAGES = [{"name": "Approval", "approver": "permission", "role_ids": []}]
MAX_DOC_BYTES = 5 * 1024 * 1024

KINDS: dict[str, dict[str, Any]] = {
    "loan": {
        "self": P.LOANS_REQUEST_SELF,
        "all": P.LOANS_READ_ALL,
        "approve": P.LOANS_APPROVE,
        "disburse": P.LOANS_DISBURSE,
        "manage": P.LOANS_MANAGE,
        "label": "loan",
        "prefix": "LN",
        "sequence": "employee_loan",
        "link": "/loans",
    },
    "advance": {
        "self": P.ADVANCES_REQUEST_SELF,
        "all": P.ADVANCES_READ_ALL,
        "approve": P.ADVANCES_APPROVE,
        "disburse": P.ADVANCES_DISBURSE,
        "manage": P.ADVANCES_MANAGE,
        "label": "salary advance",
        "prefix": "ADV",
        "sequence": "salary_advance",
        "link": "/advances",
    },
}


def _now() -> datetime:
    return datetime.now(UTC)


def _k(kind: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise NotFoundError("Not found")
    return KINDS[kind]


def _commit(db: Session) -> None:
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise ConflictError(
            "This record was changed by someone else. Reload and try again.", code="stale_version"
        ) from None


# --- Types ------------------------------------------------------------------------------


def list_types(db: Session, ctx: AuthContext, kind: str, *, include_inactive: bool = False) -> list[LoanTypeOut]:
    k = _k(kind)
    if not ctx.has_any(k["self"], k["all"], k["manage"], k["approve"]):
        raise PermissionDeniedError(f"You cannot view {k['label']} types")
    stmt = select(LoanType).where(LoanType.tenant_id == ctx.tenant_id, LoanType.kind == kind)
    if not include_inactive or not ctx.has(k["manage"]):
        stmt = stmt.where(LoanType.status == "active")
    return [LoanTypeOut.model_validate(t) for t in db.scalars(stmt.order_by(LoanType.name))]


def _check_stage_roles(db: Session, ctx: AuthContext, data: LoanTypeWrite) -> None:
    from app.models import Role  # noqa: PLC0415

    ids = {r for s in data.approval_stages for r in s.role_ids}
    if not ids:
        return
    found = set(
        db.scalars(
            select(Role.id).where(Role.id.in_(ids), or_(Role.tenant_id == ctx.tenant_id, Role.tenant_id.is_(None)))
        )
    )
    if found != ids:
        raise ValidationFailedError("An approval stage names an unknown role")


def create_type(db: Session, ctx: AuthContext, data: LoanTypeWrite) -> LoanTypeOut:
    k = _k(data.kind)
    if not ctx.has(k["manage"]):
        raise PermissionDeniedError(f"You cannot manage {k['label']} types")
    _check_stage_roles(db, ctx, data)
    if db.scalar(select(LoanType.id).where(LoanType.tenant_id == ctx.tenant_id, LoanType.code == data.code)):
        raise ConflictError("A loan or advance type with this code exists", code="duplicate_code")
    values = data.model_dump()
    values["approval_stages"] = [s.model_dump() for s in data.approval_stages]
    t = LoanType(tenant_id=ctx.tenant_id, created_by=ctx.user_id, updated_by=ctx.user_id, **values)
    db.add(t)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{data.kind}.type_created",
        resource_type="loan_type",
        resource_id=t.id,
        metadata={"code": t.code},
    )
    db.commit()
    return LoanTypeOut.model_validate(t)


def update_type(db: Session, ctx: AuthContext, type_id: uuid.UUID, data: LoanTypeWrite) -> LoanTypeOut:
    t = db.scalar(select(LoanType).where(LoanType.tenant_id == ctx.tenant_id, LoanType.id == type_id))
    if t is None:
        raise NotFoundError("Type not found")
    k = _k(t.kind)
    if not ctx.has(k["manage"]):
        raise PermissionDeniedError(f"You cannot manage {k['label']} types")
    if data.kind != t.kind:
        raise ValidationFailedError("The kind of a type cannot change")
    _check_stage_roles(db, ctx, data)
    before = LoanTypeOut.model_validate(t).model_dump(mode="json")
    values = data.model_dump()
    values["approval_stages"] = [s.model_dump() for s in data.approval_stages]
    for key, value in values.items():
        setattr(t, key, value)
    t.updated_by = ctx.user_id
    db.flush()
    after = LoanTypeOut.model_validate(t).model_dump(mode="json")
    changed = sorted(key for key in after if key not in ("version",) and before.get(key) != after.get(key))
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{t.kind}.type_updated",
        resource_type="loan_type",
        resource_id=t.id,
        metadata={"changed": changed},
    )
    _commit(db)
    return LoanTypeOut.model_validate(t)


def _type(db: Session, ctx: AuthContext, type_id: uuid.UUID, kind: str) -> LoanType:
    t = db.scalar(
        select(LoanType).where(LoanType.tenant_id == ctx.tenant_id, LoanType.id == type_id, LoanType.kind == kind)
    )
    if t is None:
        raise NotFoundError("Type not found")
    return t


# --- Eligibility ------------------------------------------------------------------------


def _months_between(start: date, end: date) -> int:
    months = (end.year - start.year) * 12 + end.month - start.month
    return months - (1 if end.day < start.day else 0)


def _terms(t: LoanType) -> dict[str, Any]:
    return {
        "type_id": str(t.id),
        "code": t.code,
        "name": t.name,
        "type_version": t.version,
        "min_amount": str(t.min_amount) if t.min_amount is not None else None,
        "max_amount": str(t.max_amount) if t.max_amount is not None else None,
        "max_salary_multiple": str(t.max_salary_multiple) if t.max_salary_multiple is not None else None,
        "min_tenure_months": t.min_tenure_months,
        "max_installments": t.max_installments,
        "max_open": t.max_open,
        "interest_method": t.interest_method,
        "annual_interest_rate": str(t.annual_interest_rate),
        "rounding": t.rounding,
        "min_net_pay_percent": str(t.min_net_pay_percent),
        "shortfall_policy": t.shortfall_policy,
        "approval_stages": t.approval_stages or DEFAULT_STAGES,
        "requires_document": t.requires_document,
    }


def evaluate(
    db: Session,
    tenant_id: uuid.UUID,
    emp: Employee,
    t: LoanType,
    amount: Decimal,
    installments: int,
    *,
    exclude: uuid.UUID | None = None,
) -> EligibilityOut:
    today = common.company_today(db, tenant_id)
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, ok: str, fail: str) -> None:
        checks.append({"check": name, "passed": passed, "message": ok if passed else fail})

    status = getattr(emp.status, "value", emp.status)
    allowed = t.eligible_statuses or ["probation", "active"]
    check(
        "employment_status",
        status in allowed,
        f"Employment status {status} is eligible",
        f"Employment status {status} is not eligible (allowed: {', '.join(allowed)})",
    )
    etype = getattr(emp.employment_type, "value", emp.employment_type)
    if t.employment_types:
        check(
            "employment_type",
            etype in t.employment_types,
            f"Employment type {etype} is eligible",
            f"Employment type {etype} is not eligible",
        )
    if t.department_ids:
        check(
            "department",
            emp.department_id in t.department_ids,
            "Department is eligible",
            "This type is not offered to the employee's department",
        )
    if t.designation_ids:
        check(
            "designation",
            emp.designation_id in t.designation_ids,
            "Designation is eligible",
            "This type is not offered for the employee's designation",
        )
    tenure = _months_between(emp.date_of_joining, today)
    check(
        "tenure",
        tenure >= t.min_tenure_months,
        f"Tenure {tenure} month(s) meets the minimum of {t.min_tenure_months}",
        f"Tenure {tenure} month(s) is below the minimum of {t.min_tenure_months}",
    )
    if t.min_amount is not None:
        check(
            "minimum_amount",
            amount >= t.min_amount,
            f"Amount is at least {t.min_amount}",
            f"The minimum amount is {t.min_amount}",
        )
    if t.max_amount is not None:
        check(
            "maximum_amount",
            amount <= t.max_amount,
            f"Amount is within the maximum of {t.max_amount}",
            f"The maximum amount is {t.max_amount}",
        )
    contract = common.contract_on(db, tenant_id, emp.id, today)
    gross = contract.gross if contract.configuration_id else None
    if t.max_salary_multiple is not None:
        if gross is None:
            check(
                "salary_limit",
                False,
                "",
                "No salary configuration is in force, so the salary-based limit cannot be checked",
            )
        else:
            limit = (gross * t.max_salary_multiple).quantize(Decimal("0.01"))
            check(
                "salary_limit",
                amount <= limit,
                f"Amount is within {t.max_salary_multiple} × monthly gross ({limit})",
                f"Amount exceeds {t.max_salary_multiple} × monthly gross ({limit})",
            )
    check(
        "installments",
        installments <= t.max_installments,
        f"{installments} installment(s) allowed",
        f"At most {t.max_installments} installment(s) are allowed",
    )
    open_count = (
        db.scalar(
            select(func.count())
            .select_from(EmployeeLoan)
            .where(
                EmployeeLoan.tenant_id == tenant_id,
                EmployeeLoan.employee_id == emp.id,
                EmployeeLoan.loan_type_id == t.id,
                EmployeeLoan.status.in_(OPEN[1:]),
                EmployeeLoan.id != (exclude or uuid.uuid4()),
            )
        )
        or 0
    )
    check(
        "open_items",
        open_count < t.max_open,
        f"{open_count} open of this type (limit {t.max_open})",
        f"The employee already has {open_count} open of this type (limit {t.max_open})",
    )
    estimate = None
    try:
        plan = engine.schedule(
            amount,
            installments,
            annual_rate=t.annual_interest_rate,
            method=t.interest_method,
            first_month=engine.add_months(today, 1),
            rounding=t.rounding,
        )
        estimate = max(i.amount for i in plan)
    except engine.ScheduleError as exc:
        check("schedule", False, "", str(exc))
    if estimate is not None and t.min_net_pay_percent > 0:
        if gross is None:
            check("minimum_net_pay", False, "", "No salary configuration is in force, so net pay cannot be protected")
        else:
            net_after = gross - contract.deductions - estimate
            floor = (gross * t.min_net_pay_percent / 100).quantize(Decimal("0.01"))
            check(
                "minimum_net_pay",
                net_after >= floor,
                f"Estimated net pay after the installment ({net_after}) stays at or above {floor}",
                f"Estimated net pay after the installment ({net_after}) would fall below {floor} "
                f"({t.min_net_pay_percent}% of gross)",
            )
    return EligibilityOut(
        eligible=all(c["passed"] for c in checks),
        checks=checks,
        monthly_gross=gross,
        estimated_installment=estimate,
    )


def eligibility(db: Session, ctx: AuthContext, kind: str, data: LoanApply) -> EligibilityOut:
    t = _type(db, ctx, data.loan_type_id, kind)
    emp = _applicant(db, ctx, kind, data.employee_id)
    n = _installments(kind, t, data.preferred_installments)
    return evaluate(db, ctx.tenant_id, emp, t, data.requested_amount, n)


def _installments(kind: str, t: LoanType, preferred: int | None) -> int:
    if preferred:
        return preferred
    return 1 if kind == "advance" else t.max_installments


def preview(data: SchedulePreviewIn) -> list[dict[str, Any]]:
    try:
        plan = engine.schedule(
            data.amount,
            data.installments,
            annual_rate=data.annual_interest_rate,
            method=data.interest_method,
            first_month=data.first_month,
            rounding=data.rounding,
        )
    except engine.ScheduleError as exc:
        raise ValidationFailedError(str(exc)) from None
    return [
        {
            "seq": i.seq,
            "due_month": i.due_month,
            "opening_principal": i.opening_principal,
            "principal": i.principal,
            "interest": i.interest,
            "amount": i.amount,
        }
        for i in plan
    ]


# --- Visibility and stages --------------------------------------------------------------


def _applicant(db: Session, ctx: AuthContext, kind: str, employee_id: uuid.UUID | None) -> Employee:
    k = _k(kind)
    if employee_id is None or employee_id == ctx.employee_id:
        if ctx.employee_id is None:
            raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
        if not ctx.has(k["self"]):
            raise PermissionDeniedError(f"You cannot apply for a {k['label']}")
        return common.employee(db, ctx.tenant_id, ctx.employee_id)
    if not ctx.has(k["manage"]):
        raise PermissionDeniedError(f"You cannot apply for a {k['label']} on behalf of an employee")
    return common.employee(db, ctx.tenant_id, employee_id)


def _role_id(db: Session, ctx: AuthContext) -> int | None:
    return db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))


def _delegators(db: Session, ctx: AuthContext) -> set[uuid.UUID]:
    today = common.company_today(db, ctx.tenant_id)
    return set(
        db.scalars(
            select(ApprovalDelegation.delegator_user_id).where(
                ApprovalDelegation.tenant_id == ctx.tenant_id,
                ApprovalDelegation.delegate_user_id == ctx.user_id,
                ApprovalDelegation.revoked_at.is_(None),
                ApprovalDelegation.starts_on <= today,
                ApprovalDelegation.ends_on >= today,
            )
        )
    )


def _stages(loan: EmployeeLoan) -> list[dict[str, Any]]:
    return list(loan.terms.get("approval_stages") or DEFAULT_STAGES)


def _decided_users(db: Session, loan: EmployeeLoan) -> set[uuid.UUID]:
    return {
        r.actor_user_id
        for r in approval_service.history(db, loan.tenant_id, "employee_loan", loan.id)
        if r.action in ("stage_approved", "approved") and r.actor_user_id
    }


def can_decide(db: Session, ctx: AuthContext, loan: EmployeeLoan) -> bool:
    if loan.status not in PENDING:
        return False
    k = KINDS[loan.kind]
    if ctx.employee_id is not None and ctx.employee_id == loan.employee_id:
        return False
    if ctx.user_id in _decided_users(db, loan):
        return False
    stages = _stages(loan)
    if loan.stage_index >= len(stages):
        return False
    stage = stages[loan.stage_index]
    approver = stage.get("approver", "permission")
    if approver == "manager":
        if ctx.has(k["approve"]) and approval_service.in_reporting_line(db, ctx, loan.employee_id):
            return True
        manager_user = approval_service.manager_user(db, ctx.tenant_id, loan.employee_id)
        return manager_user is not None and manager_user in _delegators(db, ctx)
    if not ctx.has(k["approve"]):
        return False
    if approver == "role":
        return _role_id(db, ctx) in (stage.get("role_ids") or [])
    return ctx.has(k["all"]) or approval_service.in_reporting_line(db, ctx, loan.employee_id)


def _can_view(db: Session, ctx: AuthContext, loan: EmployeeLoan) -> bool:
    k = KINDS[loan.kind]
    if ctx.has_any(k["all"], k["manage"], k["disburse"]):
        return True
    if ctx.employee_id == loan.employee_id and ctx.has_any(k["self"], k["approve"]):
        return True
    if ctx.has(k["approve"]) and approval_service.in_reporting_line(db, ctx, loan.employee_id):
        return True
    return can_decide(db, ctx, loan)


def _load(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, *, lock: bool = False) -> EmployeeLoan:
    loan = db.scalar(
        select(EmployeeLoan).where(
            EmployeeLoan.tenant_id == ctx.tenant_id, EmployeeLoan.id == loan_id, EmployeeLoan.kind == kind
        )
    )
    if loan is None or not _can_view(db, ctx, loan):
        raise NotFoundError(f"{KINDS[kind]['label'].capitalize()} not found")
    if lock:
        approval_service.lock(db, ctx.tenant_id, loan.id, "loan")
        db.refresh(loan, with_for_update=True)
    return loan


# --- Output -----------------------------------------------------------------------------


def closure_amount(db: Session, loan: EmployeeLoan, on: date) -> Decimal:
    """Principal outstanding plus interest of installments already due (future interest is not
    charged on early closure)."""
    month = engine.month_start(on)
    interest = db.scalar(
        select(func.coalesce(func.sum(LoanInstallment.interest - LoanInstallment.recovered_interest), 0)).where(
            LoanInstallment.loan_id == loan.id,
            LoanInstallment.status.in_(ACTIVE_INSTALLMENT),
            LoanInstallment.due_month <= month,
        )
    )
    return loan.principal_outstanding + Decimal(interest or 0)


def _out(db: Session, ctx: AuthContext, loan: EmployeeLoan, emp: Employee | None = None) -> dict[str, Any]:
    emp = emp or db.get(Employee, loan.employee_id)
    assert emp is not None
    stages = _stages(loan)
    current = stages[loan.stage_index]["name"] if loan.status in PENDING and loan.stage_index < len(stages) else None
    today = common.company_today(db, ctx.tenant_id)
    return {
        "id": loan.id,
        "number": loan.number,
        "kind": loan.kind,
        "employee": common.employee_brief(emp),
        "loan_type": {
            "id": str(loan.loan_type_id),
            "name": loan.terms.get("name") or "",
            "code": loan.terms.get("code"),
        },
        "status": loan.status,
        "requested_amount": loan.requested_amount,
        "purpose": loan.purpose,
        "preferred_installments": loan.preferred_installments,
        "preferred_installment_amount": loan.preferred_installment_amount,
        "application_date": loan.application_date,
        "recovery_start": loan.recovery_start,
        "approved_amount": loan.approved_amount,
        "installments": loan.installments,
        "interest_method": loan.interest_method,
        "annual_interest_rate": loan.annual_interest_rate,
        "eligibility": loan.eligibility,
        "current_stage": current,
        "stages": [{"name": s["name"], "approver": s.get("approver")} for s in stages],
        "rejection_reason": loan.rejection_reason,
        "disbursed_amount": loan.disbursed_amount,
        "disbursed_on": loan.disbursed_on,
        "disbursement_method": loan.disbursement_method,
        "disbursement_reference": loan.disbursement_reference,
        "principal_outstanding": loan.principal_outstanding,
        "interest_outstanding": loan.interest_outstanding,
        "closure_amount": closure_amount(db, loan, today) if loan.status == "disbursed" else None,
        "closed_at": loan.closed_at,
        "closure_reason": loan.closure_reason,
        "cancel_reason": loan.cancel_reason,
        "remarks": loan.remarks,
        "can_decide": can_decide(db, ctx, loan),
        "version": loan.version,
    }


def detail(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID) -> LoanDetail:
    loan = _load(db, ctx, kind, loan_id)
    return _detail(db, ctx, loan)


def _detail(db: Session, ctx: AuthContext, loan: EmployeeLoan) -> LoanDetail:
    schedule = db.scalars(
        select(LoanInstallment)
        .where(LoanInstallment.loan_id == loan.id)
        .order_by(LoanInstallment.schedule_version, LoanInstallment.seq)
    ).all()
    txns = db.scalars(
        select(LoanTransaction).where(LoanTransaction.loan_id == loan.id).order_by(LoanTransaction.created_at)
    ).all()
    reversed_ids = {t.reverses_id for t in txns if t.reverses_id}
    docs = db.execute(
        select(PayrollCaseFile, StoredFile)
        .join(StoredFile, StoredFile.id == PayrollCaseFile.file_id)
        .where(PayrollCaseFile.subject_type == "employee_loan", PayrollCaseFile.subject_id == loan.id)
        .order_by(PayrollCaseFile.created_at)
    ).all()
    return LoanDetail(
        **_out(db, ctx, loan),
        schedule=schedule,
        transactions=[
            {
                **{
                    c: getattr(t, c)
                    for c in (
                        "id",
                        "kind",
                        "amount",
                        "principal",
                        "interest",
                        "effective_date",
                        "run_id",
                        "reference",
                        "note",
                        "reverses_id",
                        "created_at",
                    )
                },
                "reversed": t.id in reversed_ids,
            }
            for t in txns
        ],
        history=_history(db, loan),
        documents=[
            {
                "id": str(cf.id),
                "name": f.original_name,
                "note": cf.note,
                "scan_status": f.scan_status,
                "uploaded_at": cf.created_at,
            }
            for cf, f in docs
        ],
    )


def _history(db: Session, loan: EmployeeLoan) -> list[dict[str, Any]]:
    from app.models import User  # noqa: PLC0415

    rows = approval_service.history(db, loan.tenant_id, "employee_loan", loan.id)
    names = {
        u.id: u.full_name
        for u in db.scalars(select(User).where(User.id.in_({r.actor_user_id for r in rows if r.actor_user_id})))
    }
    return [
        {
            "action": r.action,
            "actor": names.get(r.actor_user_id) if r.actor_user_id else None,
            "comment": r.comment,
            "data": r.data,
            "at": r.created_at,
        }
        for r in rows
    ]


def list_loans(
    db: Session,
    ctx: AuthContext,
    kind: str,
    *,
    status: str | None = None,
    employee_id: uuid.UUID | None = None,
    mine: bool = False,
    queue: bool = False,
    page: int = 1,
    page_size: int = 25,
) -> Page[LoanOut]:
    k = _k(kind)
    stmt = (
        select(EmployeeLoan, Employee)
        .join(Employee, Employee.id == EmployeeLoan.employee_id)
        .where(EmployeeLoan.tenant_id == ctx.tenant_id, EmployeeLoan.kind == kind)
    )
    if mine:
        if ctx.employee_id is None:
            return Page.build([], 0, page, page_size)
        stmt = stmt.where(EmployeeLoan.employee_id == ctx.employee_id)
    elif not ctx.has_any(k["all"], k["manage"], k["disburse"]):
        conditions: list[ColumnElement[bool]] = []
        if ctx.employee_id and ctx.has(k["approve"]):
            conditions.append(EmployeeLoan.employee_id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
        if ctx.employee_id and ctx.has_any(k["self"], k["approve"]):
            conditions.append(EmployeeLoan.employee_id == ctx.employee_id)
        delegators = _delegators(db, ctx)
        if delegators:
            managed = select(TenantMembership.employee_id).where(
                TenantMembership.tenant_id == ctx.tenant_id, TenantMembership.user_id.in_(delegators)
            )
            conditions.append(Employee.manager_id.in_(managed))
        if not conditions:
            raise PermissionDeniedError(f"You cannot view {k['label']}s")
        stmt = stmt.where(or_(*conditions))
    if status:
        stmt = stmt.where(EmployeeLoan.status == status)
    if employee_id:
        stmt = stmt.where(EmployeeLoan.employee_id == employee_id)
    if queue:
        stmt = stmt.where(
            EmployeeLoan.status.in_(PENDING), EmployeeLoan.employee_id != (ctx.employee_id or uuid.uuid4())
        )
    rows = db.execute(stmt.order_by(EmployeeLoan.created_at.desc())).all()
    if queue:
        rows = [r for r in rows if can_decide(db, ctx, r[0])]
    total = len(rows)
    window = rows[(page - 1) * page_size : page * page_size]
    return Page.build([LoanOut(**_out(db, ctx, loan, emp)) for loan, emp in window], total, page, page_size)


# --- Applications -----------------------------------------------------------------------


def apply(db: Session, ctx: AuthContext, kind: str, data: LoanApply) -> LoanDetail:
    k = _k(kind)
    emp = _applicant(db, ctx, kind, data.employee_id)
    t = _type(db, ctx, data.loan_type_id, kind)
    if t.status != "active":
        raise ConflictError("This type is not offered any more", code="type_inactive")
    if kind == "advance" and data.preferred_installments and data.preferred_installments > t.max_installments:
        raise ValidationFailedError(f"At most {t.max_installments} recovery month(s)")
    loan = EmployeeLoan(
        tenant_id=ctx.tenant_id,
        number=common.next_number(db, ctx.tenant_id, k["sequence"], k["prefix"]),
        kind=kind,
        employee_id=emp.id,
        loan_type_id=t.id,
        status="draft",
        requested_amount=data.requested_amount,
        purpose=data.purpose,
        preferred_installments=data.preferred_installments,
        preferred_installment_amount=data.preferred_installment_amount,
        recovery_start=engine.month_start(data.recovery_start) if data.recovery_start else None,
        remarks=data.remarks,
        application_date=common.company_today(db, ctx.tenant_id),
        terms=_terms(t),
        created_by=ctx.user_id,
    )
    db.add(loan)
    db.flush()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="created",
        data={"amount": str(loan.requested_amount)},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.created",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(emp.id), "type": t.code},
    )
    db.commit()
    return _detail(db, ctx, loan)


def _own_draft(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID) -> EmployeeLoan:
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if loan.status != "draft":
        raise ConflictError("Only a draft can be changed", code="not_draft")
    if loan.employee_id != ctx.employee_id and not ctx.has(KINDS[kind]["manage"]):
        raise PermissionDeniedError("Only the applicant can change this application")
    return loan


def update(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: LoanUpdate) -> LoanDetail:
    loan = _own_draft(db, ctx, kind, loan_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        if key == "recovery_start" and value is not None:
            value = engine.month_start(value)
        if key in ("requested_amount", "purpose") and value is None:
            continue
        setattr(loan, key, value)
    _commit(db)
    return _detail(db, ctx, loan)


def submit(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID) -> LoanDetail:
    loan = _own_draft(db, ctx, kind, loan_id)
    t = db.get(LoanType, loan.loan_type_id)
    assert t is not None
    if t.status != "active":
        raise ConflictError("This type is not offered any more", code="type_inactive")
    emp = common.employee(db, ctx.tenant_id, loan.employee_id)
    n = _installments(kind, t, loan.preferred_installments)
    result = evaluate(db, ctx.tenant_id, emp, t, loan.requested_amount, n, exclude=loan.id)
    loan.eligibility = [c.model_dump() for c in result.checks]
    if not result.eligible:
        db.commit()  # keep the explanation on the draft
        raise ValidationFailedError(
            "The application does not meet the policy",
            code="not_eligible",
            details=[{"field": c.check, "message": c.message} for c in result.checks if not c.passed],
        )
    if t.requires_document and not db.scalar(
        select(PayrollCaseFile.id).where(
            PayrollCaseFile.subject_type == "employee_loan", PayrollCaseFile.subject_id == loan.id
        )
    ):
        raise ValidationFailedError("Attach a supporting document first", code="document_required")
    loan.terms = _terms(t)
    loan.status, loan.stage_index, loan.submitted_at = "submitted", 0, _now()
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="submitted",
        data={"amount": str(loan.requested_amount)},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.submitted",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id)},
    )
    _notify_stage(db, ctx, loan)
    _commit(db)
    return _detail(db, ctx, loan)


def _notify_stage(db: Session, ctx: AuthContext, loan: EmployeeLoan) -> None:
    """Tell the people who can decide the current stage (manager and role stages)."""
    stages = _stages(loan)
    if loan.stage_index >= len(stages):
        return
    stage = stages[loan.stage_index]
    users: list[uuid.UUID | None] = []
    if stage.get("approver") == "manager":
        users.append(approval_service.manager_user(db, ctx.tenant_id, loan.employee_id))
    elif stage.get("approver") == "role":
        users.extend(
            db.scalars(
                select(TenantMembership.user_id).where(
                    TenantMembership.tenant_id == ctx.tenant_id,
                    TenantMembership.role_id.in_(stage.get("role_ids") or []),
                )
            )
        )
    label = KINDS[loan.kind]["label"]
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=users,
        type=f"{loan.kind}.approval_pending",
        title=f"A {label} application ({loan.number}) is waiting for your approval",
        body=f"Stage: {stage['name']}",
        resource_type="employee_loan",
        resource_id=loan.id,
        link=f"{KINDS[loan.kind]['link']}/{loan.id}",
        dedupe_key=f"loan:{loan.id}:stage:{loan.stage_index}",
        exclude_user=ctx.user_id,
    )


def _notify_employee(
    db: Session, ctx: AuthContext, loan: EmployeeLoan, event: str, title: str, body: str | None = None
) -> None:
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, loan.employee_id)],
        type=f"{loan.kind}.{event}",
        title=title,
        body=body,
        resource_type="employee_loan",
        resource_id=loan.id,
        link=f"/my-loans?kind={loan.kind}",
        exclude_user=ctx.user_id,
    )


def decide(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: LoanDecision) -> LoanDetail:
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if loan.status not in PENDING:
        raise ConflictError("This application has already been decided", code="already_decided")
    if ctx.employee_id is not None and ctx.employee_id == loan.employee_id:
        raise PermissionDeniedError("You cannot approve or reject your own application", code="self_approval")
    if not can_decide(db, ctx, loan):
        raise PermissionDeniedError("This application is waiting for another approver", code="wrong_stage")
    stages = _stages(loan)
    stage = stages[loan.stage_index]
    label = KINDS[kind]["label"]
    if data.action == "reject":
        loan.status, loan.rejection_reason = "rejected", (data.comment or "").strip()
        loan.decided_by, loan.decided_at = ctx.user_id, _now()
        action = "rejected"
        _notify_employee(
            db, ctx, loan, "rejected", f"Your {label} application {loan.number} was rejected", loan.rejection_reason
        )
    elif loan.stage_index < len(stages) - 1:
        loan.stage_index += 1
        loan.status = "under_approval"
        action = "stage_approved"
        _notify_stage(db, ctx, loan)
    else:
        t = db.get(LoanType, loan.loan_type_id)
        assert t is not None
        amount = data.approved_amount or loan.requested_amount
        if amount > loan.requested_amount:
            raise ValidationFailedError("The approved amount cannot exceed the requested amount")
        n = data.installments or _installments(kind, t, loan.preferred_installments)
        max_n = int(loan.terms.get("max_installments") or t.max_installments)
        if n > max_n:
            raise ValidationFailedError(f"At most {max_n} installment(s) are allowed by the policy")
        try:
            engine.schedule(
                amount,
                n,
                annual_rate=Decimal(loan.terms["annual_interest_rate"]),
                method=loan.terms["interest_method"],
                first_month=date(2000, 1, 1),
                rounding=loan.terms["rounding"],
            )
        except engine.ScheduleError as exc:
            raise ValidationFailedError(str(exc)) from None
        loan.approved_amount, loan.installments = amount, n
        loan.interest_method = loan.terms["interest_method"]
        loan.annual_interest_rate = Decimal(loan.terms["annual_interest_rate"])
        loan.rounding = loan.terms["rounding"]
        if data.recovery_start:
            loan.recovery_start = engine.month_start(data.recovery_start)
        loan.status, loan.decided_by, loan.decided_at = "approved", ctx.user_id, _now()
        action = "approved"
        _notify_employee(
            db,
            ctx,
            loan,
            "approved",
            f"Your {label} application {loan.number} was approved",
            f"Approved amount {amount} in {n} installment(s)",
        )
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action=action,
        comment=data.comment,
        data={"stage": stage["name"], "approved_amount": str(loan.approved_amount) if action == "approved" else None},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.{action}",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id), "stage": stage["name"]},
    )
    _commit(db)
    return _detail(db, ctx, loan)


def cancel(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: Cancellation) -> LoanDetail:
    loan = _load(db, ctx, kind, loan_id, lock=True)
    k = KINDS[kind]
    own = loan.employee_id == ctx.employee_id
    if loan.status not in BEFORE_DISBURSEMENT:
        raise ConflictError("Only an application that has not been disbursed can be cancelled", code="not_cancellable")
    if not (own or ctx.has_any(k["manage"], k["disburse"])):
        raise PermissionDeniedError(f"You cannot cancel this {k['label']}")
    loan.status, loan.cancelled_at, loan.cancel_reason = "cancelled", _now(), data.reason
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="cancelled",
        comment=data.reason,
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.cancelled",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id)},
    )
    _commit(db)
    return _detail(db, ctx, loan)


# --- Documents --------------------------------------------------------------------------


def attach(
    db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, *, data: bytes, filename: str | None, note: str | None
) -> LoanDetail:
    loan = _load(db, ctx, kind, loan_id, lock=True)
    k = KINDS[kind]
    if not (
        (loan.employee_id == ctx.employee_id and loan.status in ("draft", "submitted", "under_approval"))
        or ctx.has(k["manage"])
    ):
        raise PermissionDeniedError("You cannot add documents to this application")
    stored = file_service.store(
        db,
        tenant_id=ctx.tenant_id,
        purpose="loan_document",
        data=data,
        filename=filename,
        accept="pdf_or_image",
        max_bytes=MAX_DOC_BYTES,
        uploaded_by=ctx.user_id,
    )
    db.add(
        PayrollCaseFile(
            tenant_id=ctx.tenant_id,
            subject_type="employee_loan",
            subject_id=loan.id,
            employee_id=loan.employee_id,
            file_id=stored.id,
            note=note,
            uploaded_by=ctx.user_id,
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.document_attached",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"size_bytes": len(data)},
    )
    db.commit()
    return _detail(db, ctx, loan)


def document(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, doc_id: uuid.UUID) -> tuple[bytes, str, str]:
    loan = _load(db, ctx, kind, loan_id)
    cf = db.scalar(select(PayrollCaseFile).where(PayrollCaseFile.id == doc_id, PayrollCaseFile.subject_id == loan.id))
    if cf is None:
        raise NotFoundError("Document not found")
    found = file_service.read(db, ctx.tenant_id, cf.file_id)
    if found is None:
        raise NotFoundError("Document not found")
    content, stored = found
    file_service.ensure_servable(stored)
    if loan.employee_id != ctx.employee_id:
        audit_service.record(
            db,
            ctx=ctx,
            action=f"{kind}.document_viewed",
            resource_type="employee_loan",
            resource_id=loan.id,
            metadata={"document_id": str(cf.id)},
        )
        db.commit()
    return content, stored.content_type, f"{loan.number}-{str(cf.id)[:8]}.{stored.storage_key.rsplit('.', 1)[-1]}"


# --- Disbursement -----------------------------------------------------------------------


def prepare(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID) -> LoanDetail:
    k = _k(kind)
    if not ctx.has(k["disburse"]):
        raise PermissionDeniedError(f"You cannot disburse {k['label']}s")
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if loan.status != "approved":
        raise ConflictError("Only an approved application can be prepared for disbursement", code="not_approved")
    loan.status = "ready_for_disbursement"
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="ready_for_disbursement",
    )
    audit_service.record(
        db, ctx=ctx, action=f"{kind}.ready_for_disbursement", resource_type="employee_loan", resource_id=loan.id
    )
    _commit(db)
    return _detail(db, ctx, loan)


def _existing_key(db: Session, tenant_id: uuid.UUID, key: str | None, loan_id: uuid.UUID) -> LoanTransaction | None:
    if not key:
        return None
    txn = db.scalar(
        select(LoanTransaction).where(LoanTransaction.tenant_id == tenant_id, LoanTransaction.idempotency_key == key)
    )
    if txn is not None and txn.loan_id != loan_id:
        raise ConflictError("This idempotency key was used for another record", code="idempotency_conflict")
    return txn


def _write_schedule(
    db: Session, loan: EmployeeLoan, plan: list[engine.Installment], version: int, note: str | None = None
) -> None:
    for i in plan:
        db.add(
            LoanInstallment(
                tenant_id=loan.tenant_id,
                loan_id=loan.id,
                schedule_version=version,
                seq=i.seq,
                due_month=i.due_month,
                opening_principal=i.opening_principal,
                principal=i.principal,
                interest=i.interest,
                amount=i.amount,
                note=note,
            )
        )
    loan.schedule_version = version


def disburse(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: Disbursement) -> LoanDetail:
    k = _k(kind)
    if not ctx.has(k["disburse"]):
        raise PermissionDeniedError(f"You cannot disburse {k['label']}s")
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if _existing_key(db, ctx.tenant_id, data.idempotency_key, loan.id) is not None:
        return _detail(db, ctx, loan)  # the same request, already recorded
    if loan.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot disburse your own loan or advance", code="self_approval")
    if loan.status not in ("approved", "ready_for_disbursement"):
        raise ConflictError("Only an approved application can be disbursed", code="not_approved")
    assert loan.approved_amount is not None and loan.installments is not None
    if data.amount > loan.approved_amount:
        raise ValidationFailedError("The disbursed amount cannot exceed the approved amount")
    first = engine.month_start(
        data.first_recovery_month or loan.recovery_start or engine.add_months(data.disbursed_on, 1)
    )
    if first < engine.month_start(data.disbursed_on):
        raise ValidationFailedError("Recovery cannot start before the month of disbursement")
    try:
        plan = engine.schedule(
            data.amount,
            loan.installments,
            annual_rate=loan.annual_interest_rate,
            method=loan.interest_method,
            first_month=first,
            rounding=loan.rounding,
        )
    except engine.ScheduleError as exc:
        raise ValidationFailedError(str(exc)) from None
    _write_schedule(db, loan, plan, 1)
    loan.disbursed_amount, loan.disbursed_on, loan.disbursement_method = data.amount, data.disbursed_on, data.method
    loan.disbursement_reference, loan.disbursement_note, loan.disbursed_by = data.reference, data.note, ctx.user_id
    loan.recovery_start = first
    loan.status = "disbursed"
    db.add(
        LoanTransaction(
            tenant_id=ctx.tenant_id,
            loan_id=loan.id,
            employee_id=loan.employee_id,
            kind="disbursement",
            amount=data.amount,
            principal=data.amount,
            interest=ZERO,
            effective_date=data.disbursed_on,
            reference=data.reference,
            note=data.note,
            idempotency_key=data.idempotency_key,
            created_by=ctx.user_id,
        )
    )
    db.flush()
    recompute(db, loan)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="disbursed",
        data={"amount": str(data.amount), "reference": data.reference, "method": data.method},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.disbursed",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id), "amount": str(data.amount), "method": data.method},
    )
    _notify_employee(
        db,
        ctx,
        loan,
        "disbursed",
        f"Your {k['label']} {loan.number} was disbursed",
        f"Amount {data.amount}; recovery from {first.strftime('%b %Y')}",
    )
    try:
        _commit(db)
    except IntegrityError:
        db.rollback()
        raise ConflictError("This disbursement was already recorded", code="duplicate") from None
    return _detail(db, ctx, loan)


# --- Ledger -----------------------------------------------------------------------------


def recompute(db: Session, loan: EmployeeLoan) -> None:
    """Outstanding principal from the ledger; outstanding interest from the live schedule."""
    db.flush()
    rows = db.execute(
        select(LoanTransaction.kind, func.sum(LoanTransaction.principal))
        .where(LoanTransaction.loan_id == loan.id)
        .group_by(LoanTransaction.kind)
    ).all()
    sums = {kind: Decimal(v or 0) for kind, v in rows}
    reversed_principal = db.scalar(
        select(func.coalesce(func.sum(LoanTransaction.principal), 0)).where(
            LoanTransaction.loan_id == loan.id, LoanTransaction.kind == "reversal"
        )
    )
    recovered = sum(
        (sums.get(x, ZERO) for x in ("payroll_recovery", "manual_repayment", "early_closure", "settlement_recovery")),
        ZERO,
    )
    loan.principal_outstanding = max(
        sums.get("disbursement", ZERO) - recovered + Decimal(reversed_principal or 0), ZERO
    )
    interest = db.scalar(
        select(func.coalesce(func.sum(LoanInstallment.interest - LoanInstallment.recovered_interest), 0)).where(
            LoanInstallment.loan_id == loan.id, LoanInstallment.status.in_(ACTIVE_INSTALLMENT)
        )
    )
    loan.interest_outstanding = Decimal(interest or 0)


def _dues(db: Session, loan: EmployeeLoan, *, up_to: date | None = None) -> list[engine.Due]:
    stmt = select(LoanInstallment).where(
        LoanInstallment.loan_id == loan.id, LoanInstallment.status.in_(ACTIVE_INSTALLMENT)
    )
    if up_to is not None:
        stmt = stmt.where(LoanInstallment.due_month <= engine.month_start(up_to))
    return [
        engine.Due(str(i.id), i.due_month, i.interest - i.recovered_interest, i.principal - i.recovered_principal)
        for i in db.scalars(stmt.order_by(LoanInstallment.due_month, LoanInstallment.seq))
    ]


def apply_allocation(db: Session, allocation: list[dict[str, str]], *, sign: int = 1) -> None:
    for a in allocation:
        if not a.get("installment_id"):
            continue
        inst = db.get(LoanInstallment, uuid.UUID(a["installment_id"]), with_for_update=True)
        if inst is None:
            continue
        inst.recovered_principal += sign * Decimal(a["principal"])
        inst.recovered_interest += sign * Decimal(a["interest"])
        if (
            inst.recovered_principal < 0
            or inst.recovered_interest < 0
            or inst.recovered_principal > inst.principal
            or inst.recovered_interest > inst.interest
        ):
            raise ConflictError("The schedule changed since this was calculated. Recalculate.", code="inputs_changed")
        if inst.status in ("superseded", "waived"):
            continue
        if inst.recovered_principal + inst.recovered_interest >= inst.amount:
            inst.status = "recovered"
        elif inst.recovered_principal or inst.recovered_interest:
            inst.status = "partially_recovered"
        else:
            inst.status = "due"


def _next_seq(db: Session, loan: EmployeeLoan) -> int:
    return (
        int(
            db.scalar(select(func.coalesce(func.max(LoanInstallment.seq), 0)).where(LoanInstallment.loan_id == loan.id))
            or 0
        )
        + 1
    )


def _supersede(db: Session, loan: EmployeeLoan, *, after: date | None = None) -> tuple[int, Decimal]:
    """Mark unrecovered installments (due after ``after`` when given) superseded. Returns how
    many and the interest that will no longer be charged."""
    stmt = select(LoanInstallment).where(
        LoanInstallment.loan_id == loan.id, LoanInstallment.status.in_(ACTIVE_INSTALLMENT)
    )
    if after is not None:
        stmt = stmt.where(LoanInstallment.due_month > engine.month_start(after))
    n, dropped = 0, ZERO
    for inst in db.scalars(stmt):
        dropped += inst.interest - inst.recovered_interest
        inst.status = "superseded"
        n += 1
    return n, dropped


def _close_if_repaid(db: Session, loan: EmployeeLoan, reason: str) -> None:
    recompute(db, loan)
    if loan.principal_outstanding == 0 and loan.interest_outstanding == 0:
        _supersede(db, loan)
        loan.status, loan.closed_at, loan.closure_reason = "closed", _now(), reason
        loan.recover_in_full_period_id = None


def _manage(ctx: AuthContext, kind: str) -> None:
    k = _k(kind)
    if not ctx.has(k["manage"]):
        raise PermissionDeniedError(f"You cannot record {k['label']} repayments")


def repay(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: Repayment) -> LoanDetail:
    _manage(ctx, kind)
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if _existing_key(db, ctx.tenant_id, data.idempotency_key, loan.id) is not None:
        return _detail(db, ctx, loan)
    if loan.status != "disbursed":
        raise ConflictError("Repayments can be recorded only while the loan is being recovered", code="not_active")
    closing = closure_amount(db, loan, data.paid_on)
    if data.amount > closing:
        raise ValidationFailedError(f"The amount exceeds what is owed ({closing})", code="overpayment")
    if data.close and data.amount != closing:
        raise ValidationFailedError(
            f"Early closure needs exactly the closure amount ({closing})", code="closure_amount"
        )
    due_now = _dues(db, loan, up_to=data.paid_on)
    allocation, left = engine.allocate(due_now, data.amount)
    if left > 0:
        allocation.append({"installment_id": "", "principal": str(left), "interest": "0"})
    principal, interest = engine.split(allocation)
    txn = LoanTransaction(
        tenant_id=ctx.tenant_id,
        loan_id=loan.id,
        employee_id=loan.employee_id,
        kind="early_closure" if data.close else "manual_repayment",
        amount=data.amount,
        principal=principal,
        interest=interest,
        effective_date=data.paid_on,
        reference=data.reference,
        note=data.note,
        allocation=allocation,
        idempotency_key=data.idempotency_key,
        created_by=ctx.user_id,
    )
    db.add(txn)
    apply_allocation(db, allocation)
    recompute(db, loan)
    if data.close or loan.principal_outstanding == 0:
        _close_if_repaid(db, loan, "early_closure" if data.close else "repaid")
    elif left > 0:
        # A prepayment: the remaining schedule is regenerated from the new outstanding principal.
        future = db.scalars(
            select(LoanInstallment)
            .where(
                LoanInstallment.loan_id == loan.id,
                LoanInstallment.status.in_(ACTIVE_INSTALLMENT),
                LoanInstallment.due_month > engine.month_start(data.paid_on),
            )
            .order_by(LoanInstallment.due_month)
        ).all()
        count = len(future) or 1
        if data.reschedule == "keep_installment" and future:
            each = future[0].principal or Decimal("1")
            count = max(1, int((loan.principal_outstanding / each).to_integral_value(rounding="ROUND_CEILING")))
        start = future[0].due_month if future else engine.add_months(data.paid_on, 1)
        _supersede(db, loan, after=data.paid_on)
        unscheduled = loan.principal_outstanding - sum((d.principal for d in _dues(db, loan)), ZERO)
        if unscheduled > 0:
            plan = engine.schedule(
                unscheduled,
                count,
                annual_rate=loan.annual_interest_rate,
                method=loan.interest_method,
                first_month=start,
                rounding=loan.rounding,
                first_seq=_next_seq(db, loan),
            )
            _write_schedule(db, loan, plan, loan.schedule_version + 1, note=f"After prepayment ({data.reschedule})")
        recompute(db, loan)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action=txn.kind,
        data={"amount": str(data.amount), "reference": data.reference},
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.{txn.kind}",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id), "amount": str(data.amount)},
    )
    try:
        _commit(db)
    except IntegrityError:
        db.rollback()
        raise ConflictError("This repayment was already recorded", code="duplicate") from None
    return _detail(db, ctx, loan)


def restructure(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: Restructure) -> LoanDetail:
    _manage(ctx, kind)
    loan = _load(db, ctx, kind, loan_id, lock=True)
    if loan.status != "disbursed":
        raise ConflictError("Only a loan being recovered can be restructured", code="not_active")
    if kind == "advance" and data.annual_interest_rate:
        raise ValidationFailedError("Salary advances are interest-free")
    recompute(db, loan)
    if loan.principal_outstanding <= 0:
        raise ConflictError("Nothing is outstanding", code="nothing_outstanding")
    from app.models import PayrollPeriod, PayrollRun  # noqa: PLC0415

    first = engine.month_start(data.first_month)
    locked = db.scalar(
        select(PayrollPeriod.id)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .where(
            PayrollPeriod.tenant_id == ctx.tenant_id,
            PayrollPeriod.start_date >= first,
            PayrollRun.status.in_(common.LOCKED),
        )
        .limit(1)
    )
    if locked:
        raise ValidationFailedError("Payroll is already approved for that month; start the new schedule later")
    rate = data.annual_interest_rate if data.annual_interest_rate is not None else loan.annual_interest_rate
    try:
        plan = engine.schedule(
            loan.principal_outstanding,
            data.installments,
            annual_rate=rate,
            method=loan.interest_method if rate or loan.interest_method == "none" else "none",
            first_month=first,
            rounding=loan.rounding,
            first_seq=_next_seq(db, loan),
        )
    except engine.ScheduleError as exc:
        raise ValidationFailedError(str(exc)) from None
    count, dropped = _supersede(db, loan)
    _write_schedule(db, loan, plan, loan.schedule_version + 1, note=f"Restructured: {data.reason}"[:500])
    loan.annual_interest_rate = rate
    loan.installments = data.installments
    recompute(db, loan)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="restructured",
        comment=data.reason,
        data={
            "installments": data.installments,
            "first_month": str(first),
            "rate": str(rate),
            "superseded": count,
            "unrecovered_interest_dropped": str(dropped),
        },
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.restructured",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id), "installments": data.installments, "rate": str(rate)},
    )
    _commit(db)
    return _detail(db, ctx, loan)


def reverse(db: Session, ctx: AuthContext, kind: str, loan_id: uuid.UUID, data: Reversal) -> LoanDetail:
    _manage(ctx, kind)
    loan = _load(db, ctx, kind, loan_id, lock=True)
    txn = db.scalar(
        select(LoanTransaction).where(LoanTransaction.id == data.transaction_id, LoanTransaction.loan_id == loan.id)
    )
    if txn is None:
        raise NotFoundError("Transaction not found")
    if txn.kind not in ("manual_repayment", "early_closure", "payroll_recovery", "settlement_recovery"):
        raise ConflictError("Only repayments and recoveries can be reversed", code="not_reversible")
    if db.scalar(select(LoanTransaction.id).where(LoanTransaction.reverses_id == txn.id)):
        raise ConflictError("This transaction was already reversed", code="already_reversed")
    refund = None
    if txn.kind in ("payroll_recovery", "settlement_recovery"):
        if data.refund_period_id is None:
            raise ValidationFailedError(
                "A payroll recovery was deducted from salary: choose the open period in which to refund it",
                details=[{"field": "refund_period_id", "message": "Required"}],
            )
        common.open_period(db, ctx.tenant_id, data.refund_period_id)
        refund = common.add_adjustment(
            db,
            tenant_id=ctx.tenant_id,
            employee_id=loan.employee_id,
            period_id=data.refund_period_id,
            kind="earning",
            source="loan",
            source_id=loan.id,
            source_key=f"loan-refund:{txn.id}",
            label=f"Refund of {KINDS[kind]['label']} recovery {loan.number}",
            amount=txn.amount,
            reason=data.reason,
            taxable=False,
            created_by=ctx.user_id,
        )
    rev = LoanTransaction(
        tenant_id=ctx.tenant_id,
        loan_id=loan.id,
        employee_id=loan.employee_id,
        kind="reversal",
        amount=txn.amount,
        principal=txn.principal,
        interest=txn.interest,
        effective_date=common.company_today(db, ctx.tenant_id),
        reference=txn.reference,
        note=data.reason,
        allocation=txn.allocation,
        reverses_id=txn.id,
        created_by=ctx.user_id,
    )
    db.add(rev)
    reopened = False
    # Installments regenerated since (superseded) are left alone: the reinstated amount then gets
    # its own installment below.
    apply_allocation(
        db, [a for a in txn.allocation if a.get("installment_id") and _active(db, a["installment_id"])], sign=-1
    )
    if loan.status == "closed":
        loan.status, loan.closed_at, loan.closure_reason = "disbursed", None, None
        reopened = True
    recompute(db, loan)
    scheduled = sum((d.principal for d in _dues(db, loan)), ZERO)
    gap = loan.principal_outstanding - scheduled
    if gap > 0:
        month = engine.add_months(common.company_today(db, ctx.tenant_id), 1)
        plan = engine.schedule(gap, 1, first_month=month, rounding="paise", first_seq=_next_seq(db, loan))
        _write_schedule(db, loan, plan, loan.schedule_version + 1, note="Reinstated by a reversal")
        recompute(db, loan)
    approval_service.record(
        db,
        ctx,
        tenant_id=ctx.tenant_id,
        subject_type="employee_loan",
        subject_id=loan.id,
        action="reversed",
        comment=data.reason,
        data={
            "transaction_id": str(txn.id),
            "amount": str(txn.amount),
            "reopened": reopened,
            "refund_adjustment_id": str(refund.id) if refund else None,
        },
    )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"{kind}.transaction_reversed",
        resource_type="employee_loan",
        resource_id=loan.id,
        metadata={"employee_id": str(loan.employee_id), "transaction_id": str(txn.id), "amount": str(txn.amount)},
    )
    try:
        _commit(db)
    except IntegrityError:
        db.rollback()
        raise ConflictError("This transaction was already reversed", code="already_reversed") from None
    return _detail(db, ctx, loan)


def _active(db: Session, installment_id: str) -> bool:
    inst = db.get(LoanInstallment, uuid.UUID(installment_id))
    return inst is not None and inst.status != "superseded"


# --- Employee-facing helpers ------------------------------------------------------------


def open_items(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> list[EmployeeLoan]:
    return list(
        db.scalars(
            select(EmployeeLoan).where(
                EmployeeLoan.tenant_id == tenant_id,
                EmployeeLoan.employee_id == employee_id,
                EmployeeLoan.status.in_(OPEN),
            )
        )
    )


def has_active_status(emp: Employee) -> bool:
    return emp.status in (EmployeeStatus.ACTIVE, EmployeeStatus.PROBATION)
