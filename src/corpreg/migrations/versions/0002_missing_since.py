"""companies.missing_since: kaynakta artık görünmeyen kayıtlar

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('companies', sa.Column('missing_since', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_companies_missing_since'), 'companies', ['missing_since'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_companies_missing_since'), table_name='companies')
    op.drop_column('companies', 'missing_since')
