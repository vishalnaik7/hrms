"""AI assistant data (Phase 10).

- ``AiSettings``: a company's opt-in to sending its data to the configured AI provider.
- ``KnowledgeDocument`` / ``KnowledgeChunk``: approved policy texts the assistant may cite, with
  versions, effective dates and an audience (everyone or chosen roles). Chunks carry a PostgreSQL
  full-text vector for tenant-scoped retrieval.
- ``AiRequest``: one row per assistant request — outcome, token counts and latency, never the
  question or answer text.
- ``AiToolCall`` (increment 8): proposed and executed tool actions with redacted arguments.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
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
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class AiSettings(Base):
    __tablename__ = "ai_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    external_ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    enabled_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    daily_request_limit: Mapped[int | None] = mapped_column(Integer)
    # Phase 11 governance: per-feature switches, a monthly token quota and the prices the company
    # pays its provider (entered by an administrator; used only for cost *estimates*).
    policy_answers_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    assistant_actions_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    monthly_token_quota: Mapped[int | None] = mapped_column(Integer)
    input_price_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    output_price_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    price_currency: Mapped[str | None] = mapped_column(String(3))
    config_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiConfigVersion(UUIDPrimaryKey, TenantScoped, Base):
    """Every change of a company's AI configuration (Phase 11), with the prompt versions in force.
    Holds settings only — never keys, prompts or request text."""

    __tablename__ = "ai_config_versions"
    __table_args__ = (UniqueConstraint("tenant_id", "version"),)

    version: Mapped[int] = mapped_column(Integer)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    prompt_versions: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KnowledgeDocument(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        CheckConstraint("status IN ('processing', 'active', 'failed', 'archived')", name="status"),
        CheckConstraint("audience IN ('everyone', 'roles')", name="audience"),
        CheckConstraint("source IN ('upload', 'text', 'company_policy')", name="source"),
        Index("ix_knowledge_documents_active", "tenant_id", "status"),
    )

    title: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(SmallInteger, default=1)
    effective_from: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="processing")
    audience: Mapped[str] = mapped_column(String(10), default="everyone")
    role_ids: Mapped[list[int]] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(16), default="text")
    file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    source_text: Mapped[str | None] = mapped_column(Text)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("policy_versions.id", ondelete="SET NULL")
    )
    replaces_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_documents.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (Index("ix_knowledge_chunks_tsv", "tsv", postgresql_using="gin"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(heading, '') || ' ' || text)", persisted=True)
    )


class AiRequest(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "ai_requests"
    __table_args__ = (
        Index("ix_ai_requests_usage", "tenant_id", "created_at"),
        Index("ix_ai_requests_user", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(24))
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(60))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    sources: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    feedback: Mapped[int | None] = mapped_column(SmallInteger)  # +1 / -1 from the person who asked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiToolCall(UUIDPrimaryKey, TenantScoped, Base):
    """A tool action proposed for a user. Read-only tools run immediately; draft and
    approval-required tools wait for the user's explicit confirmation (and, where the action has
    its own approval workflow, that workflow still applies)."""

    __tablename__ = "ai_tool_calls"
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'executed', 'rejected', 'failed', 'expired')", name="status"),
        CheckConstraint("risk IN ('read', 'draft', 'approval')", name="risk"),
        Index("ix_ai_tool_calls_user", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    tool: Mapped[str] = mapped_column(String(40))
    risk: Mapped[str] = mapped_column(String(10))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # validated, redacted copy
    status: Mapped[str] = mapped_column(String(10), default="proposed")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(String(200))
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
