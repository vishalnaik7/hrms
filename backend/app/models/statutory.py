"""Indian statutory payroll (Phase 2): rule versions, employee statutory profiles, per-item
statutory contributions and investment proofs (tax declarations are the Phase 9 tables, extended).

Sensitive identifiers (PAN, UAN, ESI number) are stored only encrypted
(``app.core.secrets``) with the last four characters kept for masked display.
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
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

MONEY = Numeric(16, 2)
RULE_STATUSES = ("draft", "awaiting_approval", "approved", "rejected", "retired")


class StatutoryRuleSet(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One effective-dated version of one statutory rule (PF, ESI, PT for a state, LWF for a state,
    income tax for a financial year). Used by calculations only once **approved**, by someone
    other than the person who created or submitted it."""

    __tablename__ = "statutory_rule_sets"
    __table_args__ = (
        CheckConstraint("kind IN ('pf', 'esi', 'pt', 'lwf', 'income_tax', 'gratuity')", name="kind"),
        CheckConstraint(f"status IN {RULE_STATUSES}", name="status"),
        CheckConstraint("effective_until IS NULL OR effective_until >= effective_from", name="dates"),
        CheckConstraint("approved_by IS NULL OR approved_by <> created_by", name="four_eyes"),
        CheckConstraint("kind <> 'income_tax' OR financial_year IS NOT NULL", name="tax_year"),
        Index("ix_statutory_rule_sets_lookup", "tenant_id", "kind", "jurisdiction", "status", "effective_from"),
    )

    kind: Mapped[str] = mapped_column(String(12))
    jurisdiction: Mapped[str] = mapped_column(String(2))  # "IN" or a state code
    name: Mapped[str] = mapped_column(String(150))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_until: Mapped[date | None] = mapped_column(Date)
    financial_year: Mapped[str | None] = mapped_column(String(7))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # [{"url", "description", "verified_on"}]
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    unconfirmed: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    template_key: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(1000))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class EmployeeStatutoryProfile(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """Statutory settings for one employee. Date of birth, gender, employment type and location
    stay on the employee record (not duplicated)."""

    __tablename__ = "employee_statutory_profiles"
    __table_args__ = (
        UniqueConstraint("employee_id"),
        CheckConstraint("pf_status IN ('auto', 'member', 'excluded')", name="pf_status"),
        CheckConstraint("eps IN ('auto', 'yes', 'no')", name="eps"),
        CheckConstraint("esi_status IN ('auto', 'covered', 'exempt')", name="esi_status"),
        CheckConstraint("tax_regime IS NULL OR tax_regime IN ('old', 'new')", name="tax_regime"),
        CheckConstraint("vpf_percent >= 0 AND vpf_percent <= 100", name="vpf"),
        CheckConstraint("NOT pt_exempt OR pt_exempt_reason IS NOT NULL", name="pt_reason"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    pan_encrypted: Mapped[str | None] = mapped_column(Text)
    pan_last4: Mapped[str | None] = mapped_column(String(4))
    uan_encrypted: Mapped[str | None] = mapped_column(Text)
    uan_last4: Mapped[str | None] = mapped_column(String(4))
    esi_number_encrypted: Mapped[str | None] = mapped_column(Text)
    esi_last4: Mapped[str | None] = mapped_column(String(4))
    pf_status: Mapped[str] = mapped_column(String(10), default="auto", server_default="auto")
    eps: Mapped[str] = mapped_column(String(5), default="auto", server_default="auto")
    pf_on_actual_wages: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    vpf_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"), server_default="0")
    pf_joined_on: Mapped[date | None] = mapped_column(Date)
    previous_pf_member: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    previous_pf_exit_date: Mapped[date | None] = mapped_column(Date)
    esi_status: Mapped[str] = mapped_column(String(10), default="auto", server_default="auto")
    esi_disability: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    work_state: Mapped[str | None] = mapped_column(String(2))
    pt_exempt: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    pt_exempt_reason: Mapped[str | None] = mapped_column(String(300))
    lwf_exempt: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    tax_regime: Mapped[str | None] = mapped_column(String(3))
    metro_city: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class StatutoryContribution(UUIDPrimaryKey, TenantScoped, Base):
    """One statutory figure of one payroll item (``pf``, ``esi``, ``pt``, ``lwf``, ``tds``), for reports,
    challan preparation and year-to-date totals. Rewritten when the run is recalculated; frozen with
    the run once approved."""

    __tablename__ = "statutory_contributions"
    __table_args__ = (
        UniqueConstraint("run_item_id", "kind"),
        CheckConstraint("kind IN ('pf', 'esi', 'pt', 'lwf', 'tds')", name="kind"),
        Index("ix_statutory_contributions_period", "tenant_id", "period_id", "kind"),
        Index("ix_statutory_contributions_employee", "tenant_id", "employee_id", "financial_year", "kind"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"), index=True)
    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_run_items.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id", ondelete="CASCADE"))
    financial_year: Mapped[str] = mapped_column(String(7))
    kind: Mapped[str] = mapped_column(String(5))
    jurisdiction: Mapped[str] = mapped_column(String(2))
    wage_base: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    employee_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    employer_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    rule_set_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)


class TaxProof(UUIDPrimaryKey, TenantScoped, Base):
    """An uploaded proof for a declaration item. Never approved automatically: a reviewer with
    ``tax:declarations:review`` decides, and the history keeps every decision."""

    __tablename__ = "tax_proofs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        CheckConstraint("amount >= 0", name="amount"),
        CheckConstraint("status <> 'rejected' OR rejection_reason IS NOT NULL", name="reason"),
        Index("ix_tax_proofs_declaration", "tenant_id", "declaration_id"),
        Index("ix_tax_proofs_status", "tenant_id", "status"),
        Index("ix_tax_proofs_employee", "tenant_id", "employee_id"),
    )

    declaration_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tax_declarations.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    # The declaration item (Phase 9 ``tax_declaration_items``) the proof supports.
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tax_declaration_items.id", ondelete="RESTRICT"))
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="RESTRICT"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


VALIDATION_KINDS = ("pf", "esi", "pt", "lwf", "gratuity")


class StatutoryValidationCase(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A worked example from an authoritative source (Phase 18): inputs for one statutory engine
    and the figures the source says are correct. The product never supplies expected values;
    a person enters them with the source, and validation runs compare the engine against them."""

    __tablename__ = "statutory_validation_cases"
    __table_args__ = (
        CheckConstraint(f"kind IN {VALIDATION_KINDS}", name="kind"),
        CheckConstraint("status IN ('active', 'retired')", name="status"),
        Index("ix_statutory_validation_cases_kind", "tenant_id", "kind", "jurisdiction", "status"),
    )

    kind: Mapped[str] = mapped_column(String(12))
    jurisdiction: Mapped[str] = mapped_column(String(2))
    name: Mapped[str] = mapped_column(String(150))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class StatutoryValidationRun(UUIDPrimaryKey, TenantScoped, Base):
    """The validation cases of a rule's kind and jurisdiction executed against one rule version."""

    __tablename__ = "statutory_validation_runs"
    __table_args__ = (Index("ix_statutory_validation_runs_rule", "tenant_id", "rule_set_id", "created_at"),)

    rule_set_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("statutory_rule_sets.id", ondelete="CASCADE"))
    params_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    run_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StatutoryRuleValidation(UUIDPrimaryKey, TenantScoped, Base):
    """A compliance expert's recorded decision on an approved rule version (separate from the
    four-eyes approval): who validated it, their qualification, the scope and the evidence.
    It records a person's statement; the product does not certify legal compliance."""

    __tablename__ = "statutory_rule_validations"
    __table_args__ = (
        CheckConstraint("outcome IN ('validated', 'rejected')", name="outcome"),
        Index("ix_statutory_rule_validations_rule", "tenant_id", "rule_set_id", "created_at"),
    )

    rule_set_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("statutory_rule_sets.id", ondelete="CASCADE"))
    validation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("statutory_validation_runs.id", ondelete="SET NULL")
    )
    params_hash: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(10))
    validator_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    validator_name: Mapped[str] = mapped_column(String(150))
    qualification: Mapped[str] = mapped_column(String(200))
    organisation: Mapped[str | None] = mapped_column(String(200))
    scope: Mapped[str] = mapped_column(String(1000))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    revoke_reason: Mapped[str | None] = mapped_column(String(500))
