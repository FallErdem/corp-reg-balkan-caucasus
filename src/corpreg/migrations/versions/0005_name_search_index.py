"""Arayüz için index'ler: şirket ve kişi adında arama, bağlantılı şirketler, son değişiklikler

Arayüzde şirket ve kişi adı "içinde geçen" bir metinle aranır (ILIKE '%metin%'). Normal index bunu hızlandıramaz;
PostgreSQL'in pg_trgm eklentisiyle kurulan GIN index'i hızlandırır. Veri değişmez, yalnız okuma hızlanır.
Dolu bir veritabanında index'lerin kurulması birkaç dakika sürebilir.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08
"""

from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX IF NOT EXISTS ix_companies_legal_name_trgm ON companies "
               "USING gin (legal_name gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_companies_legal_name_latin_trgm ON companies "
               "USING gin (legal_name_latin gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_officers_name_trgm ON officers USING gin (name gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_officers_name_latin_trgm ON officers USING gin (name_latin gin_trgm_ops)")
    op.create_index("ix_officers_person_key", "officers", ["person_key"])
    op.create_index("ix_company_history_valid_to", "company_history", ["valid_to"])


def downgrade() -> None:
    op.drop_index("ix_company_history_valid_to", "company_history")
    op.drop_index("ix_officers_person_key", "officers")
    op.execute("DROP INDEX IF EXISTS ix_officers_name_latin_trgm")
    op.execute("DROP INDEX IF EXISTS ix_officers_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_companies_legal_name_latin_trgm")
    op.execute("DROP INDEX IF EXISTS ix_companies_legal_name_trgm")
