"""Phase 17: make the employee-names covering index usable under row-level security

Follow-up to 0038 (which stays as applied). Re-analysis as the application role (``hrms_app``,
RLS on, tenant scope) showed the 0038 index ``employees (id) INCLUDE (last_name, first_name)``
is not used for index-only lookups by the application: the employees RLS policy also reads
``tenant_id``, which the index did not carry, so every joined row went back to the table.
Measured on the dev DB (company with 50,000 employees, 31-day range, page 10,
``EXPLAIN ANALYZE`` as ``hrms_app``): 155 ms with the 0038 index; 108-113 ms with
``employees (id) INCLUDE (tenant_id, last_name, first_name)`` (index-only scan). The analysis
done for 0038 had run as the table owner, which bypasses RLS.

The new index is built first, then the old one is dropped, both ``CONCURRENTLY`` (outside the
migration transaction) so writes are not blocked. Data is unchanged.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-12 23:40:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "ix_employees_id_names"
NEW = "ix_employees_id_tenant_names"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {NEW} ON employees (id) INCLUDE (tenant_id, last_name, first_name)"
        )
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {OLD}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {OLD} ON employees (id) INCLUDE (last_name, first_name)")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {NEW}")
