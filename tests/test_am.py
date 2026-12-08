"""Ermenistan modülü uçtan uca: sahte portal (gerçek sayfa yapısıyla) + test veritabanı. İnternet gerektirmez.

Şirket sayfaları tests/fixtures/am/company_llc.html'deki değerler değiştirilerek üretilir; arama sayfaları portalın
HTML yapısıyla üretilir. Şirket adları ve numaraları yapaydır.
"""

from collections import Counter
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from corpreg.config import AppConfig, Settings, SourceConfig
from corpreg.countries import am, am_discovery
from corpreg.countries.am import STATUS_ACTIVE_TEXT, STATUS_TERMINATED_TEXT, ArmeniaFetcher, search_text, split_title
from corpreg.db.models import Checkpoint, Company
from corpreg.http import HttpClient
from corpreg.reference import am_seed
from corpreg.reference.am_seed import AmSeed
from corpreg.runner import run_country

FIX = Path(__file__).resolve().parent / "fixtures" / "am"
TEMPLATE = (FIX / "company_llc.html").read_text(encoding="utf-8")
SEARCH_TEMPLATE = (FIX / "search_one.html").read_text(encoding="utf-8")

# uid -> (ekrandaki ad, kayıt no, vergi no, durum metni, adres)
COMPANIES = {
    "100": ("«ԱԼՖԱ ՇԻՆ» ՍՊԸ", "264.110.0000100", "00000100", STATUS_ACTIVE_TEXT,
            "ՕՐԻՆԱԿ Փ., 1, ԵՐԵՎԱՆ, 0001, ԵՐԵՎԱՆ, ՀՀ"),
    "200": ("«ԲԵՏԱ ՏՐԱՆՍ» ՓԲԸ", "264.140.0000200", "00000200", STATUS_TERMINATED_TEXT,
            "ՕՐԻՆԱԿ Փ., 2, ԳՅՈՒՄՐԻ, 3101, ՇԻՐԱԿ, ՀՀ"),
    # Adı plandaki hiçbir aramayla ve diğer adlarla ortak harf üçlüsüyle bulunamaz: yalnız vergi numarasıyla.
    "300": ("«ՄԱՍԻՍ» ՍՊԸ", "264.110.0000300", "00000300", STATUS_ACTIVE_TEXT,
            "ՕՐԻՆԱԿ Փ., 3, ՄԱՍԻՍ, 0801, ԱՐԱՐԱՏ, ՀՀ"),
    "400": ("ԱՆՈՒՆ ԱԶԳԱՆՈՒՆՅԱՆ Ա/Ձ", "67.0000400", "00000400", STATUS_ACTIVE_TEXT,
            "ՕՐԻՆԱԿ Փ., 4, ԻՋԵՎԱՆ, 4001, ՏԱՎՈՒՇ, ՀՀ"),
    # Aramada görünüyor ama sayfası artık yok (404).
    "500": ("«ԱԼՖԱ ՍԵՐՎԻՍ» ՍՊԸ", "264.110.0000500", "00000500", STATUS_ACTIVE_TEXT, ""),
}
GONE = {"500"}
SEED = AmSeed(
    queries_legal=["ԱԼՖԱ", "ԲԵՏԱ"],
    queries_individual=["ԱԶԳԱՆ"],
    tins_legal=["00000100", "00000200", "00000300", "00000999"],  # 999: portalda yok
    tins_individual=["00000400"],
    generated_on="2026-12-08",
)


def company_html(uid: str) -> str:
    title, reg, tax, status, address = COMPANIES[uid]
    html = TEMPLATE
    for old, new in (("«ԱԼՈՒԹՐԵՅԴ» ՍՊԸ", title), ("264.110.1271002", reg), ("01046298", tax),
                     ("53584247", uid), (STATUS_ACTIVE_TEXT, status),
                     ("Ա. ՏԻԳՐԱՆՅԱՆ Փ., 5/1, ՇԵՆՔ, 4 ԲՆ., ԵՐԵՎԱՆ, 0021, ԵՐԵՎԱՆ, ՀՀ", address)):
        assert old in html
        html = html.replace(old, new)
    return html


def search_html(uids: list[str]) -> str:
    start = SEARCH_TEMPLATE.index('<section class="standard-viewport-section" aria-label="Company search results">')
    end = SEARCH_TEMPLATE.index("</section>", start) + len("</section>")
    if not uids:
        return SEARCH_TEMPLATE[:start] + SEARCH_TEMPLATE[end:]
    articles = "".join(
        f'<article class="company-search-result"><a href="/hy/companies/{u}"><h4>{COMPANIES[u][0]}</h4></a></article>'
        for u in uids)
    section = ('<section class="standard-viewport-section" aria-label="Company search results">'
               f"<h2>Որոնման արդյունքների քանակը՝ ({len(uids)})</h2>{articles}</section>")
    return SEARCH_TEMPLATE[:start] + section + SEARCH_TEMPLATE[end:]


class FakePortal:
    def __init__(self):
        self.calls: Counter = Counter()
        self.fail_on_page: str | None = None  # bu kimliğin sayfası istenince çalıştırma kesilir

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls[path] += 1
        if path == "/hy/search/companies":
            q = request.url.params.get("query", "")
            exact = [u for u, c in COMPANIES.items() if q in (c[1], c[2])]  # kayıt no / vergi no: kesin eşleşme
            by_name = [u for u, c in COMPANIES.items() if len(q) >= 3 and q in search_text(split_title(c[0])[0])]
            uids = sorted(set(exact or by_name), key=lambda u: COMPANIES[u][0])
            return httpx.Response(200, text=search_html(uids))
        if path.startswith("/hy/companies/"):
            uid = path.rsplit("/", 1)[1]
            if uid == self.fail_on_page:
                raise KeyboardInterrupt
            if uid in GONE or uid not in COMPANIES:
                return httpx.Response(404)
            return httpx.Response(200, text=company_html(uid))
        return httpx.Response(404)

    def client(self) -> HttpClient:
        cfg = SourceConfig(requests_per_minute=0, max_retries=1, backoff_base_seconds=0)
        return HttpClient(cfg, transport=httpx.MockTransport(self.handler), sleep=lambda s: None)


@pytest.fixture(autouse=True)
def small_scan(monkeypatch):
    monkeypatch.setattr(am_seed, "load_seed", lambda path=None: SEED)
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: [])


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def app_cfg(**options) -> AppConfig:
    return AppConfig(defaults={"batch_size": 2}, countries={"AM": {"options": options}})


def run(sf, settings, portal, mode="full", ids=None, **options):
    with portal.client() as http:
        return run_country("AM", mode, settings, app_cfg(**options), sf, ids=ids, fetcher=ArmeniaFetcher(), http=http)


def companies(sf) -> dict[str, Company]:
    with sf() as s:
        return {c.registration_number: c for c in s.scalars(select(Company).where(Company.country == "AM"))}


def checkpoints(sf) -> int:
    with sf() as s:
        return s.scalar(select(func.count()).select_from(Checkpoint).where(Checkpoint.country == "AM"))


def store_path(settings) -> Path:
    return settings.data_dir / "am" / am.STORE_FILE


# --- testler ----------------------------------------------------------------------------------------

def test_full_run_maps_records_and_finds_by_tax_number(session_factory, settings):
    portal = FakePortal()
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    got = companies(session_factory)
    assert set(got) == {"264.110.0000100", "264.140.0000200", "264.110.0000300"}  # bireysel yok, 404 yok
    assert r.stats["detail_not_found"] == 1
    assert r.stats["am_tin_new_records"] == 1 and r.stats["am_tin_not_found"] == 1  # 300 bulundu, 999 yok

    c = got["264.110.0000100"]
    assert (c.legal_name, c.legal_form, c.legal_name_latin) == ("«ԱԼՖԱ ՇԻՆ»", "ՍՊԸ", "«ALFA SHIN»")  # tamamı büyük harf: büyük kalır
    assert (c.tax_id, c.status, c.status_detail) == ("00000100", "active", STATUS_ACTIVE_TEXT)
    assert c.incorporation_date == date(2022, 10, 20)
    assert (c.city, c.address_full) == ("ԵՐԵՎԱՆ", "ՕՐԻՆԱԿ Փ., 1, ԵՐԵՎԱՆ, 0001, ԵՐԵՎԱՆ, ՀՀ")
    assert c.source_url == "https://e-register.moj.am/hy/companies/100"
    assert c.raw["unique_id"] == "100" and c.raw["restricted"] is True
    assert len(c.raw["beneficial_owner_declarations"]) == 4
    assert got["264.140.0000200"].status == "dissolved"

    assert checkpoints(session_factory) == 0  # tarama bitti
    assert "am_coverage_ratio" not in r.stats  # kontrol örneği bu testte boş: oran hesaplanamaz


def test_individuals_only_when_enabled(session_factory, settings):
    r = run(session_factory, settings, FakePortal(), include_individuals=True)
    assert r.status == "success", r.error
    ie = companies(session_factory)["67.0000400"]
    assert ie.legal_form == "Ա/Ձ" and ie.legal_name == "ԱՆՈՒՆ ԱԶԳԱՆՈՒՆՅԱՆ"


def test_interrupted_details_resume_without_losing_records(session_factory, settings, monkeypatch):
    monkeypatch.setattr(am, "DETAIL_CHECKPOINT_EVERY", 1)
    portal = FakePortal()
    portal.fail_on_page = "200"
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, portal)
    assert set(companies(session_factory)) == {"264.110.0000100"}  # 200'den önceki kayıt yazıldı
    searches_before = portal.calls["/hy/search/companies"]

    portal.fail_on_page = None
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert set(companies(session_factory)) == {"264.110.0000100", "264.140.0000200", "264.110.0000300"}
    assert portal.calls["/hy/companies/100"] == 1  # imleçten devam: önceki kayıt yeniden çekilmedi
    # Bulma aşaması tekrarlanmadı; yalnız vergi numarası aramaları yapıldı (100, 200 detaylardan biliniyor).
    assert portal.calls["/hy/search/companies"] - searches_before == 2  # 300 ve 999


def test_next_full_run_after_completion_starts_a_new_scan(session_factory, settings):
    portal = FakePortal()
    assert run(session_factory, settings, portal).status == "success"
    first_searches = portal.calls["/hy/search/companies"]
    assert run(session_factory, settings, portal).status == "success"
    assert portal.calls["/hy/search/companies"] == 2 * first_searches  # yeni tarama: aramalar baştan


def test_missing_store_restarts_scan(session_factory, settings, monkeypatch):
    monkeypatch.setattr(am, "DETAIL_CHECKPOINT_EVERY", 1)
    portal = FakePortal()
    portal.fail_on_page = "200"
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, portal)
    with session_factory() as s:
        assert s.get(Checkpoint, ("AM", am.SCAN_TASK)) is not None
    ArmeniaFetcher._remove_store(store_path(settings))  # bulma dosyası kayboldu
    portal.fail_on_page = None
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert portal.calls["/hy/companies/100"] == 2  # baştan başladı


def test_option_change_mid_scan_keeps_original_settings(session_factory, settings, monkeypatch, caplog):
    monkeypatch.setattr(am, "DETAIL_CHECKPOINT_EVERY", 1)
    portal = FakePortal()
    portal.fail_on_page = "200"
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, portal)
    portal.fail_on_page = None
    r = run(session_factory, settings, portal, include_individuals=True)
    assert r.status == "success", r.error
    assert "67.0000400" not in companies(session_factory)  # tarama başladığı ayarla bitti
    assert "seçenekler değişmiş" in caplog.text


def test_refresh_by_registration_number(session_factory, settings):
    portal = FakePortal()
    r = run(session_factory, settings, portal, mode="refresh", ids=["264.110.0000300", "999.999.999"])
    assert r.status == "success", r.error
    assert set(companies(session_factory)) == {"264.110.0000300"}
    assert r.stats["ids_not_found"] == 1


def test_broken_company_page_is_skipped_not_fatal(session_factory, settings, monkeypatch):
    real = FakePortal.handler

    def handler(self, request):
        resp = real(self, request)
        if request.url.path == "/hy/companies/200":
            return httpx.Response(200, text=resp.text.replace("Գրանցման համար", "Նոր դաշտ"))
        return resp

    monkeypatch.setattr(FakePortal, "handler", handler)
    r = run(session_factory, settings, FakePortal())
    assert r.status == "success", r.error  # az kayıtta oran kontrolü yapılmaz
    assert r.stats["skipped"] == 1 and "264.140.0000200" not in companies(session_factory)


def test_interrupted_tin_phase_does_not_lose_found_record(session_factory, settings, monkeypatch):
    """Vergi numarasıyla bulunan kayıt yazılırken süreç kesilirse kayıt kaybolmamalı: bulma dosyasındaki işareti
    ancak kayıt veritabanına yazıldıktan sonra konur, bir sonraki çalıştırma onu yeniden çeker."""
    from corpreg import runner

    real_apply = runner.apply_batch
    state = {"fail": True}

    def apply_batch(session, records, now):
        if state["fail"] and any(r.registration_number == "264.110.0000300" for r in records):
            raise KeyboardInterrupt  # 300 yazılırken kesildi
        return real_apply(session, records, now)

    monkeypatch.setattr(runner, "apply_batch", apply_batch)
    portal = FakePortal()
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, portal)
    assert "264.110.0000300" not in companies(session_factory)

    state["fail"] = False
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert "264.110.0000300" in companies(session_factory)
    assert portal.calls["/hy/companies/300"] == 2  # yeniden çekildi
