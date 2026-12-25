"""Learning and development (Phase 14): course catalogue, enrolments (self-enrolled or assigned),
completion with optional certificate, and engagement action plans. Tenant-scoped with row-level
security."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

COURSE_FORMATS = ("online", "classroom", "external", "video")
COURSE_STATUSES = ("draft", "published", "archived")
ENROLMENT_STATUSES = ("enrolled", "in_progress", "completed", "cancelled")
ACTION_PLAN_STATUSES = ("open", "in_progress", "done", "cancelled")


class Course(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "courses"
    __table_args__ = (
        CheckConstraint(f"format IN {COURSE_FORMATS}", name="format"),
        CheckConstraint(f"status IN {COURSE_STATUSES}", name="status"),
        Index("ix_courses_catalogue", "tenant_id", "status", "title"),
    )

    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str | None] = mapped_column(String(60))
    format: Mapped[str] = mapped_column(String(10), default="online")
    duration_hours: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
    provider: Mapped[str | None] = mapped_column(String(120))
    url: Mapped[str | None] = mapped_column(String(500))
    # [{"skill": "python", "level": 3}]: levels an employee reaches by completing the course.
    skills: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    # Certificates expire this many months after completion (None: never).
    certificate_validity_months: Mapped[int | None] = mapped_column(SmallInteger)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class Enrolment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One employee taking one course once. A second attempt is a new row (history is kept);
    only one open attempt per course and employee may exist."""

    __tablename__ = "course_enrolments"
    __table_args__ = (
        CheckConstraint(f"status IN {ENROLMENT_STATUSES}", name="status"),
        CheckConstraint("source IN ('self', 'assigned')", name="source"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress"),
        Index(
            "uq_course_enrolments_open",
            "course_id",
            "employee_id",
            unique=True,
            postgresql_where=text("status IN ('enrolled', 'in_progress')"),
        ),
        Index("ix_course_enrolments_employee", "tenant_id", "employee_id", "status"),
        Index("ix_course_enrolments_due", "tenant_id", "status", "due_date"),
    )

    course_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(8))
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="enrolled", server_default="enrolled")
    progress: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    certificate_number: Mapped[str | None] = mapped_column(String(40), unique=True)
    certificate_expires_on: Mapped[date | None] = mapped_column(Date)
    # Optional uploaded certificate (scanned like every upload).
    certificate_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("stored_files.id", ondelete="SET NULL")
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class EngagementActionPlan(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """What a company commits to do about an engagement finding (Phase 14)."""

    __tablename__ = "engagement_action_plans"
    __table_args__ = (
        CheckConstraint(f"status IN {ACTION_PLAN_STATUSES}", name="status"),
        Index("ix_engagement_action_plans_survey_id", "survey_id"),
    )

    survey_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("surveys.id", ondelete="SET NULL"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    finding: Mapped[str] = mapped_column(Text)
    # [{"title": str, "owner_user_id": str | None, "due_date": "YYYY-MM-DD" | None, "done": bool}]
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(12), default="open", server_default="open")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
