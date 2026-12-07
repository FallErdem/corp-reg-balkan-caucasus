"""companies.activity_scheme ve yıllık finansallar (financials) tablosu

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('financials',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('record_id', sa.String(length=64), nullable=False),
    sa.Column('year', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('unit_multiplier', sa.Integer(), nullable=False),
    sa.Column('total_assets', sa.Numeric(), nullable=True),
    sa.Column('equity', sa.Numeric(), nullable=True),
    sa.Column('loss', sa.Numeric(), nullable=True),
    sa.Column('revenue', sa.Numeric(), nullable=True),
    sa.Column('net_profit', sa.Numeric(), nullable=True),
    sa.Column('net_loss', sa.Numeric(), nullable=True),
    sa.Column('employees', sa.Integer(), nullable=True),
    sa.Column('raw', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.ForeignKeyConstraint(['record_id'], ['companies.record_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('record_id', 'year')
    )
    op.create_index(op.f('ix_financials_record_id'), 'financials', ['record_id'], unique=False)
    op.add_column('companies', sa.Column('activity_scheme', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('companies', 'activity_scheme')
    op.drop_index(op.f('ix_financials_record_id'), table_name='financials')
    op.drop_table('financials')
