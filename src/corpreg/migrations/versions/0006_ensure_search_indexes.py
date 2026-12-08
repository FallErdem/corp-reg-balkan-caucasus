"""0005'in index'lerinin hepsinin kurulu olduğundan emin olur

0005'in ilk sürümü yalnız şirket adı index'lerini kuruyordu; kişi adı, kişi kimliği ve son değişiklikler
index'leri sonradan aynı migration'a eklendi. Veritabanı ilk sürümle 0005'e yükseltildiyse alembic 0005'i
uygulanmış saydığı için bu index'ler hiç kurulmaz (arayüzde kişi araması yavaşlar). Burada hepsi "yoksa kur"
biçiminde yeniden istenir: zaten kuruluysa hiçbir şey değişmez.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08
"""

from alembic import op

revision = '0006'
down_revision = '0005'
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
    op.execute("CREATE INDEX IF NOT EXISTS ix_officers_person_key ON officers (person_key)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_company_history_valid_to ON company_history (valid_to)")


def downgrade() -> None:
    # Index'ler 0005'e aittir; 0005'e geri dönüldüğünde yerinde kalmaları gerekir (0005'in downgrade'i siler).
    pass
