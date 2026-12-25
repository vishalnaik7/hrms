"""foreign key indexes

Phase 1 (production readiness) database audit: indexes for foreign keys and filters that had none
(no index contained the column at all), chosen where a lookup or a parent delete would otherwise
scan the child table — the Phase 14 tables, workflow approvals/executions by employee, survey
responses by respondent (department engagement scores), project tasks/activity/time entries and
policy acknowledgements. No data changes.

Built with ``CREATE INDEX CONCURRENTLY IF NOT EXISTS`` outside a transaction so that running it on
a live database does not block writes, and so a retry after an interrupted run is safe. Downgrade
drops exactly these indexes.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-06 20:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (index name, table, columns) — must match the Index() entries in app/models.
INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_employees_tenant_designation", "employees", ("tenant_id", "designation_id")),
    ("ix_performance_reviews_employee", "performance_reviews", ("tenant_id", "employee_id")),
    ("ix_goals_parent_goal_id", "goals", ("parent_goal_id",)),
    ("ix_improvement_plans_review_id", "improvement_plans", ("review_id",)),
    ("ix_engagement_action_plans_survey_id", "engagement_action_plans", ("survey_id",)),
    ("ix_survey_responses_respondent_employee_id", "survey_responses", ("respondent_employee_id",)),
    ("ix_workflow_approvals_employee", "workflow_approvals", ("tenant_id", "employee_id")),
    ("ix_workflow_approvals_escalated_from_id", "workflow_approvals", ("escalated_from_id",)),
    ("ix_workflow_executions_employee", "workflow_executions", ("tenant_id", "employee_id")),
    ("ix_tasks_parent_id", "tasks", ("parent_id",)),
    ("ix_project_activity_task_id", "project_activity", ("task_id",)),
    ("ix_time_entries_project_id", "time_entries", ("project_id",)),
    ("ix_policy_acknowledgements_policy_id", "policy_acknowledgements", ("policy_id",)),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, columns in INDEXES:
            op.execute(f'CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({", ".join(columns)})')


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _table, _columns in reversed(INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
