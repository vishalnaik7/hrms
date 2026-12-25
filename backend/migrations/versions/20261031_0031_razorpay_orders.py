"""razorpay orders

Phase 12. ``payments.provider_order_id`` binds a checkout to its Razorpay order; partial unique
indexes make order ids and provider payment ids unique per provider. The upgrade stops (changes
nothing) if existing rows already share a provider payment id.

Revision ID: 0031
Revises: 0030
Create Date: 2026-10-31 10:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0031'
down_revision: str | None = '0030'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    duplicates = op.get_bind().execute(
        sa.text(
            "SELECT count(*) FROM (SELECT provider, provider_payment_id FROM payments "
            "WHERE provider_payment_id IS NOT NULL GROUP BY 1, 2 HAVING count(*) > 1) d"
        )
    ).scalar()
    if duplicates:
        raise RuntimeError(f"{duplicates} provider payment ids are shared by several payments; resolve them first")
    op.add_column('payments', sa.Column('provider_order_id', sa.String(length=64), nullable=True))
    op.create_index(
        'uq_payments_provider_order',
        'payments',
        ['provider', 'provider_order_id'],
        unique=True,
        postgresql_where=sa.text('provider_order_id IS NOT NULL'),
    )
    op.create_index(
        'uq_payments_provider_payment',
        'payments',
        ['provider', 'provider_payment_id'],
        unique=True,
        postgresql_where=sa.text('provider_payment_id IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_payments_provider_payment', table_name='payments')
    op.drop_index('uq_payments_provider_order', table_name='payments')
    op.drop_column('payments', 'provider_order_id')
