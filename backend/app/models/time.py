"""Time & attendance: attendance policies, raw punches, daily summaries, corrections,
shift templates and assignments, work calendars and holidays, and overtime requests.

Raw punches are append-only: corrections add new punches and void (never delete) the
ones they replace, so every daily figure can be traced back. Daily summaries are derived
data, recalculated from the effective punches, the schedule and the policy.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

_ACTIVE = "status IN ('active', 'inactive')"


# --- Attendance policy ------------------------------------------------------------------


class AttendancePolicy(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Company attendance rules, versioned by ``effective_from``. The version in force on a
    work date is used for that date, so changing the policy never rewrites earlier days
    unless they are explicitly recalculated."""

    __tablename__ = "attendance_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "effective_from"),
        CheckConstraint("grace_minutes BETWEEN 0 AND 240", name="grace"),
        CheckConstraint("half_day_minutes > 0 AND full_day_minutes >= half_day_minutes", name="day_thresholds"),
        CheckConstraint("overtime_rate_multiplier >= 1", name="overtime_rate"),
    )

    effective_from: Mapped[date] = mapped_column(Date)
    # Schedule used when an employee has no shift assignment.
    default_shift_start: Mapped[time] = mapped_column(Time, default=time(9, 0))
    default_shift_end: Mapped[time] = mapped_column(Time, default=time(18, 0))
    default_break_minutes: Mapped[int] = mapped_column(Integer, default=60)
    grace_minutes: Mapped[int] = mapped_column(Integer, default=10)
    early_departure_grace_minutes: Mapped[int] = mapped_column(Integer, default=10)
    # Worked time needed for a half day / full day (below half day = absent).
    half_day_minutes: Mapped[int] = mapped_column(Integer, default=240)
    full_day_minutes: Mapped[int] = mapped_column(Integer, default=420)
    # Unpaid break deducted from a day with a single in/out session longer than 6 hours.
    auto_break_minutes: Mapped[int] = mapped_column(Integer, default=60)
    overtime_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Extra time beyond the schedule below this threshold is not overtime-eligible.
    overtime_threshold_minutes: Mapped[int] = mapped_column(Integer, default=30)
    overtime_daily_cap_minutes: Mapped[int] = mapped_column(Integer, default=240)
    # Whether all work on weekly offs / holidays is overtime-eligible.
    overtime_on_days_off: Mapped[bool] = mapped_column(Boolean, default=True)
    overtime_rate_multiplier: Mapped[Decimal] = mapped_column(Numeric(4, 2), default=Decimal("1.50"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


# --- Punches, summaries, corrections ----------------------------------------------------


class PunchKind(StrEnum):
    IN = "in"
    OUT = "out"


class AttendancePunch(Base):
    __tablename__ = "attendance_punches"
    __table_args__ = (
        CheckConstraint("kind IN ('in', 'out')", name="kind"),
        CheckConstraint("source IN ('web', 'mobile', 'api', 'correction', 'admin', 'biometric')", name="source"),
        Index("ix_attendance_punches_employee_date", "tenant_id", "employee_id", "work_date"),
        Index("ix_attendance_punches_date", "tenant_id", "work_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(3))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The company-local work day the punch belongs to (an overnight shift's start day).
    work_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(20), default="web")
    correction_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("attendance_corrections.id", ondelete="SET NULL")
    )
    # Replaced by an approved correction; kept for the audit trail.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by_correction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("attendance_corrections.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AttendanceStatus(StrEnum):
    PRESENT = "present"
    ABSENT = "absent"
    LATE = "late"
    HALF_DAY = "half_day"
    ON_LEAVE = "on_leave"
    HOLIDAY = "holiday"
    WEEKLY_OFF = "weekly_off"
    MISSING_PUNCH = "missing_punch"
    PENDING_CORRECTION = "pending_correction"


_STATUSES = "(" + ", ".join(f"'{s}'" for s in AttendanceStatus) + ")"


class DailyAttendance(UUIDPrimaryKey, TenantScoped, Base):
    """Calculated attendance for one employee and work day (derived; recalculable)."""

    __tablename__ = "daily_attendance_summaries"
    __table_args__ = (
        UniqueConstraint("employee_id", "work_date"),
        CheckConstraint(f"status IN {_STATUSES}", name="status"),
        Index("ix_daily_attendance_date_status", "tenant_id", "work_date", "status"),
        Index("ix_daily_attendance_employee", "tenant_id", "employee_id", "work_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    shift_template_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("shift_templates.id", ondelete="SET NULL")
    )
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("attendance_policies.id", ondelete="SET NULL"))
    is_working_day: Mapped[bool] = mapped_column(Boolean, default=True)
    scheduled_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_minutes: Mapped[int] = mapped_column(Integer, default=0)
    first_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # True while clocked in (an "in" without a matching "out").
    is_open: Mapped[bool] = mapped_column(Boolean, default=False)
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0)
    early_departure_minutes: Mapped[int] = mapped_column(Integer, default=0)
    overtime_eligible_minutes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))
    leave_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leave_requests.id", ondelete="SET NULL")
    )
    # Leave covering part of the day (0.5) or all of it (1).
    leave_days: Mapped[Decimal] = mapped_column(Numeric(3, 1), default=Decimal("0"))
    has_correction: Mapped[bool] = mapped_column(Boolean, default=False)
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AttendanceCorrection(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "attendance_corrections"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="status"),
        CheckConstraint("requested_in IS NOT NULL OR requested_out IS NOT NULL", name="something_requested"),
        CheckConstraint("requested_out IS NULL OR requested_in IS NULL OR requested_out > requested_in", name="order"),
        Index(
            "uq_attendance_corrections_pending",
            "employee_id",
            "work_date",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_attendance_corrections_status", "tenant_id", "status", "created_at"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    requested_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # Effective punches and summary at the time of the request (before values).
    original: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))


# --- Shifts and calendars ---------------------------------------------------------------


class ShiftTemplate(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A working pattern. ``end_time <= start_time`` means the shift ends the next day."""

    __tablename__ = "shift_templates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(_ACTIVE, name="status"),
        CheckConstraint("start_time <> end_time", name="non_zero"),
        CheckConstraint("break_minutes >= 0", name="break"),
    )

    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(20))
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0)
    # ISO weekdays this shift is worked on (1 = Monday); empty = the work calendar's days.
    days_of_week: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), default=list, server_default="{}")
    grace_minutes: Mapped[int | None] = mapped_column(Integer)
    color: Mapped[str | None] = mapped_column(String(7))
    status: Mapped[str] = mapped_column(String(20), default="active")


class ShiftAssignment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A shift for an employee or a team over a date range. Employee assignments take
    precedence over team ones; overlapping assignments for the same target are refused."""

    __tablename__ = "shift_assignments"
    __table_args__ = (
        CheckConstraint("(employee_id IS NULL) <> (team_id IS NULL)", name="one_target"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="dates"),
        Index("ix_shift_assignments_employee", "tenant_id", "employee_id", "effective_from"),
        Index("ix_shift_assignments_team", "tenant_id", "team_id", "effective_from"),
    )

    shift_template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("shift_templates.id"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("teams.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class WorkCalendar(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "work_calendars"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(_ACTIVE, name="status"),
        Index("uq_work_calendars_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
    )

    name: Mapped[str] = mapped_column(String(100))
    # ISO weekdays that are working days.
    work_week: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), default=lambda: [1, 2, 3, 4, 5])
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")


class CompanyHoliday(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "company_holidays"
    __table_args__ = (
        UniqueConstraint("calendar_id", "holiday_date"),
        Index("ix_company_holidays_date", "tenant_id", "holiday_date"),
    )

    calendar_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_calendars.id", ondelete="CASCADE"))
    holiday_date: Mapped[date] = mapped_column(Date)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CalendarAssignment(UUIDPrimaryKey, TenantScoped, Base):
    """Which calendar applies to a location or (overriding it) one employee."""

    __tablename__ = "calendar_assignments"
    __table_args__ = (
        CheckConstraint("(employee_id IS NULL) <> (location_id IS NULL)", name="one_target"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="dates"),
        Index("ix_calendar_assignments_target", "tenant_id", "employee_id", "location_id"),
    )

    calendar_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_calendars.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Overtime ---------------------------------------------------------------------------


class OvertimeRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An overtime claim for one work day. Approved records are never edited: a correction
    creates a new request that ``supersedes`` the old one (status ``superseded``)."""

    __tablename__ = "overtime_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled', 'superseded')", name="status"),
        CheckConstraint("claimed_minutes > 0", name="claimed"),
        CheckConstraint("approved_minutes IS NULL OR approved_minutes BETWEEN 0 AND claimed_minutes", name="approved"),
        Index(
            "uq_overtime_requests_active",
            "employee_id",
            "work_date",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
        Index("ix_overtime_requests_status", "tenant_id", "status", "work_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    attendance_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("daily_attendance_summaries.id", ondelete="SET NULL")
    )
    claimed_minutes: Mapped[int] = mapped_column(Integer)
    # Calculated from attendance and the policy when the claim was made.
    eligible_minutes: Mapped[int] = mapped_column(Integer, default=0)
    approved_minutes: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    reason: Mapped[str] = mapped_column(String(1000))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("overtime_requests.id", ondelete="SET NULL")
    )
    # The payroll run that paid it (set when the run is approved).
    payroll_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="SET NULL"))


# --- Approval history (shared) ----------------------------------------------------------


class ApprovalRecord(Base):
    """Immutable history of approval decisions for attendance corrections, leave, overtime,
    expenses, payroll runs and travel requests. Rows are only ever inserted."""

    __tablename__ = "approval_records"
    __table_args__ = (
        CheckConstraint(
            "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', "
            "'expense_claim', 'payroll_run', 'travel_request', 'headcount_scenario', 'employee_loan', "
            "'salary_arrear', 'fnf_settlement', 'exit_clearance', 'leave_encashment', 'gratuity')",
            name="subject_type",
        ),
        Index("ix_approval_records_subject", "tenant_id", "subject_type", "subject_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(40))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
