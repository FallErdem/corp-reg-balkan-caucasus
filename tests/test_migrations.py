"""Migration ile kurulan şema, koddaki modellerle birebir aynı mı?"""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from corpreg.db.models import Base


def test_schema_matches_models(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"Modeller ile migration farklı: {diff}"
