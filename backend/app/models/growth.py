"""Growth plan modules (Phase 8): workflow automation (with a transactional event outbox),
custom report definitions, headcount planning and pre-boarding.

Workflows never run code from configuration: definitions are validated against code-defined
catalogs of triggers, condition fields and actions. Executions are pinned to the published
version that started them. Planning scenarios never create employees; pre-boarding records are
not employees until an explicit joining transition.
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

# --- Event outbox -----------------------------------------------------------------------


class DomainEvent(Base):
    """Something that happened, written in the same transaction as the change itself (so a
    rolled-back change leaves no event). ``dedupe_key`` makes time-based events (task overdue,
    asset return due, document expiring) unique per occurrence."""

    __tablename__ = "domain_events"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'processed')", name="status"),
        Index("ix_domain_events_pending", "id", postgresql_where=text("status = 'pending'")),
        Index("ix_domain_events_tenant", "tenant_id", "event_type", "occurred_at"),
        Index(
            "uq_domain_events_dedupe",
            "tenant_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(60))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[str] = mapped_column(String(64))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    # Allowlisted attributes only (the condition fields of the trigger).
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    dedupe_key: Mapped[str | None] = mapped_column(String(160))
    # Set on events raised by a "start workflow" action: the target and the chain depth.
    target_workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Workflows --------------------------------------------------------------------------


class Workflow(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "workflows"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'active', 'paused', 'archived')", name="status"),
        UniqueConstraint("tenant_id", "name"),
        Index("ix_workflows_trigger", "tenant_id", "trigger", "status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(1000))
    trigger: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    # The editable definition (conditions and steps); published as an immutable version.
    draft: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    draft_changed: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_versions.id", ondelete="SET NULL", use_alter=True)
    )
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_validation: Mapped[list[Any] | None] = mapped_column(JSONB)
    # Phase 9: signs webhook steps (HMAC-SHA256); encrypted with SECRETS_ENCRYPTION_KEY, shown once.
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class WorkflowVersion(UUIDPrimaryKey, TenantScoped, Base):
    """An immutable published definition."""

    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "version"),)

    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("workflows.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(60))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


EXECUTION_STATUSES = (
    "queued",
    "running",
    "waiting_approval",
    "waiting_until",
    "succeeded",
    "stopped",
    "failed",
    # Phase 11: an administrator paused or cancelled the run.
    "paused",
    "cancelled",
)


class WorkflowExecution(UUIDPrimaryKey, TenantScoped, Base):
    """One run of one workflow for one event, pinned to the version active at dispatch (unique:
    a duplicate event delivery creates nothing new, even after a re-publish)."""

    __tablename__ = "workflow_executions"
    __table_args__ = (
        CheckConstraint(f"status IN {EXECUTION_STATUSES}", name="status"),
        UniqueConstraint("workflow_id", "event_id"),
        Index("ix_workflow_executions_workflow", "workflow_id", "created_at"),
        Index(
            "ix_workflow_executions_due",
            "status",
            "next_attempt_at",
            postgresql_where=text("status IN ('queued', 'waiting_until')"),
        ),
        Index("ix_workflow_executions_tenant_running", "tenant_id", postgresql_where=text("status = 'running'")),
        Index("ix_workflow_executions_employee", "tenant_id", "employee_id"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("workflows.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("workflow_versions.id", ondelete="CASCADE"))
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("domain_events.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    depth: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    current_step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_summary: Mapped[str | None] = mapped_column(String(500))
    # While paused: the status to return to on resume (Phase 11).
    paused_from: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkflowExecutionStep(Base):
    """What each step did (a safe summary, never message bodies or personal data)."""

    __tablename__ = "workflow_execution_steps"
    __table_args__ = (
        CheckConstraint("status IN ('succeeded', 'skipped', 'waiting', 'failed')", name="status"),
        UniqueConstraint("execution_id", "step_index"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    execution_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("workflow_executions.id", ondelete="CASCADE"))
    step_index: Mapped[int] = mapped_column(Integer)
    step_type: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str | None] = mapped_column(String(300))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApprovalDelegation(UUIDPrimaryKey, TenantScoped, Base):
    """While active (``starts_on``–``ends_on``, not revoked), ``delegate_user_id`` may decide the
    workflow approvals addressed to ``delegator_user_id`` (Phase 14). The decision records who
    decided and on whose behalf; the delegate can never decide about themselves."""

    __tablename__ = "approval_delegations"
    __table_args__ = (
        CheckConstraint("ends_on >= starts_on", name="period"),
        CheckConstraint("delegate_user_id <> delegator_user_id", name="distinct_users"),
        Index("ix_approval_delegations_active", "tenant_id", "delegate_user_id", "starts_on", "ends_on"),
    )

    delegator_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    delegate_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkflowApproval(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "workflow_approvals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired', 'escalated', 'cancelled')", name="status"
        ),
        CheckConstraint("approver_kind IN ('manager', 'role', 'user')", name="approver_kind"),
        UniqueConstraint("execution_id", "step_index", "approver_index"),
        Index("ix_workflow_approvals_pending", "tenant_id", "status", "due_at"),
        Index("ix_workflow_approvals_employee", "tenant_id", "employee_id"),
        Index("ix_workflow_approvals_escalated_from_id", "escalated_from_id"),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("workflow_executions.id", ondelete="CASCADE"))
    step_index: Mapped[int] = mapped_column(Integer)
    # Phase 11: several approvers decide one step in parallel (0..4); an escalation of approver
    # ``i`` is stored as ``10 + i`` and points at the approval it replaced.
    approver_index: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    escalated_from_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_approvals.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str | None] = mapped_column(String(1000))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    approver_kind: Mapped[str] = mapped_column(String(10))
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approver_role_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("roles.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str | None] = mapped_column(String(1000))
    # Phase 14: set when a delegate decided on behalf of the named approver.
    decided_on_behalf_of: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Custom reports ---------------------------------------------------------------------


class CustomReport(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A report built from the backend field catalog. ``definition`` holds only catalog
    identifiers (source, fields, filters, grouping, aggregations, sort); it is validated on
    every save and run."""

    __tablename__ = "custom_reports"
    __table_args__ = (
        CheckConstraint("visibility IN ('private', 'shared')", name="visibility"),
        Index("ix_custom_reports_owner", "tenant_id", "owner_user_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(40))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    chart: Mapped[str] = mapped_column(String(20), default="table", server_default="table")
    visibility: Mapped[str] = mapped_column(String(20), default="private", server_default="private")
    # Roles a shared report is visible to (company roles of the same tenant).
    shared_role_ids: Mapped[list[int]] = mapped_column(JSONB, default=list)


# --- Headcount planning -----------------------------------------------------------------

SCENARIO_STATUSES = ("draft", "submitted", "approved", "rejected", "archived")


class HeadcountScenario(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "headcount_scenarios"
    __table_args__ = (
        CheckConstraint(f"status IN {SCENARIO_STATUSES}", name="status"),
        CheckConstraint("period_end >= period_start", name="period"),
        Index("ix_headcount_scenarios_tenant", "tenant_id", "status", "period_start"),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(1000))
    assumptions: Mapped[str | None] = mapped_column(Text)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    department_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    location_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Active employees in scope when the scenario was approved (recorded, not recomputed).
    baseline_headcount: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))


class PlannedPosition(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A planned role in a scenario. Not a job opening and not an employee."""

    __tablename__ = "planned_positions"
    __table_args__ = (
        CheckConstraint("planned_count BETWEEN 1 AND 1000", name="count"),
        CheckConstraint("status IN ('planned', 'on_hold', 'cancelled')", name="status"),
        CheckConstraint("budget_amount IS NULL OR budget_amount >= 0", name="budget"),
        Index("ix_planned_positions_scenario", "scenario_id", "target_start_date"),
    )

    scenario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("headcount_scenarios.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="SET NULL"))
    employment_type: Mapped[str] = mapped_column(String(20), default="full_time")
    planned_count: Mapped[int] = mapped_column(Integer)
    target_start_date: Mapped[date] = mapped_column(Date)
    # Restricted to headcount:budget.
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20), default="planned", server_default="planned")
    notes: Mapped[str | None] = mapped_column(String(1000))
    manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))


class PositionFill(Base):
    """A real employee filling a planned position (how "filled" is counted)."""

    __tablename__ = "position_fills"
    __table_args__ = (UniqueConstraint("scenario_id", "employee_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    scenario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("headcount_scenarios.id", ondelete="CASCADE"))
    position_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("planned_positions.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    filled_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    filled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExpectedDeparture(Base):
    """A manually entered planning assumption (never inferred about any person)."""

    __tablename__ = "headcount_expected_departures"
    __table_args__ = (
        CheckConstraint("departures BETWEEN 0 AND 100000", name="count"),
        UniqueConstraint("scenario_id", "month", "department_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    scenario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("headcount_scenarios.id", ondelete="CASCADE"))
    month: Mapped[date] = mapped_column(Date)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    departures: Mapped[int] = mapped_column(Integer)


class HeadcountScenarioVersion(Base):
    """Snapshot of a scenario at submission and decision (history)."""

    __tablename__ = "headcount_scenario_versions"
    __table_args__ = (Index("ix_headcount_scenario_versions", "scenario_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    scenario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("headcount_scenarios.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    event: Mapped[str] = mapped_column(String(20))  # submitted, approved, rejected
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Pre-boarding -----------------------------------------------------------------------

PREBOARDING_STATUSES = ("draft", "invited", "in_progress", "ready", "joined", "withdrawn")


class PreboardingRecord(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Someone who accepted an offer and has not joined yet. Not an employee: no employee
    record, no membership, no HRMS access until the explicit joining transition."""

    __tablename__ = "preboarding_records"
    __table_args__ = (
        CheckConstraint(f"status IN {PREBOARDING_STATUSES}", name="status"),
        Index("ix_preboarding_records_tenant", "tenant_id", "status", "planned_joining_date"),
        Index(
            "uq_preboarding_records_open_email",
            "tenant_id",
            text("lower(personal_email)"),
            unique=True,
            postgresql_where=text("status NOT IN ('joined', 'withdrawn')"),
        ),
        UniqueConstraint("employee_id"),
    )

    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    personal_email: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(30))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="SET NULL"))
    employment_type: Mapped[str] = mapped_column(String(20), default="full_time")
    planned_joining_date: Mapped[date] = mapped_column(Date)
    hr_owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    position_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("planned_positions.id", ondelete="SET NULL"))
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("onboarding_template_versions.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    # Shown to the candidate in the portal.
    joining_instructions: Mapped[str | None] = mapped_column(Text)
    # HR only; never shown in the portal.
    internal_notes: Mapped[str | None] = mapped_column(Text)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class PreboardingTask(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "preboarding_tasks"
    __table_args__ = (
        CheckConstraint("owner IN ('candidate', 'hr')", name="owner"),
        CheckConstraint("kind IN ('task', 'document', 'information')", name="kind"),
        CheckConstraint("status IN ('pending', 'completed', 'exception', 'cancelled')", name="status"),
        Index("ix_preboarding_tasks_record", "record_id", "position"),
        Index("ix_preboarding_tasks_due", "tenant_id", "status", "due_date"),
        Index(
            "uq_preboarding_tasks_source",
            "record_id",
            "source_key",
            unique=True,
            postgresql_where=text("source_key IS NOT NULL"),
        ),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("preboarding_records.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(15), default="task")
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    document_category_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_categories.id", ondelete="SET NULL")
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    response_text: Mapped[str | None] = mapped_column(String(2000))
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    exception_note: Mapped[str | None] = mapped_column(String(1000))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    completed_by_candidate: Mapped[bool] = mapped_column(Boolean, default=False)
    # When the candidate was e-mailed a reminder for this task (at most once).
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_key: Mapped[str | None] = mapped_column(String(80))


class PreboardingInvitation(UUIDPrimaryKey, TenantScoped, Base):
    """A portal invitation. Only the SHA-256 of the token is stored; it expires, can be revoked,
    and is revoked automatically when a new one is sent or the person joins."""

    __tablename__ = "preboarding_invitations"
    __table_args__ = (
        Index(
            "uq_preboarding_invitations_active",
            "record_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("preboarding_records.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
