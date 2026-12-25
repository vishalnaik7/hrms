"""Performance management (Phase 14): goals and OKRs, review cycles with self and manager
assessments, 360-degree feedback, competency ratings, calibration, performance improvement plans,
employee skills and role skill requirements. Every table is tenant-scoped with row-level security.

Ratings use a fixed 1–5 scale. Nothing here changes pay, employment or access: a rating or a PIP
outcome is information for people to act on, never an automatic action.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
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

CYCLE_KINDS = ("quarterly", "annual", "custom")
CYCLE_STATUSES = ("draft", "active", "calibration", "closed")
GOAL_STATUSES = ("draft", "active", "completed", "cancelled")
REVIEW_STATUSES = ("self_review", "manager_review", "calibration", "completed")
FEEDBACK_RELATIONS = ("peer", "direct_report", "manager", "other")
FEEDBACK_STATUSES = ("requested", "submitted", "declined")
PIP_STATUSES = ("draft", "active", "extended", "succeeded", "not_met", "cancelled")


class PerformanceCycle(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "performance_cycles"
    __table_args__ = (
        CheckConstraint(f"kind IN {CYCLE_KINDS}", name="kind"),
        CheckConstraint(f"status IN {CYCLE_STATUSES}", name="status"),
        CheckConstraint("period_end >= period_start", name="period"),
    )

    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    self_review_due: Mapped[date | None] = mapped_column(Date)
    manager_review_due: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="draft", server_default="draft")
    # [{"key": "communication", "label": "Communication"}, …] rated 1–5 in every assessment.
    competencies: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Who is reviewed: everyone active at launch, optionally limited to departments.
    department_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class Goal(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A goal or an OKR objective (with key results) for one employee."""

    __tablename__ = "goals"
    __table_args__ = (
        CheckConstraint(f"status IN {GOAL_STATUSES}", name="status"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress"),
        CheckConstraint("weight BETWEEN 0 AND 100", name="weight"),
        Index("ix_goals_employee", "tenant_id", "employee_id", "status"),
        Index("ix_goals_parent_goal_id", "parent_goal_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("performance_cycles.id", ondelete="SET NULL"), index=True
    )
    parent_goal_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("goals.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    weight: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    progress: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    due_date: Mapped[date | None] = mapped_column(Date)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class KeyResult(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "goal_key_results"
    __table_args__ = (CheckConstraint("target_value <> start_value", name="target"),)

    goal_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    start_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    target_value: Mapped[float] = mapped_column(Numeric(14, 2))
    current_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    unit: Mapped[str | None] = mapped_column(String(20))
    position: Mapped[int] = mapped_column(SmallInteger, default=0)


class PerformanceReview(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One employee in one cycle: self assessment → manager assessment → calibration → completed."""

    __tablename__ = "performance_reviews"
    __table_args__ = (
        UniqueConstraint("cycle_id", "employee_id"),
        CheckConstraint(f"status IN {REVIEW_STATUSES}", name="status"),
        CheckConstraint("manager_rating IS NULL OR manager_rating BETWEEN 1 AND 5", name="manager_rating"),
        CheckConstraint("final_rating IS NULL OR final_rating BETWEEN 1 AND 5", name="final_rating"),
        Index("ix_performance_reviews_manager", "tenant_id", "manager_employee_id"),
        Index("ix_performance_reviews_employee", "tenant_id", "employee_id"),
    )

    cycle_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("performance_cycles.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    # The manager when the cycle started (kept even if the reporting line changes later).
    manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), default="self_review", server_default="self_review")
    # {"summary": str, "competencies": {key: 1-5}}
    self_assessment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    self_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manager_assessment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    manager_rating: Mapped[int | None] = mapped_column(SmallInteger)
    manager_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    final_rating: Mapped[int | None] = mapped_column(SmallInteger)
    calibration_note: Mapped[str | None] = mapped_column(String(1000))
    calibrated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    calibrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class ReviewFeedback(UUIDPrimaryKey, TenantScoped, Base):
    """360-degree feedback requested from a colleague for one review. The employee and their
    manager see feedback only aggregated and without names, and only when at least
    ``FEEDBACK_MIN_RESPONSES`` people answered; HR sees who gave it."""

    __tablename__ = "review_feedback"
    __table_args__ = (
        UniqueConstraint("review_id", "reviewer_user_id"),
        CheckConstraint(f"relationship IN {FEEDBACK_RELATIONS}", name="relationship"),
        CheckConstraint(f"status IN {FEEDBACK_STATUSES}", name="status"),
        Index("ix_review_feedback_reviewer", "tenant_id", "reviewer_user_id", "status"),
    )

    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("performance_reviews.id", ondelete="CASCADE"), index=True
    )
    reviewer_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    relationship: Mapped[str] = mapped_column(String(14))
    status: Mapped[str] = mapped_column(String(10), default="requested", server_default="requested")
    ratings: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    comments: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewEvent(Base):
    """Insert-only history of a review (who did what, when)."""

    __tablename__ = "performance_review_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("performance_reviews.id", ondelete="CASCADE"), index=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40))
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImprovementPlan(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A performance improvement plan. Its outcome is recorded by people; it never ends
    employment or changes pay by itself."""

    __tablename__ = "improvement_plans"
    __table_args__ = (
        CheckConstraint(f"status IN {PIP_STATUSES}", name="status"),
        CheckConstraint("end_date >= start_date", name="period"),
        Index("ix_improvement_plans_employee", "tenant_id", "employee_id"),
        Index("ix_improvement_plans_review_id", "review_id"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    review_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("performance_reviews.id", ondelete="SET NULL"))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reason: Mapped[str] = mapped_column(Text)
    # [{"title": str, "measure": str, "met": bool | None}]
    objectives: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    outcome_note: Mapped[str | None] = mapped_column(Text)
    employee_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class ImprovementPlanCheckin(Base):
    __tablename__ = "improvement_plan_checkins"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("improvement_plans.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmployeeSkill(UUIDPrimaryKey, TenantScoped, Base):
    """An employee's level (1–5) in a skill, from an assessment, a completed course or HR."""

    __tablename__ = "employee_skills"
    __table_args__ = (
        UniqueConstraint("employee_id", "skill"),
        CheckConstraint("level BETWEEN 1 AND 5", name="level"),
        CheckConstraint("source IN ('assessment', 'course', 'manual')", name="source"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(80))
    level: Mapped[int] = mapped_column(SmallInteger)
    source: Mapped[str] = mapped_column(String(12))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SkillRequirement(UUIDPrimaryKey, TenantScoped, Base):
    """The level a designation needs in a skill (for skills-gap analysis)."""

    __tablename__ = "skill_requirements"
    __table_args__ = (
        UniqueConstraint("designation_id", "skill"),
        CheckConstraint("required_level BETWEEN 1 AND 5", name="level"),
    )

    designation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="CASCADE"))
    skill: Mapped[str] = mapped_column(String(80))
    required_level: Mapped[int] = mapped_column(SmallInteger)
