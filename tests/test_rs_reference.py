import os
import time

from rs_helpers import FakeApr, tabela_veza_xlsx

from corpreg.reference.rs_activities import (
    CACHE_NAME,
    KD2010,
    KD2025,
    load_reference,
    normalize_code,
    parse_tabela_veza,
)


def _ref(tmp_path):
    p = tmp_path / "t.xlsx"
    p.write_bytes(tabela_veza_xlsx())
    return parse_tabela_veza(p)


def test_normalize_code():
    assert normalize_code("01.11") == "0111"
    assert normalize_code("53.10") == "5310"
    assert normalize_code("") is None and normalize_code(None) is None
    assert normalize_code(1.1) is None  # sayı olarak gelen hücre güvenilmez (01.10 mu 1.1 mi?)


def test_parse_reads_both_sheets_and_cleans_names(tmp_path):
    ref = _ref(tmp_path)
    assert ref.kd2010["5310"] == "Поштанске активности јавног сервиса"
    assert ref.kd2025["5310"] == "Поштанске делатности универзалног услужног сервиса"
    assert ref.kd2025["0141"] == "Узгој музних крава"  # sondaki boşluk temizlendi
    assert ref.kd2025["0111"].endswith("уљарица")  # çift boşluk temizlendi
    assert "4100" in ref.only_kd2025 and "5610" in ref.only_kd2010


def test_default_scheme_is_decided_from_data(tmp_path):
    ref = _ref(tmp_path)
    assert ref.default_scheme(["5310", "4931", "4100"]) == KD2025  # 4100 yalnız KD2025'te var
    assert ref.default_scheme(["5310", "4931", "5610"]) == KD2010  # KD2025'e özgü kod yok


def test_resolve(tmp_path):
    ref = _ref(tmp_path)
    # iki listede de olan, anlamı farklı kod: dosyanın genel listesine göre çözülür
    assert ref.resolve("4931", KD2025) == (KD2025, "Редовни друмски превоз путника")
    assert ref.resolve("4931", KD2010) == (KD2010, "Градски и приградски копнени превоз путника")
    # yalnız bir listede olan kod: genel liste ne olursa olsun kesin
    assert ref.resolve("5610", KD2025) == (KD2010, "Делатности ресторана и покретних угоститељских објекта")
    assert ref.resolve("6210", KD2010) == (KD2025, "Делатности рачунарског програмирања")
    assert ref.resolve("9999", KD2025) == (None, None)
    assert ref.resolve(None, KD2025) == (None, None)


def test_load_downloads_then_uses_cache(tmp_path):
    fake = FakeApr()
    with fake.client() as http:
        assert load_reference(tmp_path, http) is not None
        assert load_reference(tmp_path, http) is not None
    assert sum(fake.calls.values()) == 1  # ikinci çağrı önbellekten
    assert (tmp_path / "reference" / CACHE_NAME).exists()


def test_stale_cache_is_refreshed(tmp_path):
    fake = FakeApr()
    with fake.client() as http:
        load_reference(tmp_path, http)
        cache = tmp_path / "reference" / CACHE_NAME
        old = time.time() - 31 * 24 * 3600
        os.utime(cache, (old, old))
        load_reference(tmp_path, http)
    assert sum(fake.calls.values()) == 2


def test_download_failure_falls_back_to_cache_or_none(tmp_path):
    fake = FakeApr()
    with fake.client() as http:
        fake.xlsx = None  # 404
        assert load_reference(tmp_path, http) is None  # önbellek de yok

        fake.xlsx = tabela_veza_xlsx()
        load_reference(tmp_path, http)
        cache = tmp_path / "reference" / CACHE_NAME
        old = time.time() - 31 * 24 * 3600
        os.utime(cache, (old, old))
        fake.xlsx = None
        assert load_reference(tmp_path, http) is not None  # eski kopya kullanıldı


def test_corrupt_download_does_not_overwrite_good_cache(tmp_path):
    fake = FakeApr()
    with fake.client() as http:
        load_reference(tmp_path, http)
        cache = tmp_path / "reference" / CACHE_NAME
        good = cache.read_bytes()
        old = time.time() - 31 * 24 * 3600
        os.utime(cache, (old, old))
        fake.xlsx = b"<html>bakim calismasi</html>"
        assert load_reference(tmp_path, http) is not None
        assert cache.read_bytes() == good
        assert not cache.with_name(cache.stem + ".download.xlsx").exists()
