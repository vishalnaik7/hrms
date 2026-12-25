"""Employee timeline (Phase 7, feature ``strength.employee_timeline``).

A read-only view assembled from the records each module already keeps (no copy of the data
and no second source of truth): the employee record, organisation-assignment history, audited
record changes (field names only, never values), documents, onboarding/offboarding, approved
leave and attendance corrections, asset movements and approved travel. Nothing is inferred:
an event appears only if a record of it exists.

Every source has its own visibility rule, matching the module it comes from, so the timeline
never shows more than the viewer could see elsewhere. Salary changes, exit reasons, survey
answers, payroll data and raw audit entries are never included.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Perm
from app.models import (
    Asset,
    AssetCategory,
    AssetEvent,
    AttendanceCorrection,
    AuditLog,
    Department,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    EmployeeOrgAssignment,
    LeaveRequest,
    LeaveType,
    Location,
    OffboardingRecord,
    OnboardingRecord,
    OnboardingTask,
    TravelRequest,
    User,
)
from app.repositories.employee_repository import reporting_line_ids
from app.schemas.timeline import TimelineEvent, TimelinePage
from app.services import approval_service

EVENT_TYPES = (
    "employee",
    "employment",
    "document",
    "onboarding",
    "offboarding",
    "leave",
    "attendance",
    "asset",
    "travel",
)
# Field names shown for audited record changes. Compensation is never shown here.
FIELD_LABELS = {
    "first_name": "first name",
    "middle_name": "middle name",
    "last_name": "last name",
    "display_name": "display name",
    "work_email": "work e-mail",
    "work_phone": "work phone",
    "personal_email": "personal e-mail",
    "phone": "phone",
    "address": "address",
    "date_of_birth": "date of birth",
    "gender": "gender",
    "date_of_joining": "date of joining",
    "employment_type": "employment type",
    "status": "employment status",
    "designation_id": "designation",
    "employee_code": "employee code",
    "preferred_language": "language",
}
# Department, location and manager come from the assignment history (with names).
ASSIGNMENT_FIELDS = {"department_id", "location_id", "manager_id"}


class _Viewer:
    def __init__(self, db: Session, ctx: AuthContext, employee_id: uuid.UUID):
        self.ctx = ctx
        self.own = ctx.employee_id == employee_id
        self.in_team = (
            not self.own
            and ctx.employee_id is not None
            and db.scalar(
                select(Employee.id).where(
                    Employee.id == employee_id, Employee.id.in_(reporting_line_ids(ctx.tenant_id, ctx.employee_id))
                )
            )
            is not None
        )

    def may(self, all_perm: Perm | None, team_perm: Perm | None, self_perm: Perm | None) -> bool:
        c = self.ctx
        return bool(
            (all_perm and c.has(all_perm))
            or (team_perm and self.in_team and c.has(team_perm))
            or (self_perm and self.own and c.has(self_perm))
        )


def _check_access(db: Session, ctx: AuthContext, employee_id: uuid.UUID) -> Employee:
    emp = db.scalar(select(Employee).where(Employee.id == employee_id, Employee.tenant_id == ctx.tenant_id))
    if emp is None:
        raise NotFoundError("Employee not found")
    if ctx.employee_id == employee_id:
        if not ctx.has(Perm.TIMELINE_READ_SELF):
            raise PermissionDeniedError("You cannot view this timeline")
        return emp
    if not ctx.has(Perm.TIMELINE_READ):
        raise PermissionDeniedError("You cannot view this timeline")
    if ctx.has(Perm.EMPLOYEES_READ_ALL) or (
        ctx.has(Perm.EMPLOYEES_READ_TEAM) and approval_service.in_reporting_line(db, ctx, employee_id)
    ):
        return emp
    raise NotFoundError("Employee not found")


def _ts(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=UTC)


Source = Callable[[Session, _Viewer, Employee, Any, Any, int], list[TimelineEvent]]


def _employee(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    if not (lo <= emp.created_at < hi):
        return []
    return [
        TimelineEvent(
            id=f"employee:{emp.id}",
            type="employee",
            title="Employee record created",
            detail=f"Date of joining {emp.date_of_joining.isoformat()}",
            occurred_at=emp.created_at,
            actor=db.scalar(select(User.full_name).where(User.id == emp.created_by)) if emp.created_by else None,
        )
    ]


def _assignments(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    mgr = Employee.__table__.alias("mgr")
    rows = db.execute(
        select(EmployeeOrgAssignment, Department.name, Location.name, mgr.c.first_name, mgr.c.last_name, User.full_name)
        .outerjoin(Department, Department.id == EmployeeOrgAssignment.department_id)
        .outerjoin(Location, Location.id == EmployeeOrgAssignment.location_id)
        .outerjoin(mgr, mgr.c.id == EmployeeOrgAssignment.manager_employee_id)
        .outerjoin(User, User.id == EmployeeOrgAssignment.changed_by)
        .where(
            EmployeeOrgAssignment.employee_id == emp.id,
            EmployeeOrgAssignment.created_at >= lo,
            EmployeeOrgAssignment.created_at < hi,
        )
        .order_by(EmployeeOrgAssignment.created_at.desc())
        .limit(n)
    ).all()
    out = []
    for a, dept, loc, mf, ml, actor in rows:
        parts = [
            f"Department: {dept or 'none'}",
            f"Location: {loc or 'none'}",
            f"Manager: {f'{mf} {ml}' if mf else 'none'}",
        ]
        out.append(
            TimelineEvent(
                id=f"assignment:{a.id}",
                type="employment",
                title="Department, location or manager recorded",
                detail=f"From {a.effective_from.isoformat()}. " + "; ".join(parts),
                occurred_at=a.created_at,
                actor=actor,
            )
        )
    return out


def _changes(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    rows = db.execute(
        select(AuditLog, User.full_name)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(
            AuditLog.tenant_id == v.ctx.tenant_id,
            AuditLog.resource_type == "employee",
            AuditLog.resource_id == str(emp.id),
            AuditLog.action == "employee.updated",
            AuditLog.created_at >= lo,
            AuditLog.created_at < hi,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(n)
    ).all()
    out = []
    for log, actor in rows:
        fields = sorted(FIELD_LABELS[k] for k in (log.meta or {}) if k in FIELD_LABELS)
        if not fields:  # e.g. only salary or assignment fields changed
            continue
        out.append(
            TimelineEvent(
                id=f"audit:{log.id}",
                type="employment",
                title="Record details updated",
                detail="Changed: " + ", ".join(fields),
                occurred_at=log.created_at,
                actor=actor,
            )
        )
    return out


def _documents(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    c = v.ctx
    if not (v.own or c.has(Perm.DOCUMENTS_READ)):
        return []
    conditions = [
        EmployeeDocument.tenant_id == c.tenant_id,
        EmployeeDocument.employee_id == emp.id,
        EmployeeDocument.created_at >= lo,
        EmployeeDocument.created_at < hi,
    ]
    if not v.own and not c.has(Perm.DOCUMENTS_READ_SENSITIVE):
        conditions.append(DocumentCategory.is_sensitive.is_(False))
    rows = db.execute(
        select(EmployeeDocument, DocumentCategory.name, User.full_name)
        .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
        .outerjoin(User, User.id == EmployeeDocument.uploaded_by)
        .where(*conditions)
        .order_by(EmployeeDocument.created_at.desc())
        .limit(n)
    ).all()
    return [
        TimelineEvent(
            id=f"document:{d.id}",
            type="document",
            title="Document uploaded",
            detail=f"{cat}: {d.title}",
            occurred_at=d.created_at,
            actor=actor,
            link=f"/employees/{emp.id}?tab=documents" if not v.own else "/profile",
        )
        for d, cat, actor in rows
    ]


def _onboarding(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    c = v.ctx
    hr = c.has_any(Perm.ONBOARDING_READ, Perm.ONBOARDING_MANAGE)
    if not (hr or v.own):
        return []
    out: list[TimelineEvent] = []
    recs = db.scalars(
        select(OnboardingRecord).where(
            OnboardingRecord.tenant_id == c.tenant_id, OnboardingRecord.employee_id == emp.id
        )
    ).all()
    for r in recs:
        link = f"/onboarding/{r.id}" if hr else "/my-onboarding"
        if lo <= r.created_at < hi:
            out.append(
                TimelineEvent(
                    id=f"onboarding:{r.id}",
                    type="onboarding",
                    title="Onboarding started",
                    detail=f"Start date {r.start_date.isoformat()}",
                    occurred_at=r.created_at,
                    link=link,
                )
            )
        if r.completed_at and lo <= r.completed_at < hi:
            out.append(
                TimelineEvent(
                    id=f"onboarding-done:{r.id}",
                    type="onboarding",
                    title="Onboarding completed",
                    occurred_at=r.completed_at,
                    link=link,
                )
            )
    task_conditions = [
        OnboardingTask.tenant_id == c.tenant_id,
        OnboardingTask.record_id.in_([r.id for r in recs]),
        OnboardingTask.completed_at.is_not(None),
        OnboardingTask.completed_at >= lo,
        OnboardingTask.completed_at < hi,
    ]
    if not hr:  # employees see the tasks shared with them only
        task_conditions.append(
            OnboardingTask.employee_visible.is_(True) | (OnboardingTask.assignee_user_id == c.user_id)
        )
    if recs:
        for t, actor in db.execute(
            select(OnboardingTask, User.full_name)
            .outerjoin(User, User.id == OnboardingTask.completed_by)
            .where(*task_conditions)
            .order_by(OnboardingTask.completed_at.desc())
            .limit(n)
        ).all():
            out.append(
                TimelineEvent(
                    id=f"onboarding-task:{t.id}",
                    type="onboarding",
                    title="Onboarding task completed",
                    detail=t.title,
                    occurred_at=t.completed_at,
                    actor=actor,
                )
            )
    return out


def _offboarding(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    # HR milestones only; exit reasons are never part of the timeline.
    if not v.ctx.has_any(Perm.OFFBOARDING_READ, Perm.OFFBOARDING_MANAGE) or v.own:
        return []
    out = []
    for r in db.scalars(
        select(OffboardingRecord).where(
            OffboardingRecord.tenant_id == v.ctx.tenant_id, OffboardingRecord.employee_id == emp.id
        )
    ):
        link = f"/offboarding/{r.id}"
        if lo <= r.created_at < hi:
            out.append(
                TimelineEvent(
                    id=f"offboarding:{r.id}",
                    type="offboarding",
                    title="Offboarding started",
                    detail=f"Exit date {r.exit_date.isoformat()}",
                    occurred_at=r.created_at,
                    link=link,
                )
            )
        if r.finalized_at and lo <= r.finalized_at < hi:
            out.append(
                TimelineEvent(
                    id=f"offboarding-final:{r.id}",
                    type="offboarding",
                    title="Offboarding finalised",
                    occurred_at=r.finalized_at,
                    link=link,
                )
            )
    return out


def _leave(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    if not v.may(Perm.LEAVE_READ_ALL, Perm.LEAVE_APPROVE, Perm.LEAVE_REQUEST):
        return []
    rows = db.execute(
        select(LeaveRequest, LeaveType.name, User.full_name)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .outerjoin(User, User.id == LeaveRequest.reviewed_by)
        .where(
            LeaveRequest.tenant_id == v.ctx.tenant_id,
            LeaveRequest.employee_id == emp.id,
            LeaveRequest.status == "approved",
            LeaveRequest.reviewed_at >= lo,
            LeaveRequest.reviewed_at < hi,
        )
        .order_by(LeaveRequest.reviewed_at.desc())
        .limit(n)
    ).all()
    return [
        TimelineEvent(
            id=f"leave:{r.id}",
            type="leave",
            title="Leave approved",
            detail=f"{name}: {r.start_date.isoformat()} to {r.end_date.isoformat()} ({r.days} days)",
            occurred_at=r.reviewed_at,
            actor=actor,
            link="/leave",
        )
        for r, name, actor in rows
    ]


def _attendance(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    if not v.may(Perm.ATTENDANCE_READ_ALL, Perm.ATTENDANCE_READ_TEAM, Perm.ATTENDANCE_PUNCH):
        return []
    rows = db.execute(
        select(AttendanceCorrection, User.full_name)
        .outerjoin(User, User.id == AttendanceCorrection.reviewed_by)
        .where(
            AttendanceCorrection.tenant_id == v.ctx.tenant_id,
            AttendanceCorrection.employee_id == emp.id,
            AttendanceCorrection.status == "approved",
            AttendanceCorrection.reviewed_at >= lo,
            AttendanceCorrection.reviewed_at < hi,
        )
        .order_by(AttendanceCorrection.reviewed_at.desc())
        .limit(n)
    ).all()
    return [
        TimelineEvent(
            id=f"correction:{r.id}",
            type="attendance",
            title="Attendance correction approved",
            detail=f"Work date {r.work_date.isoformat()}",
            occurred_at=r.reviewed_at,
            actor=actor,
            link="/attendance",
        )
        for r, actor in rows
    ]


_ASSET_TITLES = {
    "assigned": "Asset assigned",
    "returned": "Asset returned",
    "transferred": "Asset transferred",
    "status_changed": "Asset status changed",
}


def _assets(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    if not v.may(Perm.ASSETS_READ, None, Perm.ASSETS_READ_SELF):
        return []
    rows = db.execute(
        select(AssetEvent, Asset.asset_tag, AssetCategory.name, User.full_name)
        .join(Asset, Asset.id == AssetEvent.asset_id)
        .join(AssetCategory, AssetCategory.id == Asset.category_id)
        .outerjoin(User, User.id == AssetEvent.actor_user_id)
        .where(
            AssetEvent.tenant_id == v.ctx.tenant_id,
            AssetEvent.employee_id == emp.id,
            AssetEvent.event.in_(list(_ASSET_TITLES)),
            AssetEvent.occurred_at >= lo,
            AssetEvent.occurred_at < hi,
        )
        .order_by(AssetEvent.occurred_at.desc())
        .limit(n)
    ).all()
    return [
        TimelineEvent(
            id=f"asset:{e.id}",
            type="asset",
            title=_ASSET_TITLES[e.event],
            detail=f"{cat} {tag}",
            occurred_at=e.occurred_at,
            actor=actor,
            link=f"/assets/{e.asset_id}" if v.ctx.has(Perm.ASSETS_READ) else "/my-assets",
        )
        for e, tag, cat, actor in rows
    ]


def _travel(db: Session, v: _Viewer, emp: Employee, lo: Any, hi: Any, n: int) -> list[TimelineEvent]:
    if not v.may(Perm.TRAVEL_READ_ALL, Perm.TRAVEL_APPROVE, Perm.TRAVEL_REQUEST):
        return []
    rows = db.execute(
        select(TravelRequest, User.full_name)
        .outerjoin(User, User.id == TravelRequest.decided_by)
        .where(
            TravelRequest.tenant_id == v.ctx.tenant_id,
            TravelRequest.employee_id == emp.id,
            TravelRequest.status.in_(("approved", "completed")),
            TravelRequest.decided_at >= lo,
            TravelRequest.decided_at < hi,
        )
        .order_by(TravelRequest.decided_at.desc())
        .limit(n)
    ).all()
    return [
        TimelineEvent(
            id=f"travel:{r.id}",
            type="travel",
            title="Travel approved",
            detail=f"{r.destination}, {r.start_date.isoformat()} to {r.end_date.isoformat()}",
            occurred_at=r.decided_at,
            actor=actor,
            link=f"/travel/{r.id}",
        )
        for r, actor in rows
    ]


SOURCES: dict[str, list[Source]] = {
    "employee": [_employee],
    "employment": [_assignments, _changes],
    "document": [_documents],
    "onboarding": [_onboarding],
    "offboarding": [_offboarding],
    "leave": [_leave],
    "attendance": [_attendance],
    "asset": [_assets],
    "travel": [_travel],
}


def timeline(
    db: Session,
    ctx: AuthContext,
    employee_id: uuid.UUID,
    *,
    types: list[str] | None,
    start: date | None,
    end: date | None,
    page: int,
    page_size: int,
) -> TimelinePage:
    emp = _check_access(db, ctx, employee_id)
    viewer = _Viewer(db, ctx, employee_id)
    lo = _ts(start) if start else datetime(1970, 1, 1, tzinfo=UTC)
    hi = _ts(end) + timedelta(days=1) if end else datetime(9999, 1, 1, tzinfo=UTC)
    # Each source returns at most the rows needed for this page; the merge keeps the newest.
    wanted = page * page_size + 1
    events: list[TimelineEvent] = []
    for key in types or EVENT_TYPES:
        for source in SOURCES.get(key, []):
            events.extend(source(db, viewer, emp, lo, hi, wanted))
    events.sort(key=lambda e: (e.occurred_at, e.id), reverse=True)
    window = events[(page - 1) * page_size : page * page_size + 1]
    return TimelinePage(
        employee_id=emp.id,
        items=window[:page_size],
        page=page,
        page_size=page_size,
        has_more=len(window) > page_size,
        types=list(EVENT_TYPES),
    )
