"""practitioner polish: firm vs forecast demand, product margin, supplier compliance screening, sole source

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-08 09:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('suppliers') as b:
        b.add_column(sa.Column('compliance_status', sa.String(length=16), nullable=True))
        b.add_column(sa.Column('compliance_screened_on', sa.Date(), nullable=True))
        b.add_column(sa.Column('compliance_notes', sa.String(length=500), nullable=False, server_default=''))
    with op.batch_alter_table('parts') as b:
        b.add_column(sa.Column('sole_source', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    with op.batch_alter_table('demand_lines') as b:
        b.add_column(sa.Column('firm_qty', sa.Float(), nullable=True))
    with op.batch_alter_table('products') as b:
        b.add_column(sa.Column('margin_pct', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('products') as b:
        b.drop_column('margin_pct')
    with op.batch_alter_table('demand_lines') as b:
        b.drop_column('firm_qty')
    with op.batch_alter_table('parts') as b:
        b.drop_column('sole_source')
    with op.batch_alter_table('suppliers') as b:
        b.drop_column('compliance_notes')
        b.drop_column('compliance_screened_on')
        b.drop_column('compliance_status')
