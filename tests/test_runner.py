"""Runner'ın uçtan uca davranışı: sahte bir ülke modülüyle (internet gerektirmez)."""

import httpx
from sqlalchemy import func, select

from corpreg.config import AppConfig, Settings
from corpreg.countries.base import CheckpointMark, CountryFetcher
from corpreg.db.models import Checkpoint, Company, Run
from corpreg.http import HttpClient
from corpreg.records import CompanyRecord
from corpreg.runner import run_country

SETTINGS = Settings(database_url="unused")
APP_CFG = AppConfig(defaults={"batch_size": 2})


def _http():
    return HttpClient(APP_CFG.for_country("XX"), transport=httpx.MockTransport(lambda r: httpx.Response(200)))


class PagedFetcher(CountryFetcher):
    """5 sayfa x 2 kayıt üretir; her sayfadan sonra checkpoint bırakır.
    fail_at verilirse o sayfada hata fırlatır (bağlantı kopması gibi)."""

    code = "RS"
    source_name = "test"

    def __init__(self, fail_at=None):
        self.fail_at = fail_at
        self.started_from = None

    def iter_full(self, ctx):
        start = (ctx.get_checkpoint("pages") or {}).get("next_page", 1)
        self.started_from = start
        for page in range(start, 6):
            if page == self.fail_at:
                raise ConnectionError("kaynak koptu")
            for i in range(2):
                yield CompanyRecord(country="RS", registration_number=f"{page}-{i}", source_name="test")
            yield CheckpointMark("pages", {"next_page": page + 1})
        yield CheckpointMark("pages", None)  # tarama bitti


def test_successful_run(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(), http=_http())
    assert r.status == "success" and r.stats["inserted"] == 10 and r.stats["fetched"] == 10
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Company)) == 10
        assert s.scalar(select(func.count()).select_from(Checkpoint)) == 0  # bitti -> silindi
        run = s.scalars(select(Run)).one()
        assert run.status == "success" and run.finished_at is not None


def test_failure_keeps_progress_and_resume_continues(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(fail_at=3), http=_http())
    assert r.status == "failed" and "kaynak koptu" in r.error
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Company)) == 4  # sayfa 1-2 yazıldı
        assert s.get(Checkpoint, ("RS", "pages")).state == {"next_page": 3}

    f = PagedFetcher()
    r2 = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=f, http=_http())
    assert r2.status == "success"
    assert f.started_from == 3  # sıfırdan değil, kaldığı yerden başladı
    assert r2.stats["inserted"] == 6
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Company)) == 10


def test_missing_country_module_fails_only_that_country(session_factory):
    r = run_country("AM", "incremental", SETTINGS, APP_CFG, session_factory)
    assert r.status == "failed" and "henüz yok" in r.error


def test_refresh_not_supported_is_reported(session_factory):
    r = run_country("RS", "refresh", SETTINGS, APP_CFG, session_factory, ids=["1"], fetcher=PagedFetcher(), http=_http())
    assert r.status == "failed" and "desteklemiyor" in r.error
