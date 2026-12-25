"""Employee expenses: categories, claims with line items and receipts, and reimbursement
records. A claim is "reimbursed" only when a payment outcome is recorded (manually or
through an approved payroll run), never merely because it was approved."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

CLAIM_STATUSES = (
    "draft",
    "submitted",
    "under_review",
    "approved",
    "rejected",
    "reimbursement_processing",
    "reimbursed",
    "cancelled",
)


class ExpenseCategory(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "expense_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("max_amount IS NULL OR max_amount > 0", name="max_amount"),
        CheckConstraint("receipt_required_above IS NULL OR receipt_required_above >= 0", name="receipt_threshold"),
    )

    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(String(500))
    # Per item; NULL = no limit. Receipts required for items above the threshold (0 = always).
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    receipt_required_above: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(20), default="active")


class ExpenseClaim(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "expense_claims"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(f"status IN {CLAIM_STATUSES}", name="status"),
        CheckConstraint("total_amount >= 0", name="total"),
        Index("ix_expense_claims_employee", "tenant_id", "employee_id", "created_at"),
        Index("ix_expense_claims_status", "tenant_id", "status", "submitted_at"),
    )

    number: Mapped[str] = mapped_column(String(30))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(30), default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    # Reimbursement: either paid through payroll (an adjustment) or recorded manually.
    reimburse_via_payroll: Mapped[bool] = mapped_column(Boolean, default=False)
    reimbursement_reference: Mapped[str | None] = mapped_column(String(120))
    reimbursed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reimbursed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class ExpenseItem(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "expense_items"
    __table_args__ = (CheckConstraint("amount > 0", name="amount"),)

    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("expense_claims.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("expense_categories.id"))
    expense_date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(String(300))
    merchant: Mapped[str | None] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    receipt_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
