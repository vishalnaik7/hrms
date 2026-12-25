"""report formats

Phase 11. Report runs record their output format (CSV, Excel or PDF). Existing runs are CSV.

Revision ID: 0029
Revises: 0028
Create Date: 2026-10-30 14:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0029'
down_revision: str | None = '0028'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('report_runs', sa.Column('format', sa.String(length=5), server_default='csv', nullable=False))
    op.create_check_constraint(op.f('ck_report_runs_format'), 'report_runs', "format IN ('csv', 'xlsx', 'pdf')")


def downgrade() -> None:
    op.drop_constraint(op.f('ck_report_runs_format'), 'report_runs', type_='check')
    op.drop_column('report_runs', 'format')
