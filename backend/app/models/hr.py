"""Phase 4 HR records: employee documents, onboarding and offboarding checklists,
in-app notifications and company announcements.

Nothing here is hard-deleted by the application: documents and announcements are archived,
checklists are completed or cancelled, so history stays auditable.
"""

import uuid
from datetime import date, datetime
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

# --- Documents --------------------------------------------------------------------------


class DocumentCategory(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Company-defined document type. A category is metadata only; it does not make a
    document legally sufficient. ``is_sensitive`` documents (e.g. identity papers) need
    ``documents:read:sensitive``; ``is_required`` drives the document-completion report."""

    __tablename__ = "document_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(40))
    description: Mapped[str | None] = mapped_column(String(300))
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


class DocumentReview(StrEnum):
    SUBMITTED = "submitted"
    VERIFIED = "verified"
    REJECTED = "rejected"


class ScanStatus(StrEnum):
    # No scanner is configured: shown as "not scanned", never as safe.
    NOT_SCANNED = "not_scanned"
    CLEAN = "clean"
    INFECTED = "infected"


class EmployeeDocument(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "employee_documents"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')", name="status"),
        CheckConstraint("review_status IN ('submitted', 'verified', 'rejected')", name="review_status"),
        CheckConstraint("scan_status IN ('not_scanned', 'clean', 'infected')", name="scan_status"),
        Index("ix_employee_documents_employee", "tenant_id", "employee_id", "status"),
        Index("ix_employee_documents_category", "tenant_id", "category_id", "status"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("document_categories.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(200))
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    review_status: Mapped[str] = mapped_column(String(20), default=DocumentReview.SUBMITTED, server_default="submitted")
    scan_status: Mapped[str] = mapped_column(String(20), default=ScanStatus.NOT_SCANNED, server_default="not_scanned")
    notes: Mapped[str | None] = mapped_column(String(1000))
    expires_on: Mapped[date | None] = mapped_column(Date)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Onboarding / offboarding checklists ------------------------------------------------


class ChecklistStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


_RECORD_STATUS = "status IN ('not_started', 'in_progress', 'completed', 'cancelled')"
_TASK_STATUS = "status IN ('pending', 'completed', 'cancelled')"
_OPEN = text("status IN ('not_started', 'in_progress')")


class _Record(UUIDPrimaryKey, TenantScoped, Timestamps):
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default=ChecklistStatus.NOT_STARTED, server_default="not_started")
    notes: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    # The template version the tasks were generated from (Phase 7); kept when the template changes.
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("onboarding_template_versions.id", ondelete="SET NULL")
    )


class _Task(UUIDPrimaryKey, TenantScoped, Timestamps):
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default=TaskStatus.PENDING, server_default="pending")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    # Shown to the employee the checklist is about (tasks assigned to them are always shown).
    employee_visible: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Phase 7: task category, the document category to collect, and where the task came from
    # ("tpl:<template task id>", "asset:<assignment id>"), unique per checklist so that
    # generating the same tasks twice creates nothing new.
    category: Mapped[str | None] = mapped_column(String(20))
    document_category_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_categories.id", ondelete="SET NULL")
    )
    source_key: Mapped[str | None] = mapped_column(String(80))


class OnboardingRecord(_Record, Base):
    __tablename__ = "onboarding_records"
    __table_args__ = (
        CheckConstraint(_RECORD_STATUS, name="status"),
        # One open onboarding per employee; completed and cancelled ones are kept.
        Index("uq_onboarding_records_open", "employee_id", unique=True, postgresql_where=_OPEN),
        Index("ix_onboarding_records_tenant_status", "tenant_id", "status", "created_at"),
    )

    start_date: Mapped[date] = mapped_column(Date)
    target_date: Mapped[date | None] = mapped_column(Date)


class OnboardingTask(_Task, Base):
    __tablename__ = "onboarding_tasks"
    __table_args__ = (
        CheckConstraint(_TASK_STATUS, name="status"),
        Index("ix_onboarding_tasks_record", "record_id", "position"),
        Index("ix_onboarding_tasks_assignee", "tenant_id", "assignee_user_id", "status", "due_date"),
        Index("ix_onboarding_tasks_due", "tenant_id", "status", "due_date"),
        Index(
            "uq_onboarding_tasks_source",
            "record_id",
            "source_key",
            unique=True,
            postgresql_where=text("source_key IS NOT NULL"),
        ),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("onboarding_records.id", ondelete="CASCADE"))


class OffboardingRecord(_Record, Base):
    __tablename__ = "offboarding_records"
    __table_args__ = (
        CheckConstraint(_RECORD_STATUS, name="status"),
        CheckConstraint(
            "reason_category IS NULL OR reason_category IN "
            "('resignation', 'termination', 'retirement', 'contract_end', 'mutual', 'death', 'other')",
            name="reason_category",
        ),
        CheckConstraint("notice_waived_days >= 0", name="notice_waived"),
        CheckConstraint("notice_required_days IS NULL OR notice_required_days >= 0", name="notice_required"),
        CheckConstraint("notice_waived_days = 0 OR notice_waiver_reason IS NOT NULL", name="waiver_reason"),
        Index("uq_offboarding_records_open", "employee_id", unique=True, postgresql_where=_OPEN),
        Index("ix_offboarding_records_tenant_status", "tenant_id", "status", "exit_date"),
    )

    exit_date: Mapped[date] = mapped_column(Date)
    # Private: visible only to users who manage offboarding.
    reason_category: Mapped[str | None] = mapped_column(String(30))
    reason_notes: Mapped[str | None] = mapped_column(Text)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    account_deactivated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Phase 3 exit details. ``exit_date`` remains the (approved) last working day used by payroll.
    resignation_date: Mapped[date | None] = mapped_column(Date)
    notice_date: Mapped[date | None] = mapped_column(Date)
    requested_last_day: Mapped[date | None] = mapped_column(Date)
    # Null = from the approved settlement policy for the employee's employment type.
    notice_required_days: Mapped[int | None] = mapped_column(Integer)
    notice_waived_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notice_waiver_reason: Mapped[str | None] = mapped_column(String(500))
    notice_waiver_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    # Exit caused by disablement (some gratuity rules waive the minimum service for it).
    disablement: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    exit_comments: Mapped[str | None] = mapped_column(Text)


class OffboardingTask(_Task, Base):
    __tablename__ = "offboarding_tasks"
    __table_args__ = (
        CheckConstraint(_TASK_STATUS, name="status"),
        Index("ix_offboarding_tasks_record", "record_id", "position"),
        Index("ix_offboarding_tasks_assignee", "tenant_id", "assignee_user_id", "status", "due_date"),
        Index("ix_offboarding_tasks_due", "tenant_id", "status", "due_date"),
        Index(
            "uq_offboarding_tasks_source",
            "record_id",
            "source_key",
            unique=True,
            postgresql_where=text("source_key IS NOT NULL"),
        ),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("offboarding_records.id", ondelete="CASCADE"))


# --- Notifications and announcements ----------------------------------------------------


class Notification(Base):
    """One in-app notification for one user in one company. Titles and bodies never carry
    sensitive HR detail (no salary, exit reasons or document contents)."""

    __tablename__ = "notifications"
    __table_args__ = (
        # Reminders and other repeatable events are created at most once per key.
        UniqueConstraint("recipient_user_id", "dedupe_key"),
        Index("ix_notifications_inbox", "tenant_id", "recipient_user_id", "created_at"),
        Index(
            "ix_notifications_unread",
            "tenant_id",
            "recipient_user_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        # The worker's e-mail queue.
        Index("ix_notifications_email_pending", "id", postgresql_where=text("email_status = 'pending'")),
        Index("ix_notifications_push_pending", "id", postgresql_where=text("push_status = 'pending'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(String(500))
    resource_type: Mapped[str | None] = mapped_column(String(60))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    # In-app path to open; the target page enforces its own permissions.
    link: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str | None] = mapped_column(String(120))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # False when the recipient muted the category in the inbox but asked for e-mail.
    in_app: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # E-mail copy: NULL (not requested), pending, sent or failed — as reported by the sender.
    email_status: Mapped[str | None] = mapped_column(String(10))
    email_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Retries of transient e-mail failures (bounded, with backoff) - Phase 7.
    email_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    email_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Web Push copy (Phase 9): NULL (no device subscribed), pending, accepted (a push service took
    # it — not proof it was shown) or failed.
    push_status: Mapped[str | None] = mapped_column(String(10))
    push_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Announcement(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "announcements"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="status"),
        Index("ix_announcements_tenant_status", "tenant_id", "status", "published_at"),
    )

    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    # {"all": true} or {"department_ids": [...], "location_ids": [...]} within the company.
    audience: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=lambda: {"all": True}, server_default='{"all": true}'
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
