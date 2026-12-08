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


class FinalMarkFetcher(CountryFetcher):
    """3 kayıt, ardından final checkpoint; fail_after verilirse işaretten sonra hata fırlatır."""

    code = "RS"
    source_name = "test"

    def __init__(self, fail_after=False):
        self.fail_after = fail_after

    def iter_full(self, ctx):
        for i in range(3):
            yield CompanyRecord(country="RS", registration_number=str(i), source_name="test")
        yield CheckpointMark("snapshot", {"file_date": "2026-11-30"}, final=True)
        if self.fail_after:
            raise ConnectionError("son adımda koptu")


def test_final_checkpoint_saved_only_on_success(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory,
                    fetcher=FinalMarkFetcher(fail_after=True), http=_http())
    assert r.status == "failed"
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Company)) == 3  # kayıtlar korunur
        assert s.get(Checkpoint, ("RS", "snapshot")) is None  # ama iş bitmiş sayılmaz

    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=FinalMarkFetcher(), http=_http())
    assert r.status == "success"
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "snapshot")).state == {"file_date": "2026-11-30"}


def test_missing_country_module_fails_only_that_country(session_factory):
    # Modülü hiç olmayacak bir kod: gerçek ülkeler zamanla eklendiği için onlar kullanılmaz.
    r = run_country("XX", "incremental", SETTINGS, APP_CFG, session_factory)
    assert r.status == "failed" and "henüz yok" in r.error


def test_refresh_not_supported_is_reported(session_factory):
    r = run_country("RS", "refresh", SETTINGS, APP_CFG, session_factory, ids=["1"], fetcher=PagedFetcher(), http=_http())
    assert r.status == "failed" and "desteklemiyor" in r.error


# ---------------- Ekstra 1: kilit ve yarım kalan çalıştırmalar ----------------
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from corpreg.countries.base import SnapshotComplete
from corpreg.runner import lock_key


def test_concurrent_run_of_same_country_is_skipped(session_factory, engine):
    with engine.connect() as other:  # başka bir süreç RS'yi çalıştırıyormuş gibi kilidi tut
        assert other.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_key("RS")})
        r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(), http=_http())
        other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_key("RS")})
    assert r.status == "skipped" and "zaten devam ediyor" in r.error
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Company)) == 0
    # kilit bırakıldıktan sonra normal çalışır
    r2 = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(), http=_http())
    assert r2.status == "success"


def test_stale_running_rows_become_interrupted(session_factory):
    with session_factory() as s:
        s.add(Run(country="RS", mode="full", status="running", started_at=datetime.now(timezone.utc), stats={}))
        s.commit()
    run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(), http=_http())
    with session_factory() as s:
        statuses = sorted(s.scalars(select(Run.status)).all())
    assert statuses == ["interrupted", "success"]


# ---------------- Ekstra 2: kayıt bazında hata toleransı ----------------
class SometimesBroken(CountryFetcher):
    code = "RS"
    source_name = "test"

    def __init__(self, total=100, broken_every=None):
        self.total, self.broken_every = total, broken_every

    def iter_full(self, ctx):
        for i in range(self.total):
            broken = self.broken_every and i % self.broken_every == 0
            row = {"mb": "" if broken else str(i)}
            rec = ctx.safe_record(
                lambda: CompanyRecord(country="RS", registration_number=row["mb"], source_name="test"),
                source_id=str(i),
            )
            if rec:
                yield rec


def test_few_broken_records_are_skipped(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory,
                    fetcher=SometimesBroken(total=100, broken_every=50), http=_http())  # %2 bozuk
    assert r.status == "success"
    assert r.stats["skipped"] == 2 and r.stats["inserted"] == 98
    assert len(r.stats["error_samples"]) == 2 and r.stats["error_samples"][0]["source_id"] == "0"


def test_many_broken_records_fail_the_run(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory,
                    fetcher=SometimesBroken(total=100, broken_every=5), http=_http())  # %20 bozuk
    assert r.status == "failed" and "biçimi değişmiş" in r.error
    assert r.stats["inserted"] == 80  # sağlam kayıtlar yine de yazıldı


# ---------------- Ekstra 5: kaynakta görünmeyen kayıtlar ----------------
class SnapshotFetcher(CountryFetcher):
    """Her çalıştırmada verilen kayıt numaralarının tam listesini döndüren kaynak."""

    code = "RS"
    source_name = "test"

    def __init__(self, regs):
        self.regs = regs

    def iter_full(self, ctx):
        for reg in self.regs:
            yield CompanyRecord(country="RS", registration_number=reg, source_name="test")
        yield SnapshotComplete(ctx.run_started_at)


def _missing(session_factory):
    with session_factory() as s:
        return sorted(s.scalars(select(Company.registration_number).where(Company.missing_since.is_not(None))))


def test_records_dropped_from_source_are_marked_and_cleared(session_factory):
    regs = [str(i) for i in range(10)]
    run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs), http=_http())
    assert _missing(session_factory) == []

    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs[:8]), http=_http())
    assert r.stats["marked_missing"] == 2
    assert _missing(session_factory) == ["8", "9"]
    with session_factory() as s:
        assert s.get(Company, "RS:8").status is None  # durum değiştirilmez

    run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs), http=_http())
    assert _missing(session_factory) == []  # geri geldiler


def test_suspiciously_small_snapshot_does_not_mark(session_factory):
    regs = [str(i) for i in range(10)]
    run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs), http=_http())
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs[:2]), http=_http())
    assert r.stats.get("missing_marking_skipped") == 1
    assert _missing(session_factory) == []


def test_failed_run_does_not_mark_missing(session_factory):
    class FailAfterSnapshot(SnapshotFetcher):
        def iter_full(self, ctx):
            yield from super().iter_full(ctx)
            raise ConnectionError("koptu")

    regs = [str(i) for i in range(10)]
    run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=SnapshotFetcher(regs), http=_http())
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=FailAfterSnapshot(regs[:8]), http=_http())
    assert r.status == "failed" and _missing(session_factory) == []


# ---------------- Yarım kalan taramada atlanan kayıt oranı ----------------
class ResumableBroken(CountryFetcher):
    """Her kaydın %20'si bozuk; 10 kayıtta bir checkpoint bırakır, sonda SnapshotComplete üretir.
    Kaldığı yerden devam eder (AM ve GE gibi)."""

    code = "RS"
    source_name = "test"

    def iter_full(self, ctx):
        start = (ctx.get_checkpoint("scan") or {}).get("next", 0)
        for i in range(start, 100):
            row = {"mb": "" if i % 5 == 0 else str(i)}
            rec = ctx.safe_record(
                lambda: CompanyRecord(country="RS", registration_number=row["mb"], source_name="test"),
                source_id=str(i),
            )
            if rec:
                yield rec
            if (i + 1) % 10 == 0:
                yield CheckpointMark("scan", {"next": i + 1})
        yield SnapshotComplete(ctx.run_started_at)
        yield CheckpointMark("scan", None, final=True)


def test_skip_ratio_counts_the_whole_resumed_scan(session_factory):
    first = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=ResumableBroken(), http=_http())
    assert first.status == "failed" and "biçimi değişmiş" in first.error

    # İkinci deneme yalnız son adımı yapar (kayıt üretmez); oran önceki çalıştırmanın sayılarıyla hesaplanır
    second = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=ResumableBroken(), http=_http())
    assert second.status == "failed" and "20/100" in second.error
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "scan")) is not None  # tarama "bitti" sayılmadı


def test_skip_totals_are_cleared_after_success(session_factory):
    r = run_country("RS", "full", SETTINGS, APP_CFG, session_factory, fetcher=PagedFetcher(), http=_http())
    assert r.status == "success"
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Checkpoint)) == 0
