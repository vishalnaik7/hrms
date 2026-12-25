"""Workforce planning (Phase 19, batch 1): roster planning, shift rotation, biometric device
ingestion and compensatory off.

- **Rosters** plan one shift (or a day off) per employee per day for a period, optionally for a
  department. Draft entries are edited freely; an approved roster *publishes* its entries
  (``published_kind`` / ``published_shift_id``), and only published values change schedules and
  attendance. An employee/day can be published by one roster only (partial unique index).
- **Rotation** patterns are cycles of shifts (per day, week or month); rotation groups apply a
  pattern from an anchor date to their members and generate draft roster entries.
- **Biometric** devices push signed attendance events. Events are stored first (idempotent per
  device event id), then processed into attendance punches by the worker, with retries.
- **Compensatory off** credits leave days for approved extra work on a weekly off, a holiday or
  (if the company allows it) beyond the scheduled minutes of a working day. Credits and expiries
  are rows in the existing leave balance ledger, so comp-off is used through ordinary leave
  requests on the configured leave type.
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

ROSTER_STATUSES = ("draft", "submitted", "approved", "rejected", "cancelled")
ENTRY_KINDS = ("shift", "off")
AVAILABILITY_KINDS = ("unavailable", "preferred_off", "preferred_shift")
ROTATION_UNITS = ("day", "week", "month")
BIOMETRIC_EVENT_STATUSES = ("received", "processed", "duplicate", "unmapped", "failed", "ignored")
COMP_OFF_STATUSES = ("pending", "approved", "rejected", "cancelled", "revoked")


# --- Rosters ------------------------------------------------------------------------------------


class RosterRules(Base):
    """Company planning rules checked on rosters and rotation patterns. These are company
    settings, not statutory limits; the company decides the values."""

    __tablename__ = "roster_rules"
    __table_args__ = (
        CheckConstraint("min_rest_hours BETWEEN 0 AND 24", name="rest"),
        CheckConstraint("max_weekly_hours BETWEEN 1 AND 168", name="weekly"),
        CheckConstraint("max_consecutive_days BETWEEN 1 AND 31", name="consecutive"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    min_rest_hours: Mapped[int] = mapped_column(SmallInteger, default=11, server_default="11")
    max_weekly_hours: Mapped[int] = mapped_column(SmallInteger, default=48, server_default="48")
    max_consecutive_days: Mapped[int] = mapped_column(SmallInteger, default=6, server_default="6")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Roster(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "rosters"
    __table_args__ = (
        CheckConstraint(f"status IN {ROSTER_STATUSES}", name="status"),
        CheckConstraint("period_end >= period_start AND period_end - period_start <= 62", name="period"),
        Index("ix_rosters_period", "tenant_id", "period_start", "period_end"),
        Index("ix_rosters_status", "tenant_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(150))
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("departments.id", ondelete="SET NULL"), index=True
    )
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    note: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class RosterEntry(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "roster_entries"
    __table_args__ = (
        UniqueConstraint("roster_id", "employee_id", "work_date"),
        CheckConstraint("kind IN ('shift', 'off')", name="kind"),
        CheckConstraint("(kind = 'shift') = (shift_template_id IS NOT NULL)", name="shift"),
        CheckConstraint("source IN ('manual', 'rotation', 'override')", name="source"),
        CheckConstraint(
            "published_kind IS NULL OR (published_kind IN ('shift', 'off') "
            "AND (published_kind = 'shift') = (published_shift_id IS NOT NULL))",
            name="published",
        ),
        # One published plan per employee and day, whichever roster published it.
        Index(
            "uq_roster_entries_published",
            "tenant_id",
            "employee_id",
            "work_date",
            unique=True,
            postgresql_where=text("published_kind IS NOT NULL"),
        ),
        Index("ix_roster_entries_employee", "tenant_id", "employee_id", "work_date"),
    )

    roster_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rosters.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    # Draft plan (None kind = the entry is removed from the draft but still published).
    kind: Mapped[str | None] = mapped_column(String(5))
    shift_template_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shift_templates.id"))
    source: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")
    note: Mapped[str | None] = mapped_column(String(300))
    published_kind: Mapped[str | None] = mapped_column(String(5))
    published_shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shift_templates.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RosterEvent(Base):
    """Append-only roster history: status changes, rotation applications and overrides."""

    __tablename__ = "roster_events"
    __table_args__ = (Index("ix_roster_events_roster", "tenant_id", "roster_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    roster_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rosters.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_status: Mapped[str | None] = mapped_column(String(10))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(1000))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmployeeAvailability(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "employee_availability"
    __table_args__ = (
        CheckConstraint("kind IN ('unavailable', 'preferred_off', 'preferred_shift')", name="kind"),
        CheckConstraint("(kind = 'preferred_shift') = (shift_template_id IS NOT NULL)", name="shift"),
        CheckConstraint("end_date >= start_date AND end_date - start_date <= 90", name="dates"),
        CheckConstraint("status IN ('active', 'withdrawn')", name="status"),
        Index("ix_employee_availability_employee", "tenant_id", "employee_id", "start_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))
    shift_template_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shift_templates.id"))
    note: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Rotation -----------------------------------------------------------------------------------


class RotationPattern(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """``steps`` is a list of shift template ids (strings) or ``None`` for a day off. With the
    ``day`` unit each step is one day; with ``week`` / ``month`` each step is one week / calendar
    month on that shift, and ``rest_days`` (ISO weekdays) are days off within it."""

    __tablename__ = "rotation_patterns"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("unit IN ('day', 'week', 'month')", name="unit"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(5))
    steps: Mapped[list[str | None]] = mapped_column(JSONB, default=list)
    rest_days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), default=list, server_default="{}")
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class RotationGroup(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "rotation_groups"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    name: Mapped[str] = mapped_column(String(100))
    pattern_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rotation_patterns.id"), index=True)
    anchor_date: Mapped[date] = mapped_column(Date)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class RotationGroupMember(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "rotation_group_members"
    __table_args__ = (
        # An employee follows one rotation at a time.
        UniqueConstraint("tenant_id", "employee_id"),
        CheckConstraint("step_offset BETWEEN 0 AND 61", name="offset"),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rotation_groups.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    step_offset: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Biometric devices --------------------------------------------------------------------------


class BiometricDevice(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "biometric_devices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "serial_number"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        CheckConstraint("duplicate_window_seconds BETWEEN 0 AND 600", name="window"),
    )

    name: Mapped[str] = mapped_column(String(100))
    serial_number: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(30))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    # Fernet-encrypted shared secret (HMAC needs the plain value server-side); shown once.
    secret_encrypted: Mapped[str] = mapped_column(Text)
    secret_hint: Mapped[str] = mapped_column(String(8))
    duplicate_window_seconds: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class BiometricEnrollment(UUIDPrimaryKey, TenantScoped, Base):
    """Maps the user code stored on devices to an employee (one code, one employee)."""

    __tablename__ = "biometric_enrollments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "device_user_code"),
        Index("ix_biometric_enrollments_employee", "tenant_id", "employee_id"),
    )

    device_user_code: Mapped[str] = mapped_column(String(40))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BiometricEvent(Base):
    __tablename__ = "biometric_events"
    __table_args__ = (
        # Idempotent ingestion: a device's event id is stored once.
        UniqueConstraint("device_id", "device_event_id"),
        CheckConstraint("direction IN ('in', 'out', 'unknown')", name="direction"),
        CheckConstraint(f"status IN {BIOMETRIC_EVENT_STATUSES}", name="status"),
        Index("ix_biometric_events_queue", "tenant_id", "status", "next_attempt_at"),
        Index("ix_biometric_events_device", "tenant_id", "device_id", "occurred_at"),
        Index("ix_biometric_events_employee", "tenant_id", "employee_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("biometric_devices.id", ondelete="CASCADE"))
    device_event_id: Mapped[str] = mapped_column(String(80))
    device_user_code: Mapped[str] = mapped_column(String(40))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    direction: Mapped[str] = mapped_column(String(7))
    status: Mapped[str] = mapped_column(String(10), default="received", server_default="received")
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(300))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    punch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("attendance_punches.id", ondelete="SET NULL"))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Compensatory off ---------------------------------------------------------------------------


class CompOffSettings(Base):
    __tablename__ = "comp_off_settings"
    __table_args__ = (
        CheckConstraint("validity_days BETWEEN 1 AND 365", name="validity"),
        CheckConstraint("half_day_minutes > 0 AND full_day_minutes > half_day_minutes", name="minutes"),
        CheckConstraint("request_window_days BETWEEN 1 AND 365", name="window"),
        CheckConstraint("working_day_extra_minutes > 0", name="extra"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    leave_type_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="SET NULL"))
    validity_days: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    half_day_minutes: Mapped[int] = mapped_column(Integer, default=240, server_default="240")
    full_day_minutes: Mapped[int] = mapped_column(Integer, default=480, server_default="480")
    allow_weekly_off: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    allow_holiday: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    allow_working_day_extra: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    working_day_extra_minutes: Mapped[int] = mapped_column(Integer, default=240, server_default="240")
    request_window_days: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CompOffRequest(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "comp_off_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {COMP_OFF_STATUSES}", name="status"),
        CheckConstraint("days IN (0.5, 1.0)", name="days"),
        CheckConstraint("day_type IN ('weekly_off', 'holiday', 'working')", name="day_type"),
        CheckConstraint("expired_days >= 0", name="expired"),
        # One live claim per employee and day.
        Index(
            "uq_comp_off_requests_day",
            "tenant_id",
            "employee_id",
            "work_date",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
        Index("ix_comp_off_requests_employee", "tenant_id", "employee_id", "created_at"),
        Index("ix_comp_off_requests_expiry", "tenant_id", "status", "expires_on"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    work_date: Mapped[date] = mapped_column(Date)
    day_type: Mapped[str] = mapped_column(String(10))
    worked_minutes: Mapped[int] = mapped_column(Integer)
    extra_minutes: Mapped[int] = mapped_column(Integer)
    days: Mapped[Decimal] = mapped_column(Numeric(3, 1))
    reason: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    leave_type_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    expires_on: Mapped[date | None] = mapped_column(Date)
    expired_days: Mapped[Decimal] = mapped_column(Numeric(3, 1), default=Decimal("0"), server_default="0")
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
