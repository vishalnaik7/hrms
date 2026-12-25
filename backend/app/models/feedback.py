"""Continuous feedback and employee–manager 1:1 meetings (Phase 18).

Feedback is a record of a conversation, never an input to a decision: nothing in the product
reads it to change pay, promotion or employment. ``shared`` feedback is visible to the recipient
and their reporting line; ``manager_only`` feedback is not shown to the recipient. HR sees all
feedback with ``performance:read:all``.

A 1:1 meeting belongs to a manager and an employee in that manager's reporting line. Agenda,
shared notes and action items are visible to both; a private note only to its author. HR sees
when meetings happen, never their notes.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

FEEDBACK_RELATIONSHIPS = ("manager", "peer", "direct_report", "other")
FEEDBACK_KINDS = ("praise", "constructive", "general")
FEEDBACK_VISIBILITY = ("shared", "manager_only")
REQUEST_STATUSES = ("open", "completed", "declined", "cancelled")
MEETING_STATUSES = ("scheduled", "completed", "cancelled")
RECURRENCES = ("none", "weekly", "biweekly", "monthly")


class FeedbackRequest(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "feedback_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {REQUEST_STATUSES}", name="status"),
        CheckConstraint("requester_user_id <> responder_user_id", name="not_self"),
        Index("ix_feedback_requests_responder", "tenant_id", "responder_user_id", "status"),
        Index("ix_feedback_requests_requester", "tenant_id", "requester_user_id", "created_at"),
    )

    requester_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    # Whom the feedback is about (the requester themself, or a manager asking about a report).
    subject_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    responder_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    message: Mapped[str | None] = mapped_column(String(1000))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open", server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FeedbackEntry(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "feedback_entries"
    __table_args__ = (
        CheckConstraint(f"relationship IN {FEEDBACK_RELATIONSHIPS}", name="relationship"),
        CheckConstraint(f"kind IN {FEEDBACK_KINDS}", name="kind"),
        CheckConstraint(f"visibility IN {FEEDBACK_VISIBILITY}", name="visibility"),
        CheckConstraint("char_length(body) BETWEEN 3 AND 4000", name="body"),
        CheckConstraint("giver_employee_id IS NULL OR giver_employee_id <> recipient_employee_id", name="not_self"),
        Index("ix_feedback_entries_recipient", "tenant_id", "recipient_employee_id", "created_at"),
        Index("ix_feedback_entries_giver", "tenant_id", "giver_user_id", "created_at"),
    )

    giver_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    giver_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    recipient_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    relationship: Mapped[str] = mapped_column(String(14))
    kind: Mapped[str] = mapped_column(String(14))
    visibility: Mapped[str] = mapped_column(String(14))
    body: Mapped[str] = mapped_column(Text)
    request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("feedback_requests.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OneOnOneMeeting(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "one_on_one_meetings"
    __table_args__ = (
        CheckConstraint(f"status IN {MEETING_STATUSES}", name="status"),
        CheckConstraint(f"recurrence IN {RECURRENCES}", name="recurrence"),
        CheckConstraint("duration_minutes BETWEEN 5 AND 480", name="duration"),
        CheckConstraint("manager_employee_id <> employee_id", name="pair"),
        Index("ix_one_on_one_meetings_manager", "tenant_id", "manager_employee_id", "scheduled_at"),
        Index("ix_one_on_one_meetings_employee", "tenant_id", "employee_id", "scheduled_at"),
        Index("ix_one_on_one_meetings_due", "tenant_id", "status", "scheduled_at"),
        Index("ix_one_on_one_meetings_series", "series_id"),
    )

    series_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    manager_employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30)
    recurrence: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    status: Mapped[str] = mapped_column(String(10), default="scheduled", server_default="scheduled")
    title: Mapped[str] = mapped_column(String(150), default="1:1")
    # [{"id", "text", "added_by", "done"}]
    agenda: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    shared_notes: Mapped[str | None] = mapped_column(Text)
    follow_up_date: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class OneOnOnePrivateNote(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "one_on_one_private_notes"
    __table_args__ = (UniqueConstraint("meeting_id", "author_user_id"),)

    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("one_on_one_meetings.id", ondelete="CASCADE"))
    author_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    body: Mapped[str] = mapped_column(Text)


class OneOnOneActionItem(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "one_on_one_action_items"
    __table_args__ = (
        Index("ix_one_on_one_action_items_meeting", "meeting_id"),
        Index("ix_one_on_one_action_items_owner", "tenant_id", "owner_employee_id", "done_at"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("one_on_one_meetings.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    owner_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
