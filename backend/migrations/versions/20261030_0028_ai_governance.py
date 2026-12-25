"""ai governance

Phase 11. Per-company AI feature switches, monthly token quota and administrator-entered provider
prices (cost estimates only) on ``ai_settings``; ``ai_config_versions`` keeps every configuration
change with the prompt versions in force (no keys, prompts or request text). Row-level security on
the new table. Existing companies keep both features enabled (the Phase 10 behaviour).

Revision ID: 0028
Revises: 0027
Create Date: 2026-10-30 13:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0028'
down_revision: str | None = '0027'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> tuple[sa.Column, ...]:
    return (
        sa.Column('policy_answers_enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('assistant_actions_enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('monthly_token_quota', sa.Integer(), nullable=True),
        sa.Column('input_price_per_mtok', sa.Numeric(12, 4), nullable=True),
        sa.Column('output_price_per_mtok', sa.Numeric(12, 4), nullable=True),
        sa.Column('price_currency', sa.String(length=3), nullable=True),
        sa.Column('config_version', sa.Integer(), server_default='0', nullable=False),
        sa.Column('updated_by', sa.Uuid(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )


def upgrade() -> None:
    for column in _columns():
        op.add_column('ai_settings', column)
    op.create_foreign_key(
        op.f('fk_ai_settings_updated_by_users'), 'ai_settings', 'users', ['updated_by'], ['id'], ondelete='SET NULL'
    )
    op.create_table(
        'ai_config_versions',
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('prompt_versions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('changed_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ['changed_by'], ['users.id'], name=op.f('fk_ai_config_versions_changed_by_users'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['tenant_id'], ['tenants.id'], name=op.f('fk_ai_config_versions_tenant_id_tenants'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_config_versions')),
        sa.UniqueConstraint('tenant_id', 'version', name=op.f('uq_ai_config_versions_tenant_id_version')),
    )
    op.create_index(op.f('ix_ai_config_versions_tenant_id'), 'ai_config_versions', ['tenant_id'], unique=False)
    expr = (
        "(current_setting('app.scope', true) = 'system') "
        "OR (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    op.execute("ALTER TABLE ai_config_versions ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY rls_tenant ON ai_config_versions USING ({expr}) WITH CHECK ({expr})")


def downgrade() -> None:
    op.drop_index(op.f('ix_ai_config_versions_tenant_id'), table_name='ai_config_versions')
    op.drop_table('ai_config_versions')
    op.drop_constraint(op.f('fk_ai_settings_updated_by_users'), 'ai_settings', type_='foreignkey')
    for column in reversed(_columns()):
        op.drop_column('ai_settings', column.name)
