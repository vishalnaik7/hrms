"""Advanced reports (Phase 7, feature ``strength.advanced_reports``).

A fixed library of approved report definitions with validated filters; there is no
free-form query builder. Each definition names the permissions (and module feature) it needs,
which are checked when a report is previewed, saved, run (also for scheduled runs, with the
owner's permissions *at run time*) and downloaded.

Runs are queued and executed by the worker (``process_runs``), so large exports never block a
request. Output is a formula-safe CSV, Excel or PDF file (Phase 11, ``report_exports``) kept
privately for ``REPORT_FILE_RETENTION_DAYS`` and downloadable only by the person who requested it.

Phase 11 adds recruitment funnel, project delivery, payroll summary, workflow runs and AI usage
reports. They aggregate (no candidate names, salaries per person, budgets or AI text) and need the
module's own read permission in addition to ``reports:read``. Scheduled runs are created idempotently
(one per saved report and scheduled time).
"""

import hashlib
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Date, and_, func, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import (
    AI_POLICY,
    ASSETS,
    EMPLOYEE_SURVEYS,
    EXPENSES,
    LEARNING,
    LEAVE,
    ONBOARDING,
    PAYROLL,
    PERF_REVIEWS,
    PROJECTS,
    RECRUITMENT,
    TIME_TRACKING,
    TRAVEL,
    WORKFLOWS,
)
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.integrations.storage import get_storage, new_key
from app.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    CustomReport,
    DailyAttendance,
    Department,
    Employee,
    ExpenseClaim,
    LeaveRequest,
    LeaveType,
    Location,
    MembershipStatus,
    OffboardingRecord,
    OnboardingRecord,
    OnboardingTask,
    ReportRun,
    SavedReport,
    StoredFile,
    Tenant,
    TenantMembership,
    TravelRequest,
    User,
)
from app.schemas.common import Page
from app.schemas.report_library import (
    FilterSpec,
    PreviewOut,
    ReportDefinitionOut,
    ReportFilters,
    ReportRunOut,
    RunIn,
    SavedReportOut,
    SavedReportWrite,
)
from app.services import audit_service, notification_service, report_exports

PREVIEW_ROWS = 50
FILE_PURPOSE = "report_export"


@dataclass(frozen=True)
class Range:
    start: date | None
    end: date | None


@dataclass(frozen=True)
class Definition:
    key: str
    title: str
    description: str
    columns: list[str]
    filters: tuple[str, ...]
    perms: tuple[Perm, ...]
    feature: str | None
    rows: Callable[[Session, AuthContext, ReportFilters, Range], Iterator[list[Any]]]
    statuses: tuple[str, ...] = ()
    default_days: int = 30
    max_days: int = 366 * 3
    period_required: bool = True
    extra: dict = field(default_factory=dict)


# --- Report queries ---------------------------------------------------------------------


def _emp_filters(ctx: AuthContext, f: ReportFilters) -> list[Any]:
    conditions: list[Any] = [Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None)]
    if f.department_id:
        conditions.append(Employee.department_id == f.department_id)
    if f.location_id:
        conditions.append(Employee.location_id == f.location_id)
    if f.employment_type:
        conditions.append(Employee.employment_type == f.employment_type)
    return conditions


def _stream(db: Session, stmt: Any) -> Iterator[Any]:
    yield from db.execute(stmt.execution_options(yield_per=1000))


def _employee_directory(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    mgr = Employee.__table__.alias("mgr")
    conditions = _emp_filters(ctx, f)
    if f.status:
        conditions.append(Employee.status == f.status)
    if r.start:
        conditions.append(Employee.date_of_joining >= r.start)
    if r.end:
        conditions.append(Employee.date_of_joining <= r.end)
    stmt = (
        select(Employee, Department.name, Location.name, mgr.c.first_name, mgr.c.last_name)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Location, Location.id == Employee.location_id)
        .outerjoin(mgr, mgr.c.id == Employee.manager_id)
        .where(*conditions)
        .order_by(Employee.employee_code)
    )
    for e, dept, loc, mf, ml in _stream(db, stmt):
        yield [
            e.employee_code,
            e.full_name,
            e.work_email,
            dept or "",
            loc or "",
            f"{mf} {ml}" if mf else "",
            e.employment_type.value if e.employment_type else "",
            e.status.value if e.status else "",
            e.date_of_joining.isoformat(),
        ]


def _joiners_leavers(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    base = _emp_filters(ctx, f)
    joiners = (
        select(Employee, Department.name)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*base, Employee.date_of_joining.between(r.start, r.end))
        .order_by(Employee.date_of_joining)
    )
    for e, dept in _stream(db, joiners):
        yield [e.employee_code, e.full_name, dept or "", "Joined", e.date_of_joining.isoformat()]
    exits = (
        select(Employee, Department.name, OffboardingRecord.exit_date)
        .join(OffboardingRecord, OffboardingRecord.employee_id == Employee.id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(
            *base,
            OffboardingRecord.status != "cancelled",
            (OffboardingRecord.status == "completed") | OffboardingRecord.finalized_at.is_not(None),
            OffboardingRecord.exit_date.between(r.start, r.end),
        )
        .order_by(OffboardingRecord.exit_date)
    )
    for e, dept, exit_date in _stream(db, exits):
        yield [e.employee_code, e.full_name, dept or "", "Exited", exit_date.isoformat()]


def _leave_taken(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    conditions = [
        *_emp_filters(ctx, f),
        LeaveRequest.status == "approved",
        LeaveRequest.start_date <= r.end,
        LeaveRequest.end_date >= r.start,
    ]
    if f.leave_type_id:
        conditions.append(LeaveRequest.leave_type_id == f.leave_type_id)
    stmt = (
        select(LeaveRequest, Employee, Department.name, LeaveType.name)
        .join(Employee, Employee.id == LeaveRequest.employee_id)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
        .order_by(LeaveRequest.start_date, Employee.employee_code)
    )
    for lr, e, dept, lt in _stream(db, stmt):
        yield [
            e.employee_code,
            e.full_name,
            dept or "",
            lt,
            lr.start_date.isoformat(),
            lr.end_date.isoformat(),
            lr.days,
        ]


def _attendance_summary(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    A = DailyAttendance
    stmt = (
        select(
            Employee.employee_code,
            Employee.first_name,
            Employee.last_name,
            Department.name,
            func.count().filter(A.is_working_day),
            func.count().filter(A.status.in_(("present", "late", "half_day"))),
            func.count().filter(A.status == "late"),
            func.count().filter(A.status == "absent"),
            func.count().filter(A.status == "on_leave"),
            func.coalesce(func.sum(A.worked_minutes), 0),
        )
        .select_from(A)
        .join(Employee, Employee.id == A.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*_emp_filters(ctx, f), A.work_date.between(r.start, r.end))
        .group_by(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name, Department.name)
        .order_by(Employee.employee_code)
    )
    for code, first, last, dept, working, present, late, absent, leave, minutes in _stream(db, stmt):
        yield [code, f"{first} {last}", dept or "", working, present, late, absent, leave, round(minutes / 60, 2)]


def _onboarding_status(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    T = OnboardingTask
    progress = (
        select(
            T.record_id,
            func.count().filter(T.status != "cancelled").label("total"),
            func.count().filter(T.status == "completed").label("done"),
        )
        .where(T.tenant_id == ctx.tenant_id)
        .group_by(T.record_id)
        .subquery()
    )
    conditions = [*_emp_filters(ctx, f), OnboardingRecord.start_date.between(r.start, r.end)]
    if f.status:
        conditions.append(OnboardingRecord.status == f.status)
    stmt = (
        select(OnboardingRecord, Employee, Department.name, progress.c.total, progress.c.done)
        .join(Employee, Employee.id == OnboardingRecord.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(progress, progress.c.record_id == OnboardingRecord.id)
        .where(*conditions)
        .order_by(OnboardingRecord.start_date)
    )
    for rec, e, dept, total, done in _stream(db, stmt):
        yield [
            e.employee_code,
            e.full_name,
            dept or "",
            rec.start_date.isoformat(),
            rec.target_date.isoformat() if rec.target_date else "",
            rec.status,
            done or 0,
            total or 0,
        ]


def _asset_register(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    conditions: list[Any] = [Asset.tenant_id == ctx.tenant_id]
    if f.status:
        conditions.append(Asset.status == f.status)
    if f.category_id:
        conditions.append(Asset.category_id == f.category_id)
    if f.location_id:
        conditions.append(Asset.location_id == f.location_id)
    stmt = (
        select(
            Asset, AssetCategory.name, Location.name, Employee.employee_code, Employee.first_name, Employee.last_name
        )
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .outerjoin(Location, Location.id == Asset.location_id)
        .outerjoin(AssetAssignment, and_(AssetAssignment.asset_id == Asset.id, AssetAssignment.returned_at.is_(None)))
        .outerjoin(Employee, Employee.id == AssetAssignment.employee_id)
        .where(*conditions)
        .order_by(Asset.asset_tag)
    )
    for a, cat, loc, code, first, last in _stream(db, stmt):
        yield [
            a.asset_tag,
            cat,
            a.make or "",
            a.model or "",
            a.serial_number or "",
            a.status,
            loc or "",
            code or "",
            f"{first} {last}" if first else "",
        ]


def _travel_requests(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    conditions = [
        *_emp_filters(ctx, f),
        TravelRequest.start_date <= r.end,
        TravelRequest.end_date >= r.start,
        TravelRequest.status != "draft",
    ]
    if f.status:
        conditions.append(TravelRequest.status == f.status)
    stmt = (
        select(TravelRequest, Employee, Department.name)
        .join(Employee, Employee.id == TravelRequest.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
        .order_by(TravelRequest.start_date)
    )
    for t, e, dept in _stream(db, stmt):
        yield [
            e.employee_code,
            e.full_name,
            dept or "",
            t.destination,
            t.purpose,
            t.start_date.isoformat(),
            t.end_date.isoformat(),
            t.estimated_amount,
            t.currency,
            t.status,
        ]


def _expense_claims(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == ctx.tenant_id)) or "UTC"
    submitted = func.timezone(tz, ExpenseClaim.submitted_at).cast(Date)
    conditions = [*_emp_filters(ctx, f), ExpenseClaim.status != "draft", submitted.between(r.start, r.end)]
    if f.status:
        conditions.append(ExpenseClaim.status == f.status)
    stmt = (
        select(ExpenseClaim, Employee, Department.name)
        .join(Employee, Employee.id == ExpenseClaim.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
        .order_by(ExpenseClaim.submitted_at)
    )
    for c, e, dept in _stream(db, stmt):
        yield [
            c.number,
            e.employee_code,
            e.full_name,
            dept or "",
            c.title,
            c.currency,
            c.total_amount,
            c.status,
            c.submitted_at.isoformat() if c.submitted_at else "",
            c.reimbursed_at.isoformat() if c.reimbursed_at else "",
        ]


def _dt_range(r: Range) -> tuple[datetime, datetime]:
    assert r.start and r.end
    return (
        datetime.combine(r.start, time.min, tzinfo=UTC),
        datetime.combine(r.end + timedelta(days=1), time.min, tzinfo=UTC),
    )


def _recruitment_funnel(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.models import Application, JobRequisition, Offer  # noqa: PLC0415

    start, end = _dt_range(r)
    in_range = and_(Application.created_at >= start, Application.created_at < end)
    conditions = [JobRequisition.tenant_id == ctx.tenant_id, JobRequisition.status != "draft"]
    if f.department_id:
        conditions.append(JobRequisition.department_id == f.department_id)
    if f.status:
        conditions.append(JobRequisition.status == f.status)
    accepted = (
        select(func.count())
        .select_from(Offer)
        .join(Application, Application.id == Offer.application_id)
        .where(Application.requisition_id == JobRequisition.id, Offer.status == "accepted", in_range)
        .scalar_subquery()
    )
    stmt = (
        select(
            JobRequisition.code,
            JobRequisition.title,
            Department.name,
            JobRequisition.status,
            JobRequisition.vacancies,
            func.count(Application.id).filter(in_range),
            func.count(Application.id).filter(in_range, Application.status == "active"),
            func.count(Application.id).filter(in_range, Application.status == "hired"),
            func.count(Application.id).filter(in_range, Application.status == "rejected"),
            func.count(Application.id).filter(in_range, Application.status == "withdrawn"),
            accepted,
        )
        .outerjoin(Department, Department.id == JobRequisition.department_id)
        .outerjoin(Application, Application.requisition_id == JobRequisition.id)
        .where(*conditions)
        .group_by(JobRequisition.id, Department.name)
        .order_by(JobRequisition.code)
    )
    for row in _stream(db, stmt):
        code, title, dept, status, vacancies, *counts = row
        yield [code, title, dept or "", status, vacancies, *counts]


def _project_delivery(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.models import Milestone, Project, ProjectTaskStatus, Task  # noqa: PLC0415

    start, end = _dt_range(r)
    today = _today(db, ctx.tenant_id)
    is_open = ProjectTaskStatus.category != "done"
    conditions = [Project.tenant_id == ctx.tenant_id, Project.archived_at.is_(None)]
    if f.department_id:
        conditions.append(Project.department_id == f.department_id)
    if f.status:
        conditions.append(Project.status == f.status)
    milestones = (
        select(func.count(), func.count().filter(Milestone.status == "completed"))
        .where(Milestone.project_id == Project.id)
        .correlate(Project)
    )
    ms_total = milestones.with_only_columns(func.count()).scalar_subquery()
    ms_done = milestones.with_only_columns(func.count().filter(Milestone.status == "completed")).scalar_subquery()
    stmt = (
        select(
            Project.key,
            Project.name,
            Department.name,
            Project.status,
            Project.target_date,
            func.count(Task.id),
            func.count(Task.id).filter(~is_open),
            func.count(Task.id).filter(is_open, Task.due_date < today),
            func.count(Task.id).filter(Task.completed_at >= start, Task.completed_at < end),
            ms_done,
            ms_total,
        )
        .outerjoin(Department, Department.id == Project.department_id)
        .outerjoin(Task, Task.project_id == Project.id)
        .outerjoin(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(*conditions)
        .group_by(Project.id, Department.name)
        .order_by(Project.key)
    )
    for key, name, dept, status, target, total, done, overdue, completed, mdone, mtotal in _stream(db, stmt):
        yield [
            key,
            name,
            dept or "",
            status,
            target.isoformat() if target else "",
            total,
            done,
            overdue,
            completed,
            f"{mdone}/{mtotal}",
        ]


def _payroll_summary(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.models import PayrollPeriod, PayrollRun, PayrollRunItem  # noqa: PLC0415

    conditions = [
        PayrollRun.tenant_id == ctx.tenant_id,
        PayrollPeriod.pay_date.between(r.start, r.end),
        PayrollRun.status.in_(("pending_approval", "approved", "payment_processing", "paid")),
    ]
    if f.department_id:
        conditions.append(Employee.department_id == f.department_id)
    if f.location_id:
        conditions.append(Employee.location_id == f.location_id)
    stmt = (
        select(
            PayrollPeriod.name,
            PayrollPeriod.pay_date,
            PayrollRun.status,
            PayrollRun.currency,
            func.count(PayrollRunItem.id),
            func.sum(PayrollRunItem.gross),
            func.sum(PayrollRunItem.deductions),
            func.sum(PayrollRunItem.net),
        )
        .select_from(PayrollRunItem)
        .join(PayrollRun, PayrollRun.id == PayrollRunItem.run_id)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollRun.period_id)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .where(*conditions)
        .group_by(PayrollRun.id, PayrollPeriod.name, PayrollPeriod.pay_date)
        .order_by(PayrollPeriod.pay_date)
    )
    for name, pay_date, status, currency, n, gross, deductions, net in _stream(db, stmt):
        yield [name, pay_date.isoformat(), status, currency, n, gross or 0, deductions or 0, net or 0]


def _workflow_runs(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.models import DomainEvent, Workflow, WorkflowExecution, WorkflowVersion  # noqa: PLC0415

    start, end = _dt_range(r)
    conditions = [
        WorkflowExecution.tenant_id == ctx.tenant_id,
        WorkflowExecution.created_at >= start,
        WorkflowExecution.created_at < end,
    ]
    if f.status:
        conditions.append(WorkflowExecution.status == f.status)
    stmt = (
        select(
            WorkflowExecution, Workflow.name, WorkflowVersion.version, DomainEvent.event_type, Employee.employee_code
        )
        .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
        .join(WorkflowVersion, WorkflowVersion.id == WorkflowExecution.version_id)
        .join(DomainEvent, DomainEvent.id == WorkflowExecution.event_id)
        .outerjoin(Employee, Employee.id == WorkflowExecution.employee_id)
        .where(*conditions)
        .order_by(WorkflowExecution.created_at)
    )
    for ex, name, version, event, code in _stream(db, stmt):
        yield [
            name,
            version,
            event,
            code or "",
            ex.status,
            ex.current_step,
            ex.attempts,
            ex.created_at.isoformat(),
            ex.finished_at.isoformat() if ex.finished_at else "",
            ex.error_summary or "",
        ]


def _ai_usage(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.models import AiRequest  # noqa: PLC0415
    from app.services.ai_governance_service import settings_of  # noqa: PLC0415

    start, end = _dt_range(r)
    s = settings_of(db, ctx.tenant_id)
    priced = s.input_price_per_mtok is not None and s.output_price_per_mtok is not None and s.price_currency
    day = func.date_trunc("day", AiRequest.created_at)
    stmt = (
        select(
            day,
            AiRequest.kind,
            AiRequest.status,
            AiRequest.model,
            func.count(),
            func.sum(AiRequest.input_tokens),
            func.sum(AiRequest.output_tokens),
            func.avg(AiRequest.latency_ms),
        )
        .where(AiRequest.tenant_id == ctx.tenant_id, AiRequest.created_at >= start, AiRequest.created_at < end)
        .group_by(day, AiRequest.kind, AiRequest.status, AiRequest.model)
        .order_by(day)
    )
    for d, kind, status, model, n, tin, tout, lat in _stream(db, stmt):
        tin, tout = int(tin or 0), int(tout or 0)
        cost = ""
        if priced and s.input_price_per_mtok is not None and s.output_price_per_mtok is not None:
            amount = (tin * s.input_price_per_mtok + tout * s.output_price_per_mtok) / 1_000_000
            cost = f"{amount:.4f} {s.price_currency}"
        yield [d.date().isoformat(), kind, status, model or "", n, tin, tout, round(float(lat)) if lat else "", cost]


def _performance_ratings(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    """Per cycle (period ending in the range) and department: progress and rating distribution."""
    from app.models import PerformanceCycle, PerformanceReview  # noqa: PLC0415

    rating = PerformanceReview.final_rating
    conditions = [
        PerformanceCycle.tenant_id == ctx.tenant_id,
        PerformanceCycle.status != "draft",
        PerformanceCycle.period_end.between(r.start, r.end),
    ]
    if f.department_id:
        conditions.append(Employee.department_id == f.department_id)
    stmt = (
        select(
            PerformanceCycle.name,
            Department.name,
            func.count(),
            func.count().filter(PerformanceReview.status == "completed"),
            func.avg(PerformanceReview.manager_rating),
            func.avg(rating),
            *[func.count().filter(rating == v) for v in range(1, 6)],
        )
        .select_from(PerformanceReview)
        .join(PerformanceCycle, PerformanceCycle.id == PerformanceReview.cycle_id)
        .join(Employee, Employee.id == PerformanceReview.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conditions)
        .group_by(PerformanceCycle.id, PerformanceCycle.name, Department.name)
        .order_by(PerformanceCycle.name, Department.name)
    )
    for cycle, dept, n, done, avg_m, avg_f, *dist in _stream(db, stmt):
        yield [
            cycle,
            dept or "",
            n,
            done,
            round(float(avg_m), 2) if avg_m is not None else "",
            round(float(avg_f), 2) if avg_f is not None else "",
            *dist,
        ]


def _training_completion(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    """Per course: enrolments created in the period, completed, open, overdue today."""
    from app.models import Course, Enrolment  # noqa: PLC0415

    start, end = _dt_range(r)
    today = _today(db, ctx.tenant_id)
    is_open = Enrolment.status.in_(("enrolled", "in_progress"))
    conditions = [
        Enrolment.tenant_id == ctx.tenant_id,
        Enrolment.created_at >= start,
        Enrolment.created_at < end,
        Enrolment.status != "cancelled",
    ]
    if f.department_id:
        conditions.append(Employee.department_id == f.department_id)
    stmt = (
        select(
            Course.title,
            Course.category,
            func.count(),
            func.count().filter(Enrolment.status == "completed"),
            func.count().filter(is_open),
            func.count().filter(is_open, Enrolment.due_date < today),
        )
        .select_from(Enrolment)
        .join(Course, Course.id == Enrolment.course_id)
        .join(Employee, Employee.id == Enrolment.employee_id)
        .where(*conditions)
        .group_by(Course.id, Course.title, Course.category)
        .order_by(Course.title)
    )
    for title, category, n, done, open_, overdue in _stream(db, stmt):
        yield [title, category or "", n, done, open_, overdue, f"{100 * done / n:.1f}%" if n else ""]


def _engagement_trend(db: Session, ctx: AuthContext, f: ReportFilters, r: Range) -> Iterator[list[Any]]:
    from app.services import engagement_service  # noqa: PLC0415

    for p in engagement_service.trend(db, ctx, limit=100)["points"]:
        if r.start <= p["date"] <= r.end:
            yield [
                p["date"].isoformat(),
                p["title"],
                p["kind"],
                p["responses"],
                "" if p["score"] is None else p["score"],
                "yes" if p["hidden"] else "",
            ]


_ORG = ("department_id", "location_id", "employment_type")

DEFINITIONS: dict[str, Definition] = {
    d.key: d
    for d in (
        Definition(
            "employee_directory",
            "Employee directory",
            "Employees with their organisation details (no salary). The period filters the date of joining.",
            ["Code", "Name", "Work e-mail", "Department", "Location", "Manager", "Employment type", "Status", "Joined"],
            ("period", *_ORG, "status"),
            (Perm.REPORTS_READ, Perm.EMPLOYEES_READ_ALL),
            None,
            _employee_directory,
            statuses=("probation", "active", "on_notice", "exited"),
            period_required=False,
        ),
        Definition(
            "joiners_and_leavers",
            "Joiners and leavers",
            "Dates of joining and exit dates of completed or finalised offboardings in the period.",
            ["Code", "Name", "Department", "Event", "Date"],
            ("period", *_ORG),
            (Perm.REPORTS_READ, Perm.EMPLOYEES_READ_ALL),
            None,
            _joiners_leavers,
            default_days=90,
        ),
        Definition(
            "leave_taken",
            "Leave taken",
            "Approved leave overlapping the period.",
            ["Code", "Name", "Department", "Leave type", "From", "To", "Days"],
            ("period", *_ORG, "leave_type_id"),
            (Perm.REPORTS_READ, Perm.LEAVE_READ_ALL),
            LEAVE,
            _leave_taken,
        ),
        Definition(
            "attendance_summary",
            "Attendance summary",
            "Per employee: working days, present, late, absent and leave days, hours worked (at most 93 days).",
            ["Code", "Name", "Department", "Working days", "Present", "Late", "Absent", "On leave", "Hours worked"],
            ("period", *_ORG),
            (Perm.REPORTS_READ, Perm.ATTENDANCE_READ_ALL),
            TIME_TRACKING,
            _attendance_summary,
            max_days=93,
        ),
        Definition(
            "onboarding_status",
            "Onboarding status",
            "Onboarding checklists started in the period with task progress.",
            ["Code", "Name", "Department", "Start", "Target", "Status", "Tasks done", "Tasks"],
            ("period", "department_id", "location_id", "status"),
            (Perm.REPORTS_READ, Perm.ONBOARDING_READ),
            ONBOARDING,
            _onboarding_status,
            statuses=("not_started", "in_progress", "completed", "cancelled"),
            default_days=90,
        ),
        Definition(
            "asset_register",
            "Asset register",
            "Every asset with its current holder.",
            ["Asset tag", "Category", "Make", "Model", "Serial number", "Status", "Location", "Holder code", "Holder"],
            ("location_id", "status", "category_id"),
            (Perm.REPORTS_READ, Perm.ASSETS_READ),
            ASSETS,
            _asset_register,
            statuses=("available", "assigned", "in_maintenance", "lost", "retired"),
            period_required=False,
        ),
        Definition(
            "travel_requests",
            "Travel requests",
            "Submitted travel overlapping the period with estimated budgets (nothing is booked by the application).",
            ["Code", "Name", "Department", "Destination", "Purpose", "From", "To", "Estimated", "Currency", "Status"],
            ("period", *_ORG, "status"),
            (Perm.REPORTS_READ, Perm.TRAVEL_READ_ALL),
            TRAVEL,
            _travel_requests,
            statuses=("submitted", "under_review", "approved", "rejected", "cancelled", "completed"),
            default_days=90,
        ),
        Definition(
            "expense_claims",
            "Expense claims",
            "Claims submitted in the period. Reimbursed only where a reimbursement was recorded.",
            ["Number", "Code", "Name", "Department", "Title", "Currency", "Total", "Status", "Submitted", "Reimbursed"],
            ("period", *_ORG, "status"),
            (Perm.REPORTS_READ, Perm.EXPENSES_READ_ALL),
            EXPENSES,
            _expense_claims,
            statuses=("submitted", "under_review", "approved", "rejected", "reimbursement_processing", "reimbursed"),
        ),
        # --- Phase 11 ---------------------------------------------------------------------
        Definition(
            "recruitment_funnel",
            "Recruitment funnel",
            "Per requisition: applications received in the period and where they are now. No candidate details.",
            [
                "Code",
                "Title",
                "Department",
                "Status",
                "Vacancies",
                "Applications",
                "Active",
                "Hired",
                "Rejected",
                "Withdrawn",
                "Offers accepted",
            ],
            ("period", "department_id", "status"),
            (Perm.REPORTS_READ, Perm.RECRUITMENT_READ),
            RECRUITMENT,
            _recruitment_funnel,
            statuses=("pending_approval", "approved", "published", "paused", "closed", "rejected", "archived"),
            default_days=90,
        ),
        Definition(
            "project_delivery",
            "Project delivery",
            "Per project: tasks done, overdue and completed in the period, milestone progress. "
            "Budgets are not included.",
            [
                "Key",
                "Project",
                "Department",
                "Status",
                "Target date",
                "Tasks",
                "Done",
                "Overdue",
                "Completed in period",
                "Milestones done",
            ],
            ("period", "department_id", "status"),
            (Perm.REPORTS_READ, Perm.PROJECTS_READ_ALL),
            PROJECTS,
            _project_delivery,
            statuses=("planning", "active", "on_hold", "completed", "cancelled"),
        ),
        Definition(
            "payroll_summary",
            "Payroll summary",
            "Per payroll run with a pay date in the period: employees and totals (no individual pay). "
            "Department and location filters total only those employees.",
            ["Period", "Pay date", "Status", "Currency", "Employees", "Gross", "Deductions", "Net"],
            ("period", "department_id", "location_id"),
            (Perm.REPORTS_READ, Perm.PAYROLL_READ),
            PAYROLL,
            _payroll_summary,
            default_days=90,
        ),
        Definition(
            "workflow_runs",
            "Workflow runs",
            "Every workflow run started in the period with its outcome (employee code only).",
            [
                "Workflow",
                "Version",
                "Trigger",
                "Employee code",
                "Status",
                "Step",
                "Attempts",
                "Started",
                "Finished",
                "Error",
            ],
            ("period", "status"),
            (Perm.REPORTS_READ, Perm.WORKFLOWS_MANAGE),
            WORKFLOWS,
            _workflow_runs,
            statuses=(
                "queued",
                "running",
                "waiting_approval",
                "waiting_until",
                "succeeded",
                "stopped",
                "failed",
                "paused",
                "cancelled",
            ),
        ),
        Definition(
            "ai_usage",
            "AI usage and cost",
            "Assistant requests per day, outcome and model with tokens and latency. Cost is an estimate from the "
            "prices your administrator entered (blank without prices). No questions or answers are stored.",
            [
                "Day",
                "Kind",
                "Outcome",
                "Model",
                "Requests",
                "Input tokens",
                "Output tokens",
                "Avg latency (ms)",
                "Estimated cost",
            ],
            ("period",),
            (Perm.REPORTS_READ, Perm.AI_USAGE_READ),
            AI_POLICY,
            _ai_usage,
        ),
        # --- Phase 14 ---------------------------------------------------------------------
        Definition(
            "performance_ratings",
            "Performance ratings",
            "Per cycle (period ending in the range) and department: reviews, completed, average manager and "
            "final ratings and how many reviews got each final rating. No individual ratings.",
            [
                "Cycle",
                "Department",
                "Reviews",
                "Completed",
                "Avg manager rating",
                "Avg final rating",
                "Rated 1",
                "Rated 2",
                "Rated 3",
                "Rated 4",
                "Rated 5",
            ],
            ("period", "department_id"),
            (Perm.REPORTS_READ, Perm.PERFORMANCE_READ_ALL),
            PERF_REVIEWS,
            _performance_ratings,
            default_days=90,
            max_days=366 * 3,
        ),
        Definition(
            "training_completion",
            "Training completion",
            "Per course: enrolments created in the period, completed, still open and overdue today.",
            ["Course", "Category", "Enrolments", "Completed", "Open", "Overdue", "Completion rate"],
            ("period", "department_id"),
            (Perm.REPORTS_READ, Perm.LEARNING_READ_ALL),
            LEARNING,
            _training_completion,
            default_days=90,
        ),
        Definition(
            "engagement_trend",
            "Engagement trend",
            "Engagement score (0–100) per engagement or pulse survey opened in the period; blank when a survey "
            "has fewer responses than its minimum group size.",
            ["Date", "Survey", "Kind", "Responses", "Score", "Hidden (too few responses)"],
            ("period",),
            (Perm.REPORTS_READ, Perm.ENGAGEMENT_MANAGE),
            EMPLOYEE_SURVEYS,
            _engagement_trend,
            default_days=90,
        ),
    )
}

_FILTER_LABELS = {
    "period": ("Period", "period"),
    "department_id": ("Department", "department"),
    "location_id": ("Location", "location"),
    "employment_type": ("Employment type", "employment_type"),
    "status": ("Status", "status"),
    "leave_type_id": ("Leave type", "leave_type"),
    "category_id": ("Asset category", "asset_category"),
}


# --- Access and validation --------------------------------------------------------------


def _definition(key: str) -> Definition:
    d = DEFINITIONS.get(key)
    if d is None:
        raise NotFoundError("Unknown report")
    return d


def _denial(db: Session, ctx: AuthContext, d: Definition) -> str | None:
    if not ctx.has(*d.perms):
        return "no_permission"
    if d.feature and not entitlements.allowed(db, ctx.tenant_id, d.feature):
        return "not_in_plan"
    return None


def _check(db: Session, ctx: AuthContext, d: Definition) -> None:
    reason = _denial(db, ctx, d)
    if reason == "no_permission":
        raise PermissionDeniedError("You cannot run this report")
    if reason:
        entitlements.ensure(db, ctx.tenant_id, d.feature or "")


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id)) or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except Exception:
        return datetime.now(UTC).date()


def resolve_range(d: Definition, f: ReportFilters, today: date) -> Range:
    period = f.period or ("custom" if f.start and f.end else None)
    if period is None:
        if not d.period_required:
            return Range(None, None)
        period = "last_30_days" if d.default_days == 30 else "last_90_days"
    q_start = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    first = today.replace(day=1)
    ranges = {
        "this_month": (first, today),
        "last_month": ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1)),
        "this_quarter": (q_start, today),
        "last_quarter": (
            date(q_start.year if q_start.month > 1 else q_start.year - 1, (q_start.month - 4) % 12 + 1, 1),
            q_start - timedelta(days=1),
        ),
        "this_year": (date(today.year, 1, 1), today),
        "last_year": (date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)),
        "last_30_days": (today - timedelta(days=29), today),
        "last_90_days": (today - timedelta(days=89), today),
        "custom": (f.start, f.end),
    }
    start, end = ranges[period]
    if start is None or end is None:
        raise ValidationFailedError("A custom period needs a start and an end date")
    if (end - start).days + 1 > d.max_days:
        raise ValidationFailedError(f"Choose a period of at most {d.max_days} days for this report")
    return Range(start, end)


def validate_filters(db: Session, ctx: AuthContext, d: Definition, f: ReportFilters) -> None:
    used = {k for k, v in f.model_dump(exclude_none=True).items()} - {"start", "end"}
    if f.start or f.end:
        used.add("period")
    unknown = used - set(d.filters)
    if unknown:
        raise ValidationFailedError(
            "Filter not available for this report",
            details=[{"field": k, "message": "Not supported"} for k in sorted(unknown)],
        )
    if f.status and f.status not in d.statuses:
        raise ValidationFailedError("Invalid filter", details=[{"field": "status", "message": "Unknown status"}])
    for model, value, name in (
        (Department, f.department_id, "department_id"),
        (Location, f.location_id, "location_id"),
        (LeaveType, f.leave_type_id, "leave_type_id"),
        (AssetCategory, f.category_id, "category_id"),
    ):
        if value and not db.scalar(select(model.id).where(model.id == value, model.tenant_id == ctx.tenant_id)):
            raise ValidationFailedError("Invalid filter", details=[{"field": name, "message": "Unknown value"}])


# --- Definitions and preview ------------------------------------------------------------


def definitions(db: Session, ctx: AuthContext) -> list[ReportDefinitionOut]:
    out = []
    for d in DEFINITIONS.values():
        reason = _denial(db, ctx, d)
        out.append(
            ReportDefinitionOut(
                key=d.key,
                title=d.title,
                description=d.description,
                columns=d.columns,
                filters=[
                    FilterSpec(
                        name=name,
                        label=_FILTER_LABELS[name][0],
                        kind=_FILTER_LABELS[name][1],
                        options=list(d.statuses) if name == "status" else None,
                    )
                    for name in d.filters
                ],
                available=reason is None,
                reason=reason,
            )
        )
    return out


def preview(db: Session, ctx: AuthContext, key: str, f: ReportFilters) -> PreviewOut:
    d = _definition(key)
    _check(db, ctx, d)
    validate_filters(db, ctx, d, f)
    r = resolve_range(d, f, _today(db, ctx.tenant_id))
    rows: list[list[str]] = []
    truncated = False
    for row in d.rows(db, ctx, f, r):
        if len(rows) == PREVIEW_ROWS:
            truncated = True
            break
        rows.append(["" if v is None else str(v) for v in row])
    return PreviewOut(report_key=d.key, columns=d.columns, rows=rows, truncated=truncated, start=r.start, end=r.end)


# --- Saved reports ----------------------------------------------------------------------


def _next_run(schedule: str, tz: str, now: datetime) -> datetime | None:
    if schedule == "none":
        return None
    try:
        zone = ZoneInfo(tz)
    except Exception:
        zone = ZoneInfo("UTC")
    local = now.astimezone(zone)
    day = local.date()
    if schedule == "daily":
        target = day + timedelta(days=1)
    elif schedule == "weekly":
        target = day + timedelta(days=7 - day.weekday())  # next Monday
    else:
        target = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
    return datetime.combine(target, time(6, 0), tzinfo=zone).astimezone(UTC)


def _saved_out(s: SavedReport) -> SavedReportOut:
    return SavedReportOut(
        id=s.id,
        name=s.name,
        report_key=s.report_key,
        report_title=DEFINITIONS[s.report_key].title if s.report_key in DEFINITIONS else s.report_key,
        filters=s.filters,
        schedule=s.schedule,
        next_run_at=s.next_run_at,
        last_run_at=s.last_run_at,
        created_at=s.created_at,
    )


def list_saved(db: Session, ctx: AuthContext) -> list[SavedReportOut]:
    rows = db.scalars(
        select(SavedReport)
        .where(SavedReport.tenant_id == ctx.tenant_id, SavedReport.owner_user_id == ctx.user_id)
        .order_by(SavedReport.name)
    )
    return [_saved_out(s) for s in rows]


def _own_saved(db: Session, ctx: AuthContext, saved_id: uuid.UUID) -> SavedReport:
    s = db.scalar(
        select(SavedReport).where(
            SavedReport.id == saved_id, SavedReport.tenant_id == ctx.tenant_id, SavedReport.owner_user_id == ctx.user_id
        )
    )
    if s is None:
        raise NotFoundError("Saved report not found")
    return s


def save(db: Session, ctx: AuthContext, data: SavedReportWrite, saved_id: uuid.UUID | None = None) -> SavedReportOut:
    d = _definition(data.report_key)
    _check(db, ctx, d)
    validate_filters(db, ctx, d, data.filters)
    resolve_range(d, data.filters, _today(db, ctx.tenant_id))
    if data.schedule != "none" and not ctx.has(Perm.REPORTS_EXPORT):
        raise PermissionDeniedError("Scheduling a report needs permission to export reports")
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == ctx.tenant_id)) or "UTC"
    name = data.name.strip()
    exists = db.scalar(
        select(SavedReport.id).where(
            SavedReport.tenant_id == ctx.tenant_id,
            SavedReport.owner_user_id == ctx.user_id,
            SavedReport.name == name,
            SavedReport.id != saved_id if saved_id else true(),
        )
    )
    if exists:
        raise ConflictError("You already have a saved report with this name", code="duplicate_name")
    s = _own_saved(db, ctx, saved_id) if saved_id else SavedReport(tenant_id=ctx.tenant_id, owner_user_id=ctx.user_id)
    s.name = name
    s.report_key = d.key
    s.filters = data.filters.model_dump(mode="json", exclude_none=True)
    s.schedule = data.schedule
    s.next_run_at = _next_run(data.schedule, tz, datetime.now(UTC))
    if saved_id is None:
        db.add(s)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="report.saved" if saved_id is None else "report.saved_updated",
        resource_type="saved_report",
        resource_id=s.id,
        metadata={"report_key": d.key, "schedule": s.schedule},
    )
    db.commit()
    return _saved_out(s)


def delete_saved(db: Session, ctx: AuthContext, saved_id: uuid.UUID) -> None:
    s = _own_saved(db, ctx, saved_id)
    db.delete(s)
    audit_service.record(db, ctx=ctx, action="report.saved_deleted", resource_type="saved_report", resource_id=saved_id)
    db.commit()


# --- Runs -------------------------------------------------------------------------------


CUSTOM_PREFIX = "custom:"


def _custom_id(key: str) -> uuid.UUID | None:
    """Custom reports (Growth plan) run through the same queue as ``custom:<report id>``."""
    if not key.startswith(CUSTOM_PREFIX):
        return None
    try:
        return uuid.UUID(key[len(CUSTOM_PREFIX) :])
    except ValueError:
        return None


def _title(db: Session, key: str) -> str:
    if key in DEFINITIONS:
        return DEFINITIONS[key].title
    custom = _custom_id(key)
    if custom:
        return db.scalar(select(CustomReport.name).where(CustomReport.id == custom)) or "Custom report (deleted)"
    return key


def _custom_export(db: Session, ctx: AuthContext, key: str) -> tuple[str, list[str], Iterator[list[Any]]]:
    from app.services import report_builder_service  # noqa: PLC0415 - import cycle

    custom = _custom_id(key)
    if custom is None:
        raise NotFoundError("Unknown report")
    return report_builder_service.export_rows(db, ctx, custom)


def _run_out(db: Session, r: ReportRun) -> ReportRunOut:
    saved_name = (
        db.scalar(select(SavedReport.name).where(SavedReport.id == r.saved_report_id)) if r.saved_report_id else None
    )
    return ReportRunOut(
        id=r.id,
        report_key=r.report_key,
        report_title=_title(db, r.report_key),
        saved_report_id=r.saved_report_id,
        saved_report_name=saved_name,
        trigger=r.trigger,
        status=r.status,
        row_count=r.row_count,
        error=r.error,
        created_at=r.created_at,
        started_at=r.started_at,
        finished_at=r.finished_at,
        downloadable=r.status == "succeeded" and r.file_id is not None,
        format=r.format,
    )


def request_run(db: Session, ctx: AuthContext, data: RunIn, saved_id: uuid.UUID | None = None) -> ReportRunOut:
    if not ctx.has(Perm.REPORTS_EXPORT):
        raise PermissionDeniedError("You cannot export reports")
    if saved_id:
        s = _own_saved(db, ctx, saved_id)
        key, filters = s.report_key, ReportFilters.model_validate(s.filters)
    else:
        key, filters = data.report_key, data.filters
    d = _definition(key)
    _check(db, ctx, d)
    validate_filters(db, ctx, d, filters)
    resolve_range(d, filters, _today(db, ctx.tenant_id))
    run = ReportRun(
        tenant_id=ctx.tenant_id,
        saved_report_id=saved_id,
        report_key=d.key,
        filters=filters.model_dump(mode="json", exclude_none=True),
        format=data.format,
        trigger="manual",
        requested_by=ctx.user_id,
    )
    db.add(run)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="report.run_requested",
        resource_type="report_run",
        resource_id=run.id,
        metadata={"report_key": d.key, "format": data.format},
    )
    db.commit()
    return _run_out(db, run)


def list_runs(
    db: Session, ctx: AuthContext, *, page: int, page_size: int, custom: bool | None = None
) -> Page[ReportRunOut]:
    conditions = [ReportRun.tenant_id == ctx.tenant_id, ReportRun.requested_by == ctx.user_id]
    if custom is not None:
        is_custom = ReportRun.report_key.startswith(CUSTOM_PREFIX)
        conditions.append(is_custom if custom else ~is_custom)
    total = db.scalar(select(func.count()).select_from(ReportRun).where(*conditions)) or 0
    rows = db.scalars(
        select(ReportRun)
        .where(*conditions)
        .order_by(ReportRun.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page.build([_run_out(db, r) for r in rows], total, page, page_size)


def _own_run(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> ReportRun:
    r = db.scalar(
        select(ReportRun).where(
            ReportRun.id == run_id, ReportRun.tenant_id == ctx.tenant_id, ReportRun.requested_by == ctx.user_id
        )
    )
    if r is None:
        raise NotFoundError("Report run not found")
    return r


def get_run(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> ReportRunOut:
    return _run_out(db, _own_run(db, ctx, run_id))


def download(db: Session, ctx: AuthContext, run_id: uuid.UUID) -> tuple[bytes, str, str]:
    r = _own_run(db, ctx, run_id)
    # Permission is checked again: a role change since the run stops the download.
    if _custom_id(r.report_key):
        _custom_export(db, ctx, r.report_key)
        file_key = "custom-report"
    else:
        d = _definition(r.report_key)
        _check(db, ctx, d)
        file_key = d.key
    if not ctx.has(Perm.REPORTS_EXPORT):
        raise PermissionDeniedError("You cannot export reports")
    if r.status == "expired":
        raise ConflictError("This report file has expired. Run the report again.", code="expired")
    if r.status != "succeeded" or r.file_id is None:
        raise ConflictError("The report is not ready", code="not_ready")
    f = db.get(StoredFile, r.file_id)
    data = get_storage().get(f.storage_key) if f else None
    if data is None:
        raise NotFoundError("Report file not found")
    audit_service.record(db, ctx=ctx, action="report.downloaded", resource_type="report_run", resource_id=r.id)
    db.commit()
    fmt = r.format or "csv"
    return data, f"{file_key}-{r.created_at.date().isoformat()}.{fmt}", report_exports.CONTENT_TYPES[fmt]


# --- Worker -----------------------------------------------------------------------------


def context_for(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID | None) -> AuthContext | None:
    """The requester's current permissions, or None if they no longer have an active account."""
    if user_id is None:
        return None
    row = db.execute(
        select(TenantMembership, User)
        .join(User, User.id == TenantMembership.user_id)
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    ).first()
    if row is None or not row[1].is_active:
        return None
    m, u = row
    return AuthContext(
        user_id=u.id,
        email=u.email,
        role=m.role,
        permissions=frozenset(p.code for p in m.role_ref.permissions),
        ip_address=None,
        request_id=None,
        tenant_id=tenant_id,
        membership_id=m.id,
        employee_id=m.employee_id,
    )


_TooManyRows = report_exports.TooManyRows


def _execute(db: Session, run: ReportRun) -> None:
    ctx = context_for(db, run.tenant_id, run.requested_by)
    if ctx is None:
        raise PermissionDeniedError("The person who requested this report no longer has an active account")
    if not ctx.has(Perm.REPORTS_EXPORT):
        raise PermissionDeniedError("The requester can no longer export reports")
    if _custom_id(run.report_key):
        _, columns, rows = _custom_export(db, ctx, run.report_key)
        name = "custom-report"
    else:
        d = _definition(run.report_key)
        _check(db, ctx, d)
        filters = ReportFilters.model_validate(run.filters)
        validate_filters(db, ctx, d, filters)
        rows = d.rows(db, ctx, filters, resolve_range(d, filters, _today(db, run.tenant_id)))
        columns, name = d.columns, d.key
    fmt = run.format or "csv"
    title = _title(db, run.report_key)
    data, count = report_exports.write(fmt, title, columns, rows, get_settings().report_max_rows)
    content_type = report_exports.CONTENT_TYPES[fmt]
    key = new_key(run.tenant_id, FILE_PURPOSE, fmt)
    get_storage().put(key, data, content_type)
    f = StoredFile(
        tenant_id=run.tenant_id,
        purpose=FILE_PURPOSE,
        storage_key=key,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        original_name=f"{name}.{fmt}",
        uploaded_by=run.requested_by,
        # Generated by the server from database rows, not uploaded: no malware scan applies.
        scan_status="not_required",
    )
    db.add(f)
    db.flush()
    run.file_id, run.row_count, run.status = f.id, count, "succeeded"


def process_runs(db: Session, *, limit: int = 5) -> int:
    """Run queued reports (claimed with SKIP LOCKED). Unexpected errors are retried up to
    three attempts; permission and validation problems fail immediately."""
    done = 0
    for _ in range(limit):
        run = db.scalar(
            select(ReportRun)
            .where(ReportRun.status == "queued")
            .order_by(ReportRun.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            break
        run.status, run.started_at, run.attempts = "running", datetime.now(UTC), run.attempts + 1
        db.commit()
        run_id = run.id
        try:
            run = db.get_one(ReportRun, run_id)
            # Generated for one company only: narrow row-level security to it.
            with rls.tenant_scope(db, run.tenant_id):
                _execute(db, run)
            run.error = None
        except _TooManyRows as exc:
            db.rollback()
            run = db.get_one(ReportRun, run_id)
            hint = " PDF is limited; use CSV or Excel." if run.format == "pdf" else ""
            run.status, run.error = "failed", f"More than {exc.limit} rows. Narrow the filters.{hint}"
        except (PermissionDeniedError, ValidationFailedError, NotFoundError) as exc:
            db.rollback()
            run = db.get_one(ReportRun, run_id)
            run.status, run.error = "failed", exc.message[:300]
        except Exception as exc:  # noqa: BLE001 - recorded on the run and retried
            db.rollback()
            run = db.get_one(ReportRun, run_id)
            if getattr(exc, "code", None) == "entitlement_denied":
                run.status, run.error = "failed", "The report's module is not in the company's plan"
            else:
                run.status = "queued" if run.attempts < 3 else "failed"
                run.error = "The report could not be generated" if run.status == "failed" else None
        run.finished_at = datetime.now(UTC) if run.status != "queued" else None
        if run.status in ("succeeded", "failed") and run.requested_by:
            notification_service.notify(
                db,
                tenant_id=run.tenant_id,
                user_ids=[run.requested_by],
                type="report.ready" if run.status == "succeeded" else "report.failed",
                title="Your report is ready" if run.status == "succeeded" else "Your report could not be generated",
                resource_type="report_run",
                resource_id=run.id,
                link="/reports/library",
                dedupe_key=f"report:{run.id}",
            )
        if run.saved_report_id:
            db.execute(
                update(SavedReport).where(SavedReport.id == run.saved_report_id).values(last_run_at=datetime.now(UTC))
            )
        db.commit()
        done += 1
    return done


def schedule_due(db: Session, now: datetime | None = None) -> int:
    """Queue runs for scheduled reports that are due (idempotent per saved report and time)."""
    now = now or datetime.now(UTC)
    created = 0
    due = db.scalars(
        select(SavedReport)
        .where(SavedReport.schedule != "none", SavedReport.next_run_at <= now)
        .with_for_update(skip_locked=True)
    ).all()
    for s in due:
        tz = db.scalar(select(Tenant.timezone).where(Tenant.id == s.tenant_id)) or "UTC"
        inserted = db.scalar(
            pg_insert(ReportRun)
            .values(
                id=uuid.uuid4(),
                tenant_id=s.tenant_id,
                saved_report_id=s.id,
                report_key=s.report_key,
                filters=s.filters,
                trigger="schedule",
                scheduled_for=s.next_run_at,
                status="queued",
                requested_by=s.owner_user_id,
            )
            .on_conflict_do_nothing(
                index_elements=["saved_report_id", "scheduled_for"], index_where=ReportRun.scheduled_for.is_not(None)
            )
            .returning(ReportRun.id)
        )
        created += 1 if inserted else 0
        s.next_run_at = _next_run(s.schedule, tz, max(now, s.next_run_at or now))
    db.commit()
    return created


def expire_files(db: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=get_settings().report_file_retention_days)
    runs = db.scalars(
        select(ReportRun).where(ReportRun.status == "succeeded", ReportRun.finished_at < cutoff).limit(500)
    ).all()
    for r in runs:
        if r.file_id:
            f = db.get(StoredFile, r.file_id)
            if f:
                get_storage().delete(f.storage_key)
                r.file_id = None
                db.delete(f)
        r.status = "expired"
    db.commit()
    return len(runs)
