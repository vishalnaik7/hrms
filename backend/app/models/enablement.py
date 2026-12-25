"""Phase 19, batch 3: learning paths, learning assessments, course content, the employee helpdesk
and HR letters. Every table is company data with row-level security (migration 0043)."""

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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

# --- Learning paths --------------------------------------------------------------------------------


class LearningPath(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An ordered set of courses. With ``sequential`` a step can only be started once the required
    steps before it are completed."""

    __tablename__ = "learning_paths"
    __table_args__ = (
        UniqueConstraint("tenant_id", "title"),
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="status"),
    )

    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    sequential: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class LearningPathStep(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "learning_path_steps"
    __table_args__ = (UniqueConstraint("path_id", "course_id"),)

    path_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("learning_paths.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("courses.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    required: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class LearningPathAssignment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "learning_path_assignments"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'completed', 'cancelled')", name="status"),
        CheckConstraint("source IN ('self', 'assigned')", name="source"),
        Index(
            "uq_learning_path_assignments_active",
            "path_id",
            "employee_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_learning_path_assignments_employee", "tenant_id", "employee_id", "status"),
    )

    path_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("learning_paths.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(8))
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Assessments -----------------------------------------------------------------------------------


class LearningAssessment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """The test of one course. Answers are graded on the server; correct answers never leave it."""

    __tablename__ = "learning_assessments"
    __table_args__ = (
        UniqueConstraint("course_id"),
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="status"),
        CheckConstraint("pass_mark BETWEEN 1 AND 100", name="pass_mark"),
        CheckConstraint("max_attempts BETWEEN 1 AND 10", name="max_attempts"),
        CheckConstraint("time_limit_minutes IS NULL OR time_limit_minutes BETWEEN 1 AND 240", name="time_limit"),
    )

    course_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("courses.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str | None] = mapped_column(Text)
    pass_mark: Mapped[int] = mapped_column(SmallInteger, default=70)
    max_attempts: Mapped[int] = mapped_column(SmallInteger, default=3)
    time_limit_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    # Passing it is what completes the course (self-reported completion is refused).
    required_for_completion: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class AssessmentQuestion(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "assessment_questions"
    __table_args__ = (
        CheckConstraint("kind IN ('single', 'multiple', 'true_false')", name="kind"),
        CheckConstraint("points BETWEEN 1 AND 10", name="points"),
    )

    assessment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("learning_assessments.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    kind: Mapped[str] = mapped_column(String(10))
    prompt: Mapped[str] = mapped_column(Text)
    # [{"id": "a", "text": "..."}]
    options: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Option ids that are correct (never sent to learners).
    correct: Mapped[list[str]] = mapped_column(JSONB)
    points: Mapped[int] = mapped_column(SmallInteger, default=1)
    explanation: Mapped[str | None] = mapped_column(Text)


class AssessmentAttempt(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "assessment_attempts"
    __table_args__ = (
        UniqueConstraint("enrolment_id", "attempt_no"),
        CheckConstraint("status IN ('in_progress', 'submitted', 'expired')", name="status"),
        Index(
            "uq_assessment_attempts_open",
            "enrolment_id",
            unique=True,
            postgresql_where=text("status = 'in_progress'"),
        ),
        Index("ix_assessment_attempts_assessment", "tenant_id", "assessment_id"),
    )

    assessment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("learning_assessments.id", ondelete="CASCADE"))
    enrolment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("course_enrolments.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    attempt_no: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(12), default="in_progress", server_default="in_progress")
    # The questions this attempt was given (graded against them).
    question_ids: Mapped[list[str]] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {question_id: [option ids]}
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    score_points: Mapped[int | None] = mapped_column(Integer)
    max_points: Mapped[int | None] = mapped_column(Integer)
    score_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    passed: Mapped[bool | None] = mapped_column(Boolean)


# --- Course content --------------------------------------------------------------------------------


class CourseModule(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One piece of course content: an uploaded document (stored and scanned like every upload), an
    external link or video link (hosted elsewhere, shown as such), or text."""

    __tablename__ = "course_modules"
    __table_args__ = (
        CheckConstraint("kind IN ('document', 'link', 'video_link', 'text')", name="kind"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
        CheckConstraint("duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440", name="duration"),
        Index("ix_course_modules_course", "course_id", "position"),
    )

    course_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("courses.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(10))
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    url: Mapped[str | None] = mapped_column(String(500))
    body: Mapped[str | None] = mapped_column(Text)
    duration_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    required: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class ModuleProgress(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "course_module_progress"
    __table_args__ = (UniqueConstraint("enrolment_id", "module_id"),)

    enrolment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("course_enrolments.id", ondelete="CASCADE"), index=True
    )
    module_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("course_modules.id", ondelete="CASCADE"))
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Helpdesk --------------------------------------------------------------------------------------

TICKET_STATUSES = ("open", "in_progress", "waiting", "resolved", "closed")
TICKET_PRIORITIES = ("low", "normal", "high", "urgent")


class HelpdeskCategory(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "helpdesk_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("first_response_hours BETWEEN 1 AND 720", name="first_response"),
        CheckConstraint("resolution_hours BETWEEN 1 AND 2160", name="resolution"),
    )

    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(500))
    # Tickets in a confidential category are seen only by helpdesk:confidential agents.
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    first_response_hours: Mapped[int] = mapped_column(SmallInteger, default=8)
    resolution_hours: Mapped[int] = mapped_column(SmallInteger, default=72)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class HelpdeskTicket(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "helpdesk_tickets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {TICKET_STATUSES}", name="status"),
        CheckConstraint(f"priority IN {TICKET_PRIORITIES}", name="priority"),
        CheckConstraint("satisfaction IS NULL OR satisfaction BETWEEN 1 AND 5", name="satisfaction"),
        Index("ix_helpdesk_tickets_queue", "tenant_id", "status", "resolution_due_at"),
        Index("ix_helpdesk_tickets_requester", "tenant_id", "requester_user_id"),
    )

    number: Mapped[str] = mapped_column(String(20))
    requester_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    requester_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL")
    )
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("helpdesk_categories.id", ondelete="RESTRICT"))
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(8), default="normal", server_default="normal")
    status: Mapped[str] = mapped_column(String(12), default="open", server_default="open")
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    first_response_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolution_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breach_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    satisfaction: Mapped[int | None] = mapped_column(SmallInteger)
    satisfaction_comment: Mapped[str | None] = mapped_column(String(1000))


class HelpdeskMessage(TenantScoped, Base):
    __tablename__ = "helpdesk_messages"
    __table_args__ = (Index("ix_helpdesk_messages_ticket", "ticket_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"))
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    # Internal notes are for agents only; the requester never sees them.
    internal: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # "message" or a system event such as "status:resolved".
    kind: Mapped[str] = mapped_column(String(30), default="message", server_default="message")
    body: Mapped[str] = mapped_column(Text)
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- HR letters ------------------------------------------------------------------------------------

LETTER_KINDS = (
    "employment_verification",
    "experience",
    "address_proof",
    "salary_certificate",
    "relieving",
    "noc",
    "custom",
)
LETTER_STATUSES = ("requested", "pending_approval", "approved", "rejected", "issued", "cancelled")


class LetterTemplate(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "letter_templates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(f"kind IN {LETTER_KINDS}", name="kind"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    # Sensitive letters (salary, relieving or any salary placeholder) need an approver before issue.
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    employee_requestable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class HrLetter(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "hr_letters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {LETTER_STATUSES}", name="status"),
        Index("ix_hr_letters_employee", "tenant_id", "employee_id", "status"),
        Index("ix_hr_letters_queue", "tenant_id", "status", "created_at"),
    )

    number: Mapped[str] = mapped_column(String(24))
    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("letter_templates.id", ondelete="RESTRICT"))
    template_version: Mapped[int] = mapped_column(Integer)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    prepared_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    purpose: Mapped[str | None] = mapped_column(String(300))
    addressee: Mapped[str | None] = mapped_column(String(200))
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(18))
    # The text as approved and issued (a snapshot: later template edits never change it).
    subject: Mapped[str | None] = mapped_column(String(200))
    rendered_body: Mapped[str | None] = mapped_column(Text)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    sha256: Mapped[str | None] = mapped_column(String(64))
