"""Phase 19 batch 2: job board distribution, ATS connections, succession planning, the 9-box talent
grid and career paths.

Nothing here decides anything about a person on its own: successors are nominated and approved by
people, 9-box placement uses only a calibrated performance rating and a potential assessment made
by an authorised reviewer, and career paths are guidance that never changes a designation.
"""

import uuid
from datetime import date, datetime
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

# --- Job boards ---------------------------------------------------------------------------------

POSTING_STATUSES = ("live", "pending", "failed", "removed")


class JobBoardChannel(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A place the company's jobs are distributed to. ``xml_feed`` is a pull feed (an XML/JSON URL
    with a secret token that job aggregators fetch); vendor push APIs are listed by the adapter
    registry but refused until they are verified with real credentials."""

    __tablename__ = "job_board_channels"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        UniqueConstraint("feed_token_hash"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
    )

    provider: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    # Feed channels: the token is shown once; only its hash is kept.
    feed_token_hash: Mapped[str | None] = mapped_column(String(64))
    token_hint: Mapped[str | None] = mapped_column(String(8))
    # Push channels (when an adapter becomes live): encrypted credentials.
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    auto_post: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetch_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class JobPosting(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One requisition on one channel. A feed posting is ``live`` while the requisition is
    published; it is never shown once the requisition is paused, closed or past its deadline."""

    __tablename__ = "job_postings"
    __table_args__ = (
        UniqueConstraint("channel_id", "requisition_id"),
        CheckConstraint(f"status IN {POSTING_STATUSES}", name="status"),
        Index("ix_job_postings_requisition", "tenant_id", "requisition_id"),
        Index("ix_job_postings_due", "next_attempt_at", postgresql_where=text("status = 'pending'")),
    )

    channel_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_board_channels.id", ondelete="CASCADE"))
    requisition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_requisitions.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(10), default="live", server_default="live")
    external_id: Mapped[str | None] = mapped_column(String(120))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


# --- ATS connections ----------------------------------------------------------------------------

ATS_EVENT_STATUSES = ("received", "processed", "failed", "ignored")


class AtsConnection(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An external applicant-tracking system that sends candidates and applications in through a
    signed webhook. The signing secret is generated here, stored encrypted and shown once."""

    __tablename__ = "ats_connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
    )

    provider: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    secret_encrypted: Mapped[str] = mapped_column(Text)
    secret_hint: Mapped[str] = mapped_column(String(8))
    # Default source label recorded on imported applications ("ats:<name>" when empty).
    source_label: Mapped[str | None] = mapped_column(String(40))
    last_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class AtsJobMapping(UUIDPrimaryKey, TenantScoped, Base):
    """The external system's job id → our requisition."""

    __tablename__ = "ats_job_mappings"
    __table_args__ = (UniqueConstraint("connection_id", "external_job_id"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ats_connections.id", ondelete="CASCADE"))
    external_job_id: Mapped[str] = mapped_column(String(120))
    requisition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_requisitions.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AtsInboundEvent(Base):
    """Every accepted delivery, idempotent on the sender's event id. Payloads keep only the fields
    the import uses; processing retries with backoff and never imports the same event twice."""

    __tablename__ = "ats_inbound_events"
    __table_args__ = (
        UniqueConstraint("connection_id", "external_event_id"),
        CheckConstraint(f"status IN {ATS_EVENT_STATUSES}", name="status"),
        Index("ix_ats_inbound_events_due", "next_attempt_at", postgresql_where=text("status = 'failed'")),
        Index("ix_ats_inbound_events_connection", "connection_id", "received_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ats_connections.id", ondelete="CASCADE"))
    external_event_id: Mapped[str] = mapped_column(String(120))
    event_type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="received", server_default="received")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="SET NULL"))
    application_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("applications.id", ondelete="SET NULL"))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Succession planning ------------------------------------------------------------------------

LEVELS = ("low", "medium", "high")
READINESS = ("ready_now", "one_to_two_years", "three_plus_years")


class CriticalRole(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A position the company must be able to fill (by designation, optionally in a department),
    with its current holder and how critical and exposed it is."""

    __tablename__ = "critical_roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "title"),
        CheckConstraint(f"criticality IN {LEVELS}", name="criticality"),
        CheckConstraint(f"vacancy_risk IN {LEVELS}", name="vacancy_risk"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
    )

    title: Mapped[str] = mapped_column(String(150))
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="SET NULL"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    incumbent_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL")
    )
    criticality: Mapped[str] = mapped_column(String(8))
    vacancy_risk: Mapped[str] = mapped_column(String(8))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class SuccessionNomination(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A possible successor for a critical role. Nominated by one person, approved by another;
    approval records the plan only — it never changes anyone's job."""

    __tablename__ = "succession_nominations"
    __table_args__ = (
        CheckConstraint(f"readiness IN {READINESS}", name="readiness"),
        CheckConstraint("status IN ('nominated', 'approved', 'rejected', 'withdrawn')", name="status"),
        Index(
            "uq_succession_nominations_open",
            "role_id",
            "employee_id",
            unique=True,
            postgresql_where=text("status IN ('nominated', 'approved')"),
        ),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("critical_roles.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    readiness: Mapped[str] = mapped_column(String(20))
    development_plan: Mapped[str | None] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="nominated", server_default="nominated")
    nominated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))


# --- 9-box talent grid --------------------------------------------------------------------------


class PotentialAssessment(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A reviewer's judgement of an employee's potential (1 low, 2 medium, 3 high) for one
    performance cycle, with the reason. Only submitted assessments place people on the grid;
    a calibrated value replaces the reviewer's."""

    __tablename__ = "potential_assessments"
    __table_args__ = (
        UniqueConstraint("cycle_id", "employee_id"),
        CheckConstraint("potential BETWEEN 1 AND 3", name="potential"),
        CheckConstraint("calibrated_potential IS NULL OR calibrated_potential BETWEEN 1 AND 3", name="calibrated"),
        CheckConstraint("status IN ('draft', 'submitted', 'calibrated')", name="status"),
    )

    cycle_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("performance_cycles.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    potential: Mapped[int] = mapped_column(SmallInteger)
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    assessed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calibrated_potential: Mapped[int | None] = mapped_column(SmallInteger)
    calibration_note: Mapped[str | None] = mapped_column(String(1000))
    calibrated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    calibrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


# --- Career paths -------------------------------------------------------------------------------


class CareerPath(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "career_paths"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class CareerPathStep(UUIDPrimaryKey, TenantScoped, Base):
    """A move from one designation to the next, with what the company expects first. Skill needs
    come from the target designation's skill requirements."""

    __tablename__ = "career_path_steps"
    __table_args__ = (
        UniqueConstraint("path_id", "from_designation_id", "to_designation_id"),
        CheckConstraint("from_designation_id <> to_designation_id", name="distinct"),
        CheckConstraint("min_months_in_role BETWEEN 0 AND 240", name="months"),
        CheckConstraint("min_rating IS NULL OR min_rating BETWEEN 1 AND 5", name="rating"),
    )

    path_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("career_paths.id", ondelete="CASCADE"), index=True)
    from_designation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="CASCADE"))
    to_designation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="CASCADE"))
    min_months_in_role: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    min_rating: Mapped[int | None] = mapped_column(SmallInteger)
    expectations: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")


class CareerInterest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An employee's stated interest in a next step, seen by their manager and HR."""

    __tablename__ = "career_interests"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'discussed', 'withdrawn')", name="status"),
        Index(
            "uq_career_interests_open",
            "employee_id",
            "step_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    step_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("career_path_steps.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(10), default="open", server_default="open")
    response: Mapped[str | None] = mapped_column(String(1000))
    responded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    target_date: Mapped[date | None] = mapped_column(Date)
