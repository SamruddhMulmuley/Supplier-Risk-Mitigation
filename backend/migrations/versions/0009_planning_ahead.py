"""planning ahead: saved stress tests, actual restart dates for incident replay

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06 20:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('stress_tests',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('outage_days', sa.Integer(), nullable=False),
    sa.Column('targets', sa.JSON(), nullable=False),
    sa.Column('as_of', sa.Date(), nullable=False),
    sa.Column('results', sa.JSON(), nullable=False),
    sa.Column('created_by', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('incidents') as b:
        b.add_column(sa.Column('actual_restart_date', sa.Date(), nullable=True))
        b.add_column(sa.Column('closed_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('incident_sites') as b:
        b.add_column(sa.Column('actual_restart_date', sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('incident_sites') as b:
        b.drop_column('actual_restart_date')
    with op.batch_alter_table('incidents') as b:
        b.drop_column('closed_at')
        b.drop_column('actual_restart_date')
    op.drop_table('stress_tests')
