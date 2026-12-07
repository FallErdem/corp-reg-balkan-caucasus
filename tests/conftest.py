"""Ortak test hazırlıkları.

Veritabanı gerektiren testler ayrı bir TEST veritabanı kullanır:
- TEST_DATABASE_URL tanımlıysa o adres,
- değilse .env'deki bağlantının veritabanı adının sonuna "_test" eklenmiş hali
  (ör. corpreg -> corpreg_test). Bu veritabanı yoksa otomatik oluşturulur.

Testler bu veritabanındaki tabloları silip yeniden kurar; asıl veritabanınıza dokunulmaz.
PostgreSQL'e ulaşılamazsa veritabanı testleri atlanır (diğer testler yine çalışır).
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import OperationalError

from corpreg.config import Settings
from corpreg.db.models import Base
from corpreg.db.session import make_engine, make_session_factory, upgrade_schema


def _test_db_url() -> str:
    if os.environ.get("TEST_DATABASE_URL"):
        return os.environ["TEST_DATABASE_URL"]
    main = make_url(Settings().db_url)
    return main.set(database=f"{main.database}_test").render_as_string(hide_password=False)


def _ensure_database(url: str) -> None:
    target = make_url(url)
    if target.database == make_url(Settings().db_url).database and not os.environ.get("TEST_DATABASE_URL"):
        raise RuntimeError("Test veritabanı asıl veritabanıyla aynı olamaz")
    admin = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": target.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def engine():
    url = _test_db_url()
    try:
        _ensure_database(url)
    except OperationalError as e:
        pytest.skip(f"PostgreSQL'e bağlanılamadı ({e.orig}); 'docker compose up -d db' çalışıyor mu?")
    eng = make_engine(url)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    upgrade_schema(url)  # tabloları migration ile kurar (migration'ı da test etmiş oluruz)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    return make_session_factory(engine)
