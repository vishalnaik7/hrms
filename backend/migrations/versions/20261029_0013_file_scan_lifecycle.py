"""malware-scan lifecycle on stored files

Phase 9. Adds the scan status and its details to ``stored_files``. Existing files are *not*
trusted: every user-uploaded file becomes ``pending_scan`` and is scanned by the worker before it is
served normally; server-generated report exports become ``not_required``. Files previously
recorded as clean by an employee-document row are still rescanned (no scanner existed before).

Downgrade drops the columns (scan history is lost; files remain).

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-29 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GENERATED = ("report_export",)


def upgrade() -> None:
    op.add_column(
        "stored_files", sa.Column("scan_status", sa.String(length=20), server_default="pending_scan", nullable=False)
    )
    op.add_column("stored_files", sa.Column("scan_engine", sa.String(length=120), nullable=True))
    op.add_column("stored_files", sa.Column("scan_detail", sa.String(length=200), nullable=True))
    op.add_column("stored_files", sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("stored_files", sa.Column("scan_attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("stored_files", sa.Column("scan_next_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "scan_status",
        "stored_files",
        "scan_status IN ('pending_scan', 'scanning', 'clean', 'infected', 'scan_failed', 'quarantined', "
        "'not_required', 'not_scanned')",
    )
    op.create_index(
        "ix_stored_files_scan_due",
        "stored_files",
        ["scan_next_at"],
        unique=False,
        postgresql_where=sa.text("scan_status = 'pending_scan'"),
    )
    op.execute(
        sa.text("UPDATE stored_files SET scan_status = 'not_required' WHERE purpose = ANY(:p)").bindparams(
            p=list(GENERATED)
        )
    )


def downgrade() -> None:
    op.drop_index("ix_stored_files_scan_due", table_name="stored_files", postgresql_where=sa.text("scan_status = 'pending_scan'"))
    op.drop_constraint(op.f("ck_stored_files_scan_status"), "stored_files", type_="check")
    for col in ("scan_next_at", "scan_attempts", "scanned_at", "scan_detail", "scan_engine", "scan_status"):
        op.drop_column("stored_files", col)
