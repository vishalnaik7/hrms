"""Attendance verification (Phase 7): optional selfie and location checks at clock-in/out.

A verification record belongs to one punch. Selfies are private files readable only by
reviewers; precise coordinates are visible only to reviewers. Both are erased by the worker
after the company's retention period, keeping the outcome (inside/outside, reviewed) only.
No face recognition or biometric matching is performed, and a location is a signal for
review, never proof of identity or grounds for an automatic decision.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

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
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

VERIFICATION_MODES = ("off", "optional", "required")


class AttendanceVerificationPolicy(Base):
    __tablename__ = "attendance_verification_policies"
    __table_args__ = (
        CheckConstraint(f"selfie_mode IN {VERIFICATION_MODES}", name="selfie_mode"),
        CheckConstraint(f"location_mode IN {VERIFICATION_MODES}", name="location_mode"),
        CheckConstraint("outside_action IN ('flag', 'block')", name="outside_action"),
        CheckConstraint("max_accuracy_m BETWEEN 10 AND 5000", name="accuracy"),
        CheckConstraint("selfie_retention_days BETWEEN 1 AND 365", name="selfie_retention"),
        CheckConstraint("location_retention_days BETWEEN 1 AND 365", name="location_retention"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    selfie_mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off")
    location_mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off")
    # Outside every geofence: "flag" records the punch for review; "block" refuses it (the
    # employee can still ask for an attendance correction).
    outside_action: Mapped[str] = mapped_column(String(10), default="flag", server_default="flag")
    max_accuracy_m: Mapped[int] = mapped_column(Integer, default=150, server_default="150")
    selfie_retention_days: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    location_retention_days: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    # Bumped when the purpose text changes; employees consent to a specific version.
    consent_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    purpose_text: Mapped[str] = mapped_column(
        String(1000),
        default="",
        server_default="",
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkLocationGeofence(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A circular area around an approved work location."""

    __tablename__ = "work_location_geofences"
    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("radius_m BETWEEN 20 AND 5000", name="radius"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        UniqueConstraint("tenant_id", "name"),
    )

    name: Mapped[str] = mapped_column(String(120))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    radius_m: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


class AttendanceVerificationConsent(Base):
    """An employee's informed consent to one kind of check, for one version of the purpose
    text. Withdrawal is recorded, not deleted."""

    __tablename__ = "attendance_verification_consents"
    __table_args__ = (
        CheckConstraint("kind IN ('selfie', 'location')", name="kind"),
        Index(
            "uq_attendance_verification_consents_active",
            "tenant_id",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))
    policy_version: Mapped[int] = mapped_column(Integer)
    given_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AttendanceVerificationExemption(UUIDPrimaryKey, TenantScoped, Base):
    """An employee who clocks in without selfie/location checks (e.g. no camera, accessibility,
    field work). Granted by HR, with a reason and optional end date."""

    __tablename__ = "attendance_verification_exemptions"
    __table_args__ = (
        Index(
            "uq_attendance_verification_exemptions_active",
            "employee_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(500))
    valid_until: Mapped[date | None] = mapped_column(Date)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class AttendanceVerification(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "attendance_verifications"
    __table_args__ = (
        CheckConstraint(
            "location_result IN ('not_requested', 'inside', 'outside', 'low_accuracy', 'unavailable', 'exempt')",
            name="location_result",
        ),
        CheckConstraint(
            "selfie_result IN ('not_requested', 'captured', 'unavailable', 'exempt', 'erased')", name="selfie_result"
        ),
        CheckConstraint("review_status IN ('not_needed', 'pending', 'accepted', 'rejected')", name="review_status"),
        UniqueConstraint("punch_id"),
        Index("ix_attendance_verifications_review", "tenant_id", "review_status", "created_at"),
        Index("ix_attendance_verifications_employee", "tenant_id", "employee_id", "created_at"),
    )

    punch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("attendance_punches.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    location_result: Mapped[str] = mapped_column(String(20))
    # Precise coordinates: reviewers only; erased after the retention period.
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    accuracy_m: Mapped[int | None] = mapped_column(Integer)
    distance_m: Mapped[int | None] = mapped_column(Integer)
    geofence_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("work_location_geofences.id", ondelete="SET NULL")
    )
    location_error: Mapped[str | None] = mapped_column(String(30))
    location_erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    selfie_result: Mapped[str] = mapped_column(String(20))
    selfie_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    review_status: Mapped[str] = mapped_column(String(20), default="not_needed")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
    exempt: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
