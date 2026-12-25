"""Projects and tasks (Phase 10, feature ``projects.project_management``).

Visibility: project members, or ``projects:read:all``. Project roles: owner and manager manage the
project; member works on tasks; viewer reads. Budgets need ``projects:budget``. Time entries are
visible to the person who logged them and to the project's owners and managers only; there is no
activity monitoring of any kind. People are existing users (no separate identities).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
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
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

PROJECT_STATUSES = ("planning", "active", "on_hold", "completed", "cancelled")
PROJECT_ROLES = ("owner", "manager", "member", "viewer")
STATUS_CATEGORIES = ("todo", "in_progress", "done")
TASK_PRIORITIES = ("low", "normal", "high", "urgent")


class Project(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key"),
        CheckConstraint(f"status IN {PROJECT_STATUSES}", name="status"),
        CheckConstraint(f"priority IN {TASK_PRIORITIES}", name="priority"),
        CheckConstraint("target_date IS NULL OR start_date IS NULL OR target_date >= start_date", name="dates"),
    )

    key: Mapped[str] = mapped_column(String(10))  # e.g. "WEB"; task numbers are WEB-1, WEB-2 …
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    start_date: Mapped[date | None] = mapped_column(Date)
    target_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    status: Mapped[str] = mapped_column(String(12), default="planning")
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    track_time: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Phase 18: client for billable-hour reporting, and whether new time is billable by default.
    client_name: Mapped[str | None] = mapped_column(String(150))
    billable_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    next_task_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (CheckConstraint(f"role IN {PROJECT_ROLES}", name="role"),)

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10), default="member")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectTaskStatus(UUIDPrimaryKey, TenantScoped, Base):
    """A project's task status. ``allowed_from`` lists the status keys a task may come from (empty =
    any). Statuses in use are deactivated, not deleted."""

    __tablename__ = "task_statuses"
    __table_args__ = (
        UniqueConstraint("project_id", "key"),
        CheckConstraint(f"category IN {STATUS_CATEGORIES}", name="category"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(30))
    label: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(12), default="todo")
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    allowed_from: Mapped[list[str]] = mapped_column(JSONB, default=list)
    active: Mapped[bool] = mapped_column(default=True, server_default="true")


class Milestone(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "milestones"
    __table_args__ = (CheckConstraint("status IN ('open', 'completed')", name="status"),)

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Task(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "number"),
        CheckConstraint(f"priority IN {TASK_PRIORITIES}", name="priority"),
        CheckConstraint("due_date IS NULL OR start_date IS NULL OR due_date >= start_date", name="dates"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        Index("ix_tasks_project_status", "project_id", "status_id"),
        Index("ix_tasks_assignee", "tenant_id", "assignee_id", "due_date"),
        Index("ix_tasks_parent_id", "parent_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("milestones.id", ondelete="SET NULL"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    status_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("task_statuses.id"))
    start_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    labels: Mapped[list[str]] = mapped_column(JSONB, default=list)
    estimate_hours: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    position: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    overdue_notified_on: Mapped[date | None] = mapped_column(Date)
    due_reminded_on: Mapped[date | None] = mapped_column(Date)


class TaskDependency(Base):
    """``task_id`` cannot start/finish before ``depends_on_id`` (no cycles; same project)."""

    __tablename__ = "task_dependencies"
    __table_args__ = (CheckConstraint("task_id <> depends_on_id", name="not_self"),)

    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


class TaskComment(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "task_comments"

    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaskAttachment(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "task_attachments"

    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="CASCADE"))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectActivity(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "project_activity"
    __table_args__ = (
        Index("ix_project_activity_project", "project_id", "created_at"),
        Index("ix_project_activity_task_id", "task_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TimeEntry(UUIDPrimaryKey, TenantScoped, Base):
    """Time a person logged themselves on a task (only when the project tracks time)."""

    __tablename__ = "time_entries"
    __table_args__ = (
        CheckConstraint("minutes > 0 AND minutes <= 1440", name="minutes"),
        Index("ix_time_entries_task", "task_id"),
        Index("ix_time_entries_user", "tenant_id", "user_id", "work_date"),
        Index("ix_time_entries_project_id", "project_id"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    minutes: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(300))
    # Phase 18: billable flag and the weekly timesheet the entry belongs to.
    billable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    timesheet_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("timesheets.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


TIMESHEET_STATUSES = ("draft", "submitted", "approved", "rejected")


class Timesheet(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One person's week (Monday–Sunday) of time entries (Phase 18). Submitted and approved weeks
    are locked; a rejected week can be corrected and resubmitted. Only approved weeks count as
    billable hours."""

    __tablename__ = "timesheets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "week_start"),
        CheckConstraint(f"status IN {TIMESHEET_STATUSES}", name="status"),
        CheckConstraint("EXTRACT(ISODOW FROM week_start) = 1", name="monday"),
        CheckConstraint("decided_by IS NULL OR decided_by <> user_id", name="not_self"),
        Index("ix_timesheets_status", "tenant_id", "status", "week_start"),
        Index("ix_timesheets_employee", "tenant_id", "employee_id", "week_start"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    week_start: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    total_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    billable_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class TimesheetEvent(Base):
    """Insert-only approval history of a timesheet."""

    __tablename__ = "timesheet_events"
    __table_args__ = (Index("ix_timesheet_events_sheet", "timesheet_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    timesheet_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("timesheets.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(20))
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_status: Mapped[str] = mapped_column(String(10))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TimesheetSettings(Base):
    """Company timesheet settings: no time can be added or changed before ``lock_before``."""

    __tablename__ = "timesheet_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    lock_before: Mapped[date | None] = mapped_column(Date)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BillingRate(UUIDPrimaryKey, TenantScoped, Base):
    """Hourly billing rate from ``effective_from``: for a person on a project, a whole project or
    a person on every project (the most specific one applies). Needs ``projects:budget``."""

    __tablename__ = "billing_rates"
    __table_args__ = (
        CheckConstraint("hourly_rate > 0", name="rate"),
        CheckConstraint("project_id IS NOT NULL OR user_id IS NOT NULL", name="target"),
        Index(
            "uq_billing_rates_target",
            "tenant_id",
            "project_id",
            "user_id",
            "effective_from",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    hourly_rate: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    effective_from: Mapped[date] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
