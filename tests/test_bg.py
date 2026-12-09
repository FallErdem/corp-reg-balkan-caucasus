"""Bulgaristan modülü uçtan uca: sahte data.egov.bg (liste API'si + günlük XML indirme), proxy'ler, sahte sicil
portalı (EPZEU) + test veritabanı.

İnternet gerektirmez. Günlük dosyalar: tests/fixtures/bg (07.12.2026'dan seçilmiş gerçek işlemler ve elle yazılmış
ikinci gün). Portal cevabı: portal_209053718.json (gerçek cevaptan kısaltıldı), testte başka EIK'lere de verilir.
"""

import copy
import json
from collections import Counter
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from corpreg import runner
from corpreg.config import AppConfig, Settings, SourceConfig
from corpreg.countries import bg
from corpreg.countries.bg import DATASET_URI, BulgariaFetcher, resource_day
from corpreg.db.models import Checkpoint, Company
from corpreg.http import HttpClient
from corpreg.runner import run_country

FIX = Path(__file__).resolve().parent / "fixtures" / "bg"
DAY1 = (FIX / "daily_20261207_sample.xml").read_bytes()
DAY2 = (FIX / "daily_day2_synthetic.xml").read_bytes()

R1 = {"uri": "aaaa-1", "name": "Търговски регистър 07.12.2026", "created_at": "2026-12-08 22:06:10", "file_format": 5}
R2 = {"uri": "bbbb-2", "name": "Търговски регистър 08.12.2026", "created_at": "2026-12-09 21:00:00", "file_format": 5}
RGONE = {"uri": "cccc-3", "name": "Tърговски регистър 05.12.2026", "created_at": "2026-12-06 13:38:46", "file_format": 5}
RZIP = {"uri": "zzzz-0", "name": "Търговски регистър 2008-01-03 г", "created_at": "2022-06-27 16:41:42", "file_format": 12}
EPZEU_SAMPLE = json.loads((FIX / "portal_209053718.json").read_text(encoding="utf-8"))


def epzeu_reply(uic: str) -> dict:
    d = copy.deepcopy(EPZEU_SAMPLE)
    d["uic"] = uic
    return d


class FakeEpzeu:
    """Sicil portalının şirket API'si: EIK -> cevap (sözlük ya da HTTP durum kodu; liste verilirse sırayla, son
    cevap tekrar eder). Listede olmayan EIK: 404."""

    def __init__(self, replies=None):
        self.replies = {k: list(v) if isinstance(v, list) else [v] for k, v in (replies or {}).items()}
        self.asked: list[str] = []
        self.configs: list[SourceConfig] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        uic = request.url.path.rsplit("/", 1)[-1]
        self.asked.append(uic)
        queue = self.replies.get(uic)
        if not queue:
            return httpx.Response(404, text="Not found")
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, int):
            return httpx.Response(reply, text="error")
        return httpx.Response(200, json=reply, headers={"X-ContextLimiter-Token": f"t{len(self.asked)}"})

    def factory(self, cfg: SourceConfig) -> HttpClient:
        self.configs.append(cfg)
        return HttpClient(cfg, transport=httpx.MockTransport(self.handle), sleep=lambda s: None, clock=lambda: 0.0)


class FakePortal:
    """data.egov.bg + proxy'ler. Proxy adı davranışı belirler: 'dead' bağlanamaz, 'foreign' 403 alır
    (Bulgaristan dışı IP gibi), 'broken' yarım dosya döndürür, diğerleri çalışır."""

    def __init__(self, resources, files):
        self.resources = list(resources)
        self.files = dict(files)
        self.calls: Counter = Counter()

    def handler(self, proxy):
        def handle(request: httpx.Request) -> httpx.Response:
            label = proxy or "direct"
            self.calls[(label, request.url.path)] += 1
            if "dead" in label:
                raise httpx.ConnectError("proxy kapalı", request=request)
            if "socksbad" in label:  # gerçek hata: socksio.exceptions.ProtocolError("Malformed reply")
                from socksio.exceptions import ProtocolError

                raise ProtocolError("Malformed reply")
            if "foreign" in label:
                return httpx.Response(403, text="Forbidden")
            path = request.url.path
            if path == "/api/listDatasets" and request.method == "POST":
                ds = {"uri": DATASET_URI, "name": "Търговски регистър - списък набори данни",
                      "resource": {r["uri"]: {**r, "id": i} for i, r in enumerate(self.resources)}}
                return httpx.Response(200, json={"success": True, "total_records": 1, "datasets": [ds]})
            if path.startswith("/resource/download/") and path.endswith("/xml"):
                uri = path.split("/")[3]
                if uri not in self.files:  # sunucuda olmayan dosya: sayfaya yönlendirme
                    return httpx.Response(302, headers={"location": f"https://data.egov.bg/data/resourceView/{uri}"})
                body = self.files[uri]
                if "broken" in label:
                    body = body[: len(body) // 2]
                return httpx.Response(200, headers={"content-type": "text/xml;charset=UTF-8"}, content=body)
            return httpx.Response(404)

        return handle

    def factory(self, proxy):
        # Proxy httpx'e verilmez (gerçek bağlantı kurmaya çalışır); davranışı sahte sunucu proxy adına göre belirler
        cfg = SourceConfig(requests_per_minute=0, max_retries=0, backoff_base_seconds=0)
        return HttpClient(cfg, transport=httpx.MockTransport(self.handler(proxy)), sleep=lambda s: None)


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data", config_path=tmp_path / "config.yaml")


def app_cfg(country=None, **options) -> AppConfig:
    return AppConfig(defaults={"batch_size": 4}, countries={"BG": {**(country or {}), "options": {
        "proxy_round_pause_seconds": 0, **options}}})


def run(sf, settings, portal, mode="incremental", ids=None, epzeu=None, sleeps=None, country=None, **options):
    # Sicil portalı her zaman sahte (portal_on_refresh varsayılan açık: gerçek siteye istek gitmesin)
    epzeu = epzeu or FakeEpzeu()
    fetcher = BulgariaFetcher(client_factory=portal.factory,
                              sleep=sleeps.append if sleeps is not None else (lambda s: None),
                              portal_factory=epzeu.factory)
    with portal.factory(None) as http:
        return run_country("BG", mode, settings, app_cfg(country, **options), sf, ids=ids, fetcher=fetcher,
                           http=http)


def companies(sf) -> dict[str, Company]:
    with sf() as s:
        return {c.registration_number: c for c in s.scalars(select(Company).where(Company.country == "BG"))}


def daily(settings) -> Path:
    return settings.data_dir / "bg" / "daily"


def manifest(settings) -> dict[str, str]:
    return {u: r["status"] for u, r in bg.read_manifest(daily(settings)).items()}


def checkpoints(sf) -> int:
    with sf() as s:
        return s.scalar(select(func.count()).select_from(Checkpoint).where(Checkpoint.country == "BG"))


# --- testler ------------------------------------------------------------------------------------------------

def test_full_run_downloads_processes_and_writes(session_factory, settings):
    portal = FakePortal([R2, RZIP, R1], {"aaaa-1": DAY1, "bbbb-2": DAY2})
    r = run(session_factory, settings, portal, mode="full")
    assert r.status == "success", r.error
    assert r.stats["bg_files_downloaded"] == 2 and r.stats["bg_files_processed"] == 2
    assert r.stats["bg_resources_listed"] == 3 and r.stats["inserted"] == 14

    got = companies(session_factory)
    dimov = got["209053691"]
    # İkinci günün değişiklikleri birinci günün üstüne uygulandı (dosyalar tarih sırasıyla)
    assert dimov.city == "София" and dimov.legal_form == "Еднолично дружество с ограничена отговорност"
    assert dimov.tax_id == "209053691" and dimov.legal_name_latin == "DIMOV 2026"
    assert dimov.source_url == "https://data.egov.bg/data/resourceView/bbbb-2"  # en son değiştiren dosya
    assert got["205188241"].status == "dissolved"
    assert got["000404060"].source_url.endswith("/aaaa-1")

    assert manifest(settings) == {"aaaa-1": "ok", "bbbb-2": "ok"}  # ZIP listede var ama alınmaz
    assert sorted(p.name for p in daily(settings).glob("*.xml")) == [
        "2026-12-08_aaaa-1.xml", "2026-12-09_bbbb-2.xml"]
    assert (settings.data_dir / "bg" / "resources.json").exists()
    assert checkpoints(session_factory) == 0


def test_incremental_downloads_and_writes_only_new_changes(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1, "bbbb-2": DAY2})
    assert run(session_factory, settings, portal).stats["inserted"] == 14

    portal.resources.append(R2)  # ertesi gün yeni dosya yayımlandı
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert r.stats["bg_files_downloaded"] == 1 and r.stats["bg_files_processed"] == 1
    assert r.stats["fetched"] == 3 and r.stats["updated"] == 3  # yalnız ikinci günde değişen 3 şirket
    assert portal.calls[("direct", "/resource/download/aaaa-1/xml")] == 1  # eski dosya yeniden indirilmedi

    r = run(session_factory, settings, portal)  # yeni bir şey yok
    assert r.stats["fetched"] == 0 and "bg_files_downloaded" not in r.stats


def test_proxy_rotation_and_missing_file(session_factory, settings):
    (settings.config_path.parent / "bg_proxies.txt").write_text(
        "# yorum\nhttp://dead:1\nhttp://foreign:2\nsocks5://socksbad:4\nsocks5://good:3\n", encoding="utf-8")
    portal = FakePortal([RGONE, R1], {"aaaa-1": DAY1})  # 05.12 dosyası sunucuda yok
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert manifest(settings) == {"cccc-3": "missing", "aaaa-1": "ok"}
    assert r.stats["bg_files_processed"] == 1 and r.stats["inserted"] == 14  # yok olan dosya sırayı tıkamaz
    # Liste isteği: dead ve foreign denendi, good çalıştı; sonra hep önce good denendi
    assert portal.calls[("http://dead:1", "/api/listDatasets")] == 1
    assert portal.calls[("http://dead:1", "/resource/download/aaaa-1/xml")] == 0
    assert portal.calls[("socks5://good:3", "/resource/download/aaaa-1/xml")] == 1


def test_all_connections_fail_stops_download_but_keeps_order(session_factory, settings):
    (settings.config_path.parent / "bg_proxies.txt").write_text("http://broken:1\n", encoding="utf-8")
    portal = FakePortal([R1, R2], {"aaaa-1": DAY1, "bbbb-2": DAY2})
    # İkinci günün dosyası önceden (ör. logs/bg_download.py ile) inmiş, birinci gün inmemiş
    daily(settings).mkdir(parents=True)
    bg.target_path(daily(settings), R2).write_bytes(DAY2)
    r = run(session_factory, settings, portal, proxy_rounds=2)
    assert r.status == "success", r.error
    assert r.stats["bg_download_stopped"] == 1
    assert r.stats["bg_files_waiting"] == 2  # 07.12 inmeden 08.12 işlenmez (eski değişiklik yeninin üstüne yazılmasın)
    assert "bg_files_processed" not in r.stats and companies(session_factory) == {}
    assert not list(daily(settings).glob("*.part"))  # yarım dosya bırakılmadı
    assert portal.calls[("http://broken:1", "/resource/download/aaaa-1/xml")] == 2  # iki tur

    (settings.config_path.parent / "bg_proxies.txt").write_text("http://good:1\n", encoding="utf-8")
    r = run(session_factory, settings, portal)
    assert r.stats["bg_files_processed"] == 2 and companies(session_factory)["209053691"].city == "София"


def test_works_offline_with_already_downloaded_files(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    (settings.config_path.parent / "bg_proxies.txt").write_text("http://foreign:1\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Bulgaristan IP"):
        BulgariaFetcher(client_factory=portal.factory, sleep=lambda s: None)._prepare(
            _ctx(settings, portal), bg.BgStore(settings.data_dir / "bg" / bg.STORE_FILE))

    # logs/bg_download.py'nin indirdiği dosya ve manifest: liste alınamasa da işlenir
    bg.target_path(daily(settings), R1).write_bytes(DAY1)
    bg.append_manifest(daily(settings), R1, "ok", len(DAY1))
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert r.stats["bg_list_failed"] == 1 and r.stats["inserted"] == 14


def _ctx(settings, portal):
    from corpreg.countries.base import FetchContext

    cfg = app_cfg(proxy_rounds=1).for_country("BG")
    return FetchContext(country="BG", http=portal.factory(None), settings=settings, config=cfg)


def test_interrupted_write_resumes_without_losing_records(session_factory, settings, monkeypatch):
    monkeypatch.setattr(bg, "EMIT_BATCH", 5)
    real_apply = runner.apply_batch
    state = {"batches": 0}

    def apply_batch(session, records, now):
        state["batches"] += 1
        if state["batches"] == 3:
            raise KeyboardInterrupt  # ikinci 5'lik grubun yazılması sırasında
        return real_apply(session, records, now)

    monkeypatch.setattr(runner, "apply_batch", apply_batch)
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    with pytest.raises(KeyboardInterrupt):
        run(session_factory, settings, portal)
    written = len(companies(session_factory))
    assert 0 < written < 14

    monkeypatch.setattr(runner, "apply_batch", real_apply)
    r = run(session_factory, settings, portal)
    assert r.status == "success", r.error
    assert len(companies(session_factory)) == 14
    assert "bg_files_processed" not in r.stats  # dosya yeniden işlenmedi, yalnız yazılmayanlar yazıldı
    store = bg.BgStore(settings.data_dir / "bg" / bg.STORE_FILE)
    assert store.dirty_count() == 0
    store.close()


def test_full_rewrites_everything_from_saved_state(session_factory, settings):
    """Hazır state.sqlite ile kurulum (ör. hocanın bilgisayarı): XML dosyaları ve bağlantı olmadan full."""
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    run(session_factory, settings, portal)
    for p in daily(settings).iterdir():
        p.unlink()
    with session_factory() as s:
        s.query(Company).delete()  # boş veritabanı
        s.commit()
    r = run(session_factory, settings, portal, mode="full", download=False)
    assert r.status == "success", r.error
    assert r.stats["inserted"] == 14 and len(companies(session_factory)) == 14


def test_refresh_ids_from_current_state(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    run(session_factory, settings, portal)
    r = run(session_factory, settings, portal, mode="refresh", ids=["209053691", "999999999", "209053691"])
    assert r.status == "success", r.error
    assert r.stats["fetched"] == 1 and r.stats["ids_not_found"] == 1


def test_unreadable_file_is_set_aside_and_downloaded_again(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    daily(settings).mkdir(parents=True)
    bad = DAY1.replace(b"<SubDeed", b"<SubDeed <", 1)  # başı ve sonu sağlam, ortası bozuk
    bg.target_path(daily(settings), R1).write_bytes(bad)
    r = run(session_factory, settings, portal)
    assert r.stats["bg_files_bad"] == 1 and companies(session_factory) == {}
    assert (daily(settings) / "2026-12-08_aaaa-1.xml.bad").exists()
    r = run(session_factory, settings, portal)
    assert r.stats["bg_files_downloaded"] == 1 and r.stats["inserted"] == 14


def test_rebuild_state_reprocesses_downloaded_files(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    run(session_factory, settings, portal)
    r = run(session_factory, settings, portal, rebuild_state=True)
    assert r.stats["bg_files_processed"] == 1 and r.stats["fetched"] == 14 and r.stats["unchanged"] == 14


def test_resource_day_from_name():
    assert resource_day({"name": "20210104", "created_at": "2021-03-11 09:17:28"}) == date(2021, 1, 4)
    assert resource_day({"name": "Търговски регистър25.02.2023г.", "created_at": "2023-03-02"}) == date(2023, 2, 25)
    assert resource_day({"name": "Tърговски регистър  01.02.2025", "created_at": "2025-02-03"}) == date(2025, 2, 1)
    # Geçersiz tarih ("31.11"): portala eklenme tarihi
    assert resource_day({"name": "Търговски регистър 31.11.2024 г.", "created_at": "2024-12-02 09:47"}) == date(
        2024, 12, 2)


def test_state_file_version_is_checked(settings):
    store = bg.BgStore(settings.data_dir / "bg" / bg.STORE_FILE)
    store.check_version()
    with store.conn:
        store.conn.execute("UPDATE meta SET value = '0' WHERE key = 'state_version'")
    with pytest.raises(RuntimeError, match="rebuild_state"):
        store.check_version()
    store.close()
    assert json.loads(json.dumps({"ok": True}))


# --- sicil portalı ------------------------------------------------------------------------------------------

# 07.12.2026 örneğinde kuruluşu dosyada görülmeyen (bilgisi eksik olabilecek) 11 şirket; silinmiş ikisi en sonda
DISSOLVED_IN_DAY1 = {"814201195", "202738630"}


def test_portal_fills_companies_missing_from_daily_files(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    epzeu = FakeEpzeu({"825383087": epzeu_reply("825383087"), "202299133": epzeu_reply("202299133")})
    r = run(session_factory, settings, portal, epzeu=epzeu, country={"proxy": "http://good:9"}, portal_fill=True,
            portal_max_per_run=0)
    assert r.status == "success", r.error
    assert r.stats["bg_portal_pending"] == 11 and len(epzeu.asked) == 11
    assert r.stats["bg_portal_found"] == 2 and r.stats["bg_portal_not_found"] == 9
    assert set(epzeu.asked[-2:]) == DISSOLVED_IN_DAY1  # silinmişler en son
    assert epzeu.asked[0] == "205373934"  # en son değişen faal şirket önce
    assert not {"209053691", "209054407", "209055021"} & set(epzeu.asked)  # kuruluşu dosyada olanlar sorulmaz
    # Hız ve bağlantı: dakikada 4 istek, yeniden deneme yok (bekleme modülde), data.egov.bg proxy'si kullanılmaz
    cfg = epzeu.configs[0]
    assert (cfg.requests_per_minute, cfg.max_retries, cfg.proxy) == (4, 0, None)

    got = companies(session_factory)
    gr = got["825383087"]
    assert gr.city == "Варна" and gr.address_full.startswith("9000 гр. Варна")
    assert gr.raw["portal_url"].endswith("uic=825383087") and gr.raw["portal_checked"]
    assert gr.raw["capital"] == "10.00" and gr.raw["capital_currency"] == "EUR"
    assert gr.source_url.endswith("/aaaa-1")  # günlük dosyadaki şirket: kaynak adresi yine dosya
    assert got["202299133"].city == "Варна" and got["202299133"].status == "active"
    assert got["000404060"].raw.get("portal_url") is None  # portalda bulunamayan: değişmedi

    # Her şirket bir kez sorulur
    r = run(session_factory, settings, portal, epzeu=epzeu, portal_fill=True, portal_max_per_run=0)
    assert len(epzeu.asked) == 11 and r.stats["fetched"] == 0 and r.stats["bg_portal_pending"] == 0

    # Durum baştan kurulsa da portal bilgisi kalır
    r = run(session_factory, settings, portal, epzeu=epzeu, portal_fill=True, rebuild_state=True)
    assert r.stats["fetched"] == 14 and r.stats["unchanged"] == 14 and len(epzeu.asked) == 11
    assert companies(session_factory)["825383087"].city == "Варна"


def test_portal_waits_when_busy_and_stops_when_refused(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    epzeu = FakeEpzeu({"205373934": [429, 503, epzeu_reply("205373934")], "203574970": 403})
    sleeps: list[float] = []
    r = run(session_factory, settings, portal, epzeu=epzeu, sleeps=sleeps, portal_fill=True, portal_max_per_run=0)
    assert r.status == "success", r.error
    assert sleeps == [300, 600]  # 429 ve 503'te bekleyip aynı şirketi yeniden sordu (bekleme iki katına çıkar)
    assert epzeu.asked == ["205373934"] * 3 + ["203574970"]  # 403: portal adımı durdu
    assert r.stats["bg_portal_busy"] == 2 and r.stats["bg_portal_found"] == 1 and r.stats["bg_portal_stopped"] == 1
    assert companies(session_factory)["205373934"].city == "Варна"

    # Reddedilen şirket kaydedilmedi: sonraki çalıştırma ondan devam eder
    epzeu.replies["203574970"] = [epzeu_reply("203574970")]
    run(session_factory, settings, portal, epzeu=epzeu, portal_fill=True, portal_max_per_run=1)
    assert epzeu.asked[-1] == "203574970" and companies(session_factory)["203574970"].city == "Варна"


def test_portal_gives_up_after_repeated_errors_and_respects_run_limit(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    epzeu = FakeEpzeu({"205373934": 429})
    sleeps: list[float] = []
    r = run(session_factory, settings, portal, epzeu=epzeu, sleeps=sleeps, portal_fill=True, portal_max_busy=2,
            portal_pause_seconds=10, portal_max_pause_seconds=15)
    assert r.status == "success", r.error
    assert sleeps == [10, 15] and epzeu.asked == ["205373934"] * 3 and r.stats["bg_portal_stopped"] == 1

    epzeu.replies.clear()  # artık hepsi 404
    r = run(session_factory, settings, portal, epzeu=epzeu, portal_fill=True, portal_max_per_run=3)
    assert len(epzeu.asked) == 6 and r.stats["bg_portal_not_found"] == 3
    r = run(session_factory, settings, portal, epzeu=epzeu, portal_fill=True, portal_max_per_run=3,
            portal_requests_per_minute=60)
    assert len(epzeu.asked) == 9 and len(set(epzeu.asked)) == 6  # kaldığı yerden (ilk şirket ikinci turda soruldu)
    assert epzeu.configs[-1].requests_per_minute == 5  # üst sınır


def test_refresh_ids_asks_portal_and_adds_unknown_company(session_factory, settings):
    portal = FakePortal([R1], {"aaaa-1": DAY1})
    run(session_factory, settings, portal)
    epzeu = FakeEpzeu({"123456789": epzeu_reply("123456789"), "825383087": epzeu_reply("825383087")})
    r = run(session_factory, settings, portal, mode="refresh", ids=["123456789", "825383087", "abc"], epzeu=epzeu)
    assert r.status == "success", r.error
    assert r.stats["fetched"] == 2 and r.stats["ids_not_found"] == 1
    assert epzeu.asked == ["123456789", "825383087"]  # geçersiz EIK portala sorulmaz
    new = companies(session_factory)["123456789"]
    assert new.legal_name == "Смарт Софтуер Груп" and new.legal_form == "Дружество с ограничена отговорност"
    assert new.status == "unknown" and new.source_url.endswith("uic=123456789")

    r = run(session_factory, settings, portal, mode="refresh", ids=["825383087"], epzeu=epzeu,
            portal_on_refresh=False)
    assert r.stats["fetched"] == 1 and len(epzeu.asked) == 2
