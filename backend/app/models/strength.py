"""Strength plan modules (Phase 7): onboarding templates, travel desk, asset tracking,
surveys (exit, pulse and engagement), saved reports and report runs, reminder rules.

History tables (template versions, asset events, report runs) are insert-only from the
application's point of view: a template change creates a new version, an asset movement adds
an event, and nothing that was recorded is rewritten.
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

# --- Onboarding templates ---------------------------------------------------------------

TASK_CATEGORIES = ("hr", "it", "finance", "facilities", "manager", "employee", "compliance", "other")
TASK_OWNERS = ("employee", "manager", "record_creator", "user")


class OnboardingTemplate(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A reusable checklist template for onboarding or offboarding. Its tasks live in immutable
    versions; ``current_version_id`` is the version used for new checklists. Criteria (all
    optional) select the template automatically for matching employees."""

    __tablename__ = "onboarding_templates"
    __table_args__ = (
        CheckConstraint("kind IN ('onboarding', 'offboarding', 'preboarding')", name="kind"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
        UniqueConstraint("tenant_id", "kind", "name"),
        Index("ix_onboarding_templates_tenant_kind", "tenant_id", "kind", "status"),
    )

    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="SET NULL"))
    employment_type: Mapped[str | None] = mapped_column(String(20))
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("onboarding_template_versions.id", ondelete="SET NULL", use_alter=True)
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class OnboardingTemplateVersion(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "onboarding_template_versions"
    __table_args__ = (UniqueConstraint("template_id", "version"),)

    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("onboarding_templates.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OnboardingTemplateTask(UUIDPrimaryKey, TenantScoped, Base):
    """One task of a template version. ``conditions`` limits it to employees whose attributes
    match (keys: employment_types, department_ids, location_ids, designation_ids; any value in
    a list matches, every given key must match)."""

    __tablename__ = "onboarding_template_tasks"
    __table_args__ = (
        CheckConstraint(f"category IN {TASK_CATEGORIES}", name="category"),
        CheckConstraint(f"owner_type IN {TASK_OWNERS}", name="owner_type"),
        CheckConstraint("owner_type <> 'user' OR owner_user_id IS NOT NULL", name="owner_user"),
        CheckConstraint("due_offset_days BETWEEN -365 AND 365", name="due_offset"),
        Index("ix_onboarding_template_tasks_version", "version_id", "position"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("onboarding_template_versions.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(20), default="hr")
    owner_type: Mapped[str] = mapped_column(String(20), default="record_creator")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    # Onboarding: days after the start date; offboarding: days before the exit date.
    due_offset_days: Mapped[int] = mapped_column(Integer, default=0)
    employee_visible: Mapped[bool] = mapped_column(Boolean, default=False)
    # Document collection: the employee is asked to upload a document of this category.
    document_category_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_categories.id", ondelete="SET NULL")
    )
    conditions: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


# --- Travel desk ------------------------------------------------------------------------

TRAVEL_STATUSES = ("draft", "submitted", "under_review", "approved", "rejected", "cancelled", "completed")


class TravelRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A request to travel for work. Approval records permission to travel and an estimated
    budget; nothing is booked by the application."""

    __tablename__ = "travel_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {TRAVEL_STATUSES}", name="status"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("estimated_amount >= 0", name="amount"),
        Index("ix_travel_requests_employee", "tenant_id", "employee_id", "start_date"),
        Index("ix_travel_requests_status", "tenant_id", "status", "start_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str | None] = mapped_column(String(120))
    destination: Mapped[str] = mapped_column(String(120))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    estimated_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class TravelAttachment(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "travel_attachments"
    __table_args__ = (Index("ix_travel_attachments_request", "request_id"),)

    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("travel_requests.id", ondelete="CASCADE"))
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="RESTRICT"))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Asset tracking ---------------------------------------------------------------------

ASSET_STATUSES = ("available", "assigned", "in_maintenance", "lost", "retired")
ASSET_CONDITIONS = ("new", "good", "fair", "poor", "damaged")


class AssetCategory(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "asset_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


class Asset(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(f"status IN {ASSET_STATUSES}", name="status"),
        CheckConstraint(f"condition IN {ASSET_CONDITIONS}", name="condition"),
        Index("uq_assets_tag", "tenant_id", text("lower(asset_tag)"), unique=True),
        Index(
            "uq_assets_serial",
            "tenant_id",
            text("lower(serial_number)"),
            unique=True,
            postgresql_where=text("serial_number IS NOT NULL"),
        ),
        Index("ix_assets_tenant_status", "tenant_id", "status", "category_id"),
    )

    asset_tag: Mapped[str] = mapped_column(String(40))
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("asset_categories.id", ondelete="RESTRICT"))
    make: Mapped[str | None] = mapped_column(String(80))
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="available", server_default="available")
    condition: Mapped[str] = mapped_column(String(20), default="good", server_default="good")
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    purchase_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class AssetAssignment(UUIDPrimaryKey, TenantScoped, Base):
    """One period an asset was with one employee. The partial unique index guarantees at most
    one open assignment per asset, even under concurrent requests. Rows are closed, never
    deleted."""

    __tablename__ = "asset_assignments"
    __table_args__ = (
        CheckConstraint(f"condition_at_assignment IN {ASSET_CONDITIONS}", name="condition_out"),
        CheckConstraint(
            f"condition_at_return IS NULL OR condition_at_return IN {ASSET_CONDITIONS}", name="condition_in"
        ),
        CheckConstraint(
            "end_reason IS NULL OR end_reason IN ('returned', 'transferred', 'lost', 'retired')", name="end_reason"
        ),
        CheckConstraint("(returned_at IS NULL) = (end_reason IS NULL)", name="closed"),
        Index("uq_asset_assignments_open", "asset_id", unique=True, postgresql_where=text("returned_at IS NULL")),
        Index("ix_asset_assignments_employee", "tenant_id", "employee_id", "assigned_at"),
        Index(
            "ix_asset_assignments_due",
            "tenant_id",
            "expected_return_date",
            postgresql_where=text("returned_at IS NULL AND expected_return_date IS NOT NULL"),
        ),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="RESTRICT"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    expected_return_date: Mapped[date | None] = mapped_column(Date)
    condition_at_assignment: Mapped[str] = mapped_column(String(20))
    assignment_notes: Mapped[str | None] = mapped_column(String(1000))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    condition_at_return: Mapped[str | None] = mapped_column(String(20))
    return_notes: Mapped[str | None] = mapped_column(String(1000))
    end_reason: Mapped[str | None] = mapped_column(String(20))


class AssetEvent(Base):
    """Insert-only history of everything that happened to an asset."""

    __tablename__ = "asset_events"
    __table_args__ = (
        Index("ix_asset_events_asset", "asset_id", "id"),
        Index("ix_asset_events_employee", "tenant_id", "employee_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="CASCADE"))
    # created, updated, assigned, returned, transferred, status_changed
    event: Mapped[str] = mapped_column(String(30))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("asset_assignments.id", ondelete="SET NULL")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Surveys (exit, pulse, engagement) --------------------------------------------------

SURVEY_KINDS = ("exit", "pulse", "engagement")
QUESTION_TYPES = ("rating", "scale_10", "single_choice", "multi_choice", "yes_no", "text")


class Survey(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A survey and its privacy model. ``anonymous`` surveys store answers without any link to
    the respondent (see SurveyResponse); identifiable surveys store who answered.

    Exit surveys are templates assigned to offboarding records (one invitation each); pulse and
    engagement surveys invite their audience when opened.
    """

    __tablename__ = "surveys"
    __table_args__ = (
        CheckConstraint(f"kind IN {SURVEY_KINDS}", name="kind"),
        CheckConstraint("status IN ('draft', 'open', 'closed', 'archived')", name="status"),
        CheckConstraint("min_group_size BETWEEN 3 AND 100", name="min_group"),
        CheckConstraint("closes_at IS NULL OR opens_at IS NULL OR closes_at > opens_at", name="window"),
        Index("ix_surveys_tenant_kind", "tenant_id", "kind", "status"),
    )

    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    anonymous: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    audience: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Exit surveys: days the leaver has to answer after being invited.
    response_days: Mapped[int | None] = mapped_column(Integer)
    # Aggregates over fewer responses than this are not shown.
    min_group_size: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # Answers are deleted this many days after the survey closes (exit: after submission).
    retention_days: Mapped[int | None] = mapped_column(Integer)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class SurveyQuestion(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "survey_questions"
    __table_args__ = (
        CheckConstraint(f"type IN {QUESTION_TYPES}", name="type"),
        UniqueConstraint("survey_id", "position"),
    )

    survey_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("surveys.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(500))
    type: Mapped[str] = mapped_column(String(20))
    options: Mapped[list[str] | None] = mapped_column(JSONB)
    required: Mapped[bool] = mapped_column(Boolean, default=True)


class SurveyInvitation(UUIDPrimaryKey, TenantScoped, Base):
    """Who is asked to answer, and whether they have. For anonymous surveys it records only
    that the person answered (on which day), never which response is theirs; it has no
    exact-time columns that could be matched against responses."""

    __tablename__ = "survey_invitations"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'completed', 'cancelled')", name="status"),
        Index("uq_survey_invitations_user", "survey_id", "user_id", unique=True),
        Index("ix_survey_invitations_user", "tenant_id", "user_id", "status"),
        Index("ix_survey_invitations_survey", "survey_id", "status"),
    )

    survey_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("surveys.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    offboarding_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("offboarding_records.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    invited_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date)
    completed_on: Mapped[date | None] = mapped_column(Date)


class SurveyResponse(UUIDPrimaryKey, TenantScoped, Base):
    """One submitted response. For anonymous surveys ``respondent_user_id`` and
    ``invitation_id`` are NULL (enforced by the service and a check constraint against the
    survey's flag copy) and only the day is stored, so a response cannot be matched to a
    person through the invitation table."""

    __tablename__ = "survey_responses"
    __table_args__ = (
        CheckConstraint(
            "(anonymous AND respondent_user_id IS NULL AND invitation_id IS NULL) OR "
            "(NOT anonymous AND respondent_user_id IS NOT NULL)",
            name="privacy",
        ),
        Index("uq_survey_responses_invitation", "invitation_id", unique=True, postgresql_where=text("NOT anonymous")),
        Index("ix_survey_responses_survey", "survey_id", "submitted_on"),
        Index("ix_survey_responses_respondent_employee_id", "respondent_employee_id"),
    )

    survey_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("surveys.id", ondelete="CASCADE"))
    anonymous: Mapped[bool] = mapped_column(Boolean)
    invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("survey_invitations.id", ondelete="SET NULL")
    )
    respondent_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    respondent_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL")
    )
    submitted_on: Mapped[date] = mapped_column(Date)


class SurveyAnswer(Base):
    __tablename__ = "survey_answers"
    __table_args__ = (
        UniqueConstraint("response_id", "question_id"),
        Index("ix_survey_answers_question", "question_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    response_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("survey_responses.id", ondelete="CASCADE"))
    question_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("survey_questions.id", ondelete="CASCADE"))
    number_value: Mapped[int | None] = mapped_column(Integer)
    text_value: Mapped[str | None] = mapped_column(Text)
    choice_values: Mapped[list[int] | None] = mapped_column(JSONB)


# --- Saved reports and report runs -------------------------------------------------------


class SavedReport(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A named configuration of an approved report definition (``report_key``) with validated
    filters. Runs always use the owner's permissions at run time."""

    __tablename__ = "saved_reports"
    __table_args__ = (
        CheckConstraint("schedule IN ('none', 'daily', 'weekly', 'monthly')", name="schedule"),
        UniqueConstraint("tenant_id", "owner_user_id", "name"),
        Index("ix_saved_reports_due", "next_run_at", postgresql_where=text("schedule <> 'none'")),
    )

    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    report_key: Mapped[str] = mapped_column(String(60))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    schedule: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportRun(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "report_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'expired')", name="status"),
        CheckConstraint("trigger IN ('manual', 'schedule')", name="trigger"),
        CheckConstraint("format IN ('csv', 'xlsx', 'pdf')", name="format"),
        Index("ix_report_runs_tenant", "tenant_id", "requested_by", "created_at"),
        Index("ix_report_runs_queue", "status", "created_at", postgresql_where=text("status = 'queued'")),
        Index(
            "uq_report_runs_schedule",
            "saved_report_id",
            "scheduled_for",
            unique=True,
            postgresql_where=text("scheduled_for IS NOT NULL"),
        ),
    )

    saved_report_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("saved_reports.id", ondelete="SET NULL"))
    report_key: Mapped[str] = mapped_column(String(60))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Phase 11: output format of the generated file.
    format: Mapped[str] = mapped_column(String(5), default="csv", server_default="csv")
    trigger: Mapped[str] = mapped_column(String(20), default="manual")
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    row_count: Mapped[int | None] = mapped_column(Integer)
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(String(300))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Reminder rules ---------------------------------------------------------------------

REMINDER_KINDS = (
    "onboarding_task_due",
    "pending_approvals",
    "document_expiry",
    "asset_return_due",
    "survey_due",
    "travel_upcoming",
)


class ReminderRule(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A company-configured reminder. The worker evaluates enabled rules once a day; every
    reminder carries a dedupe key, so re-running a day never sends twice."""

    __tablename__ = "reminder_rules"
    __table_args__ = (
        CheckConstraint(f"kind IN {REMINDER_KINDS}", name="kind"),
        CheckConstraint("days_before BETWEEN 0 AND 60", name="days_before"),
        CheckConstraint("repeat_every_days IS NULL OR repeat_every_days BETWEEN 1 AND 30", name="repeat"),
        CheckConstraint("max_reminders BETWEEN 1 AND 10", name="max_reminders"),
        UniqueConstraint("tenant_id", "kind"),
    )

    kind: Mapped[str] = mapped_column(String(30))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Remind this many days before the due date (0 = on the day).
    days_before: Mapped[int] = mapped_column(Integer, default=1)
    # After the due date (or for pending approvals, after submission), repeat every N days.
    repeat_every_days: Mapped[int | None] = mapped_column(Integer)
    max_reminders: Mapped[int] = mapped_column(Integer, default=3)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    last_run_on: Mapped[date | None] = mapped_column(Date)
