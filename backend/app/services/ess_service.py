"""Employee self-service: the employee dashboard, own profile, profile correction requests
and the employee's own onboarding/offboarding view.

Everything is derived from the caller's token: the tenant from the host and the employee from
the active membership. No endpoint here accepts an employee id from the client.

Dashboard: one bounded request that reads each module's own source of truth (attendance
summaries, leave ledger, payslips, documents, notifications, announcements). A section the
company's plan does not include, the user may not use, or that is not set up yet is returned as
unavailable with a reason, never with invented figures.

Profile: employees edit display name (when the company allows it), preferred language,
personal e-mail, phone and address. Official fields (name, dates, employment type,
organisation and manager) change only through a correction request approved by a reviewer
holding ``profile:correction:review`` and ``employees:update``, who cannot review their own.
The self-service profile never includes compensation.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import (
    ANNOUNCEMENTS,
    EMPLOYEE_DOCUMENTS,
    LEAVE,
    NOTIFICATIONS,
    OFFBOARDING,
    ONBOARDING,
    PAYROLL,
    TIME_TRACKING,
)
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Announcement,
    AnnouncementRead,
    AttendanceCorrection,
    Department,
    Designation,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    EmploymentType,
    ExpenseClaim,
    Gender,
    LeaveRequest,
    LeaveType,
    Location,
    Notification,
    OffboardingRecord,
    OffboardingTask,
    OnboardingRecord,
    OnboardingTask,
    OvertimeRequest,
    ProfileCorrectionRequest,
    User,
)
from app.models.ess import CORRECTION_FIELDS
from app.schemas.employee import EmployeeOut, EmployeeRef
from app.schemas.ess import (
    AnnouncementBrief,
    AnnouncementsSummary,
    AttendanceToday,
    CorrectionCreate,
    CorrectionDecision,
    CorrectionOut,
    DocumentBrief,
    DocumentsSummary,
    LeaveBalanceBrief,
    LeaveSummary,
    MyChecklist,
    MyDashboard,
    MyProfileUpdate,
    MyTask,
    MyTaskUpdate,
    NotificationBrief,
    NotificationsSummary,
    PayrollSummary,
    ProfilePolicy,
    RequestsSummary,
    UpcomingLeave,
    Welcome,
)
from app.services import (
    announcement_service,
    approval_service,
    attendance_service,
    audit_service,
    checklist_service,
    company_service,
    employee_service,
    leave_service,
    notification_service,
    payroll_service,
)
from app.services.schedule_service import local_today

FIELD_LABELS = {
    "first_name": "First name",
    "middle_name": "Middle name",
    "last_name": "Last name",
    "date_of_birth": "Date of birth",
    "gender": "Gender",
    "work_phone": "Work phone",
    "date_of_joining": "Date of joining",
    "employment_type": "Employment type",
    "department_id": "Department",
    "designation_id": "Designation",
    "location_id": "Location",
    "manager_id": "Reporting manager",
}
SELF_FIELDS = ["display_name", "preferred_language", "personal_email", "phone", "address", "photo"]
_REQUIRED_FIELDS = ("first_name", "last_name", "date_of_joining", "employment_type")


def _employee(db: Session, ctx: AuthContext) -> Employee:
    if ctx.employee_id is None:
        raise NotFoundError("Your account is not linked to an employee record", code="no_employee_record")
    emp = db.scalar(select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id == ctx.employee_id))
    if emp is None:
        raise NotFoundError("Your account is not linked to an employee record", code="no_employee_record")
    return emp


def _allowed(db: Session, ctx: AuthContext, feature: str) -> bool:
    return entitlements.check_entitlement(db, ctx.tenant_id, feature).allowed


def _gate(db: Session, ctx: AuthContext, feature: str, perm: Perm | None, *, needs_employee: bool = True) -> Any:
    """None when the section can be shown, else (reason) for an unavailable section."""
    if needs_employee and ctx.employee_id is None:
        return "no_employee_record"
    if not _allowed(db, ctx, feature):
        return "not_in_plan"
    if perm is not None and not ctx.has(perm):
        return "no_permission"
    return None


# --- Dashboard --------------------------------------------------------------------------


def _welcome(db: Session, emp: Employee) -> Welcome:
    dept = db.scalar(select(Department.name).where(Department.id == emp.department_id)) if emp.department_id else None
    desig = (
        db.scalar(select(Designation.title).where(Designation.id == emp.designation_id)) if emp.designation_id else None
    )
    manager = db.get(Employee, emp.manager_id) if emp.manager_id else None
    missing = []
    if not emp.phone:
        missing.append("Phone")
    if not emp.personal_email:
        missing.append("Personal e-mail")
    if not emp.address:
        missing.append("Address")
    if not emp.photo_file_id:
        missing.append("Profile photo")
    req_total, req_done, req_missing = _required_documents(db, emp)
    missing += [f"Document: {name}" for name in req_missing]
    total = 4 + req_total
    done = total - len(missing)
    return Welcome(
        full_name=emp.full_name,
        employee_code=emp.employee_code,
        designation=desig,
        department=dept,
        manager=EmployeeRef.model_validate(manager) if manager else None,
        date_of_joining=emp.date_of_joining,
        has_photo=emp.photo_file_id is not None,
        profile_completion=round(100 * done / total) if total else 100,
        missing=missing,
    )


def _required_documents(db: Session, emp: Employee) -> tuple[int, int, list[str]]:
    required = db.execute(
        select(DocumentCategory.id, DocumentCategory.name).where(
            DocumentCategory.tenant_id == emp.tenant_id,
            DocumentCategory.is_required.is_(True),
            DocumentCategory.status == "active",
        )
    ).all()
    if not required:
        return 0, 0, []
    have = set(
        db.scalars(
            select(EmployeeDocument.category_id).where(
                EmployeeDocument.tenant_id == emp.tenant_id,
                EmployeeDocument.employee_id == emp.id,
                EmployeeDocument.status == "active",
                EmployeeDocument.review_status != "rejected",
            )
        )
    )
    missing = [name for cid, name in required if cid not in have]
    return len(required), len(required) - len(missing), missing


def _attendance(db: Session, ctx: AuthContext) -> AttendanceToday:
    reason = _gate(db, ctx, TIME_TRACKING, Perm.ATTENDANCE_PUNCH)
    if reason:
        return AttendanceToday(available=False, reason=reason)
    try:
        t = attendance_service.today_status(db, ctx)
    except PermissionDeniedError:
        return AttendanceToday(available=False, reason="no_permission")
    s = t.summary
    return AttendanceToday(
        work_date=t.work_date,
        status=s.status if s else None,
        day_type=t.schedule.day_type,
        first_in=s.first_in if s else None,
        last_out=s.last_out if s and not s.is_open else None,
        worked_minutes=s.worked_minutes if s else 0,
        clocked_in=t.clocked_in,
        can_clock_in=t.can_clock_in,
        can_clock_out=t.can_clock_out,
        time_zone=t.time_zone,
    )


def _leave(db: Session, ctx: AuthContext, today: date) -> LeaveSummary:
    reason = _gate(db, ctx, LEAVE, Perm.LEAVE_REQUEST)
    if reason:
        return LeaveSummary(available=False, reason=reason)
    balances = leave_service.balances(db, ctx)
    if not balances:
        return LeaveSummary(available=False, reason="not_configured")
    pending = (
        db.scalar(
            select(func.count())
            .select_from(LeaveRequest)
            .where(
                LeaveRequest.tenant_id == ctx.tenant_id,
                LeaveRequest.employee_id == ctx.employee_id,
                LeaveRequest.status == "pending",
            )
        )
        or 0
    )
    upcoming = db.execute(
        select(LeaveRequest, LeaveType.name)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(
            LeaveRequest.tenant_id == ctx.tenant_id,
            LeaveRequest.employee_id == ctx.employee_id,
            LeaveRequest.status == "approved",
            LeaveRequest.end_date >= today,
        )
        .order_by(LeaveRequest.start_date)
        .limit(3)
    ).all()
    return LeaveSummary(
        balances=[
            LeaveBalanceBrief(leave_type=b.leave_type.name, available=b.available, pending=b.pending) for b in balances
        ],
        pending_requests=pending,
        upcoming=[
            UpcomingLeave(id=r.id, leave_type=name, start_date=r.start_date, end_date=r.end_date, days=r.days)
            for r, name in upcoming
        ],
    )


def _payroll(db: Session, ctx: AuthContext) -> PayrollSummary:
    reason = _gate(db, ctx, PAYROLL, Perm.PAYSLIPS_READ_SELF)
    if reason:
        return PayrollSummary(available=False, reason=reason)
    slips = payroll_service.list_payslips(db, ctx, mine=True)
    if not slips:
        return PayrollSummary(payslip_count=0)
    latest = slips[0]
    return PayrollSummary(
        payslip_id=latest.id,
        period_name=latest.period_name,
        pay_date=latest.pay_date,
        net=latest.net,
        currency=latest.currency,
        payment_status=latest.payment_status,
        payslip_count=len(slips),
    )


def _documents(db: Session, ctx: AuthContext, emp: Employee | None) -> DocumentsSummary:
    reason = _gate(db, ctx, EMPLOYEE_DOCUMENTS, None)
    if reason or emp is None:
        return DocumentsSummary(available=False, reason=reason or "no_employee_record")
    base = [
        EmployeeDocument.tenant_id == ctx.tenant_id,
        EmployeeDocument.employee_id == emp.id,
        EmployeeDocument.status == "active",
    ]
    # Sensitive categories are listed to the employee only if they may read them (as in Phase 4).
    if not ctx.has(Perm.DOCUMENTS_READ_SENSITIVE):
        base.append(DocumentCategory.is_sensitive.is_(False))
    total = (
        db.scalar(
            select(func.count())
            .select_from(EmployeeDocument)
            .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
            .where(*base)
        )
        or 0
    )
    recent = db.execute(
        select(EmployeeDocument, DocumentCategory.name)
        .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
        .where(*base)
        .order_by(EmployeeDocument.created_at.desc())
        .limit(3)
    ).all()
    req_total, req_done, req_missing = _required_documents(db, emp)
    return DocumentsSummary(
        total=total,
        recent=[
            DocumentBrief(
                id=d.id, title=d.title, category=name, uploaded_at=d.created_at, review_status=d.review_status
            )
            for d, name in recent
        ],
        required_total=req_total,
        required_done=req_done,
        missing_required=req_missing,
    )


def _count(db: Session, model: Any, *conditions: Any) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def _requests(db: Session, ctx: AuthContext) -> RequestsSummary:
    if ctx.employee_id is None:
        return RequestsSummary()
    t, e = ctx.tenant_id, ctx.employee_id
    open_tasks = sum(
        _count(db, task, task.tenant_id == t, task.assignee_user_id == ctx.user_id, task.status == "pending")
        for task in (OnboardingTask, OffboardingTask)
    )
    return RequestsSummary(
        attendance_corrections=_count(
            db,
            AttendanceCorrection,
            AttendanceCorrection.tenant_id == t,
            AttendanceCorrection.employee_id == e,
            AttendanceCorrection.status == "pending",
        ),
        leave=_count(
            db,
            LeaveRequest,
            LeaveRequest.tenant_id == t,
            LeaveRequest.employee_id == e,
            LeaveRequest.status == "pending",
        ),
        overtime=_count(
            db,
            OvertimeRequest,
            OvertimeRequest.tenant_id == t,
            OvertimeRequest.employee_id == e,
            OvertimeRequest.status == "pending",
        ),
        expenses=_count(
            db,
            ExpenseClaim,
            ExpenseClaim.tenant_id == t,
            ExpenseClaim.employee_id == e,
            ExpenseClaim.status.in_(("submitted", "under_review", "approved", "reimbursement_processing")),
        ),
        profile_corrections=_count(
            db,
            ProfileCorrectionRequest,
            ProfileCorrectionRequest.tenant_id == t,
            ProfileCorrectionRequest.employee_id == e,
            ProfileCorrectionRequest.status == "pending",
        ),
        open_tasks=open_tasks,
    )


def _notifications(db: Session, ctx: AuthContext) -> NotificationsSummary:
    if not _allowed(db, ctx, NOTIFICATIONS):
        return NotificationsSummary(available=False, reason="not_in_plan")
    rows = db.scalars(
        select(Notification)
        .where(
            Notification.tenant_id == ctx.tenant_id,
            Notification.recipient_user_id == ctx.user_id,
            Notification.in_app.is_(True),
        )
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(5)
    ).all()
    return NotificationsSummary(
        unread=notification_service.unread_count(db, ctx),
        recent=[
            NotificationBrief(id=n.id, title=n.title, link=n.link, read_at=n.read_at, created_at=n.created_at)
            for n in rows
        ],
    )


def _announcements(db: Session, ctx: AuthContext) -> AnnouncementsSummary:
    if not _allowed(db, ctx, ANNOUNCEMENTS):
        return AnnouncementsSummary(available=False, reason="not_in_plan")
    visible = [
        Announcement.tenant_id == ctx.tenant_id,
        Announcement.status == "published",
        announcement_service._audience_condition(db, ctx),
    ]
    read_ids = select(AnnouncementRead.announcement_id).where(AnnouncementRead.user_id == ctx.user_id)
    unread = _count(db, Announcement, *visible, Announcement.id.not_in(read_ids))
    rows = db.execute(
        select(Announcement.id, Announcement.title, Announcement.published_at, Announcement.id.in_(read_ids))
        .where(*visible)
        .order_by(Announcement.published_at.desc())
        .limit(3)
    ).all()
    return AnnouncementsSummary(
        unread=unread,
        recent=[AnnouncementBrief(id=i, title=title, published_at=at, read=bool(r)) for i, title, at, r in rows],
    )


def dashboard(db: Session, ctx: AuthContext) -> MyDashboard:
    emp = None
    if ctx.employee_id:
        emp = db.scalar(select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id == ctx.employee_id))
    today = local_today(db, ctx.tenant_id)
    return MyDashboard(
        has_employee_record=emp is not None,
        welcome=_welcome(db, emp) if emp else None,
        attendance=_attendance(db, ctx),
        leave=_leave(db, ctx, today),
        payroll=_payroll(db, ctx),
        documents=_documents(db, ctx, emp),
        requests=_requests(db, ctx),
        notifications=_notifications(db, ctx),
        announcements=_announcements(db, ctx),
        generated_at=datetime.now(UTC),
    )


# --- Profile ----------------------------------------------------------------------------


def _without_compensation(out: EmployeeOut) -> EmployeeOut:
    return out.model_copy(update={"annual_ctc": None, "compensation_visible": False})


def get_profile(db: Session, ctx: AuthContext) -> EmployeeOut:
    emp = _employee(db, ctx)
    return _without_compensation(employee_service.get_employee(db, ctx, emp.id))


def profile_policy(db: Session, ctx: AuthContext) -> ProfilePolicy:
    settings = company_service.load_settings(db, ctx.tenant_id)
    editable = [f for f in SELF_FIELDS if f != "display_name" or settings.ess_allow_display_name_edit]
    correctable = (
        list(CORRECTION_FIELDS)
        if ctx.has(Perm.PROFILE_CORRECTION_REQUEST) and _allowed(db, ctx, "ess.profile_self_service")
        else []
    )
    return ProfilePolicy(
        can_edit_display_name=settings.ess_allow_display_name_edit,
        editable_fields=editable,
        correctable_fields=correctable,
    )


def update_profile(db: Session, ctx: AuthContext, data: MyProfileUpdate) -> EmployeeOut:
    values = data.model_dump(exclude_unset=True)
    if "display_name" in values:
        if not company_service.load_settings(db, ctx.tenant_id).ess_allow_display_name_edit:
            raise PermissionDeniedError(
                "Your company does not allow changing your display name here", code="field_locked"
            )
        values["display_name"] = (values["display_name"] or "").strip() or None
    _employee(db, ctx)
    # The existing self-update path (optimistic locking, audit, uniqueness) does the write.
    allowed = ("personal_email", "phone", "address", "display_name", "preferred_language")
    changes: dict[str, Any] = {k: values[k] for k in allowed if k in values}
    emp = db.scalar(
        select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id == ctx.employee_id).with_for_update()
    )
    assert emp is not None
    out = employee_service._apply_update(db, ctx, emp, changes, data.version)
    return _without_compensation(out)


# --- Correction requests ----------------------------------------------------------------


def _parse(db: Session, tenant_id: uuid.UUID, field: str, raw: str | None) -> Any:
    """Turn a requested value into the typed value stored on the employee (validated)."""
    raw = (raw or "").strip()
    if not raw:
        if field in _REQUIRED_FIELDS or field in ("date_of_joining",):
            raise ValidationFailedError(f"{FIELD_LABELS[field]} cannot be empty")
        return None
    try:
        if field in ("date_of_birth", "date_of_joining"):
            return date.fromisoformat(raw)
        if field == "gender":
            return Gender(raw)
        if field == "employment_type":
            return EmploymentType(raw)
        if field.endswith("_id"):
            value = uuid.UUID(raw)
            model: Any = {
                "department_id": Department,
                "designation_id": Designation,
                "location_id": Location,
                "manager_id": Employee,
            }[field]
            if db.scalar(select(model.id).where(model.id == value, model.tenant_id == tenant_id)) is None:
                raise ValidationFailedError(f"{FIELD_LABELS[field]} not found in this company")
            return value
    except ValueError:
        raise ValidationFailedError(f"Invalid value for {FIELD_LABELS[field]}") from None
    if len(raw) > 100 and field != "work_phone":
        raise ValidationFailedError(f"{FIELD_LABELS[field]} is too long")
    return raw


def _label(db: Session, field: str, value: str | None) -> str | None:
    if not value:
        return None
    if field.endswith("_id"):
        try:
            key = uuid.UUID(value)
        except ValueError:
            return value
        if field == "department_id":
            return db.scalar(select(Department.name).where(Department.id == key))
        if field == "designation_id":
            return db.scalar(select(Designation.title).where(Designation.id == key))
        if field == "location_id":
            return db.scalar(select(Location.name).where(Location.id == key))
        emp = db.get(Employee, key)
        return emp.full_name if emp else None
    return value.replace("_", " ").capitalize() if field in ("gender", "employment_type") else value


def _current(emp: Employee, field: str) -> str | None:
    value = getattr(emp, field)
    if value is None:
        return None
    return value.isoformat() if isinstance(value, date) else str(getattr(value, "value", value))


def _correction_out(db: Session, c: ProfileCorrectionRequest, emp: Employee | None = None) -> CorrectionOut:
    emp = emp or db.get(Employee, c.employee_id)
    return CorrectionOut(
        id=c.id,
        employee=EmployeeRef.model_validate(emp) if emp else None,
        field=c.field,
        field_label=FIELD_LABELS[c.field],
        current_value=c.current_value,
        current_label=_label(db, c.field, c.current_value),
        requested_value=c.requested_value,
        requested_label=_label(db, c.field, c.requested_value),
        reason=c.reason,
        status=c.status,
        review_comment=c.review_comment,
        reviewed_at=c.reviewed_at,
        created_at=c.created_at,
    )


def request_correction(db: Session, ctx: AuthContext, data: CorrectionCreate) -> CorrectionOut:
    emp = _employee(db, ctx)
    parsed = _parse(db, ctx.tenant_id, data.field, data.requested_value)
    current = _current(emp, data.field)
    requested = (
        parsed.isoformat()
        if isinstance(parsed, date)
        else (str(getattr(parsed, "value", parsed)) if parsed is not None else None)
    )
    if requested == current:
        raise ValidationFailedError("This is already the value on your record")
    c = ProfileCorrectionRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        field=data.field,
        current_value=current,
        requested_value=requested,
        reason=data.reason.strip(),
        requested_by=ctx.user_id,
    )
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise ConflictError("You already have a pending correction for this field", code="correction_pending") from None
    audit_service.record(
        db,
        action="profile.correction_requested",
        resource_type="employee",
        resource_id=emp.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "field": data.field},
    )
    db.commit()
    return _correction_out(db, c, emp)


def list_corrections(
    db: Session, ctx: AuthContext, *, mine: bool, status: str | None = None, limit: int = 100
) -> list[CorrectionOut]:
    stmt = select(ProfileCorrectionRequest).where(ProfileCorrectionRequest.tenant_id == ctx.tenant_id)
    if mine:
        if ctx.employee_id is None:
            return []
        stmt = stmt.where(ProfileCorrectionRequest.employee_id == ctx.employee_id)
    else:
        if not ctx.has(Perm.PROFILE_CORRECTION_REVIEW):
            raise PermissionDeniedError("You cannot review profile corrections")
    if status:
        stmt = stmt.where(ProfileCorrectionRequest.status == status)
    rows = db.scalars(stmt.order_by(ProfileCorrectionRequest.created_at.desc()).limit(limit)).all()
    return [_correction_out(db, c) for c in rows]


def review_correction(
    db: Session, ctx: AuthContext, correction_id: uuid.UUID, data: CorrectionDecision
) -> CorrectionOut:
    if not ctx.has(Perm.PROFILE_CORRECTION_REVIEW, Perm.EMPLOYEES_UPDATE):
        raise PermissionDeniedError("You cannot review profile corrections")
    c = db.scalar(
        select(ProfileCorrectionRequest)
        .where(ProfileCorrectionRequest.tenant_id == ctx.tenant_id, ProfileCorrectionRequest.id == correction_id)
        .with_for_update()
    )
    if c is None:
        raise NotFoundError("Correction request not found")
    if ctx.employee_id == c.employee_id:
        raise PermissionDeniedError("You cannot review a correction to your own record", code="self_approval")
    if c.status != "pending":
        raise ConflictError("This request has already been decided", code="already_reviewed")
    emp = db.scalar(select(Employee).where(Employee.id == c.employee_id).with_for_update())
    if emp is None:
        raise NotFoundError("Employee not found")
    c.status = "approved" if data.approve else "rejected"
    c.reviewed_by, c.reviewed_at, c.review_comment = ctx.user_id, datetime.now(UTC), data.comment
    if data.approve:
        value = _parse(db, ctx.tenant_id, c.field, c.requested_value)
        db.flush()
        # Same validation, audit and assignment history as an HR edit; commits.
        employee_service._apply_update(db, ctx, emp, {c.field: value}, emp.version)
    audit_service.record(
        db,
        action=f"profile.correction_{c.status}",
        resource_type="employee",
        resource_id=emp.id,
        ctx=ctx,
        metadata={"employee_id": str(emp.id), "field": c.field},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[approval_service.user_for_employee(db, ctx.tenant_id, emp.id)],
        type=f"profile.correction_{c.status}",
        title=f"Profile correction {c.status}: {FIELD_LABELS[c.field]}",
        body=data.comment,
        resource_type="profile_correction",
        resource_id=c.id,
        link="/profile",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _correction_out(db, c, emp)


def cancel_correction(db: Session, ctx: AuthContext, correction_id: uuid.UUID) -> CorrectionOut:
    c = db.scalar(
        select(ProfileCorrectionRequest).where(
            ProfileCorrectionRequest.tenant_id == ctx.tenant_id, ProfileCorrectionRequest.id == correction_id
        )
    )
    if c is None or c.employee_id != ctx.employee_id:
        raise NotFoundError("Correction request not found")
    if c.status != "pending":
        raise ConflictError("Only pending requests can be cancelled", code="already_reviewed")
    c.status = "cancelled"
    audit_service.record(
        db,
        action="profile.correction_cancelled",
        resource_type="employee",
        resource_id=c.employee_id,
        ctx=ctx,
        metadata={"field": c.field},
    )
    db.commit()
    return _correction_out(db, c)


# --- My onboarding / offboarding --------------------------------------------------------


def _owner_label(db: Session, task: Any, ctx: AuthContext) -> str:
    if task.assignee_user_id == ctx.user_id:
        return "You"
    if task.assignee_user_id is None:
        return "HR"
    name = db.scalar(select(User.full_name).where(User.id == task.assignee_user_id))
    return name or "HR"


def my_checklists(db: Session, ctx: AuthContext) -> list[MyChecklist]:
    if ctx.employee_id is None:
        return []
    today = local_today(db, ctx.tenant_id)
    out: list[MyChecklist] = []
    for kind_name, rec_model, task_model, feature in (
        ("onboarding", OnboardingRecord, OnboardingTask, ONBOARDING),
        ("offboarding", OffboardingRecord, OffboardingTask, OFFBOARDING),
    ):
        if not _allowed(db, ctx, feature):
            continue
        records = db.scalars(
            select(rec_model)
            .where(
                rec_model.tenant_id == ctx.tenant_id,
                rec_model.employee_id == ctx.employee_id,
                rec_model.status != "cancelled",
            )
            .order_by(rec_model.created_at.desc())
            .limit(3)
        ).all()
        for rec in records:
            tasks = db.scalars(
                select(task_model)
                .where(task_model.record_id == rec.id, task_model.status != "cancelled")
                .order_by(task_model.position, task_model.created_at)
            ).all()
            visible = [t for t in tasks if t.assignee_user_id == ctx.user_id or t.employee_visible]
            out.append(
                MyChecklist(
                    kind=kind_name,
                    id=rec.id,
                    status=rec.status,
                    start_date=getattr(rec, "start_date", None),
                    exit_date=getattr(rec, "exit_date", None),
                    total_tasks=len(tasks),
                    completed_tasks=sum(1 for t in tasks if t.status == "completed"),
                    tasks=[
                        MyTask(
                            id=t.id,
                            title=t.title,
                            description=t.description,
                            due_date=t.due_date,
                            status=t.status,
                            overdue=t.status == "pending" and t.due_date is not None and t.due_date < today,
                            assigned_to_me=t.assignee_user_id == ctx.user_id,
                            owner_label=_owner_label(db, t, ctx),
                        )
                        for t in visible
                    ],
                )
            )
    return out


def update_my_task(
    db: Session, ctx: AuthContext, kind_name: str, task_id: uuid.UUID, data: MyTaskUpdate
) -> list[MyChecklist]:
    kind = checklist_service.ONBOARDING if kind_name == "onboarding" else checklist_service.OFFBOARDING
    if not _allowed(db, ctx, ONBOARDING if kind_name == "onboarding" else OFFBOARDING):
        raise NotFoundError("Task not found")
    task = db.scalar(select(kind.task).where(kind.task.tenant_id == ctx.tenant_id, kind.task.id == task_id))
    if task is None or task.assignee_user_id != ctx.user_id:
        # Tasks owned by HR or managers cannot be completed here, whatever the caller's role.
        raise NotFoundError("Task not found")
    from app.schemas.checklist import TaskUpdate

    checklist_service.update_task(db, ctx, kind, task_id, TaskUpdate(status=data.status))
    return my_checklists(db, ctx)
