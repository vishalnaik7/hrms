"""Recruitment (Phase 10, feature ``recruitment.candidate_management``).

Candidates are not employees: nothing here creates an employee or a login. Hiring hands over to
pre-boarding explicitly. Salary ranges and offer amounts need ``recruitment:salary``; private notes
need ``recruitment:notes``. Stage history and requisition history are append-only.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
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

REQUISITION_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "published",
    "paused",
    "closed",
    "archived",
)
STAGE_KINDS = ("active", "hired", "rejected", "withdrawn")
APPLICATION_STATUSES = ("active", "hired", "rejected", "withdrawn")
WORKPLACES = ("onsite", "hybrid", "remote")
PRIORITIES = ("low", "normal", "high", "urgent")


class RecruitmentSettings(Base):
    """Per-company rules: duplicate matching and candidate data retention (no default retention
    period ships; the company sets it on legal advice)."""

    __tablename__ = "recruitment_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    match_on_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    match_on_phone: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    retention_days: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RecruitmentStage(UUIDPrimaryKey, TenantScoped, Base):
    """A pipeline stage. Stages in use are never deleted (history refers to them); they are
    deactivated instead."""

    __tablename__ = "recruitment_stages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key"),
        CheckConstraint(f"kind IN {STAGE_KINDS}", name="kind"),
    )

    key: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(12), default="active")
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class JobRequisition(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "job_requisitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint(f"status IN {REQUISITION_STATUSES}", name="status"),
        CheckConstraint(f"workplace IN {WORKPLACES}", name="workplace"),
        CheckConstraint(f"priority IN {PRIORITIES}", name="priority"),
        CheckConstraint("vacancies >= 1", name="vacancies"),
        CheckConstraint("salary_max IS NULL OR salary_min IS NULL OR salary_max >= salary_min", name="salary"),
        Index("ix_job_requisitions_status", "tenant_id", "status"),
    )

    code: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    hiring_manager_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )
    employment_type: Mapped[str] = mapped_column(String(20), default="full_time")
    workplace: Mapped[str] = mapped_column(String(10), default="onsite")
    location: Mapped[str | None] = mapped_column(String(120))
    skills: Mapped[list[str]] = mapped_column(JSONB, default=list)
    min_experience_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    vacancies: Mapped[int] = mapped_column(SmallInteger, default=1)
    salary_min: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    # Show the salary range on the public careers page only when explicitly approved.
    salary_public: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    deadline: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RequisitionEvent(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "requisition_events"
    __table_args__ = (Index("ix_requisition_events_req", "requisition_id", "created_at"),)

    requisition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_requisitions.id", ondelete="CASCADE"))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Candidate(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "candidates"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'merged', 'anonymized')", name="status"),
        Index("ix_candidates_email", "tenant_id", "normalized_email", postgresql_where=text("status = 'active'")),
        Index("ix_candidates_phone", "tenant_id", "phone_digits", postgresql_where=text("status = 'active'")),
    )

    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100), default="")
    email: Mapped[str | None] = mapped_column(String(254))
    normalized_email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(32))
    phone_digits: Mapped[str | None] = mapped_column(String(20))
    location: Mapped[str | None] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(40), default="manual")
    skills: Mapped[list[str]] = mapped_column(JSONB, default=list)
    experience_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    education: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    work_history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    certifications: Mapped[list[str]] = mapped_column(JSONB, default=list)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_source: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(12), default="active")
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="SET NULL"))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class CandidateDocument(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "candidate_documents"
    __table_args__ = (
        CheckConstraint("kind IN ('resume', 'other')", name="kind"),
        CheckConstraint("parse_status IN ('not_parsed', 'pending', 'parsed', 'failed', 'unsupported')", name="parse"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10), default="resume")
    parse_status: Mapped[str] = mapped_column(String(12), default="not_parsed")
    parse_error: Mapped[str | None] = mapped_column(String(200))
    # Structured, untrusted extraction with source excerpts; never applied without recruiter review.
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CandidateNote(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "candidate_notes"

    candidate_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Application(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("requisition_id", "candidate_id"),
        CheckConstraint(f"status IN {APPLICATION_STATUSES}", name="status"),
        Index("ix_applications_pipeline", "tenant_id", "requisition_id", "stage_id"),
    )

    requisition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_requisitions.id", ondelete="CASCADE"))
    candidate_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    stage_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("recruitment_stages.id"))
    status: Mapped[str] = mapped_column(String(12), default="active")
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(40), default="manual")
    rejection_reason: Mapped[str | None] = mapped_column(String(300))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class ApplicationEvent(UUIDPrimaryKey, TenantScoped, Base):
    """Stage history (append-only)."""

    __tablename__ = "application_events"
    __table_args__ = (Index("ix_application_events_app", "application_id", "created_at"),)

    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id", ondelete="CASCADE"))
    from_stage_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("recruitment_stages.id"))
    to_stage_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("recruitment_stages.id"))
    status: Mapped[str] = mapped_column(String(12))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(String(300))
    comment: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


INTERVIEW_STATUSES = ("scheduled", "completed", "cancelled", "no_show")
RECOMMENDATIONS = ("strong_yes", "yes", "undecided", "no", "strong_no")
OFFER_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "sent",
    "accepted",
    "declined",
    "expired",
    "withdrawn",
    "superseded",
)


class Interview(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A scheduled interview round. ``calendar_status`` records what a calendar provider confirmed;
    without a provider it stays ``no_provider`` and nothing claims an invitation was delivered."""

    __tablename__ = "interviews"
    __table_args__ = (
        CheckConstraint(f"status IN {INTERVIEW_STATUSES}", name="status"),
        CheckConstraint("ends_at > starts_at", name="times"),
        Index("ix_interviews_application", "application_id", "starts_at"),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id", ondelete="CASCADE"))
    round: Mapped[int] = mapped_column(SmallInteger, default=1)
    title: Mapped[str] = mapped_column(String(150))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(64))
    location: Mapped[str | None] = mapped_column(String(200))
    meeting_link: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(12), default="scheduled")
    calendar_status: Mapped[str] = mapped_column(String(20), default="no_provider")
    competencies: Mapped[list[str]] = mapped_column(JSONB, default=list)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class InterviewPanelist(Base):
    __tablename__ = "interview_panelists"

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("interviews.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


class InterviewFeedback(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "interview_feedback"
    __table_args__ = (
        UniqueConstraint("interview_id", "interviewer_id"),
        CheckConstraint(f"recommendation IN {RECOMMENDATIONS}", name="recommendation"),
        CheckConstraint("status IN ('draft', 'submitted')", name="status"),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("interviews.id", ondelete="CASCADE"), index=True)
    interviewer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    ratings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    strengths: Mapped[str | None] = mapped_column(Text)
    concerns: Mapped[str | None] = mapped_column(Text)
    recommendation: Mapped[str] = mapped_column(String(12), default="undecided")
    status: Mapped[str] = mapped_column(String(10), default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class FeedbackRevision(UUIDPrimaryKey, TenantScoped, Base):
    """The previous content each time submitted feedback is changed (revision history)."""

    __tablename__ = "interview_feedback_revisions"

    feedback_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("interview_feedback.id", ondelete="CASCADE"), index=True
    )
    revision: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Offer(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An offer version. Revising creates a new version and supersedes the old one. Acceptance is
    recorded by a recruiter (no e-signature is claimed)."""

    __tablename__ = "offers"
    __table_args__ = (
        UniqueConstraint("application_id", "version"),
        CheckConstraint(f"status IN {OFFER_STATUSES}", name="status"),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    job_title: Mapped[str] = mapped_column(String(150))
    salary_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    start_date: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    terms: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_note: Mapped[str | None] = mapped_column(String(500))
    preboarding_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("preboarding_records.id", ondelete="SET NULL")
    )


class OfferEvent(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "offer_events"

    offer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("offers.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
