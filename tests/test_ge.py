"""Gürcistan modülü uçtan uca: Geostat dışa aktarım biçiminde örnek CSV + sahte HTTP sunucusu.

İnternet gerektirmez. Örneklerin üçü gerçek kayıttır (kişisel e-posta çıkarıldı), ikisi yapaydır
(bireysel girişimci ve bilinmeyen alanlı kayıt; gerçek kişi bilgisi içermez).
"""

import csv
import io
import json
from collections import Counter
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from corpreg.backfills import backfill_ge_tax_id
from corpreg.config import AppConfig, Settings, SourceConfig
from corpreg.countries import ge
from corpreg.countries.base import FetchContext
from corpreg.countries.ge import EXPORT_FILE, GeorgiaFetcher, parse_people, tax_id_for
from corpreg.db.models import Checkpoint, Company, CompanyHistory, Officer
from corpreg.hashing import content_hash
from corpreg.http import HttpClient
from corpreg.runner import run_country

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ge" / "export.csv"
APP_CFG = AppConfig(defaults={"batch_size": 5})


class FakeGeostat:
    def __init__(self):
        text = FIXTURE.read_text(encoding="utf-8")
        reader = csv.reader(io.StringIO(text))
        self.header = next(reader)
        self.rows = list(reader)
        self.total: int | None = None  # None: satır sayısı kadar bildir
        self.calls: Counter = Counter()
        self.bom = False  # True: CSV yanıtları UTF-8 BOM ile başlar

    def csv_text(self, rows) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(self.header)
        w.writerows(rows)
        return buf.getvalue()

    def set(self, code: str, column: str, value: str) -> None:
        i = self.header.index(column)
        for r in self.rows:
            if r[0] == code:
                r[i] = value

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, request.url.params
        self.calls[path] += 1
        if path == "/api/documents/export":
            wanted = params.get("identificationNumber")
            rows = [r for r in self.rows if wanted is None or r[0] == wanted]
            return httpx.Response(200, content=(b"\xef\xbb\xbf" if self.bom else b"") + self.csv_text(rows).encode())
        if path == "/api/documents":
            total = len(self.rows) if self.total is None else self.total
            body = {"data": [], "pagination": {"limit": 1, "page": 1, "total": total, "totalPages": total}}
            return httpx.Response(200, content=json.dumps(body).encode())
        return httpx.Response(404)

    def client(self) -> HttpClient:
        cfg = SourceConfig(requests_per_minute=0, max_retries=1, backoff_base_seconds=0)
        return HttpClient(cfg, transport=httpx.MockTransport(self.handler), sleep=lambda s: None)


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def run(sf, settings, fake, mode="full", ids=None):
    with fake.client() as http:
        return run_country("GE", mode, settings, APP_CFG, sf, ids=ids, fetcher=GeorgiaFetcher(), http=http)


def get(sf, code) -> Company:
    with sf() as s:
        return s.get(Company, f"GE:{code}")


def officers(sf, code) -> list[tuple]:
    with sf() as s:
        rows = s.scalars(select(Officer).where(Officer.record_id == f"GE:{code}").order_by(Officer.id)).all()
        return [(o.role, o.name, o.name_latin, None if o.share_percent is None else float(o.share_percent)) for o in rows]


def count(sf, model) -> int:
    with sf() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_full_run_maps_records(session_factory, settings):
    fake = FakeGeostat()
    r = run(session_factory, settings, fake)
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 5 and r.stats["source_rows"] == 5
    assert r.stats["unknown_status"] == 1  # ISActive boş olan kayıt

    c = get(session_factory, "200248384")
    assert (c.legal_name, c.legal_name_latin) == ("შპს ერთიგონი", "Shps Ertigoni")
    assert c.legal_form == "შეზღუდული პასუხისმგებლობის საზოგადოება"
    assert (c.status, c.status_detail) == ("active", "აქტიური")
    assert c.incorporation_date == date(2007, 10, 31)
    assert (c.activity_code, c.activity_scheme) == ("62.01.0", "NACE2")
    assert c.activity_description == "კომპიუტერული დაპროგრამების საქმიანობები"
    assert c.city == "ქ. თბილისი"  # ilçe ("ნაძალადევის რაიონი") değil şehir
    assert c.address_full.startswith("საქართველო, თბილისი")
    assert c.source_url == "https://br.geostat.ge/?identificationNumber=200248384"
    assert c.source_name == "Geostat Business Register" and c.tax_id == "200248384"
    assert officers(session_factory, "200248384") == [
        ("ხელმძღვანელი", "ბესარიონი მოსეშვილი", "Besarioni Moseshvili", None),
        ("პარტნიორი", "ავთანდილ ტაბატაძე", "Avtandil Tabatadze", 50.0),
        ("პარტნიორი", "რევაზი მოსეშვილი", "Revazi Moseshvili", 50.0),
    ]

    ks = get(session_factory, "216297950")
    assert ks.city == "ქ. რუსთავი" and ks.status == "active"
    assert [o[1:] for o in officers(session_factory, "216297950") if o[0] == "პარტნიორი"] == [
        ("დავით კალანდაძე", "Davit Kalandadze", None),
        ("დავით კალანდაძე", "Davit Kalandadze", 100.0),
        ("სვეტლანა კალანდაძე", "Svetlana Kalandadze", None),
    ]
    assert get(session_factory, "216297790").status == "inactive"

    ie = get(session_factory, "100000001")
    assert ie.raw["Personal_no"] == "01000000001" and ie.legal_form == "ინდივიდუალური მეწარმე"
    assert ie.tax_id == "01000000001"  # bireysel girişimcide vergi no = kişisel numara

    unknown = get(session_factory, "256")
    assert unknown.tax_id is None  # 9 haneli değil: vergi numarası sayılmaz
    assert unknown.status == "unknown" and unknown.legal_form is None and unknown.city is None
    assert unknown.activity_code is None and unknown.activity_description is None and unknown.incorporation_date is None

    assert count(session_factory, Checkpoint) == 0  # tarama bitti, checkpoint silindi
    assert not (settings.data_dir / "ge" / EXPORT_FILE).exists()


def test_rerun_is_incremental_and_tracks_changes(session_factory, settings):
    fake = FakeGeostat()
    run(session_factory, settings, fake)

    r = run(session_factory, settings, fake, "incremental")
    assert r.status == "success" and r.stats["unchanged"] == 5 and r.stats["updated"] == 0
    assert count(session_factory, CompanyHistory) == 0

    fake.set("200248384", "ISActive", "არააქტიური")
    fake.rows = [row for row in fake.rows if row[0] != "256"]
    r = run(session_factory, settings, fake, "incremental")
    assert r.stats["updated"] == 1 and r.stats["marked_missing"] == 1
    assert get(session_factory, "200248384").status == "inactive"
    assert get(session_factory, "256").missing_since is not None
    with session_factory() as s:
        h = s.scalars(select(CompanyHistory)).one()
        assert h.record_id == "GE:200248384" and "status" in h.changed_fields


def test_incomplete_export_fails_and_writes_nothing(session_factory, settings):
    fake = FakeGeostat()
    fake.total = 5 + ge.MAX_MISSING_ROWS + 1  # dosyada 5 satır var, kaynak paydan fazlasını bildiriyor
    r = run(session_factory, settings, fake)
    assert r.status == "failed" and "eksik" in r.error
    assert count(session_factory, Company) == 0
    assert not (settings.data_dir / "ge" / EXPORT_FILE).exists()


def test_placeholder_dates_are_stored_as_unknown(session_factory, settings):
    fake = FakeGeostat()
    fake.set("216297950", "Init_Reg_date", "1917-01-01")
    fake.set("216297790", "Init_Reg_date", "1900-01-01")
    r = run(session_factory, settings, fake)
    assert r.stats["placeholder_incorporation_date"] == 2
    c = get(session_factory, "216297950")
    assert c.incorporation_date is None and c.raw["Init_Reg_date"] == "1917-01-01"  # orijinali raw'da
    assert get(session_factory, "216297790").incorporation_date is None


def test_small_shortfall_within_tolerance_is_accepted(session_factory, settings):
    fake = FakeGeostat()
    fake.total = 5 + ge.MAX_MISSING_ROWS  # sayımdan sonra birkaç kayıt çıkmış olabilir
    r = run(session_factory, settings, fake)
    assert r.status == "success", r.error


def test_changed_csv_format_fails_clearly(session_factory, settings):
    fake = FakeGeostat()
    fake.header[0] = "ID"
    r = run(session_factory, settings, fake)
    assert r.status == "failed" and "Legal_Code" in r.error


def test_interrupted_run_resumes_without_redownload(session_factory, settings, monkeypatch):
    fake = FakeGeostat()
    monkeypatch.setattr(ge, "CHECKPOINT_EVERY", 2)
    original = GeorgiaFetcher._to_record
    calls = {"n": 0}

    def flaky(self, ctx, row):
        calls["n"] += 1
        if calls["n"] == 4:
            raise KeyboardInterrupt  # Ctrl+C
        return original(self, ctx, row)

    monkeypatch.setattr(GeorgiaFetcher, "_to_record", flaky)
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, fake)
    assert count(session_factory, Company) == 2  # checkpoint'e kadar yazılanlar
    with session_factory() as s:
        assert s.get(Checkpoint, ("GE", "snapshot")).state["rows_done"] == 2
    assert fake.calls["/api/documents/export"] == 1

    monkeypatch.setattr(GeorgiaFetcher, "_to_record", original)
    r = run(session_factory, settings, fake)
    assert r.status == "success", r.error
    assert r.stats["resumed_from_row"] == 2 and r.stats["inserted"] == 3
    assert fake.calls["/api/documents/export"] == 1  # dosya yeniden indirilmedi
    assert r.stats["marked_missing"] == 0  # ilk denemede görülenler "kayıp" sayılmadı
    assert count(session_factory, Company) == 5


def test_refresh_ids_queries_each_code(session_factory, settings):
    fake = FakeGeostat()
    r = run(session_factory, settings, fake, "refresh", ids=["216297950", "999", "216297950"])
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 1 and r.stats["ids_not_found"] == 1
    assert fake.calls["/api/documents/export"] == 2  # tekrar eden kod bir kez sorgulanır
    assert get(session_factory, "216297950").legal_name == "კს კალანდაძე"


def test_parse_people():
    people = parse_people("ა ბ-50.0 /  გ დ /  ა ბ-50.0 / ე-ვ ზ-12.5", "პარტნიორი", with_share=True)
    assert [(p.name, p.share_percent) for p in people] == [("ა ბ", 50.0), ("გ დ", None), ("ე-ვ ზ", 12.5)]
    assert parse_people(None, "ხელმძღვანელი", with_share=False) == []
    assert parse_people("ა-ბ", "ხელმძღვანელი", with_share=False)[0].name == "ა-ბ"  # yöneticide pay yok


def test_parse_people_real_edge_cases():
    # Gerçek veriden: boşluksuz "/" adın parçasıdır, ayırıcı değildir
    people = parse_people("''ი/მ მაყვალა ბერიძე'' - 100", "პარტნიორი", with_share=True)
    assert [(p.name, p.share_percent) for p in people] == [("''ი/მ მაყვალა ბერიძე''", 100.0)]
    people = parse_people("ეისიდიაი/ვოკა (ACDI/VOCA)", "პარტნიორი", with_share=True)
    assert [p.name for p in people] == ["ეისიდიაი/ვოკა (ACDI/VOCA)"]
    people = parse_people("ა ბ-38.0 /  ალექსი ქარდავა (დაბ.: 5/04/1925წ.)-1.0", "პარტნიორი", with_share=True)
    assert [(p.name, p.share_percent) for p in people] == [("ა ბ", 38.0), ("ალექსი ქარდავა (დაბ.: 5/04/1925წ.)", 1.0)]
    # 100'den büyük sayı hisse değil, adın parçası
    for text in ("შპს ხიდი-2006", "მულტიკ-7777", "კახა ჯაფარიძე - 305"):
        (p,) = parse_people(text, "პარტნიორი", with_share=True)
        assert (p.name, p.share_percent) == (text, None)
    assert parse_people("ა ბ-100.0", "პარტნიორი", with_share=True)[0].share_percent == 100.0
    assert parse_people("ა ბ-0.0", "პარტნიორი", with_share=True)[0].share_percent == 0.0


@pytest.mark.parametrize(
    ("form", "code", "personal", "expected"),
    [
        ("შეზღუდული პასუხისმგებლობის საზოგადოება", "200248384", "", "200248384"),
        ("ინდივიდუალური მეწარმე", "01001000003", "01001000003", "01001000003"),
        ("ინდივიდუალური მეწარმე", "1001000003", "01001000003", "01001000003"),  # 10 haneli eski kod
        ("ინდივიდუალური მეწარმე", "345678901", "", "345678901"),  # kişisel numarası yok (ör. yabancı)
        ("ინდივიდუალური მეწარმე", "1001000003", "", None),  # ne 11 haneli kişisel no ne 9 haneli kod
        ("ინდივიდუალური მეწარმე", "345678901", "0100000000", "345678901"),  # 10 haneli kişisel no geçersiz
        ("გაურკვეველი", "14089408", "", None),  # yabancı sicil numarası
        ("შეზღუდული პასუხისმგებლობის საზოგადოება", "2002487845", "", None),
    ],
)
def test_tax_id_for(form, code, personal, expected):
    assert tax_id_for({"Legal_Form_ID": form, "Legal_Code": code, "Personal_no": personal}) == expected


def test_backfill_fills_tax_id_without_history(session_factory, engine, settings):
    """Eski kodla yazılmış kayıtlar (tax_id yok) tek seferde doldurulur, geçmişe satır yazılmaz."""
    fake = FakeGeostat()
    run(session_factory, settings, fake)
    # Eski kodun bıraktığı durumu canlandır: vergi no boş, özet de vergi no olmadan hesaplanmış
    fetcher = GeorgiaFetcher()
    ctx = FetchContext(country="GE", http=None, settings=settings, config=SourceConfig())
    with session_factory() as s:
        for c in s.scalars(select(Company)):
            rec = fetcher._to_record(ctx, c.raw)
            c.tax_id, c.content_hash = None, content_hash(rec.model_copy(update={"tax_id": None}))
        changed = s.get(Company, "GE:216297950")  # bu kaydın kaynağı "değişmiş" olsun
        changed.content_hash = "eski-ozet"
        s.commit()

    with engine.begin() as conn:
        stats = backfill_ge_tax_id(conn)
    assert stats["updated"] == 3 and stats["no_tax_id"] == 1 and stats["skipped_hash_mismatch"] == 1
    assert get(session_factory, "200248384").tax_id == "200248384"
    assert get(session_factory, "216297950").tax_id is None  # özeti tutmayana dokunulmadı
    assert count(session_factory, CompanyHistory) == 0

    r = run(session_factory, settings, fake, "incremental")
    assert r.status == "success" and r.stats["unchanged"] == 4 and r.stats["updated"] == 1



def test_refresh_ids_handles_bom(session_factory, settings):
    """Tek kayıt tazelemede yanıt BOM ile başlarsa da sütun adları doğru okunmalı (tam taramadaki gibi)."""
    fake = FakeGeostat()
    fake.bom = True
    r = run(session_factory, settings, fake, "refresh", ids=["216297950"])
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 1 and "ids_not_found" not in r.stats
