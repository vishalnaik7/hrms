"""Phase 20, batch 1: row-level security on ``encryption_rotation_failures``.

The failures of a key rotation record the company a row belongs to (``tenant_id``), so the table is
held to the project rule that every table with ``tenant_id`` has row-level security (found by the
full test suite after 0046). Policy, as for other mixed tables: the system scope (the rotation
worker) sees everything, a company sees only its own rows (none are ever served to companies),
and the platform scope sees rows without a company. The platform console reads a run's failures
through a named, reviewed elevation (``encryption_rotation_service.run_detail``).

No data changes. Downgrade drops the policy and disables RLS on this table only.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "encryption_rotation_failures"
SYSTEM = "current_setting('app.scope', true) = 'system'"
TENANT = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
PLATFORM = "current_setting('app.scope', true) = 'platform'"
POLICY = f"({SYSTEM}) OR ({TENANT}) OR ({PLATFORM} AND tenant_id IS NULL)"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY rls_tenant ON {TABLE} USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS rls_tenant ON {TABLE}")
    op.execute(f"ALTER TABLE {TABLE} DISABLE ROW LEVEL SECURITY")
