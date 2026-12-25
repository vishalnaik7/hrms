"""Employee personal records (Phase 9): emergency contacts, bank details, tax declarations and
policy acknowledgements.

- Bank account numbers are encrypted at rest (``SECRETS_ENCRYPTION_KEY``); only the last four
  digits are stored in clear for display. A change puts the account back to "pending
  verification" and tells the employee.
- Tax declarations compute nothing: the company defines the items (and any limits) and the
  declaration window; employees declare amounts; payroll reviews them. No statutory rule ships.
- A policy acknowledgement is tied to one published version; a new version needs a new one.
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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

BANK_STATUSES = ("pending_verification", "verified", "rejected")
DECLARATION_STATUSES = ("draft", "submitted", "under_review", "approved", "rejected", "resubmission_required")
POLICY_STATUSES = ("draft", "published", "archived")


class EmergencyContact(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "emergency_contacts"
    __table_args__ = (Index("ix_emergency_contacts_employee", "tenant_id", "employee_id"),)

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    relationship: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str] = mapped_column(String(24))
    alternate_phone: Mapped[str | None] = mapped_column(String(24))
    email: Mapped[str | None] = mapped_column(String(254))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class BankAccount(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """The salary account of an employee (one per employee)."""

    __tablename__ = "bank_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_id"),
        CheckConstraint(f"status IN {BANK_STATUSES}", name="status"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    account_holder: Mapped[str] = mapped_column(String(120))
    bank_name: Mapped[str] = mapped_column(String(120))
    # The bank's branch/routing identifier (e.g. IFSC, sort code, routing number): not secret.
    routing_code: Mapped[str] = mapped_column(String(20))
    account_number_encrypted: Mapped[str] = mapped_column(Text)
    account_last4: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(25), default="pending_verification")
    verified_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(300))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class TaxDeclarationItem(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """An item employees can declare, defined by the company (label and optional limit)."""

    __tablename__ = "tax_declaration_items"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)

    code: Mapped[str] = mapped_column(String(30))
    label: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(String(500))
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    # Phase 2: the tax section the item counts under for TDS (e.g. "80C"); None = not used by TDS.
    section: Mapped[str | None] = mapped_column(String(20))
    proof_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    position: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")


class TaxDeclarationWindow(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "tax_declaration_windows"
    __table_args__ = (
        UniqueConstraint("tenant_id", "financial_year"),
        CheckConstraint("closes_on >= opens_on", name="dates"),
    )

    financial_year: Mapped[str] = mapped_column(String(9))  # company's own label, e.g. "2026-27"
    opens_on: Mapped[date] = mapped_column(Date)
    closes_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxDeclaration(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "tax_declarations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_id", "financial_year"),
        CheckConstraint(f"status IN {DECLARATION_STATUSES}", name="status"),
        CheckConstraint("regime IS NULL OR regime IN ('old', 'new')", name="regime"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    financial_year: Mapped[str] = mapped_column(String(9))
    status: Mapped[str] = mapped_column(String(25), default="draft")
    # Phase 2: regime choice and the inputs TDS needs beyond itemised deductions.
    regime: Mapped[str | None] = mapped_column(String(3))
    # [{"from": "2026-04", "to": "2027-03", "monthly_rent", "landlord_name", "landlord_pan_encrypted",
    #   "landlord_pan_last4", "metro"}]
    rent: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    # {"annual_interest", "lender", "self_occupied"}
    home_loan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # {"employer_name", "salary", "tds", "professional_tax", "provident_fund"}
    previous_employer: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(500))


class TaxDeclarationLine(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "tax_declaration_lines"
    __table_args__ = (
        UniqueConstraint("declaration_id", "item_id"),
        CheckConstraint("amount >= 0", name="amount"),
    )

    declaration_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tax_declarations.id", ondelete="CASCADE"))
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tax_declaration_items.id", ondelete="RESTRICT"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    note: Mapped[str | None] = mapped_column(String(300))
    # Phase 2: the amount the reviewer accepted (None until reviewed); TDS uses only this.
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))


class CompanyPolicy(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "company_policies"
    __table_args__ = (CheckConstraint(f"status IN {POLICY_STATUSES}", name="status"),)

    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(12), default="draft")
    draft_body: Mapped[str] = mapped_column(Text, default="")
    current_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class PolicyVersion(UUIDPrimaryKey, TenantScoped, Base):
    """A published, immutable policy text."""

    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "version"),)

    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company_policies.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PolicyAcknowledgement(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "policy_acknowledgements"
    __table_args__ = (
        UniqueConstraint("version_id", "user_id"),
        Index("ix_policy_acknowledgements_policy_id", "policy_id"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("policy_versions.id", ondelete="CASCADE"))
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company_policies.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ip_address: Mapped[str | None] = mapped_column(String(45))
