"""Sırbistan modülü uçtan uca: gerçek APR verisinden alınmış örnekler + sahte HTTP sunucusu.

İnternet gerektirmez. Runner üzerinden çalıştırıldığı için veritabanı yazımı, checkpoint,
geçmiş ve "kaynakta görünmeyen" işaretlemesi de birlikte test edilir.
"""

import os
from datetime import date

import pytest
from rs_helpers import FakeApr
from sqlalchemy import func, select

from corpreg.config import AppConfig, Settings
from corpreg.countries.rs import COMPANIES_URL, FINANCIALS_URL, SerbiaFetcher
from corpreg.db.models import Checkpoint, Company, CompanyHistory, Financial
from corpreg.reference.rs_activities import TABELA_VEZA_URL
from corpreg.runner import run_country

APP_CFG = AppConfig(defaults={"batch_size": 5})


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def run(sf, settings, fake, mode="full", ids=None):
    with fake.client() as http:
        return run_country("RS", mode, settings, APP_CFG, sf, ids=ids, fetcher=SerbiaFetcher(), http=http)


def get(sf, mb) -> Company:
    with sf() as s:
        c = s.get(Company, f"RS:{mb}")
        c.financials  # ilişkiyi yükle  # noqa: B018
        return c


def count(sf, model) -> int:
    with sf() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_full_run_maps_real_records_correctly(session_factory, settings):
    fake = FakeApr()
    r = run(session_factory, settings, fake)
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 13
    assert r.stats["financials_without_company"] == 1  # 17005944 şirket listesinde yok
    assert "activity_reference_unavailable" not in r.stats
    assert count(session_factory, Financial) == 11

    posta = get(session_factory, "07461429")
    assert posta.legal_name == "ПОШТА СРБИЈЕ ДРУШТВО С ОГРАНИЧЕНОМ ОДГОВОРНОШЋУ, БЕОГРАД"
    assert posta.legal_name_latin == "POŠTA SRBIJE DRUŠTVO S OGRANIČENOM ODGOVORNOŠĆU, BEOGRAD"
    assert (posta.status, posta.status_detail) == ("active", "Активан")
    assert posta.incorporation_date == date(1989, 12, 28)
    assert posta.city == "ПАЛИЛУЛА (БЕОГРАД)" and posta.tax_id is None and posta.address_full is None
    assert (posta.activity_code, posta.activity_scheme) == ("5310", "KD2025")
    assert posta.activity_description == "Поштанске делатности универзалног услужног сервиса"
    assert posta.source_url == COMPANIES_URL and posta.raw["SifraOpstine"] == "70203"
    [fin] = posta.financials
    assert (fin.year, fin.currency, fin.unit_multiplier) == (2025, "RSD", 1000)
    assert (float(fin.revenue), float(fin.net_profit), fin.employees) == (38300605, 1836786, 13509)

    # henüz çevrilmemiş KD2010 kodu -> KD2010 listesinden
    cig = get(session_factory, "17147706")
    assert (cig.activity_scheme, cig.activity_description) == (
        "KD2010", "Делатности ресторана и покретних угоститељских објекта")
    # iki listede de olan ama anlamı farklı kod -> dosyanın genel listesi (KD2025)
    assert get(session_factory, "17004999").activity_description == "Редовни друмски превоз путника"

    # durum eşlemesi
    assert get(session_factory, "17004999").status == "bankruptcy"
    assert get(session_factory, "17006622").status == "liquidation"
    forced = get(session_factory, "17012142")
    assert (forced.status, forced.status_detail) == ("liquidation", "У принудној ликвидацији")

    # transliterasyon: Latin içine karışmış Kiril "А" ve karışık alfabeli ad
    assert get(session_factory, "17005235").legal_name_latin == (
        "PROIZVODNO TRGOVINSKO PREDUZEĆE LISA PRODUKT DOO, LISA")
    assert get(session_factory, "17136941").legal_name_latin == "LabCore d.o.o. Beograd"

    # finans verisi olmayan şirket
    assert get(session_factory, "20013010").financials == []

    with session_factory() as s:
        cp = s.get(Checkpoint, ("RS", "snapshot")).state
    assert cp == {"companies_date": "2026-11-30", "financials_date": "2026-11-30"}


def test_incremental_skips_download_when_source_unchanged(session_factory, settings):
    fake = FakeApr()
    run(session_factory, settings, fake, "full")
    fake.calls.clear()

    r = run(session_factory, settings, fake, "incremental")
    assert r.status == "success" and r.stats["source_unchanged"] == 1
    assert r.stats["fetched"] == 0
    # iki dosyanın da yalnız ilk birkaç KB'ı okundu, tamamı indirilmedi, referans da önbellekten
    assert fake.calls[COMPANIES_URL] == 1 and fake.calls[FINANCIALS_URL] == 1
    assert fake.calls[TABELA_VEZA_URL] == 0


def test_incremental_detects_financials_only_update(session_factory, settings):
    fake = FakeApr()
    run(session_factory, settings, fake, "full")
    fake.financial["DatumPreseka"] = "2026-12-15"  # yalnız finans dosyası yenilendi
    fake.financial["Podaci"]["07461429"]["ProsecanBrojZaposlenih"] = 13600
    r = run(session_factory, settings, fake, "incremental")
    assert "source_unchanged" not in r.stats and r.stats["updated"] == 1
    assert get(session_factory, "07461429").financials[0].employees == 13600


def test_incremental_with_new_snapshot_updates_marks_missing_and_keeps_old_years(session_factory, settings):
    fake = FakeApr()
    run(session_factory, settings, fake, "full")

    fake.companies["DatumPreseka"] = fake.financial["DatumPreseka"] = "2026-12-31"
    del fake.companies["Podaci"]["20013010"]  # kaynaktan düştü
    fake.companies["Podaci"]["17003313"]["NazivStatus"] = "У ликвидацији"
    posta_fin = dict(fake.financial["Podaci"]["07461429"], GodinaFi=2026, UkupniPrihodi=40000000)
    fake.financial["Podaci"]["07461429"] = posta_fin

    r = run(session_factory, settings, fake, "incremental")
    assert r.status == "success", r.error
    assert r.stats["updated"] == 2 and r.stats["unchanged"] == 10 and r.stats["inserted"] == 0
    assert r.stats["marked_missing"] == 1

    assert get(session_factory, "20013010").missing_since is not None
    assert get(session_factory, "17003313").status == "liquidation"
    years = [(f.year, float(f.revenue)) for f in get(session_factory, "07461429").financials]
    assert years == [(2025, 38300605), (2026, 40000000)]  # eski yıl korundu

    with session_factory() as s:
        changed = {h.record_id: set(h.changed_fields) for h in s.scalars(select(CompanyHistory))}
        cp = s.get(Checkpoint, ("RS", "snapshot")).state
    assert changed["RS:17003313"] >= {"status", "status_detail", "raw"}
    assert changed["RS:07461429"] == {"financials"}
    assert cp["companies_date"] == "2026-12-31"


def test_refresh_ids_processes_only_requested(session_factory, settings):
    fake = FakeApr()
    r = run(session_factory, settings, fake, "refresh", ids=["7461429", "99999999"])  # baştaki 0 yazılmamış
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 1 and r.stats["ids_not_found"] == 1
    assert count(session_factory, Company) == 1
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "snapshot")) is None  # tazeleme tam tarama sayılmaz
    assert "marked_missing" not in r.stats


def test_missing_reference_without_cache_fails_the_run_without_writes(session_factory, settings):
    # Tablo yoksa faaliyet adları boş yazılırdı; tablo sonradan gelince tüm kayıtlar "değişmiş"
    # görünüp gereksiz geçmiş kaydı oluşurdu. Bu yüzden çalıştırma hiçbir şey yazmadan durur.
    fake = FakeApr()
    fake.xlsx = None
    r = run(session_factory, settings, fake)
    assert r.status == "failed" and "faaliyet sınıflandırma tablosu" in r.error
    assert count(session_factory, Company) == 0
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "snapshot")) is None


def test_reference_download_failure_uses_cached_copy(session_factory, settings):
    fake = FakeApr()
    assert run(session_factory, settings, fake).status == "success"  # tablo önbelleğe alındı
    cache = settings.data_dir / "reference"
    for f in cache.iterdir():  # önbellek eskimiş olsun -> yeniden indirmeyi denesin
        os.utime(f, (0, 0))
    fake.xlsx = None
    fake.companies["DatumPreseka"] = fake.financial["DatumPreseka"] = "2026-12-31"
    r = run(session_factory, settings, fake, "incremental")
    assert r.status == "success", r.error
    assert r.stats["updated"] == 0 and r.stats["unchanged"] == 13  # sahte değişiklik yok


def test_failed_run_does_not_save_snapshot_date_so_next_incremental_retries(session_factory, settings, monkeypatch):
    import corpreg.runner as runner_mod

    monkeypatch.setattr(runner_mod, "MIN_RECORDS_FOR_SKIP_CHECK", 1)  # örnek dosya 13 kayıt
    fake = FakeApr()
    good = fake.snapshot()
    for mb in ("17002635", "17003313"):  # 2/13 kayıt bozuk: %5 eşiğini aşar
        del fake.companies["Podaci"][mb]["PoslovnoIme"]
    r = run(session_factory, settings, fake, "full")
    assert r.status == "failed" and "Atlanan kayıt oranı" in r.error
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "snapshot")) is None  # dosya "işlendi" sayılmadı

    fake.companies, fake.financial = good  # aynı tarihli dosya, bu kez düzgün
    r = run(session_factory, settings, fake, "incremental")
    assert "source_unchanged" not in r.stats  # atlanmadı, yeniden işlendi
    assert r.status == "success" and r.stats["inserted"] == 2
    with session_factory() as s:
        assert s.get(Checkpoint, ("RS", "snapshot")) is not None


def test_financials_endpoint_down_fails_the_run_without_partial_writes(session_factory, settings):
    fake = FakeApr()
    fake.status[FINANCIALS_URL] = 503
    r = run(session_factory, settings, fake)
    assert r.status == "failed" and "503" in r.error
    assert count(session_factory, Company) == 0
    assert fake.calls[TABELA_VEZA_URL] == 0


def test_bad_records_are_skipped_and_unknown_status_is_flagged(session_factory, settings):
    fake = FakeApr()
    del fake.companies["Podaci"]["17002635"]["PoslovnoIme"]  # bozuk kayıt
    fake.companies["Podaci"]["17003313"]["NazivStatus"] = "Нешто ново"
    r = run(session_factory, settings, fake)
    assert r.status == "success", r.error
    assert r.stats["skipped"] == 1 and r.stats["inserted"] == 12
    assert r.stats["error_samples"][0]["source_id"] == "17002635"
    assert r.stats["unknown_status"] == 1
    c = get(session_factory, "17003313")
    assert (c.status, c.status_detail) == ("unknown", "Нешто ново")


def test_unexpected_response_shape_fails_clearly(session_factory, settings):
    fake = FakeApr()
    fake.companies = {"hata": "bakım"}
    r = run(session_factory, settings, fake)
    assert r.status == "failed" and "Podaci" in r.error
