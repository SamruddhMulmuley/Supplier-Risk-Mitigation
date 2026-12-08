"""team and usability: comments, notifications, saved views, language and theme preferences

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07 18:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('language', sa.String(length=8), nullable=True))
        b.add_column(sa.Column('theme', sa.String(length=8), nullable=False, server_default='system'))
    op.create_table('comments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('entity_type', sa.String(length=16), nullable=False),
    sa.Column('entity_id', sa.Integer(), nullable=False),
    sa.Column('author', sa.String(length=64), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('mentions', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('edited_at', sa.DateTime(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(), nullable=True),
    sa.Column('deleted_by', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_comments_entity', 'comments', ['entity_type', 'entity_id'])
    op.create_table('notifications',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(length=64), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('actor', sa.String(length=64), nullable=False),
    sa.Column('comment_id', sa.Integer(), nullable=False),
    sa.Column('entity_type', sa.String(length=16), nullable=False),
    sa.Column('entity_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['comment_id'], ['comments.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_notifications_username'), 'notifications', ['username'])
    op.create_table('saved_views',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(length=64), nullable=False),
    sa.Column('page', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('params', sa.String(length=1000), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('username', 'page', 'name')
    )
    op.create_index(op.f('ix_saved_views_username'), 'saved_views', ['username'])


def downgrade() -> None:
    op.drop_index(op.f('ix_saved_views_username'), table_name='saved_views')
    op.drop_table('saved_views')
    op.drop_index(op.f('ix_notifications_username'), table_name='notifications')
    op.drop_table('notifications')
    op.drop_index('ix_comments_entity', table_name='comments')
    op.drop_table('comments')
    with op.batch_alter_table('users') as b:
        b.drop_column('theme')
        b.drop_column('language')
