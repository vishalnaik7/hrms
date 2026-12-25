"""Phase 17: covering index for name-ordered lists that join employees

Query analysis (dev DB, company with 50,000 employees and 500k daily attendance rows, 31-day
range, page 10, ``EXPLAIN (ANALYZE, BUFFERS)``): ordering attendance records by date and
employee name made PostgreSQL fetch about 50,000 full employee rows (heap) just to read the
names, which took 199k buffers and 126 ms. With an index on ``employees (id)`` that also
carries the names, the page is chosen with index-only lookups and only the 50 rows shown are
loaded in full: 78 ms. Without the index, the same deferred-join query takes 115 ms.

Built ``CONCURRENTLY`` so it does not block writes on a live database (outside the migration
transaction). Existing data is unchanged.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-12 21:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "ix_employees_id_names"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON employees (id) INCLUDE (last_name, first_name)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
