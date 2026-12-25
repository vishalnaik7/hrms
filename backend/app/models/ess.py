"""Employee self-service and experience: profile correction requests, notification
preferences, announcement read receipts, polls and recognition.

Anonymous polls store only per-option vote counts and a participation row (who voted, not
what): no table links a person to an answer, so administrators cannot see individual choices.
Named polls additionally store each response.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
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

CORRECTION_FIELDS = (
    "first_name",
    "middle_name",
    "last_name",
    "date_of_birth",
    "gender",
    "work_phone",
    "date_of_joining",
    "employment_type",
    "department_id",
    "designation_id",
    "location_id",
    "manager_id",
)


class ProfileCorrectionRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A request to change an official, HR-controlled field of one's employee record."""

    __tablename__ = "profile_correction_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="status"),
        CheckConstraint(f"field IN {CORRECTION_FIELDS}", name="field"),
        Index(
            "uq_profile_correction_requests_pending",
            "employee_id",
            "field",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_profile_correction_requests_status", "tenant_id", "status", "created_at"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    field: Mapped[str] = mapped_column(String(40))
    current_value: Mapped[str | None] = mapped_column(String(300))
    requested_value: Mapped[str | None] = mapped_column(String(300))
    reason: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))


NOTIFICATION_CATEGORIES = ("attendance", "leave", "payroll", "expenses", "documents", "onboarding", "announcements")


class NotificationPreference(Base):
    """Per user, company and category. No row = defaults (in-app on, e-mail off)."""

    __tablename__ = "notification_preferences"
    __table_args__ = (CheckConstraint(f"category IN {NOTIFICATION_CATEGORIES}", name="category"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    category: Mapped[str] = mapped_column(String(20), primary_key=True)
    in_app: Mapped[bool] = mapped_column(Boolean, default=True)
    email: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


DIGEST_FREQUENCIES = ("off", "daily", "weekly")


class NotificationDigestSetting(Base):
    """How often a person gets an e-mail summary of their unread notifications (Phase 9).
    No row = off."""

    __tablename__ = "notification_digest_settings"
    __table_args__ = (CheckConstraint(f"frequency IN {DIGEST_FREQUENCIES}", name="frequency"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    frequency: Mapped[str] = mapped_column(String(10), default="off")
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class NotificationDigestRun(Base):
    """One digest per person and period (e.g. "2026-10-29" or "2026-W44"): the unique key makes
    a second worker or a retry send nothing twice. ``status`` is what the mail adapter reported
    ("accepted" = handed to the mail server, not proof of delivery)."""

    __tablename__ = "notification_digest_runs"
    __table_args__ = (
        CheckConstraint("status IN ('accepted', 'failed', 'empty')", name="status"),
        UniqueConstraint("tenant_id", "user_id", "period_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    period_key: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(10))
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PushSubscription(Base):
    """A browser's Web Push subscription for one person in one company (Phase 9). The endpoint is
    checked against the known push services before it is stored; keys are the browser's public
    encryption keys (not secrets of ours). Unique per company, so the same browser can follow
    several companies without one company's row being visible to another."""

    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id", "endpoint"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000))
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnnouncementRead(Base):
    __tablename__ = "announcement_reads"

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("announcements.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Polls ------------------------------------------------------------------------------


class Poll(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "polls"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'published', 'closed', 'archived')", name="status"),
        CheckConstraint(
            "results_visibility IN ('always', 'after_vote', 'after_close', 'managers_only')", name="results"
        ),
        CheckConstraint("ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at", name="dates"),
        Index("ix_polls_tenant_status", "tenant_id", "status", "created_at"),
    )

    question: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    # Anonymous: only counts are stored (see module docstring). Cannot change after publishing.
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    results_visibility: Mapped[str] = mapped_column(String(20), default="after_vote")
    # {"all": true} or {"all": false, "department_ids": [...], "location_ids": [...]}
    audience: Mapped[dict[str, Any]] = mapped_column(JSONB, default=lambda: {"all": True})
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class PollOption(UUIDPrimaryKey, Base):
    __tablename__ = "poll_options"
    __table_args__ = (UniqueConstraint("poll_id", "position"), CheckConstraint("vote_count >= 0", name="votes"))

    poll_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("polls.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)
    vote_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class PollParticipation(Base):
    """That a user voted (prevents duplicates) — never what they chose."""

    __tablename__ = "poll_participations"

    poll_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("polls.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


class PollResponse(Base):
    """Named polls only: who chose what."""

    __tablename__ = "poll_responses"

    poll_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("polls.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    option_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("poll_options.id", ondelete="CASCADE"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Recognition ------------------------------------------------------------------------


class RecognitionCategory(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "recognition_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="active")


class RecognitionPost(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "recognition_posts"
    __table_args__ = (
        CheckConstraint("status IN ('published', 'hidden', 'removed')", name="status"),
        CheckConstraint("author_employee_id IS NULL OR author_employee_id <> recipient_employee_id", name="not_self"),
        Index("ix_recognition_posts_feed", "tenant_id", "status", "created_at"),
        Index("ix_recognition_posts_recipient", "tenant_id", "recipient_employee_id", "created_at"),
    )

    author_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    author_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    recipient_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("recognition_categories.id", ondelete="SET NULL")
    )
    # Erased (replaced by an empty string) when a moderator removes the post.
    message: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="published")
    open_reports: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class RecognitionReport(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "recognition_reports"
    __table_args__ = (
        UniqueConstraint("post_id", "reporter_user_id"),
        CheckConstraint("status IN ('open', 'resolved')", name="status"),
    )

    post_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("recognition_posts.id", ondelete="CASCADE"))
    reporter_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RecognitionModeration(Base):
    """Insert-only record of moderation decisions."""

    __tablename__ = "recognition_moderation_actions"
    __table_args__ = (
        CheckConstraint("action IN ('hide', 'restore', 'remove', 'dismiss_reports')", name="action"),
        Index("ix_recognition_moderation_post", "tenant_id", "post_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    post_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("recognition_posts.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(500))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
