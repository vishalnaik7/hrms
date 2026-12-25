"""Phase 19, batch 4: MFA challenges and recovery codes, bank salary files, GL journals, receipt
scans (OCR) and mileage.

Company rows carry ``tenant_id`` and are protected by row-level security. Recovery codes belong to
the user account (like the password) and are global; only their SHA-256 hashes are stored.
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

MONEY = Numeric(14, 2)

# --- MFA ---------------------------------------------------------------------------------------


class UserMfaRecoveryCode(UUIDPrimaryKey, Base):
    """A single-use recovery code (only its SHA-256 hash). Regenerating replaces the whole set."""

    __tablename__ = "user_mfa_recovery_codes"
    __table_args__ = (UniqueConstraint("user_id", "code_hash"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


MFA_CHALLENGE_KINDS = ("verify", "setup")


class MfaChallenge(UUIDPrimaryKey, TenantScoped, Base):
    """The step between a correct first factor and a session. Only the token's hash is stored; it
    is single-use, short-lived and allows a few attempts."""

    __tablename__ = "mfa_challenges"
    __table_args__ = (
        CheckConstraint(f"kind IN {MFA_CHALLENGE_KINDS}", name="kind"),
        UniqueConstraint("token_hash"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    method: Mapped[str] = mapped_column(String(20))  # first factor: password or otp
    token_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Bank salary files -------------------------------------------------------------------------

BANK_FILE_STATUSES = ("pending_approval", "approved", "rejected", "cancelled")


class BankFileFormat(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A delimited layout configured by the company from its bank's specification."""

    __tablename__ = "bank_file_formats"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'archived')", name="status"),
        CheckConstraint("decimals BETWEEN 0 AND 3", name="decimals"),
    )

    name: Mapped[str] = mapped_column(String(80))
    columns: Mapped[list[str]] = mapped_column(JSONB)
    delimiter: Mapped[str] = mapped_column(String(2), default=",")
    header: Mapped[bool] = mapped_column(Boolean, default=True)
    date_format: Mapped[str] = mapped_column(String(20), default="%Y-%m-%d")
    decimals: Mapped[int] = mapped_column(SmallInteger, default=2)
    debit_account_hint: Mapped[str | None] = mapped_column(String(10))  # last 4 of the paying account
    status: Mapped[str] = mapped_column(String(10), default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class BankSalaryFile(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "bank_salary_files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {BANK_FILE_STATUSES}", name="status"),
        Index("ix_bank_salary_files_run", "tenant_id", "run_id"),
    )

    number: Mapped[str] = mapped_column(String(24))
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))
    format_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("bank_file_formats.id", ondelete="RESTRICT"))
    format_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="pending_approval")
    currency: Mapped[str] = mapped_column(String(3))
    value_date: Mapped[date] = mapped_column(Date)
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    excluded: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    prepared_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(String(1000))
    # Generated only after approval; stored encrypted (it holds full account numbers).
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    sha256: Mapped[str | None] = mapped_column(String(64))
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    download_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class BankSalaryFileLine(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "bank_salary_file_lines"
    __table_args__ = (
        # One active file per payroll item: the core of duplicate-payment prevention.
        Index(
            "uq_bank_salary_file_lines_active_item",
            "run_item_id",
            unique=True,
            postgresql_where=text("active"),
        ),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("bank_salary_files.id", ondelete="CASCADE"), index=True)
    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="RESTRICT"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("bank_accounts.id", ondelete="SET NULL"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    account_last4: Mapped[str] = mapped_column(String(4))
    routing_code: Mapped[str] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


# --- GL journals -------------------------------------------------------------------------------

GL_LINE_TYPES = ("earning", "deduction", "employer_expense", "employer_liability", "net_pay")
GL_SPLITS = ("none", "department", "cost_center")


class GlAccountMapping(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Which ledger account a payroll line goes to. ``component_code`` NULL is the default for its
    line type; a specific code wins over the default."""

    __tablename__ = "gl_account_mappings"
    __table_args__ = (
        CheckConstraint(f"line_type IN {GL_LINE_TYPES}", name="line_type"),
        CheckConstraint(f"split_by IN {GL_SPLITS}", name="split_by"),
        Index(
            "uq_gl_account_mappings_code",
            "tenant_id",
            "line_type",
            "component_code",
            unique=True,
            postgresql_where=text("component_code IS NOT NULL"),
        ),
        Index(
            "uq_gl_account_mappings_default",
            "tenant_id",
            "line_type",
            unique=True,
            postgresql_where=text("component_code IS NULL"),
        ),
    )

    line_type: Mapped[str] = mapped_column(String(20))
    component_code: Mapped[str | None] = mapped_column(String(40))
    account_code: Mapped[str] = mapped_column(String(40))
    account_name: Mapped[str] = mapped_column(String(120))
    split_by: Mapped[str] = mapped_column(String(12), default="none")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class GlJournal(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "gl_journals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint("status IN ('exported', 'voided')", name="status"),
        # One active journal per payroll run: exporting again needs the earlier one voided.
        Index("uq_gl_journals_active_run", "run_id", unique=True, postgresql_where=text("status = 'exported'")),
    )

    number: Mapped[str] = mapped_column(String(24))
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))
    accounting_period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    posting_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    total_debit: Mapped[Decimal] = mapped_column(MONEY)
    total_credit: Mapped[Decimal] = mapped_column(MONEY)
    line_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="exported")
    mapping_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    voided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(String(500))


class GlJournalLine(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "gl_journal_lines"
    __table_args__ = (
        CheckConstraint("(debit = 0) <> (credit = 0)", name="one_side"),
        CheckConstraint("debit >= 0 AND credit >= 0", name="non_negative"),
    )

    journal_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("gl_journals.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    account_code: Mapped[str] = mapped_column(String(40))
    account_name: Mapped[str] = mapped_column(String(120))
    line_type: Mapped[str] = mapped_column(String(20))
    component_code: Mapped[str | None] = mapped_column(String(40))
    department: Mapped[str | None] = mapped_column(String(120))
    cost_center: Mapped[str | None] = mapped_column(String(120))
    debit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    narration: Mapped[str] = mapped_column(String(200))


# --- Receipt scans (OCR) -----------------------------------------------------------------------

SCAN_STATUSES = ("extracted", "no_text", "ocr_unavailable", "confirmed", "discarded")


class ReceiptScan(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An uploaded receipt and what was read from it. Extracted values are *unverified* until the
    employee confirms or corrects them; only confirmed scans become expense items."""

    __tablename__ = "receipt_scans"
    __table_args__ = (
        CheckConstraint(f"status IN {SCAN_STATUSES}", name="status"),
        Index("ix_receipt_scans_employee", "tenant_id", "employee_id", "created_at"),
        Index("ix_receipt_scans_sha", "tenant_id", "sha256"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="RESTRICT"))
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(30))  # pdf_text, none, ...
    # {"merchant": {"value": ..., "confidence": 0..1}, "date": ..., "amount": ..., "currency": ..., "tax": ...}
    extracted: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # What the employee confirmed (or typed when nothing could be read).
    merchant: Mapped[str | None] = mapped_column(String(120))
    receipt_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(String(3))
    tax_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    corrected_fields: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("receipt_scans.id", ondelete="SET NULL"))
    duplicate_reason: Mapped[str | None] = mapped_column(String(30))
    expense_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_items.id", ondelete="SET NULL"), unique=True
    )


# --- Mileage -----------------------------------------------------------------------------------

VEHICLE_TYPES = ("car", "motorcycle", "bicycle", "other")


class MileageSettings(Base):
    __tablename__ = "mileage_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_categories.id", ondelete="SET NULL")
    )
    evidence_required_above_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    max_km_per_trip: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("1000"), server_default="1000")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MileageRate(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "mileage_rates"
    __table_args__ = (
        CheckConstraint(f"vehicle_type IN {VEHICLE_TYPES}", name="vehicle_type"),
        CheckConstraint("rate_per_km > 0", name="rate_positive"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="dates"),
        Index("ix_mileage_rates_lookup", "tenant_id", "vehicle_type", "effective_from"),
    )

    vehicle_type: Mapped[str] = mapped_column(String(12))
    rate_per_km: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    currency: Mapped[str] = mapped_column(String(3))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class MileageTrip(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A business trip typed by the employee (no tracking). Its amount is distance x the rate in
    force on the trip date, computed by the server and frozen; it is paid as an expense item."""

    __tablename__ = "mileage_trips"
    __table_args__ = (
        CheckConstraint(f"vehicle_type IN {VEHICLE_TYPES}", name="vehicle_type"),
        CheckConstraint("distance_km > 0", name="distance_positive"),
        Index("ix_mileage_trips_employee", "tenant_id", "employee_id", "trip_date"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("expense_claims.id", ondelete="CASCADE"), index=True)
    expense_item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("expense_items.id", ondelete="CASCADE"), unique=True
    )
    trip_date: Mapped[date] = mapped_column(Date)
    purpose: Mapped[str] = mapped_column(String(300))
    start_location: Mapped[str] = mapped_column(String(200))
    end_location: Mapped[str] = mapped_column(String(200))
    distance_km: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    round_trip: Mapped[bool] = mapped_column(Boolean, default=False)
    vehicle_type: Mapped[str] = mapped_column(String(12))
    vehicle_registration: Mapped[str | None] = mapped_column(String(20))
    rate_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("mileage_rates.id", ondelete="SET NULL"))
    rate_per_km: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    evidence_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
