"""Unified enterprise dashboard (Phase 11).

One management view over the modules a company already uses. Every number is a query over the
company's own records (row-level security plus an explicit ``tenant_id`` filter); nothing is
stored or estimated. Each section is shown only when the company's plan includes the module *and*
the viewer holds the permissions that already guard that data elsewhere — otherwise the section
says why it is missing (``not_in_plan`` / ``no_permission`` / ``not_implemented``).

Scope: holders of ``dashboard:org`` see the whole company; holders of ``dashboard:team`` only see
their reporting line, and only the people-based sections. Department and location filters apply to
employees (and to requisitions/projects through their department); the date range applies to
events (joiners, leave, attendance, applications, runs, AI requests).

Each metric carries a ``link`` to the existing screen that lists its records (drill-down).
Results are cached per company, permission set and filter for ``ENTERPRISE_DASHBOARD_CACHE_SECONDS``.
"""

import csv
import hashlib
import io
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, select, true
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import (
    AI_ASSISTANT,
    AI_POLICY,
    EMPLOYEE_DIRECTORY,
    EMPLOYEE_SURVEYS,
    EXPENSES,
    LEARNING,
    LEAVE,
    OVERTIME,
    PAYROLL,
    PERF_REVIEWS,
    PROJECTS,
    RECRUITMENT,
    TIME_TRACKING,
    WORKFLOWS,
)
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.csv_safe import safe_cell
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.core.redis import cache_get_json, cache_set_json
from app.db.rows import as_dict
from app.models import (
    AiRequest,
    Application,
    AttendanceCorrection,
    DailyAttendance,
    Department,
    Employee,
    EmployeeStatus,
    ExpenseClaim,
    JobRequisition,
    LeaveRequest,
    Location,
    Offer,
    OvertimeRequest,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    Project,
    ProjectTaskStatus,
    RecruitmentStage,
    Task,
    TenantMembership,
    WorkflowApproval,
    WorkflowExecution,
)
from app.repositories.employee_repository import reporting_line_ids
from app.schemas.enterprise_dashboard import DashboardOut, Metric, Section, Series

MAX_RANGE_DAYS = 366
FAILED_AI = "error"  # provider failures are logged as "error_<code>"
AGING_DAYS = 3  # pending longer than this counts as "needs escalation"


@dataclass(frozen=True)
class Filters:
    start: date
    end: date
    department_id: uuid.UUID | None
    location_id: uuid.UUID | None


def _today(db: Session, tenant_id: uuid.UUID) -> date:
    from app.services.checklist_service import company_today  # noqa: PLC0415 - import cycle

    return company_today(db, tenant_id)


def resolve_filters(
    db: Session,
    ctx: AuthContext,
    start: date | None,
    end: date | None,
    department_id: uuid.UUID | None,
    location_id: uuid.UUID | None,
) -> Filters:
    today = _today(db, ctx.tenant_id)
    end = min(end or today, today)
    start = start or end - timedelta(days=29)
    if start > end:
        raise ValidationFailedError("The start date must not be after the end date")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ValidationFailedError(f"Choose a period of at most {MAX_RANGE_DAYS} days")
    # Filter references must belong to the caller's company (RLS hides others; check anyway).
    for model, ref in ((Department, department_id), (Location, location_id)):
        if ref and db.scalar(select(model.id).where(model.id == ref, model.tenant_id == ctx.tenant_id)) is None:
            raise ValidationFailedError(f"Unknown {model.__tablename__[:-1]}")
    return Filters(start, end, department_id, location_id)


def _scope(ctx: AuthContext) -> str:
    if ctx.has(Perm.DASHBOARD_ORG):
        return "company"
    if ctx.has(Perm.DASHBOARD_TEAM) and ctx.employee_id:
        return "team"
    raise PermissionDeniedError("You cannot view the enterprise dashboard")


def _employees(ctx: AuthContext, f: Filters, scope: str) -> Any:
    """IDs of employees in view (company or reporting line, plus department/location), or None
    when the whole company is in view (no sub-select needed)."""
    if scope == "company" and not f.department_id and not f.location_id:
        return None
    stmt = select(Employee.id).where(Employee.tenant_id == ctx.tenant_id, Employee.archived_at.is_(None))
    if f.department_id:
        stmt = stmt.where(Employee.department_id == f.department_id)
    if f.location_id:
        stmt = stmt.where(Employee.location_id == f.location_id)
    if scope == "team":
        assert ctx.employee_id
        stmt = stmt.where(Employee.id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id)))
    return stmt


def _in(column: Any, emp: Any) -> Any:
    """``column IN (employees in view)``, or no restriction for the whole company."""
    return true() if emp is None else column.in_(emp)


def _query(path: str, **params: Any) -> str:
    q = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
    return f"{path}?{q}" if q else path


def _gate(plan: Any, ctx: AuthContext, features: tuple[str, ...], perms: tuple[Perm, ...]) -> str | None:
    if perms and not ctx.has_any(*perms):
        return "no_permission"
    if not any(entitlements.allows(plan, feat) for feat in features):
        return "not_in_plan"
    return None


def _unavailable(key: str, title: str, reason: str) -> Section:
    return Section(key=key, title=title, available=False, reason=reason)


def _start_dt(f: Filters) -> datetime:
    return datetime.combine(f.start, datetime.min.time(), tzinfo=UTC)


def _end_dt(f: Filters) -> datetime:
    return datetime.combine(f.end + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


# --- Sections ----------------------------------------------------------------------------


def _workforce(db: Session, ctx: AuthContext, f: Filters, emp: Any) -> Section:
    t = ctx.tenant_id
    current = and_(_in(Employee.id, emp), Employee.status != EmployeeStatus.EXITED)
    headcount, probation, notice = db.execute(
        select(
            func.count(),
            func.count().filter(Employee.status == EmployeeStatus.PROBATION),
            func.count().filter(Employee.status == EmployeeStatus.ON_NOTICE),
        ).where(Employee.tenant_id == t, current)
    ).one()
    joiners = db.scalar(
        select(func.count()).where(
            Employee.tenant_id == t, _in(Employee.id, emp), Employee.date_of_joining.between(f.start, f.end)
        )
    )
    by_department = db.execute(
        select(func.coalesce(Department.name, "Unassigned"), func.count())
        .select_from(Employee)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(Employee.tenant_id == t, current)
        .group_by(Department.name)
        .order_by(func.count().desc())
        .limit(12)
    ).all()
    dept = str(f.department_id) if f.department_id else None
    loc = str(f.location_id) if f.location_id else None
    return Section(
        key="workforce",
        title="Workforce",
        available=True,
        metrics=[
            Metric(
                key="headcount",
                label="Current headcount",
                value=headcount,
                link=_query("/employees", department_id=dept, location_id=loc),
            ),
            Metric(
                key="joiners",
                label="Joined in period",
                value=joiners or 0,
                link=_query("/employees", department_id=dept, location_id=loc, sort="-date_of_joining"),
            ),
            Metric(
                key="probation",
                label="On probation",
                value=probation,
                link=_query("/employees", status="probation", department_id=dept),
            ),
            Metric(
                key="on_notice",
                label="On notice",
                value=notice,
                link=_query("/employees", status="on_notice", department_id=dept),
            ),
        ],
        series=[
            Series(key="by_department", label="Headcount by department", points=[(n, c) for n, c in by_department])
        ],
    )


def _attendance_leave(db: Session, plan: Any, ctx: AuthContext, f: Filters, emp: Any, scope: str) -> Section:
    title = "Attendance and leave"
    all_perms = (Perm.ATTENDANCE_READ_ALL, Perm.LEAVE_READ_ALL)
    team_perms = (Perm.ATTENDANCE_READ_TEAM, Perm.LEAVE_APPROVE)
    reason = _gate(plan, ctx, (TIME_TRACKING, LEAVE), all_perms if scope == "company" else all_perms + team_perms)
    if reason:
        return _unavailable("attendance_leave", title, reason)
    t = ctx.tenant_id
    metrics: list[Metric] = []
    series: list[Series] = []
    if entitlements.allows(plan, TIME_TRACKING) and ctx.has_any(Perm.ATTENDANCE_READ_ALL, Perm.ATTENDANCE_READ_TEAM):
        rows = as_dict(
            db.execute(
                select(DailyAttendance.status, func.count())
                .where(
                    DailyAttendance.tenant_id == t,
                    _in(DailyAttendance.employee_id, emp),
                    DailyAttendance.work_date.between(f.start, f.end),
                    DailyAttendance.is_working_day.is_(True),
                )
                .group_by(DailyAttendance.status)
            ).all()
        )
        working = sum(rows.values())
        present = sum(rows.get(s, 0) for s in ("present", "late", "half_day"))
        metrics += [
            Metric(
                key="attendance_rate",
                label="Attendance rate (working days)",
                value=round(100 * present / working, 1) if working else None,
                unit="%",
                link="/attendance",
            ),
            Metric(key="late_days", label="Late arrivals", value=rows.get("late", 0), link="/attendance"),
            Metric(key="absent_days", label="Absent days", value=rows.get("absent", 0), link="/attendance"),
        ]
        series.append(
            Series(
                key="attendance_status",
                label="Attendance days by status",
                points=sorted(((str(k), v) for k, v in rows.items()), key=lambda p: -p[1]),
            )
        )
    if entitlements.allows(plan, LEAVE) and ctx.has_any(Perm.LEAVE_READ_ALL, Perm.LEAVE_APPROVE):
        mine = (LeaveRequest.tenant_id == t, _in(LeaveRequest.employee_id, emp))
        approved_days = db.scalar(
            select(func.coalesce(func.sum(LeaveRequest.days), 0)).where(
                *mine,
                LeaveRequest.status == "approved",
                LeaveRequest.start_date <= f.end,
                LeaveRequest.end_date >= f.start,
            )
        )
        # Waiting requests are counted whatever their dates: they need a decision now.
        pending = db.scalar(select(func.count()).where(*mine, LeaveRequest.status == "pending"))
        metrics += [
            Metric(
                key="leave_days", label="Approved leave days in period", value=float(approved_days or 0), link="/leave"
            ),
            Metric(key="leave_pending", label="Leave requests awaiting decision", value=pending, link="/approvals"),
        ]
    return Section(key="attendance_leave", title=title, available=True, metrics=metrics, series=series)


def _payroll(db: Session, plan: Any, ctx: AuthContext, f: Filters, emp: Any) -> Section:
    title = "Payroll"
    reason = _gate(plan, ctx, (PAYROLL,), (Perm.PAYROLL_READ,))
    if reason:
        return _unavailable("payroll", title, reason)
    t = ctx.tenant_id
    # Per period (pay date in range), from run items so department/location filters apply.
    # Only runs past calculation count; cancelled and failed runs never do.
    rows = db.execute(
        select(
            PayrollPeriod.name,
            PayrollRun.currency,
            func.count(PayrollRunItem.id),
            func.sum(PayrollRunItem.gross),
            func.sum(PayrollRunItem.net),
        )
        .select_from(PayrollRunItem)
        .join(PayrollRun, PayrollRun.id == PayrollRunItem.run_id)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollRun.period_id)
        .where(
            PayrollRun.tenant_id == t,
            PayrollRun.status.in_(("pending_approval", "approved", "payment_processing", "paid")),
            PayrollPeriod.pay_date.between(f.start, f.end),
            _in(PayrollRunItem.employee_id, emp),
        )
        .group_by(PayrollPeriod.name, PayrollPeriod.pay_date, PayrollRun.currency)
        .order_by(PayrollPeriod.pay_date)
    ).all()
    gross = sum((r[3] or 0) for r in rows)
    net = sum((r[4] or 0) for r in rows)
    currencies = sorted({r[1] for r in rows})
    awaiting = db.scalar(select(func.count()).where(PayrollRun.tenant_id == t, PayrollRun.status == "pending_approval"))
    unit = currencies[0] if len(currencies) == 1 else None
    return Section(
        key="payroll",
        title=title,
        available=True,
        note=None if len(currencies) <= 1 else "Totals mix currencies: " + ", ".join(currencies),
        metrics=[
            Metric(key="gross", label="Gross pay (pay date in period)", value=float(gross), unit=unit, link="/payroll"),
            Metric(key="net", label="Net pay (pay date in period)", value=float(net), unit=unit, link="/payroll"),
            Metric(key="runs_awaiting", label="Runs awaiting approval", value=awaiting or 0, link="/payroll"),
        ],
        series=[
            Series(
                key="net_by_period",
                label="Net pay by period",
                points=[(f"{r[0]} ({r[1]})", float(r[4] or 0)) for r in rows],
            )
        ],
    )


def _recruitment(db: Session, plan: Any, ctx: AuthContext, f: Filters) -> Section:
    title = "Recruitment"
    reason = _gate(plan, ctx, (RECRUITMENT,), (Perm.RECRUITMENT_READ,))
    if reason:
        return _unavailable("recruitment", title, reason)
    t = ctx.tenant_id
    req_filter = [JobRequisition.tenant_id == t]
    if f.department_id:
        req_filter.append(JobRequisition.department_id == f.department_id)
    open_reqs, vacancies = db.execute(
        select(func.count(), func.coalesce(func.sum(JobRequisition.vacancies), 0)).where(
            *req_filter, JobRequisition.status.in_(("approved", "published", "paused"))
        )
    ).one()
    reqs = select(JobRequisition.id).where(*req_filter)
    in_range = and_(Application.created_at >= _start_dt(f), Application.created_at < _end_dt(f))
    new_apps, hired = db.execute(
        select(func.count().filter(in_range), func.count().filter(and_(in_range, Application.status == "hired"))).where(
            Application.tenant_id == t, Application.requisition_id.in_(reqs)
        )
    ).one()
    funnel = db.execute(
        select(RecruitmentStage.label, func.count(Application.id))
        .select_from(RecruitmentStage)
        .outerjoin(
            Application,
            and_(
                Application.stage_id == RecruitmentStage.id,
                Application.status == "active",
                Application.requisition_id.in_(reqs),
            ),
        )
        .where(RecruitmentStage.tenant_id == t, RecruitmentStage.active.is_(True))
        .group_by(RecruitmentStage.label, RecruitmentStage.position)
        .order_by(RecruitmentStage.position)
    ).all()
    offers_accepted = db.scalar(
        select(func.count())
        .select_from(Offer)
        .join(Application, Application.id == Offer.application_id)
        .where(
            Offer.tenant_id == t,
            Offer.status == "accepted",
            Offer.responded_at >= _start_dt(f),
            Offer.responded_at < _end_dt(f),
            Application.requisition_id.in_(reqs),
        )
    )
    return Section(
        key="recruitment",
        title=title,
        available=True,
        metrics=[
            Metric(key="open_requisitions", label="Open requisitions", value=open_reqs, link="/recruitment"),
            Metric(key="open_vacancies", label="Open vacancies", value=int(vacancies), link="/recruitment"),
            Metric(key="applications", label="Applications in period", value=new_apps, link="/recruitment"),
            Metric(
                key="offers_accepted",
                label="Offers accepted in period",
                value=offers_accepted or 0,
                link="/recruitment",
            ),
            Metric(key="hired", label="Hired (applied in period)", value=hired, link="/recruitment"),
        ],
        series=[Series(key="funnel", label="Active candidates by stage", points=[(n, c) for n, c in funnel])],
    )


def _projects(db: Session, plan: Any, ctx: AuthContext, f: Filters) -> Section:
    title = "Projects and resources"
    reason = _gate(plan, ctx, (PROJECTS,), (Perm.PROJECTS_READ_ALL,))
    if reason:
        return _unavailable("projects", title, reason)
    t = ctx.tenant_id
    proj_filter = [Project.tenant_id == t, Project.archived_at.is_(None)]
    if f.department_id:
        proj_filter.append(Project.department_id == f.department_id)
    by_status = db.execute(select(Project.status, func.count()).where(*proj_filter).group_by(Project.status)).all()
    projects = select(Project.id).where(*proj_filter)
    is_open = ProjectTaskStatus.category != "done"
    today = _today(db, t)
    open_tasks, overdue, completed = db.execute(
        select(
            func.count().filter(is_open),
            func.count().filter(and_(is_open, Task.due_date < today)),
            func.count().filter(and_(Task.completed_at >= _start_dt(f), Task.completed_at < _end_dt(f))),
        )
        .select_from(Task)
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .where(Task.tenant_id == t, Task.project_id.in_(projects))
    ).one()
    # Resource allocation: open tasks and estimated hours per assignee department.
    allocation = db.execute(
        select(
            func.coalesce(Department.name, "Unassigned"),
            func.count(Task.id),
            func.coalesce(func.sum(Task.estimate_hours), 0),
        )
        .select_from(Task)
        .join(ProjectTaskStatus, ProjectTaskStatus.id == Task.status_id)
        .outerjoin(
            TenantMembership,
            and_(TenantMembership.tenant_id == t, TenantMembership.user_id == Task.assignee_id),
        )
        .outerjoin(Employee, Employee.id == TenantMembership.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(Task.tenant_id == t, Task.project_id.in_(projects), is_open)
        .group_by(Department.name)
        .order_by(func.count(Task.id).desc())
        .limit(12)
    ).all()
    statuses = as_dict(by_status)
    return Section(
        key="projects",
        title=title,
        available=True,
        metrics=[
            Metric(
                key="active_projects",
                label="Open projects (planning, active, on hold)",
                value=sum(statuses.get(k, 0) for k in ("planning", "active", "on_hold")),
                link="/projects",
            ),
            Metric(key="open_tasks", label="Open tasks", value=open_tasks, link="/projects"),
            Metric(key="overdue_tasks", label="Overdue tasks", value=overdue, link="/projects"),
            Metric(key="completed_tasks", label="Tasks completed in period", value=completed, link="/projects"),
        ],
        series=[
            Series(key="by_status", label="Projects by status", points=[(s, c) for s, c in by_status]),
            Series(
                key="allocation", label="Open tasks by assignee department", points=[(n, c) for n, c, _h in allocation]
            ),
            Series(
                key="allocation_hours",
                label="Open estimated hours by assignee department",
                points=[(n, float(h)) for n, _c, h in allocation],
            ),
        ],
    )


def _ai(db: Session, plan: Any, ctx: AuthContext, f: Filters) -> Section:
    title = "AI activity"
    reason = _gate(plan, ctx, (AI_POLICY, AI_ASSISTANT), (Perm.AI_USAGE_READ,))
    if reason:
        return _unavailable("ai", title, reason)
    t = ctx.tenant_id
    rows = db.execute(
        select(
            AiRequest.status, func.count(), func.coalesce(func.sum(AiRequest.input_tokens + AiRequest.output_tokens), 0)
        )
        .where(AiRequest.tenant_id == t, AiRequest.created_at >= _start_dt(f), AiRequest.created_at < _end_dt(f))
        .group_by(AiRequest.status)
    ).all()
    total = sum(r[1] for r in rows)
    failed = sum(r[1] for r in rows if r[0].startswith(FAILED_AI))
    tokens = sum(int(r[2]) for r in rows)
    return Section(
        key="ai",
        title=title,
        available=True,
        metrics=[
            Metric(key="requests", label="Assistant requests", value=total, link="/assistant/knowledge"),
            Metric(key="tokens", label="Tokens used", value=tokens, link="/assistant/knowledge"),
            Metric(
                key="failure_rate",
                label="Failed requests",
                value=round(100 * failed / total, 1) if total else None,
                unit="%",
                link="/assistant/knowledge",
            ),
        ],
        series=[Series(key="by_outcome", label="Requests by outcome", points=[(r[0], r[1]) for r in rows])],
    )


def _workflows(db: Session, plan: Any, ctx: AuthContext, f: Filters) -> Section:
    title = "Workflow automation"
    reason = _gate(plan, ctx, (WORKFLOWS,), (Perm.WORKFLOWS_MANAGE,))
    if reason:
        return _unavailable("workflows", title, reason)
    t = ctx.tenant_id
    rows = db.execute(
        select(WorkflowExecution.status, func.count())
        .where(
            WorkflowExecution.tenant_id == t,
            WorkflowExecution.created_at >= _start_dt(f),
            WorkflowExecution.created_at < _end_dt(f),
        )
        .group_by(WorkflowExecution.status)
    ).all()
    counts = as_dict(rows)
    return Section(
        key="workflows",
        title=title,
        available=True,
        metrics=[
            Metric(key="runs", label="Runs started in period", value=sum(counts.values()), link="/workflows"),
            Metric(key="completed", label="Completed", value=counts.get("completed", 0), link="/workflows"),
            Metric(key="failed", label="Failed", value=counts.get("failed", 0), link="/workflows"),
            Metric(
                key="waiting",
                label="Waiting for approval",
                value=counts.get("waiting_approval", 0),
                link="/workflow-approvals",
            ),
        ],
        series=[Series(key="by_status", label="Runs by status", points=[(s, c) for s, c in rows])],
    )


def _approvals(db: Session, plan: Any, ctx: AuthContext, emp: Any, scope: str) -> Section:
    """Pending items across modules, with how many have waited more than ``AGING_DAYS``.
    Each type is counted only when the viewer may see that module's queue."""
    t = ctx.tenant_id
    now = datetime.now(UTC)
    aged = now - timedelta(days=AGING_DAYS)
    items: list[tuple[str, str, Any, Any, str]] = []  # key, label, model, filter, link
    team_ok = scope == "company"

    def allowed(feature: str, *perms: Perm) -> bool:
        return ctx.has_any(*perms) and entitlements.allows(plan, feature)

    if allowed(LEAVE, Perm.LEAVE_APPROVE, Perm.LEAVE_READ_ALL):
        items.append(
            (
                "leave",
                "Leave requests",
                LeaveRequest,
                and_(LeaveRequest.status == "pending", _in(LeaveRequest.employee_id, emp)),
                "/approvals",
            )
        )
    if allowed(EXPENSES, Perm.EXPENSES_APPROVE, Perm.EXPENSES_READ_ALL):
        items.append(
            (
                "expenses",
                "Expense claims",
                ExpenseClaim,
                and_(ExpenseClaim.status.in_(("submitted", "under_review")), _in(ExpenseClaim.employee_id, emp)),
                "/approvals",
            )
        )
    if allowed(OVERTIME, Perm.OVERTIME_APPROVE):
        items.append(
            (
                "overtime",
                "Overtime claims",
                OvertimeRequest,
                and_(OvertimeRequest.status == "pending", _in(OvertimeRequest.employee_id, emp)),
                "/approvals",
            )
        )
    if allowed(TIME_TRACKING, Perm.ATTENDANCE_CORRECT, Perm.ATTENDANCE_READ_ALL):
        items.append(
            (
                "corrections",
                "Attendance corrections",
                AttendanceCorrection,
                and_(AttendanceCorrection.status == "pending", _in(AttendanceCorrection.employee_id, emp)),
                "/approvals",
            )
        )
    if team_ok and allowed(RECRUITMENT, Perm.RECRUITMENT_APPROVE):
        items.append(
            (
                "requisitions",
                "Job requisitions",
                JobRequisition,
                JobRequisition.status == "pending_approval",
                "/recruitment",
            )
        )
        items.append(("offers", "Offers", Offer, Offer.status == "pending_approval", "/recruitment"))
    if team_ok and allowed(PAYROLL, Perm.PAYROLL_APPROVE):
        items.append(("payroll_runs", "Payroll runs", PayrollRun, PayrollRun.status == "pending_approval", "/payroll"))
    metrics: list[Metric] = []
    points: list[tuple[str, float | int]] = []
    for key, label, model, cond, link in items:
        stamp = model.updated_at if hasattr(model, "updated_at") else model.created_at
        total, old = db.execute(
            select(func.count(), func.count().filter(stamp < aged)).where(model.tenant_id == t, cond)
        ).one()
        metrics.append(Metric(key=key, label=f"{label} pending", value=total, secondary=old, link=link))
        points.append((label, total))
    if team_ok and allowed(WORKFLOWS, Perm.WORKFLOWS_MANAGE):
        total, overdue = db.execute(
            select(func.count(), func.count().filter(WorkflowApproval.due_at < now)).where(
                WorkflowApproval.tenant_id == t, WorkflowApproval.status == "pending"
            )
        ).one()
        metrics.append(
            Metric(
                key="workflow_approvals",
                label="Workflow approvals pending",
                value=total,
                secondary=overdue,
                link="/workflow-approvals",
            )
        )
        points.append(("Workflow approvals", total))
    if not metrics:
        return _unavailable("approvals", "Pending approvals", "no_permission")
    return Section(
        key="approvals",
        title="Pending approvals",
        available=True,
        note=(
            f"The second number is how many have waited more than {AGING_DAYS} days "
            "(or passed their due date) — candidates for escalation."
        ),
        metrics=metrics,
        series=[Series(key="pending", label="Pending by type", points=points)],
    )


def _performance(db: Session, plan: Any, ctx: AuthContext, emp: Any) -> Section:
    """Phase 14: the latest launched cycle — review progress and the final-rating distribution."""
    from app.models import PerformanceCycle, PerformanceReview  # noqa: PLC0415

    title = "Performance"
    reason = _gate(plan, ctx, (PERF_REVIEWS,), (Perm.PERFORMANCE_READ_ALL, Perm.PERFORMANCE_MANAGE))
    if reason:
        return _unavailable("performance", title, reason)
    c = db.scalar(
        select(PerformanceCycle)
        .where(PerformanceCycle.tenant_id == ctx.tenant_id, PerformanceCycle.status != "draft")
        .order_by(PerformanceCycle.period_start.desc())
        .limit(1)
    )
    if c is None:
        return Section(key="performance", title=title, available=True, note="No review cycle has been launched yet.")
    base = (PerformanceReview.cycle_id == c.id, _in(PerformanceReview.employee_id, emp))
    by_status = as_dict(
        db.execute(select(PerformanceReview.status, func.count()).where(*base).group_by(PerformanceReview.status)).all()
    )
    ratings = db.execute(
        select(PerformanceReview.final_rating, func.count())
        .where(*base, PerformanceReview.final_rating.is_not(None))
        .group_by(PerformanceReview.final_rating)
        .order_by(PerformanceReview.final_rating)
    ).all()
    total = sum(by_status.values())
    rated = sum(n for _r, n in ratings)
    avg = sum(r * n for r, n in ratings) / rated if rated else None
    return Section(
        key="performance",
        title=f"{title} — {c.name}",
        available=True,
        note=f"Cycle status: {c.status}.",
        metrics=[
            Metric(key="reviews", label="Reviews in cycle", value=total, link="/performance/admin"),
            Metric(key="completed", label="Completed", value=by_status.get("completed", 0), link="/performance/admin"),
            Metric(
                key="completion",
                label="Completion rate",
                value=round(100 * by_status.get("completed", 0) / total, 1) if total else None,
                unit="%",
                link="/performance/admin",
            ),
            Metric(key="avg_rating", label="Average final rating (1–5)", value=round(avg, 2) if avg else None),
        ],
        series=[
            Series(key="ratings", label="Reviews by final rating", points=[(f"Rating {r}", n) for r, n in ratings]),
            Series(key="status", label="Reviews by status", points=sorted(by_status.items())),
        ],
    )


def _learning(db: Session, plan: Any, ctx: AuthContext, f: Filters, emp: Any) -> Section:
    """Phase 14: training assigned in the period, completions and what is overdue now."""
    from app.models import Enrolment  # noqa: PLC0415

    title = "Learning"
    reason = _gate(plan, ctx, (LEARNING,), (Perm.LEARNING_READ_ALL, Perm.LEARNING_MANAGE))
    if reason:
        return _unavailable("learning", title, reason)
    t = ctx.tenant_id
    today = _today(db, t)
    in_range = and_(Enrolment.created_at >= _start_dt(f), Enrolment.created_at < _end_dt(f))
    is_open = Enrolment.status.in_(("enrolled", "in_progress"))
    assigned, completed, overdue = db.execute(
        select(
            func.count().filter(in_range, Enrolment.status != "cancelled"),
            func.count().filter(Enrolment.completed_at >= _start_dt(f), Enrolment.completed_at < _end_dt(f)),
            func.count().filter(is_open, Enrolment.due_date < today),
        ).where(Enrolment.tenant_id == t, _in(Enrolment.employee_id, emp))
    ).one()
    return Section(
        key="learning",
        title=title,
        available=True,
        metrics=[
            Metric(key="enrolled", label="Enrolments in period", value=assigned, link="/learning/admin"),
            Metric(key="completed", label="Completions in period", value=completed, link="/learning/admin"),
            Metric(key="overdue", label="Overdue assignments now", value=overdue, link="/learning/admin"),
        ],
    )


def _engagement(db: Session, plan: Any, ctx: AuthContext) -> Section:
    """Phase 14: latest engagement score (hidden below each survey's minimum group size)."""
    from app.services import engagement_service  # noqa: PLC0415

    title = "Engagement"
    reason = _gate(plan, ctx, (EMPLOYEE_SURVEYS,), (Perm.ENGAGEMENT_MANAGE,))
    if reason:
        return _unavailable("engagement", title, reason)
    t = engagement_service.trend(db, ctx, limit=12)
    return Section(
        key="engagement",
        title=title,
        available=True,
        note=t["definition"],
        metrics=[
            Metric(key="score", label="Latest engagement score (0–100)", value=t["latest_score"], link="/engagement"),
            Metric(key="change", label="Change since previous survey", value=t["change"], link="/engagement"),
        ],
        series=[
            Series(
                key="trend",
                label="Engagement score by survey",
                points=[(p["title"], p["score"]) for p in t["points"] if p["score"] is not None],
            )
        ],
    )


def dashboard(db: Session, ctx: AuthContext, f: Filters) -> DashboardOut:
    plan = entitlements.load(db, ctx.tenant_id)  # once per request; sections check features in memory
    if not entitlements.allows(plan, EMPLOYEE_DIRECTORY):
        raise PermissionDeniedError("Your plan does not include dashboards", code="feature_not_in_plan")
    scope = _scope(ctx)
    raw = json.dumps([str(ctx.tenant_id), sorted(ctx.permissions), str(ctx.employee_id), scope, str(f)])
    key = "edash:" + hashlib.sha256(raw.encode()).hexdigest()
    if cached := cache_get_json(key):
        return DashboardOut.model_validate(cached)
    emp = _employees(ctx, f, scope)
    sections = [_workforce(db, ctx, f, emp), _attendance_leave(db, plan, ctx, f, emp, scope)]
    if scope == "company":
        sections += [_payroll(db, plan, ctx, f, emp), _recruitment(db, plan, ctx, f), _projects(db, plan, ctx, f)]
    sections.append(_approvals(db, plan, ctx, emp, scope))
    if scope == "company":
        sections += [_workflows(db, plan, ctx, f), _ai(db, plan, ctx, f)]
        sections += [_performance(db, plan, ctx, emp), _learning(db, plan, ctx, f, emp), _engagement(db, plan, ctx)]
    result = DashboardOut(
        scope=scope,
        start=f.start,
        end=f.end,
        department_id=f.department_id,
        location_id=f.location_id,
        generated_at=datetime.now(UTC),
        sections=sections,
    )
    cache_set_json(key, result.model_dump(mode="json"), get_settings().enterprise_dashboard_cache_seconds)
    return result


def export_csv(result: DashboardOut) -> bytes:
    """The visible metrics and series as a formula-safe CSV (what the viewer sees, nothing more)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "kind", "key", "label", "value", "unit", "pending_over_aging_days"])
    for s in result.sections:
        if not s.available:
            w.writerow([s.key, "unavailable", "", s.title, s.reason, "", ""])
            continue
        for m in s.metrics:
            w.writerow([safe_cell(v) for v in (s.key, "metric", m.key, m.label, m.value, m.unit, m.secondary)])
        for ser in s.series:
            for label, value in ser.points:
                w.writerow([safe_cell(v) for v in (s.key, ser.key, "", label, value, "", "")])
    header = (
        f"# Enterprise dashboard {result.start}..{result.end}, scope {result.scope}, "
        f"generated {result.generated_at:%Y-%m-%d %H:%M} UTC\n"
    )
    return (header + buf.getvalue()).encode()
