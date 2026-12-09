"""Web arayüzü ve JSON API: yapay kayıtlarla. Kaynaklara istek atılmaz."""

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from corpreg.db.models import Run
from corpreg.records import CompanyRecord, OfficerRecord
from corpreg.upsert import apply_batch
from corpreg.web import queries
from corpreg.web.app import create_app

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
GIORGI = OfficerRecord(name="გიორგი ბერიძე", name_latin="Giorgi Beridze", role="დირექტორი", share_percent=50)


def rec(reg, country="GE", **kw) -> CompanyRecord:
    base = dict(country=country, registration_number=reg, legal_name="შპს ალფა", legal_name_latin="Shps Alfa",
                status="active", source_name="test", source_url=f"https://example.test/{reg}")
    return CompanyRecord(**{**base, **kw})


def load(sf, records, now=NOW):
    with sf() as s:
        apply_batch(s, records, now)
        s.commit()


@pytest.fixture
def client(session_factory, tmp_path):
    queries.clear_stats_cache()
    alfa = dict(tax_id="200000001", legal_form="შპს", incorporation_date=date(2010, 5, 1), city="ქ. თბილისი",
                officers=[GIORGI, OfficerRecord(name="შპს ბეტა", role="პარტნიორი", is_legal_entity=True)])
    load(session_factory, [
        rec("200000001", **alfa),
        rec("200000002", legal_name="შპს ბეტა", legal_name_latin="Shps Beta", legal_form="შპს", status="inactive",
            incorporation_date=date(1985, 1, 1), city="ქ. ბათუმი", officers=[GIORGI]),
        rec("200000003", legal_name="სს გამა 100%", legal_name_latin="Ss Gama 100%", legal_form="სს",
            incorporation_date=date(2020, 7, 7), city="ქ. თბილისი", tax_id="200000001"),
        rec("12345678", country="RS", legal_name="DOO ALFA TRADE", legal_name_latin="DOO ALFA TRADE"),
    ])
    load(session_factory, [rec("200000001", **{**alfa, "status": "liquidation"})], NOW + timedelta(days=1))
    with session_factory() as s:
        s.add(Run(country="GE", mode="full", status="success", started_at=NOW, finished_at=NOW + timedelta(minutes=36),
                  stats={"inserted": 3, "updated": 0, "unchanged": 0, "source_rows": 3}))
        s.commit()
    report = tmp_path / "validation_summary.md"
    report.write_text("# Doğrulama Özeti\n\n| Ülke | Kayıt |\n|---|---:|\n| Gürcistan (GE) | 3 |\n", encoding="utf-8")
    yield TestClient(create_app(session_factory, report_path=report))
    queries.clear_stats_cache()


def ids(rows):
    return [c.record_id for c in rows]


def test_overview_shows_cards_charts_and_totals(client):
    html = client.get("/").text
    assert "Gürcistan" in html and "Sırbistan" in html
    assert 'data-tooltip="Tasfiyede: 1"' in html  # durum dağılımı
    assert 'data-tooltip="&lt;1990: 1"' in html and 'data-tooltip="2010: 1"' in html  # kuruluş yılı grafiği
    # hukuki tür ve şehir: üstte Latin, altta yerel yazım; hukuki türde Türkçe anlam (labels.py)
    assert ">K. Tbilisi</a>" in html and "ქ. თბილისი" in html and "başarılı" in html and "veri yok" in html


@pytest.mark.parametrize("q, expected", [
    ("ალფა", ["GE:200000001"]),                      # yerel yazım
    ("alfa", ["GE:200000001", "RS:12345678"]),       # Latin, büyük/küçük harf fark etmez
    ("200000001", ["GE:200000001", "GE:200000003"]),  # kayıt numarası ya da vergi numarası tam eşleşme
    ("12345678", ["RS:12345678"]),
    ("100%", ["GE:200000003"]),                      # % joker sayılmaz
    ("00000", []),                                   # numarada "içinde geçen" değil, tam eşleşme
])
def test_search_by_name_and_number(session_factory, client, q, expected):
    with session_factory() as s:
        result = queries.search_companies(s, q=q)
    assert sorted(ids(result.rows)) == expected and result.total == len(expected)


def test_advanced_filters_and_sorting(session_factory, client):
    with session_factory() as s:
        def find(**kw):
            return ids(queries.search_companies(s, **kw).rows)
        assert find(country="GE", legal_form="შპს") == ["GE:200000001", "GE:200000002"]
        assert find(city="თბილის") == ["GE:200000001", "GE:200000003"]
        assert find(year_from=2000, year_to=2015) == ["GE:200000001"]
        assert find(country="GE", sort="yeni") == ["GE:200000003", "GE:200000001", "GE:200000002"]
        assert find(status="inactive") == ["GE:200000002"]
        assert queries.search_companies(s, q="al").message.startswith("Ad araması için en az 3")
        assert queries.legal_forms(s, "GE") == [("GE", "შპს", 2), ("GE", "სს", 1)]
        # şehir filtresi Latin ve yerel yazımla çalışır
        assert queries.matching_cities(s, "tbilisi") == queries.matching_cities(s, "თბილის") == ["ქ. თბილისი"]
        assert find(city="Tbilisi") == ["GE:200000001", "GE:200000003"] and find(city="yok-boyle-sehir") == []


def test_search_page_paging_and_empty_year_box(client, monkeypatch):
    monkeypatch.setattr(queries, "PAGE_SIZE", 2)
    html = client.get("/arama", params={"country": "GE", "year_from": "", "year_to": ""}).text  # boş kutu hata vermez
    assert "3</strong>" in html and "sayfa=2" in html and 'href="/sirket/GE:200000001"' in html
    assert client.get("/arama", params={"country": "GE", "sayfa": 2}).text.count('href="/sirket/') == 1


def test_download_csv_and_json(client):
    resp = client.get("/arama/indir", params={"q": "alfa"})
    assert resp.headers["content-disposition"].endswith('"arama.csv"') and resp.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert sorted(r["record_id"] for r in rows) == ["GE:200000001", "RS:12345678"]
    data = client.get("/arama/indir", params={"q": "alfa", "country": "GE", "format": "json"}).json()
    assert data == [{"record_id": "GE:200000001", "country": "GE", "registration_number": "200000001",
                     "tax_id": "200000001", "legal_name": "შპს ალფა", "legal_name_latin": "Shps Alfa",
                     "legal_form": "შპს", "status": "liquidation", "incorporation_date": "2010-05-01",
                     "city": "ქ. თბილისი"}]


def test_company_page_history_and_related(client):
    html = client.get("/sirket/GE:200000001").text
    assert "შპს ალფა" in html and "Giorgi Beridze" in html and "https://example.test/200000001" in html
    assert '<td class="old">Aktif</td><td class="new">Tasfiyede</td>' in html  # geçmiş: aktif -> tasfiyede
    assert "Aynı vergi numarası" in html and 'href="/sirket/GE:200000003"' in html
    assert "1 şirket" in html and 'href="/sirket/GE:200000002"' in html  # aynı kişinin diğer şirketi
    assert "Sicilde:" in html  # tüzel kişi ortak "შპს ბეტა" sicildeki şirkete bağlandı
    missing = client.get("/sirket/GE:999")
    assert missing.status_code == 404 and "bulunamadı" in missing.text


def test_name_search_ignores_diacritics(session_factory, client):
    load(session_factory, [rec("87654321", country="RS", legal_name="ČAČAK ŠPED DOO", legal_name_latin="ČAČAK ŠPED DOO",
                               officers=[OfficerRecord(name="Đorđe Šćekić", name_latin="Đorđe Šćekić",
                                                       role="direktor")])])
    with session_factory() as s:
        for q in ("cacak sped", "Čačak", "CACAK"):
            assert ids(queries.search_companies(s, q=q).rows) == ["RS:87654321"], q
        people, _ = queries.search_people(s, "dorde scekic")
        assert [p["name"] for p in people] == ["Đorđe Šćekić"]
        assert sorted(ids(queries.search_companies(s, q="alfa").rows)) == ["GE:200000001", "RS:12345678"]


def test_people_search_groups_by_person(session_factory, client):
    with session_factory() as s:
        people, message = queries.search_people(s, "beridze")
        assert message is None and len(people) == 1
        assert sorted(x["company"].record_id for x in people[0]["companies"]) == ["GE:200000001", "GE:200000002"]
        assert queries.search_people(s, "be")[1].startswith("Kişi araması için en az 3")
    assert "Giorgi Beridze" in client.get("/kisiler", params={"q": "გიორგი"}).text


def test_changes_and_runs_pages(client):
    changes = client.get("/degisiklikler").text
    assert 'href="/sirket/GE:200000001"' in changes and "Durum" in changes
    assert 'href="/sirket/GE:200000001"' not in client.get("/degisiklikler", params={"alan": "city"}).text
    runs = client.get("/taramalar").text
    assert "tam tarama" in runs and "36 dk 0 sn" in runs and "source_rows" in runs


def test_validation_report_page(client, session_factory, tmp_path):
    assert "<table>" in client.get("/dogrulama").text
    missing = TestClient(create_app(session_factory, report_path=tmp_path / "yok.md"))
    assert "corpreg validate" in missing.get("/dogrulama").text


def test_json_api(client):
    found = client.get("/api/companies", params={"q": "alfa", "country": "GE"}).json()
    assert found["total"] == 1 and found["items"][0]["record_id"] == "GE:200000001"
    doc = client.get("/api/companies/GE:200000001").json()
    assert doc["officers"][0]["share_percent"] == 50 and doc["status"] == "liquidation"
    (change,) = doc["history"]
    assert change["changes"] == [{"field": "status", "old": "active", "new": "liquidation"}]
    status = {r["country"]: r for r in client.get("/api/status").json()}
    assert status["GE"]["total"] == 3 and status["GE"]["statuses"]["liquidation"] == 1
    stats = client.get("/api/stats").json()
    assert stats["years"]["GE"] == {"1985": 1, "2010": 1, "2020": 1} and stats["officers"]["GE"] == 3
    people = client.get("/api/people", params={"q": "beridze"}).json()
    assert len(people["items"][0]["companies"]) == 2
    assert client.get("/api/changes").json()[0]["changed_fields"] == ["status"]
    assert client.get("/api/runs").json()[0]["stats"]["source_rows"] == 3
    assert client.get("/api/companies/XX:1").status_code == 404


def test_search_indexes_exist(session_factory, client):
    with session_factory() as s:
        names = set(s.scalars(text("SELECT indexname FROM pg_indexes WHERE tablename IN ('companies', 'officers')")))
    assert {"ix_companies_legal_name_unaccent_trgm", "ix_companies_legal_name_latin_unaccent_trgm",
            "ix_officers_name_unaccent_trgm", "ix_officers_name_latin_unaccent_trgm"} <= names
    assert not {"ix_companies_legal_name_trgm", "ix_officers_name_trgm"} & names  # 0007 eskilerini kaldırdı


def test_legal_form_labels():
    from corpreg.web.labels import latin, legal_form_meaning
    assert latin("შეზღუდული პასუხისმგებლობის საზოგადოება", "GE") == "Shezghuduli Pasukhismgeblobis Sazogadoeba"
    assert legal_form_meaning("შეზღუდული პასუხისმგებლობის საზოგადოება", "GE") == "Limited şirket (LLC)"
    assert latin("Beograd", "RS") is None and legal_form_meaning("bilinmeyen", "GE") is None
