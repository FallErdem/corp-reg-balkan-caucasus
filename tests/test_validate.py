"""Doğrulama özeti: bilinen sorunları taşıyan yapay kayıtlarla. Kaynaklara istek atılmaz."""

from datetime import date, datetime, timedelta, timezone

from typer.testing import CliRunner

import corpreg.cli as cli
from corpreg import validate as validation
from corpreg.db.models import Run
from corpreg.records import CompanyRecord, OfficerRecord
from corpreg.upsert import apply_batch
from corpreg.validate import ERROR, INFO, OK, WARN

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def rec(country="GE", reg="200000001", **kw) -> CompanyRecord:
    base = dict(country=country, registration_number=reg, legal_name="შპს ტესტი", legal_name_latin="Shps Testi",
                status="active", source_name="test")
    return CompanyRecord(**{**base, **kw})


def load(sf, records):
    with sf() as s:
        apply_batch(s, records, NOW)
        s.commit()


def checks(report) -> dict[str, validation.Check]:
    return {f"{c.group}/{c.name}": c for c in report.checks}


def test_clean_country_has_no_warnings(session_factory):
    load(session_factory, [rec(reg=f"20000000{i}", tax_id=f"20000000{i}", incorporation_date=date(2010, 1, i + 1))
                           for i in range(5)])
    with session_factory() as s:
        (r,) = validation.validate(s, ["GE"])
    assert r.total == 5 and r.worst in (OK, INFO)
    c = checks(r)
    assert c["Boş alanlar/Vergi no"].result == "%100,0 dolu"
    assert c["Biçim/Kayıt numarası"].level == OK


def test_detects_known_problems(session_factory):
    future = date.today() + timedelta(days=30)
    load(session_factory, [
        rec(reg="200000001", tax_id="200000001"),
        rec(reg="200000002", tax_id="12345", incorporation_date=future),          # bozuk vergi no, gelecek tarih
        rec(reg="256", tax_id="200000001"),                                       # eski biçim kayıt no, aynı vergi no
        rec(reg="200000004", legal_name="ÐžÐžÐž Ð¢ÐµÑÑ‚", legal_name_latin="OOO"),  # kodlama bozulması
        rec(reg="200000005", legal_name_latin="Shps ტესტი"),                      # çeviride kalan Gürcü harfi
        rec(reg="200000006", incorporation_date=date(1800, 1, 1),
            officers=[OfficerRecord(name="A", share_percent=60), OfficerRecord(name="B", share_percent=60)]),
    ])
    with session_factory() as s:
        (r,) = validation.validate(s, ["GE"])
    c = checks(r)
    assert c["Biçim/Vergi numarası"].level == ERROR and c["Biçim/Vergi numarası"].examples == [("GE:200000002", "12345")]
    assert c["Biçim/Kayıt numarası"].level == ERROR and c["Biçim/Kayıt numarası"].examples == [("GE:256", "256")]
    assert c["Tarih ve sayılar/Gelecekte kuruluş tarihi"].level == ERROR
    assert c["Tarih ve sayılar/1850 öncesi kuruluş tarihi"].level == WARN
    assert c["UTF-8 / alfabe/Kodlama bozulması: ad"].examples == [("GE:200000004", "ÐžÐžÐž Ð¢ÐµÑÑ‚")]
    assert c["UTF-8 / alfabe/Latin harfli adda Latin olmayan harf"].examples == [("GE:200000005", "Shps ტესტი")]
    dup = c["Mükerrer kayıtlar/Aynı vergi numarası birden çok kayıtta"]
    assert dup.result == "1 numara, 2 kayıt" and dup.examples == [("GE:200000001, GE:256", "200000001")]
    assert c["Tarih ve sayılar/Hisse toplamı %100'ü aşan şirket"].result == "1 şirket"
    assert validation.has_errors([r])


def test_mojibake_patterns_in_postgres(session_factory):
    # PostgreSQL'in de deseni Python'la aynı yorumladığını gerçek veritabanında sınar.
    bad = {"200000011": "ÐžÐžÐž",            # Kiril, ikinci karakter Windows-1252 işareti (ž)
           "200000012": "áƒ¨áƒžáƒ¡",         # Gürcü
           "200000013": "ÔµÕ¶ÕÕ",          # Ermeni
           "200000014": "Ã©cole",           # Latin aksanlı
           "200000015": "ad \ufffd bozuk"}  # yerine-koyma karakteri
    good = {"200000021": "ÖZEL ŞİRKET", "200000022": "«ԱԼՖԱ»", "200000023": "შპს ტესტი", "200000024": "Тест"}
    load(session_factory, [rec(reg=reg, legal_name=name) for reg, name in {**bad, **good}.items()])
    with session_factory() as s:
        (r,) = validation.validate(s, ["GE"])
    c = checks(r)["UTF-8 / alfabe/Kodlama bozulması: ad"]
    assert c.result == "5 kayıt"
    assert {rid for rid, _ in c.examples} == {f"GE:{reg}" for reg in bad}


def test_fields_missing_at_source_are_not_errors(session_factory):
    load(session_factory, [rec(country="RS", reg="12345678", legal_name="Тест", legal_name_latin="Test", city="Beograd")])
    with session_factory() as s:
        (r,) = validation.validate(s, ["RS"])
    c = checks(r)
    assert (c["Boş alanlar/Vergi no"].level, c["Boş alanlar/Vergi no"].note) == (INFO, "kaynakta yok")
    assert not validation.has_errors([r])


def test_core_field_below_threshold_warns(session_factory):
    load(session_factory, [rec(reg=f"20000000{i}", status=None if i < 2 else "active") for i in range(5)])
    with session_factory() as s:
        (r,) = validation.validate(s, ["GE"])
    assert checks(r)["Boş alanlar/Durum"].level == WARN


def test_run_health_and_coverage(session_factory):
    load(session_factory, [rec(country="AM", reg="264.110.0000001", tax_id="00000001",
                               legal_name="«ԱԼՖԱ»", legal_name_latin="«ALFA»")])
    with session_factory() as s:
        s.add(Run(country="AM", mode="full", status="success", started_at=NOW, finished_at=NOW,
                  stats={"fetched": 100, "skipped": 1, "am_coverage_ratio": 0.93}))
        s.commit()
        (r,) = validation.validate(s, ["AM"])
    c = checks(r)
    assert c["Çalıştırmalar/Kapsam tahmini (kontrol örneği)"].level == WARN  # %93 < %95
    assert c["Çalıştırmalar/Kapsam tahmini (kontrol örneği)"].result == "%93,0"
    assert c["Çalıştırmalar/Atlanan (bozuk) kayıt"].result == "1 / 101"
    assert c["Boş alanlar/Faaliyet kodu"].note == "kaynakta yok"


def test_markdown_is_readable_and_shows_values(session_factory):
    load(session_factory, [rec(reg=f"20000000{i}", tax_id="12345" if i == 2 else f"20000000{i}") for i in range(1, 4)])
    with session_factory() as s:
        reports = validation.validate(s, ["GE", "AM"])
    md = validation.format_markdown(reports, ["AM"])
    assert "## Gürcistan (GE)" in md and "| Ermenistan (AM) | – | veri yok |" in md
    assert "### Dikkat edilecekler" in md
    assert "  - `GE:200000002`: 12345" in md  # sorunlu kayıt değeriyle
    assert "**3 kayıt.**" in md


def test_one_failing_country_does_not_stop_the_others(session_factory, monkeypatch):
    load(session_factory, [rec(), rec(country="AM", reg="264.110.0000001", tax_id="00000001",
                                      legal_name="«ԱԼՖԱ»", legal_name_latin="«ALFA»")])
    real = validation.validate_country

    def flaky(session, country):
        if country == "GE":
            raise RuntimeError("beklenmedik veri")
        return real(session, country)

    monkeypatch.setattr(validation, "validate_country", flaky)
    with session_factory() as s:
        reports = validation.validate(s, ["GE", "AM"])
    ge, am = reports
    assert ge.error == "RuntimeError: beklenmedik veri" and ge.worst == ERROR
    assert am.total == 1 and am.error is None  # AM yine kontrol edildi
    assert "Kontrol çalıştırılamadı" in validation.format_markdown(reports, [])


def test_turkish_number_format():
    assert validation._num(1164125) == "1.164.125"
    assert validation._pct(998, 1000) == "%99,8"
    assert validation._pct(1, 100000) == "<%0,1"
    assert validation._pct(0, 10) == "%0,0"


def test_cli_writes_report_and_exit_code(session_factory, tmp_path, monkeypatch):
    load(session_factory, [rec(reg="200000002", tax_id="12345")])
    monkeypatch.setattr(cli, "_session_factory", lambda: session_factory)
    out = tmp_path / "samples" / "validation_summary.md"
    r = CliRunner().invoke(cli.app, ["validate", "--country", "GE", "--out", str(out)])
    assert r.exit_code == 1, r.output  # bozuk vergi numarası: HATA
    assert "Gürcistan (GE)" in r.output and out.read_text(encoding="utf-8").startswith("# Doğrulama Özeti")


def test_source_notes_downgrade_known_source_problems_only_where_declared(session_factory):
    # Gürcistan adreslerindeki "Â¿" kaynağın kendisinde var: UYARI + açıklama. Ermenistan'da böyle bir not yok: HATA.
    load(session_factory, [
        rec(reg="200000001", address_full="ქ. თბილისი / დეპოს Â¿13"),
        rec(reg="200000002", address_full="ქ. თბილისი / Â¿ 104"),
        rec(country="AM", reg="264.110.0000001", tax_id="00000001", legal_name="«ԱԼՖԱ»", legal_name_latin="«ALFA»",
            address_full="ԵՐԵՎԱՆ Â¿5"),
    ])
    with session_factory() as s:
        ge, am = validation.validate(s, ["GE", "AM"])
    g = checks(ge)["UTF-8 / alfabe/Kodlama bozulması: adres"]
    assert g.level == WARN and "kaynakta da böyle" in g.note and len(g.examples) == 2
    assert checks(am)["UTF-8 / alfabe/Kodlama bozulması: adres"].level == ERROR


def test_georgian_individual_registration_codes_are_valid(session_factory):
    load(session_factory, [rec(reg="200000001"), rec(reg="1001000003"), rec(reg="10001000010")])  # 9, 10, 11 hane
    with session_factory() as s:
        (r,) = validation.validate(s, ["GE"])
    assert checks(r)["Biçim/Kayıt numarası"].level == OK


def test_checkpoint_after_successful_run_is_not_reported_as_unfinished(session_factory):
    from corpreg.db.models import Checkpoint

    load(session_factory, [rec(country="RS", reg="12345678", legal_name="DOO TEST", legal_name_latin="DOO TEST")])
    with session_factory() as s:
        # RS dosya tarihini kalıcı checkpoint olarak tutar; başarılı çalıştırmadan sonra "yarım" sayılmamalı
        s.add(Checkpoint(country="RS", task="snapshot", state={"companies_date": "2026-12-01"}))
        s.add(Run(country="RS", mode="full", status="success", started_at=NOW, finished_at=NOW, stats={}))
        s.commit()
        (r,) = validation.validate(s, ["RS"])
        assert "Çalıştırmalar/Devam eden tarama" not in checks(r)

        s.add(Run(country="RS", mode="full", status="interrupted", started_at=NOW + timedelta(hours=1), stats={}))
        s.commit()
        (r,) = validation.validate(s, ["RS"])
        assert checks(r)["Çalıştırmalar/Devam eden tarama"].result == "snapshot"
