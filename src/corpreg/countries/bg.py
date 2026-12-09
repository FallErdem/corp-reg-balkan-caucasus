"""Bulgaristan (BG): Ticaret Sicili'nin günlük değişiklik dosyaları (data.egov.bg, Агенция по вписванията).

Kaynak: açık veri portalındaki "Търговски регистър - списък набори данни" veri seti. 2021-01-01'den bugüne her iş günü
için bir XML dosyası var (1-2 gün gecikmeyle eklenir). 2008-2020 dönemi aynı sette çeyreklik ZIP olarak listeleniyor
ama dosyalar sunucuda yok (inceleme 2026-12-09: kayıtları duruyor, indirme adresi sayfaya geri yönlendiriyor); bu
yüzden alınmaz. Dosyaların biçimi ve şirket kaydına dönüşümü: bg_parse.py.

Erişim: data.egov.bg yalnız Bulgaristan IP'lerine cevap veriyor (diğer ülkelerden 403). Bağlantı için:
- .env'de PROXY_URL_BG (ya da config.yaml'da BG.proxy): tek bir proxy (ör. ücretli, güvenilir bir proxy);
- `proxies_file` (varsayılan: proje klasöründe bg_proxies.txt): her satırda bir proxy (http://ip:port,
  socks5://ip:port). Ücretsiz proxy'ler çabuk öldüğü için dosya her turda yeniden okunur; çalışmayan proxy'de
  sıradakine geçilir, son çalışan proxy önce denenir.
- İkisi de yoksa doğrudan bağlanılır (Bulgaristan'dan çalıştırılıyorsa).
TLS doğrulaması hiçbir durumda kapatılmaz; içeriği değiştiren bir proxy sertifika hatası verir ve atlanır.

Çalışma (her çalıştırmada, full ve incremental için aynı sıra):
1. Dosya listesi alınır (data/bg/resources.json'a da yazılır; bağlantı yoksa bu kopya, o da yoksa indirilmiş
   dosyaların listesi kullanılır).
2. İşlenmemiş ve indirilmemiş dosyalar eskiden yeniye indirilir: data/bg/daily/<eklenme-tarihi>_<kimlik>.xml,
   durumlar data/bg/daily/manifest.jsonl'de (logs/bg_download.py ile aynı düzen; o scriptin indirdikleri kullanılır).
   Bağlantı kurulamazsa indirme durur, çalıştırma elindeki dosyalarla devam eder (bir sonraki çalıştırma sürdürür).
3. İndirilen dosyalar sırayla işlenir ve her şirketin güncel hali data/bg/state.sqlite'ta tutulur. Sıra, listedeki
   tarihe göre KESİNTİSİZ olmalı: arada indirilemeyen bir dosya varsa ondan sonrakiler o dosya inene kadar işlenmez
   (eski bir değişiklik yeni bir değişikliğin üstüne yazılmasın diye). Sunucuda olmayan dosyalar (iki ayrı denemede
   yönlendirme/404) "missing" olarak atlanır. Her dosya tek işlemde (transaction) uygulanır.
4. Bu çalıştırmada değişen şirketler veritabanına yazılır ("dirty" listesi; her 500 kayıtta checkpoint). `full`
   modunda bütün şirketler yeniden yazılır (ör. hazır state.sqlite'tan ilk kurulum, ya da dönüşüm kuralları değişince;
   değişmeyen kayıtlar content_hash sayesinde yazılmaz).

5. `portal_fill` açıksa günlük dosyalarda eksik kalan şirketler (2021'den önce kurulmuş olanlar) sicil portalından
   tamamlanır: dakikada en çok 5 istek (varsayılan 4), bir çalıştırmada en çok `portal_max_per_run` şirket. Her şirket
   bir kez sorgulanır; sonraki değişiklikler zaten günlük dosyalardan gelir. Faal şirketler önce, silinmişler en son.
   Ayrıntılar ve birleştirme kuralları: bg_portal.py.

Kesinti: dosya işleme ve "dirty" listesi SQLite'ta kalıcıdır; yarıda kalan çalıştırma kaldığı yerden devam eder.
Bu kaynak tam liste değil değişiklik listesi verdiği için SnapshotComplete üretilmez: bir gün dosyada görünmeyen şirket
"kaynakta yok" sayılmaz. Şirketin silinmesi kaynağın kendi kaydından gelir (status = dissolved).

--refresh-ids: yeni günlük dosyalar indirilip işlendikten sonra istenen şirketler (`portal_on_refresh` açıksa) portaldan
yeniden sorgulanıp güncel halleri yazılır. Günlük dosyalarda hiç görünmemiş bir EIK portalda varsa o da eklenir.

Seçenekler (config.yaml -> countries.BG.options):
  proxies_file              : proxy listesi dosyası (göreli yol config.yaml'ın klasörüne göre). Boş: kullanılmaz
  proxy_rounds              : bir dosya için proxy listesinin kaç tur deneneceği (sonra indirme durur)
  proxy_round_pause_seconds : iki tur arasında bekleme
  max_downloads_per_run     : bir çalıştırmada en fazla kaç dosya indirileceği (0: sınırsız)
  download                  : false ise hiç indirilmez, yalnız elde olan dosyalar işlenir
  rebuild_state             : true ise state.sqlite sıfırlanıp indirilmiş bütün dosyalar baştan işlenir
                              (dönüşüm kuralları değişirse; bir kez çalıştırıp false'a geri alın). Portaldan alınan
                              bilgiler silinmez.
  portal_fill               : eksik şirketler portaldan tamamlansın mı
  portal_requests_per_minute: portala dakikada istek (en çok 5)
  portal_max_per_run        : bir çalıştırmada en çok kaç şirket sorgulansın (0: hepsi bitene kadar)
  portal_pause_seconds      : 429/5xx/bağlantı hatasında ilk bekleme (her seferinde iki katı)
  portal_max_pause_seconds  : beklemenin üst sınırı
  portal_max_busy           : aynı şirkette arka arkaya kaç hatadan sonra portal adımı bu çalıştırmada bıraksın
  portal_proxy              : portal için proxy (boş: doğrudan; portal Bulgaristan dışına da açık)
  portal_on_refresh         : --refresh-ids'te istenen şirketler portaldan yeniden sorgulansın mı
"""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from corpreg.config import SourceConfig
from corpreg.countries import bg_parse as bp
from corpreg.countries import bg_portal as bgp
from corpreg.countries import register
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext, Item
from corpreg.http import HttpClient

BASE = "https://data.egov.bg"
DATASET_URI = "2df0c2af-e769-4397-be33-fcbe269806f3"  # Търговски регистър - списък набори данни
ORG_ID = 4  # Агенция по вписванията
XML_FORMAT = 5  # data.egov.bg biçim kodları: 5 = XML, 12 = ZIP
STORE_FILE = "state.sqlite"
STATE_VERSION = "1"
SYNC_TASK = "sync"
EMIT_BATCH = 500
MISSING_STATUSES = {301, 302, 303, 307, 308, 404}
MISSING_AFTER = 2  # "dosya yok" cevabı kaç ayrı denemede gelirse dosya sunucuda yok sayılır
PORTAL_BATCH = 50  # sıradaki şirketler 50'şer seçilir
PORTAL_EMIT_EVERY = 20  # portaldan bu kadar şirket tamamlanınca kayıtlar veritabanına yazılır
EIK = re.compile(r"\d{9}|\d{13}")

DEFAULT_OPTIONS = {
    "proxies_file": "bg_proxies.txt",
    "proxy_rounds": 2,
    "proxy_round_pause_seconds": 60,
    "max_downloads_per_run": 0,
    "download": True,
    "rebuild_state": False,
    "portal_fill": False,
    "portal_requests_per_minute": 4,
    "portal_max_per_run": 240,
    "portal_pause_seconds": 300,
    "portal_max_pause_seconds": 3600,
    "portal_max_busy": 5,
    "portal_proxy": None,
    "portal_on_refresh": True,
}


class FileMissing(Exception):
    """Sunucu dosyanın kendisi yerine bir sayfaya yönlendiriyor ya da 404 dönüyor."""


class BadDownload(Exception):
    """Gelen cevap beklenen içerik değil (yarım dosya, HTML sayfa...): bağlantı/proxy sorunu sayılır."""


class NoConnection(Exception):
    """Listedeki hiçbir bağlantıyla istek yapılamadı."""


# --- yardımcılar --------------------------------------------------------------------------------------------

_YYYYMMDD = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")
_DD_MM_YYYY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")


def resource_day(res: dict) -> date:
    """Dosyanın hangi güne ait olduğu: adındaki tarih ("20210104", "Търговски регистър 07.12.2026"); ad geçersizse
    (ör. "31.11.2024") portala eklenme tarihi."""
    name = str(res.get("name") or "")
    for rx, order in ((_DD_MM_YYYY, (3, 2, 1)), (_YYYYMMDD, (1, 2, 3))):
        m = rx.search(name)
        if m:
            try:
                return date(*(int(m.group(i)) for i in order))
            except ValueError:
                pass
    return date.fromisoformat(str(res["created_at"])[:10])


def ordered_resources(resources: Iterable[dict]) -> list[dict]:
    xml = [r for r in resources if r.get("file_format") in (XML_FORMAT, None)]
    return sorted(xml, key=lambda r: (resource_day(r), str(r.get("created_at")), r["uri"]))


def target_path(daily: Path, res: dict) -> Path:
    return daily / f"{str(res['created_at'])[:10]}_{res['uri']}.xml"


def local_file(daily: Path, res: dict) -> Path | None:
    path = target_path(daily, res)
    for candidate in (path, path.with_name(path.name + ".gz")):
        if candidate.exists():
            return candidate
    return None


def _open(path: Path):
    return gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")


def is_complete(path: Path) -> bool:
    """Dosya XML ile başlıyor ve </Message> ile bitiyorsa tamamı inmiştir."""
    with _open(path) as f:
        head = f.read(256)
    if path.suffix == ".gz":
        with _open(path) as f:
            data = f.read()
        tail = data[-256:]
    else:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 256))
            tail = f.read()
    return (head.lstrip().startswith(b"<?xml") or b"<Message" in head) and tail.strip().endswith(b"</Message>")


def first_entry(path: Path) -> str:
    """Dosyadaki ilk işlemin giriş numarası (yyyymmddHHMMSS); dosyaları işleme sırasına koymak için."""
    try:
        with _open(path) as f:
            for _event, el in ET.iterparse(f, events=("start",)):
                number = el.get("FieldEntryNumber")
                if number:
                    return number
    except ET.ParseError:
        pass  # bozuk dosya: işlenirken yakalanıp kenara alınır
    return ""


def read_manifest(daily: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    path = daily / "manifest.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue  # yarım yazılmış son satır
            if rec.get("uri"):
                out[rec["uri"]] = rec
    return out


def append_manifest(daily: Path, res: dict, status: str, size: int = 0) -> None:
    with (daily / "manifest.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"uri": res["uri"], "name": res.get("name"), "created_at": res.get("created_at"),
                            "status": status, "bytes": size}, ensure_ascii=False) + "\n")


# --- bağlantılar --------------------------------------------------------------------------------------------

class ProxyPool:
    """Proxy listesiyle istek: çalışmayan proxy'de sıradakine geçer; liste bitince bekleyip baştan dener."""

    def __init__(self, ctx: FetchContext, factory: Callable[[str | None], HttpClient], proxies_file: Path | None,
                 rounds: int, pause: float, sleep: Callable[[float], None]):
        self.ctx = ctx
        self.factory = factory
        self.proxies_file = proxies_file
        self.rounds = max(1, int(rounds))
        self.pause = pause
        self.sleep = sleep
        self.good: str | None = None
        self._clients: dict[str | None, HttpClient] = {}

    def candidates(self) -> list[str | None]:
        out: list[str | None] = []
        if self.ctx.config.proxy:
            out.append(self.ctx.config.proxy)
        if self.proxies_file and self.proxies_file.exists():
            for line in self.proxies_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    out.append(line if "://" in line else f"http://{line}")
        out = list(dict.fromkeys(out)) or [None]  # hiç proxy yoksa doğrudan bağlantı
        if self.good in out:
            out.remove(self.good)
            out.insert(0, self.good)
        return out

    def client(self, proxy: str | None) -> HttpClient:
        if proxy not in self._clients:
            self._clients[proxy] = self.factory(proxy)
        return self._clients[proxy]

    def call(self, fn: Callable[[HttpClient], object], what: str):
        missing = 0
        for rnd in range(self.rounds):
            for proxy in self.candidates():
                label = proxy or "doğrudan"
                try:
                    result = fn(self.client(proxy))
                    self.good = proxy
                    return result
                except FileMissing as e:
                    missing += 1
                    self.ctx.log.info("BG %s: sunucu dosya yok diyor (%s), %s", what, e, label)
                    if missing >= MISSING_AFTER:
                        raise
                except Exception as e:  # noqa: BLE001 - proxy'nin her türlü hatası (ör. socksio ProtocolError): sıradaki
                    # proxy'ye geçilir. Ctrl+C (KeyboardInterrupt) Exception değildir, çalıştırmayı durdurur.
                    self.ctx.stats["bg_connection_failures"] += 1
                    self.ctx.log.info("BG %s: %s ile olmadı: %r", what, label, e)
                    if self.good == proxy:
                        self.good = None
            if rnd < self.rounds - 1:
                self.ctx.log.info("BG %s: hiçbir bağlantı çalışmadı, %.0f sn sonra liste yeniden denenecek",
                                  what, self.pause)
                self.sleep(self.pause)
        raise NoConnection(f"{what}: hiçbir bağlantı çalışmadı ({self.rounds} tur)")

    def close(self) -> None:
        for c in self._clients.values():
            c.close()
        self._clients.clear()


def default_client_factory(cfg: SourceConfig) -> Callable[[str | None], HttpClient]:
    def make(proxy: str | None) -> HttpClient:
        return HttpClient(cfg.model_copy(update={"proxy": proxy}))

    return make


# --- durum deposu (SQLite) ------------------------------------------------------------------------------------

class BgStore:
    """Şirketlerin güncel hali, işlenen dosyalar ve veritabanına yazılmayı bekleyen ("dirty") şirketler."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS companies (uic TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS dirty (uic TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS processed (
                uri TEXT PRIMARY KEY, name TEXT, day TEXT, first_entry TEXT, deeds INTEGER, companies INTEGER,
                processed_at TEXT);
            -- sicil portalından alınanlar (outcome: ok | not_found); data: bg_portal.slim çıktısı
            CREATE TABLE IF NOT EXISTS portal (uic TEXT PRIMARY KEY, checked_at TEXT NOT NULL, outcome TEXT NOT NULL,
                data TEXT);
        """)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def check_version(self) -> None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'state_version'").fetchone()
        if row is None:
            if self.count():
                raise RuntimeError(f"{self.path}: sürüm bilgisi yok. Durumu yeniden kurmak için config.yaml'da "
                                   f"BG.options.rebuild_state: true ile bir kez çalıştırın.")
            with self.conn:
                self.conn.execute("INSERT INTO meta VALUES ('state_version', ?)", (STATE_VERSION,))
        elif row[0] != STATE_VERSION:
            raise RuntimeError(f"{self.path}: durum sürümü {row[0]}, beklenen {STATE_VERSION}. Durumu yeniden kurmak "
                               f"için config.yaml'da BG.options.rebuild_state: true ile bir kez çalıştırın.")

    def reset(self) -> None:
        """Günlük dosyalardan kurulan hali siler. Portal tablosu kalır (yavaş toplanıyor, dosyalardan bağımsız)."""
        with self.conn:
            for table in ("companies", "dirty", "processed", "meta"):
                self.conn.execute(f"DELETE FROM {table}")  # sabit tablo adları

    def processed(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT uri FROM processed")}

    def count(self) -> int:
        return self.conn.execute("SELECT count(*) FROM companies").fetchone()[0]

    def load(self, uic: str) -> bp.CompanyState | None:
        row = self.conn.execute("SELECT state FROM companies WHERE uic = ?", (uic,)).fetchone()
        return bp.CompanyState.from_json(json.loads(row[0])) if row else None

    def load_raw(self, uic: str) -> str | None:
        row = self.conn.execute("SELECT state FROM companies WHERE uic = ?", (uic,)).fetchone()
        return row[0] if row else None

    def apply_file(self, res: dict, path: Path, entry: str) -> tuple[int, int]:
        """Dosyadaki işlemleri uygular; hepsi ya da hiçbiri kaydedilir. (işlem sayısı, şirket sayısı)"""
        states: dict[str, bp.CompanyState] = {}
        deeds = 0
        with _open(path) as f:
            for deed in bp.iter_deeds(f.read()):
                st = states.get(deed.uic) or self.load(deed.uic) or bp.CompanyState(uic=deed.uic)
                st.apply(deed)
                st.last_resource = res["uri"]
                states[deed.uic] = st
                deeds += 1
        with self.conn:
            self.conn.executemany(
                "INSERT INTO companies (uic, state) VALUES (?, ?) ON CONFLICT(uic) DO UPDATE SET state = excluded.state",
                [(uic, json.dumps(st.to_json(), ensure_ascii=False)) for uic, st in states.items()])
            self.conn.executemany("INSERT OR IGNORE INTO dirty (uic) VALUES (?)", [(u,) for u in states])
            self.conn.execute(
                "INSERT OR REPLACE INTO processed VALUES (?, ?, ?, ?, ?, ?, ?)",
                (res["uri"], res.get("name"), resource_day(res).isoformat(), entry, deeds, len(states),
                 datetime.now(UTC).isoformat()))
        return deeds, len(states)

    def last_processed_entry(self) -> str:
        row = self.conn.execute("SELECT max(first_entry) FROM processed").fetchone()
        return row[0] or ""

    def mark_all_dirty(self) -> None:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO dirty (uic) SELECT uic FROM companies")

    def dirty_count(self) -> int:
        return self.conn.execute("SELECT count(*) FROM dirty").fetchone()[0]

    def dirty_batch(self, limit: int) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT uic FROM dirty ORDER BY uic LIMIT ?", (limit,))]

    def clear_dirty(self, uics: list[str]) -> None:
        with self.conn:
            self.conn.executemany("DELETE FROM dirty WHERE uic = ?", [(u,) for u in uics])

    # --- portal ---
    _PORTAL_TODO = """
        FROM companies c
        WHERE NOT EXISTS (SELECT 1 FROM portal p WHERE p.uic = c.uic)
          AND json_extract(c.state, '$.registered_on') IS NULL"""

    def portal_candidates(self, limit: int) -> list[str]:
        """Portaldan henüz sorgulanmamış, kuruluşu günlük dosyalarda görülmemiş (bilgisi eksik olabilecek) şirketler;
        silinmişler en sona, ötekiler son değişikliği yeniden eskiye."""
        sql = f"""SELECT c.uic {self._PORTAL_TODO}
            ORDER BY CASE WHEN json_extract(c.state, '$.status_code') IN ('C', 'L') THEN 1 ELSE 0 END,
                     json_extract(c.state, '$.last_entry') DESC, c.uic
            LIMIT ?"""
        return [r[0] for r in self.conn.execute(sql, (limit,))]

    def portal_pending(self) -> int:
        return self.conn.execute(f"SELECT count(*) {self._PORTAL_TODO}").fetchone()[0]

    def save_portal(self, uic: str, data: dict | None) -> None:
        """Portal sonucunu kaydeder; bulunduysa şirket yeniden yazılmak üzere "dirty" olur (aynı işlemde)."""
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO portal VALUES (?, ?, ?, ?)",
                              (uic, datetime.now(UTC).isoformat(), "ok" if data else "not_found",
                               json.dumps(data, ensure_ascii=False) if data else None))
            if data:
                self.conn.execute("INSERT OR IGNORE INTO dirty (uic) VALUES (?)", (uic,))

    def load_portal(self, uic: str) -> tuple[str, dict] | None:
        """(sorgu zamanı, veri) — yalnız portalda bulunan şirketler için."""
        row = self.conn.execute("SELECT checked_at, data FROM portal WHERE uic = ? AND outcome = 'ok'",
                                (uic,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None


# --- modül ------------------------------------------------------------------------------------------------------

_NOT_FOUND = object()  # _record: şirket ne günlük dosyalarda ne portalda var


@register
class BulgariaFetcher(CountryFetcher):
    code = "BG"
    source_name = bp.SOURCE_NAME

    def __init__(self, client_factory: Callable[[str | None], HttpClient] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 portal_factory: Callable[[SourceConfig], HttpClient] | None = None):
        self._factory = client_factory
        self._sleep = sleep
        self._portal_factory = portal_factory

    # --- ortak hazırlık: liste, indirme, işleme ---
    @staticmethod
    def _options(ctx: FetchContext) -> dict:
        return {**DEFAULT_OPTIONS, **(ctx.config.options or {})}

    @staticmethod
    def _proxies_file(ctx: FetchContext, opts: dict) -> Path | None:
        name = opts.get("proxies_file")
        if not name:
            return None
        path = Path(name)
        return path if path.is_absolute() else ctx.settings.config_path.resolve().parent / path

    def _prepare(self, ctx: FetchContext, store: BgStore) -> None:
        opts = self._options(ctx)
        base = ctx.settings.data_dir / "bg"
        daily = base / "daily"
        daily.mkdir(parents=True, exist_ok=True)
        if opts["rebuild_state"]:
            ctx.log.warning("BG: rebuild_state açık; durum sıfırlanıp indirilmiş bütün dosyalar baştan işlenecek")
            store.reset()
        store.check_version()

        pool = ProxyPool(ctx, self._factory or default_client_factory(ctx.config), self._proxies_file(ctx, opts),
                         opts["proxy_rounds"], float(opts["proxy_round_pause_seconds"]), self._sleep)
        try:
            resources = self._resources(ctx, pool, base, daily, connect=bool(opts["download"]))
            if opts["download"]:
                self._download(ctx, pool, resources, daily, store, int(opts["max_downloads_per_run"] or 0))
        finally:
            pool.close()
        self._process(ctx, resources, daily, store)

    def _resources(self, ctx: FetchContext, pool: ProxyPool, base: Path, daily: Path, connect: bool) -> list[dict]:
        cache = base / "resources.json"
        if connect:
            try:
                resources = pool.call(self._fetch_list, "dosya listesi")
                cache.write_text(json.dumps({"fetched_at": datetime.now(UTC).isoformat(),
                                             "resources": resources}, ensure_ascii=False), encoding="utf-8")
                ctx.stats["bg_resources_listed"] = len(resources)
                return ordered_resources(resources)
            except NoConnection as e:
                ctx.log.warning("BG: dosya listesi alınamadı (%s); önceki liste kullanılacak", e)
                ctx.stats["bg_list_failed"] = 1
        if cache.exists():
            return ordered_resources(json.loads(cache.read_text(encoding="utf-8"))["resources"])
        # Liste hiç alınamadıysa indirilmiş dosyaların kaydı (manifest) kullanılır
        manifest = [r for r in read_manifest(daily).values() if r.get("created_at")]
        if not manifest:
            raise RuntimeError(
                "BG: data.egov.bg'ye bağlanılamadı ve elde dosya yok. Kaynak yalnız Bulgaristan IP'lerine açık: .env'de "
                "PROXY_URL_BG ya da proje klasöründe bg_proxies.txt ile Bulgaristan çıkışlı bir proxy verin (README).")
        return ordered_resources(manifest)

    @staticmethod
    def _fetch_list(client: HttpClient) -> list[dict]:
        body = {"criteria": {"org_ids": [ORG_ID], "keywords": "Търговски регистър", "locale": "bg"},
                "records_per_page": 100, "page_number": 1}
        data = client.request("POST", f"{BASE}/api/listDatasets", json=body).json()
        for ds in data.get("datasets") or []:
            if ds.get("uri") == DATASET_URI:
                return [{"uri": r["uri"], "name": r.get("name"), "created_at": r.get("created_at"),
                         "file_format": r.get("file_format")} for r in (ds.get("resource") or {}).values()]
        raise BadDownload(f"veri seti listede yok ({DATASET_URI}); cevap: {str(data)[:200]}")

    def _download(self, ctx: FetchContext, pool: ProxyPool, resources: list[dict], daily: Path, store: BgStore,
                  limit: int) -> None:
        processed, manifest = store.processed(), read_manifest(daily)
        todo = [r for r in resources if r["uri"] not in processed and not local_file(daily, r)
                and manifest.get(r["uri"], {}).get("status") != "missing"]
        ctx.stats["bg_files_to_download"] = len(todo)
        for i, res in enumerate(todo):
            if limit and i >= limit:
                ctx.log.info("BG: bu çalıştırmada indirme sınırına (%d) ulaşıldı", limit)
                break
            dest = target_path(daily, res)
            try:
                size = pool.call(lambda c, r=res, d=dest: self._download_one(c, r, d), res.get("name") or res["uri"])
            except FileMissing:
                append_manifest(daily, res, "missing")
                ctx.stats["bg_files_missing"] += 1
                continue
            except NoConnection as e:
                ctx.log.warning("BG: indirme durdu (%s). Elde olan dosyalar işlenecek; sonraki çalıştırma devam eder. "
                                "Proxy listesini yenilemek gerekebilir (bg_proxies.txt).", e)
                ctx.stats["bg_download_stopped"] = 1
                break
            append_manifest(daily, res, "ok", size)
            ctx.stats["bg_files_downloaded"] += 1
            ctx.log.info("BG: [%d/%d] %s indirildi (%.1f MB)", i + 1, len(todo), res.get("name"), size / 1e6)

    @staticmethod
    def _download_one(client: HttpClient, res: dict, dest: Path) -> int:
        try:
            size = client.download(f"{BASE}/resource/download/{res['uri']}/xml", dest, follow_redirects=False)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in MISSING_STATUSES:
                raise FileMissing(f"HTTP {e.response.status_code} {e.response.headers.get('location', '')}") from e
            raise
        if not is_complete(dest):
            dest.unlink(missing_ok=True)
            raise BadDownload(f"dosya yarım ya da XML değil ({size} bayt)")
        return size

    def _process(self, ctx: FetchContext, resources: list[dict], daily: Path, store: BgStore) -> None:
        processed, manifest = store.processed(), read_manifest(daily)
        ready: list[tuple[dict, Path]] = []
        waiting = 0
        for idx, res in enumerate(resources):
            if res["uri"] in processed:
                continue
            path = local_file(daily, res)
            if path:
                ready.append((res, path))
            elif manifest.get(res["uri"], {}).get("status") != "missing":
                waiting = len(resources) - idx  # kesintisiz sıra: bundan sonrakiler bu dosyayı bekler
                break
        if waiting:
            ctx.stats["bg_files_waiting"] = waiting
            ctx.log.info("BG: %d dosya henüz indirilmedi; sıra bozulmasın diye onlardan sonrakiler bekletiliyor",
                         waiting)
        entries = [(first_entry(path), res, path) for res, path in ready]
        entries.sort(key=lambda t: (t[0], resource_day(t[1])))
        last = store.last_processed_entry()
        for n, (entry, res, path) in enumerate(entries, 1):
            if entry and last and entry < last:
                ctx.stats["bg_files_out_of_order"] += 1
                ctx.log.warning("BG: %s, daha önce işlenmiş dosyalardan eski değişiklikler içeriyor (%s < %s)",
                                res.get("name"), entry, last)
            try:
                deeds, companies = store.apply_file(res, path, entry)
            except ET.ParseError as e:
                # Bozuk dosya: kenara alınır, bir sonraki çalıştırma yeniden indirir. Sıra bozulmasın diye
                # sonraki dosyalar da o zamana kadar bekler.
                bad = path.with_name(path.name + ".bad")
                path.replace(bad)
                ctx.stats["bg_files_bad"] += 1
                ctx.log.error("BG: %s okunamadı (%s); %s olarak kenara alındı, yeniden indirilecek",
                              res.get("name"), e, bad.name)
                break
            last = max(last, entry)
            ctx.stats["bg_files_processed"] += 1
            ctx.stats["bg_deeds"] += deeds
            ctx.log.info("BG: [%d/%d] %s işlendi: %d işlem, %d şirket", n, len(entries), res.get("name"), deeds,
                         companies)
        ctx.stats["bg_companies_in_state"] = store.count()

    # --- kayıtların üretimi ---
    @staticmethod
    def _record(ctx: FetchContext, store: BgStore, uic: str):
        """Şirketin kaydı (günlük dosyalardan çıkan hal + portal). Hiçbirinde yoksa _NOT_FOUND, kayıt
        oluşturulamazsa None (safe_record sayar)."""
        raw, portal = store.load_raw(uic), store.load_portal(uic)
        if raw is None and portal is None:
            return _NOT_FOUND

        def build():
            st = bp.CompanyState.from_json(json.loads(raw)) if raw else bp.CompanyState(uic=uic)
            if portal:
                st = bgp.merge(st, portal[1], portal[0])
            return bp.to_record(st)

        return ctx.safe_record(build, source_id=uic)

    def _emit(self, ctx: FetchContext, store: BgStore, full: bool) -> Iterator[Item]:
        ctx.stats["bg_companies_to_write"] = store.dirty_count()
        while True:
            uics = store.dirty_batch(EMIT_BATCH)
            if not uics:
                break
            for uic in uics:
                rec = self._record(ctx, store, uic)
                if rec is not None and rec is not _NOT_FOUND:
                    yield rec
            # Kayıtlar bu işaretle birlikte veritabanına yazılır; "dirty" ancak ondan SONRA temizlenir
            # (arada kesilirse kayıtlar bir sonraki çalıştırmada yeniden yazılır, kaybolmaz).
            yield CheckpointMark(SYNC_TASK, {"full": full})
            store.clear_dirty(uics)

    # --- sicil portalı ---
    def _portal_client(self, ctx: FetchContext, opts: dict) -> bgp.PortalClient:
        rpm = float(opts["portal_requests_per_minute"] or 0)
        rpm = min(rpm if rpm > 0 else DEFAULT_OPTIONS["portal_requests_per_minute"], bgp.MAX_REQUESTS_PER_MINUTE)
        cfg = ctx.config.model_copy(update={
            "requests_per_minute": rpm,
            "max_retries": 0,  # 429/5xx'te bekleme burada (_portal_check) yapılır
            "proxy": opts.get("portal_proxy") or None,  # data.egov.bg proxy'si portal için kullanılmaz
            "timeout_seconds": 60, "connect_timeout_seconds": 20,
        })
        return bgp.PortalClient((self._portal_factory or HttpClient)(cfg))

    def _portal_check(self, ctx: FetchContext, store: BgStore, portal: bgp.PortalClient, uic: str,
                      opts: dict) -> bool:
        """Şirketi portaldan sorgulayıp kaydeder. False: portal adımı bu çalıştırmada durmalı."""
        pause = float(opts["portal_pause_seconds"])
        max_busy = int(opts["portal_max_busy"])
        for attempt in range(max_busy + 1):
            try:
                data = portal.fetch(uic)
            except bgp.PortalRefused as e:
                ctx.log.error("BG portal: istek reddedildi (%s); portal adımı durduruldu", e)
                ctx.stats["bg_portal_stopped"] = 1
                return False
            except bgp.PortalBusy as e:
                ctx.stats["bg_portal_busy"] += 1
                if attempt == max_busy:
                    ctx.log.warning("BG portal: %s; arka arkaya %d hata, portal adımı sonraki çalıştırmaya kaldı",
                                    e, max_busy + 1)
                    ctx.stats["bg_portal_stopped"] = 1
                    return False
                ctx.log.warning("BG portal: %s (%s); %.0f sn bekleniyor", e, uic, pause)
                self._sleep(pause)
                pause = min(pause * 2, float(opts["portal_max_pause_seconds"]))
                continue
            store.save_portal(uic, data)
            ctx.stats["bg_portal_found" if data else "bg_portal_not_found"] += 1
            return True
        return False  # max_busy < 0 ise döngüye girilmez

    def _portal_fill(self, ctx: FetchContext, store: BgStore, full: bool) -> Iterator[Item]:
        opts = self._options(ctx)
        if not opts["portal_fill"]:
            return
        limit = int(opts["portal_max_per_run"] or 0)
        ctx.stats["bg_portal_pending"] = store.portal_pending()
        ctx.log.info("BG portal: %d şirket sırada; bu çalıştırmada en çok %s", ctx.stats["bg_portal_pending"],
                     limit or "hepsi")
        portal = self._portal_client(ctx, opts)
        done, stopped = 0, False
        try:
            while not stopped and (not limit or done < limit):
                uics = store.portal_candidates(min(PORTAL_BATCH, limit - done) if limit else PORTAL_BATCH)
                if not uics:
                    break
                for uic in uics:
                    if not self._portal_check(ctx, store, portal, uic, opts):
                        stopped = True
                        break
                    done += 1
                    if done % PORTAL_EMIT_EVERY == 0:
                        yield from self._emit(ctx, store, full)
        finally:
            portal.close()
        yield from self._emit(ctx, store, full)

    def _store(self, ctx: FetchContext) -> BgStore:
        return BgStore(ctx.settings.data_dir / "bg" / STORE_FILE)

    def _sync(self, ctx: FetchContext, full: bool) -> Iterator[Item]:
        store = self._store(ctx)
        try:
            self._prepare(ctx, store)
            cp = ctx.get_checkpoint(SYNC_TASK)
            if full and not (cp and cp.get("full")):
                store.mark_all_dirty()  # bir kez: yarıda kalırsa kalan "dirty" kayıtlarla devam edilir
                yield CheckpointMark(SYNC_TASK, {"full": True})
            full = full or bool(cp and cp.get("full"))
            yield from self._emit(ctx, store, full)
            yield from self._portal_fill(ctx, store, full)
            yield CheckpointMark(SYNC_TASK, None)
        finally:
            store.close()

    def iter_full(self, ctx: FetchContext) -> Iterator[Item]:
        return self._sync(ctx, full=True)

    def iter_incremental(self, ctx: FetchContext) -> Iterator[Item]:
        return self._sync(ctx, full=False)

    def iter_by_ids(self, ctx: FetchContext, ids: Iterable[str]) -> Iterator[Item]:
        store = self._store(ctx)
        portal = None
        try:
            self._prepare(ctx, store)
            opts = self._options(ctx)
            wanted = list(dict.fromkeys(i.strip() for i in ids if i and i.strip()))
            if opts["portal_on_refresh"] and wanted:
                portal = self._portal_client(ctx, opts)
            for uic in wanted:
                if portal is not None and EIK.fullmatch(uic) and not self._portal_check(ctx, store, portal, uic, opts):
                    portal.close()  # portal durdu: kalanlar elde olan bilgiyle yazılır
                    portal = None
                rec = self._record(ctx, store, uic)
                if rec is _NOT_FOUND:
                    ctx.stats["ids_not_found"] += 1
                elif rec is not None:
                    yield rec
        finally:
            if portal is not None:
                portal.close()
            store.close()
