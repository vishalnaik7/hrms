"""workflow controls

Phase 11. Parallel approvers and escalation on workflow approval steps (``approver_index``,
``escalated_from_id``, statuses ``escalated``/``cancelled``) and run-level pause/resume/cancel
(``paused_from``, statuses ``paused``/``cancelled``). Existing rows keep ``approver_index = 0``,
so the new unique key is satisfied by every existing approval.

Downgrade refuses to run while paused/cancelled runs or parallel/escalated approvals exist,
rather than deleting them.

Revision ID: 0027
Revises: 0026
Create Date: 2026-10-30 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_RUN = "('queued', 'running', 'waiting_approval', 'waiting_until', 'succeeded', 'stopped', 'failed')"
NEW_RUN = OLD_RUN[:-1] + ", 'paused', 'cancelled')"
OLD_APPROVAL = "('pending', 'approved', 'rejected', 'expired')"
NEW_APPROVAL = OLD_APPROVAL[:-1] + ", 'escalated', 'cancelled')"


def upgrade() -> None:
    op.add_column("workflow_executions", sa.Column("paused_from", sa.String(length=20), nullable=True))
    op.drop_constraint(op.f("ck_workflow_executions_status"), "workflow_executions", type_="check")
    op.create_check_constraint(op.f("ck_workflow_executions_status"), "workflow_executions", f"status IN {NEW_RUN}")

    op.add_column(
        "workflow_approvals", sa.Column("approver_index", sa.SmallInteger(), server_default="0", nullable=False)
    )
    op.add_column("workflow_approvals", sa.Column("escalated_from_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_workflow_approvals_escalated_from_id_workflow_approvals"),
        "workflow_approvals",
        "workflow_approvals",
        ["escalated_from_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("uq_workflow_approvals_execution_id_step_index", "workflow_approvals", type_="unique")
    op.create_unique_constraint(
        op.f("uq_workflow_approvals_execution_id_step_index_approver_index"),
        "workflow_approvals",
        ["execution_id", "step_index", "approver_index"],
    )
    op.drop_constraint(op.f("ck_workflow_approvals_status"), "workflow_approvals", type_="check")
    op.create_check_constraint(op.f("ck_workflow_approvals_status"), "workflow_approvals", f"status IN {NEW_APPROVAL}")


def downgrade() -> None:
    conn = op.get_bind()
    blocking = conn.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM workflow_executions WHERE status IN ('paused', 'cancelled'))"
            " + (SELECT count(*) FROM workflow_approvals"
            "    WHERE approver_index <> 0 OR status IN ('escalated', 'cancelled'))"
        )
    ).scalar()
    if blocking:
        raise RuntimeError(
            f"{blocking} paused/cancelled runs or parallel/escalated approvals exist; "
            "resolve them before downgrading (nothing was changed)"
        )
    op.drop_constraint(op.f("ck_workflow_approvals_status"), "workflow_approvals", type_="check")
    op.create_check_constraint(op.f("ck_workflow_approvals_status"), "workflow_approvals", f"status IN {OLD_APPROVAL}")
    op.drop_constraint(
        op.f("uq_workflow_approvals_execution_id_step_index_approver_index"), "workflow_approvals", type_="unique"
    )
    op.create_unique_constraint(
        "uq_workflow_approvals_execution_id_step_index", "workflow_approvals", ["execution_id", "step_index"]
    )
    op.drop_constraint(
        op.f("fk_workflow_approvals_escalated_from_id_workflow_approvals"), "workflow_approvals", type_="foreignkey"
    )
    op.drop_column("workflow_approvals", "escalated_from_id")
    op.drop_column("workflow_approvals", "approver_index")
    op.drop_constraint(op.f("ck_workflow_executions_status"), "workflow_executions", type_="check")
    op.create_check_constraint(op.f("ck_workflow_executions_status"), "workflow_executions", f"status IN {OLD_RUN}")
    op.drop_column("workflow_executions", "paused_from")
