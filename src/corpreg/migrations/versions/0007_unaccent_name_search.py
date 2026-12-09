"""Ad aramasında işaretsiz yazım: "Cacak" yazınca "Čačak" da bulunur

Şirket ve kişi adı aramasında hem aranan metin hem ad PostgreSQL'in unaccent eklentisiyle işaretlerinden
arındırılıp karşılaştırılır (č/ć -> c, š -> s, ž -> z, đ -> d, ά -> α ...). Bunun hızlı olması için index'ler de
arındırılmış ad üzerine kurulur; eski (arındırılmamış) ad index'leri artık kullanılmadığı için kaldırılır.

unaccent index'te kullanılabilmesi için IMMUTABLE bir sarmalayıcı fonksiyon (f_unaccent) gerekir; sözlük adı
şemasıyla yazılır ki arama yolu (search_path) değişse de sonuç değişmesin.
Veri değişmez. Dolu bir veritabanında index'lerin kurulması birkaç dakika sürebilir.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09
"""

from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

INDEXES = [  # (yeni index, tablo, sütun, eski index)
    ("ix_companies_legal_name_unaccent_trgm", "companies", "legal_name", "ix_companies_legal_name_trgm"),
    ("ix_companies_legal_name_latin_unaccent_trgm", "companies", "legal_name_latin",
     "ix_companies_legal_name_latin_trgm"),
    ("ix_officers_name_unaccent_trgm", "officers", "name", "ix_officers_name_trgm"),
    ("ix_officers_name_latin_unaccent_trgm", "officers", "name_latin", "ix_officers_name_latin_trgm"),
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    # Eklentinin kurulu olduğu şema (genelde public) fonksiyonun içine sabit yazılır
    op.execute("""
        DO $do$
        DECLARE s text;
        BEGIN
            SELECT n.nspname INTO s FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = 'unaccent';
            EXECUTE format(
                'CREATE OR REPLACE FUNCTION f_unaccent(text) RETURNS text '
                'LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT '
                'AS $f$ SELECT %I.unaccent(%L::regdictionary, $1) $f$', s, s || '.unaccent');
        END
        $do$
    """)
    for new, table, column, old in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {new} ON {table} USING gin (f_unaccent({column}) gin_trgm_ops)")
        op.execute(f"DROP INDEX IF EXISTS {old}")


def downgrade() -> None:
    for new, table, column, old in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {old} ON {table} USING gin ({column} gin_trgm_ops)")
        op.execute(f"DROP INDEX IF EXISTS {new}")
    op.execute("DROP FUNCTION IF EXISTS f_unaccent(text)")
