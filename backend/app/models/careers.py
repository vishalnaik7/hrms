"""Public career portal (Phase 19, batch 1).

The portal lists the company's *published* requisitions and accepts applications into the
existing ATS (candidates + applications, source ``careers``). Only explicit, non-internal job
fields are public. Each submission gets a reference and a one-time status token (stored hashed)
that lets the applicant see a coarse status without signing in.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, UUIDPrimaryKey


class CareerSite(Base):
    __tablename__ = "career_sites"
    __table_args__ = (CheckConstraint("min_fill_seconds BETWEEN 0 AND 120", name="fill"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    headline: Mapped[str | None] = mapped_column(String(150))
    intro: Mapped[str | None] = mapped_column(Text)
    privacy_notice: Mapped[str | None] = mapped_column(Text)
    min_fill_seconds: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CareerSubmission(UUIDPrimaryKey, TenantScoped, Base):
    __tablename__ = "career_submissions"
    __table_args__ = (Index("ix_career_submissions_created", "tenant_id", "created_at"),)

    reference: Mapped[str] = mapped_column(String(16), unique=True)
    status_token_hash: Mapped[str] = mapped_column(String(64))
    requisition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job_requisitions.id", ondelete="CASCADE"))
    candidate_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("candidates.id", ondelete="CASCADE"))
    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    # Phase 19 batch 2: the job-board channel the applicant came from (tracked link), if any.
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("job_board_channels.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
