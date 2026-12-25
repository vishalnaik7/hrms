"""shared object storage: progress of moving local files to object storage

Phase 9. One row per stored file being copied from local disk to the S3-compatible store
(``python -m app.scripts.migrate_storage``). Row-level security as for every tenant-owned table.

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-29 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SYSTEM = "current_setting('app.scope', true) = 'system'"
TENANT = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "storage_migrations",
        sa.Column("stored_file_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'verified', 'failed', 'source_deleted')",
            name=op.f("ck_storage_migrations_status"),
        ),
        sa.ForeignKeyConstraint(
            ["stored_file_id"],
            ["stored_files.id"],
            name=op.f("fk_storage_migrations_stored_file_id_stored_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_storage_migrations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("stored_file_id", name=op.f("pk_storage_migrations")),
    )
    op.create_index("ix_storage_migrations_status", "storage_migrations", ["status"], unique=False)
    op.create_index(op.f("ix_storage_migrations_tenant_id"), "storage_migrations", ["tenant_id"], unique=False)
    op.execute("ALTER TABLE storage_migrations ENABLE ROW LEVEL SECURITY")
    expr = f"({SYSTEM}) OR ({TENANT})"
    op.execute(f"CREATE POLICY rls_tenant ON storage_migrations USING ({expr}) WITH CHECK ({expr})")


def downgrade() -> None:
    op.drop_table("storage_migrations")
