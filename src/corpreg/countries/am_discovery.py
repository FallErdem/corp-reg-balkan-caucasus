"""Ermenistan sicil portalında kayıtların bulunması (kimlik + ad listesi).

Portalda "tüm kayıtları listele" yok; yalnız ada göre arama var (en fazla 200 sonuç). Kayıtlar aşamalı aramayla
bulunur. Detay sayfaları burada çekilmez; bu modül yalnız hangi kayıtların var olduğunu toplar.

Aşamalar (her çalıştırmada sırayla; tamamlanmış aramalar atlanır):
1. plan      : SRC listelerinden üretilen aramalar (reference/am_seed). Bireyseller açıksa onların ek aramaları da.
2. control   : Kapsamı ölçmek için rastgele (sabit tohumlu) CONTROL_SIZE Ermeni harf üçlüsü. Sonuçları ayrı
               tutulur ve kartopu bu üçlüleri aramaz; böylece "kartopu sonunda kontrol örneğinin ne kadarı bulundu"
               tarafsız bir kapsam tahmini olur. Ölçümden sonra kontrol sonuçları da listeye eklenir.
3. snowball  : Bulunan adlarda geçen, henüz aranmamış Ermeni harf üçlüleri aranır. 200 sınırına takılan her arama,
               bulunan adlarda o aramadan sonra gerçekten gelen karakterle bir karakter uzatılır. Yeni arama
               kalmayınca biter.
4. deep      : (isteğe bağlı) 38^3 Ermeni harf üçlüsünün tamamı + aynı uzatma kuralı. Adında portalda 200'den az
               sonuç veren bir Ermeni harf üçlüsü bulunan her kaydı bulur.

Bireysel girişimciler kapalıyken (include_individuals=False) aramalar yine bireyselleri döndürür ve onlar da
listeye yazılır, ama yeni arama üretilirken (harf üçlüsü ve uzatma) bireysellerin adları kullanılmaz: bireyseller
kayıtların çoğunluğu olduğundan, onların adlarından türeyen aramalar tüzel kişi bulmak için verimsizdir.

Kaldığı yerden devam: durum data/am/discovery.sqlite dosyasında tutulur. Her aramanın sonuçları ve "tamamlandı"
bilgisi tek bir işlemde (transaction) yazılır; çalıştırma kesilirse bir sonraki çalıştırma tamamlanmış aramaları
tekrar yapmaz.
"""

from __future__ import annotations

import json
import logging
import random
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timezone
from pathlib import Path

from corpreg.countries.am import (
    INDIVIDUAL_CODE,
    MAX_SEARCH_RESULTS,
    MIN_QUERY_LENGTH,
    SearchResult,
    search_text,
    split_title,
)

log = logging.getLogger(__name__)

ARMENIAN_LETTERS = "ԱԲԳԴԵԶԷԸԹԺԻԼԽԾԿՀՁՂՃՄՅՆՇՈՉՊՋՌՍՎՏՐՑՒՓՔՕՖ"  # 38 büyük harf
_ARMENIAN_RUN = re.compile(f"[{ARMENIAN_LETTERS}]{{3,}}")
CONTROL_SIZE = 300
CONTROL_SEED = 20261208
PROGRESS_EVERY = 100  # kaç aramada bir ilerleme log'u (~1,5 dakika)

PHASE_PLAN, PHASE_CONTROL, PHASE_SNOWBALL, PHASE_DEEP = "plan", "control", "snowball", "deep"

SearchFn = Callable[[str], SearchResult]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS queries (
    query    TEXT PRIMARY KEY,
    phase    TEXT NOT NULL,
    reported INTEGER NOT NULL,   -- portalın bildirdiği sonuç sayısı (en fazla 200)
    hits     INTEGER NOT NULL,   -- sayfada listelenen kayıt sayısı
    new      INTEGER NOT NULL,   -- bu aramayla ilk kez görülen kayıt sayısı
    done_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    uid         TEXT PRIMARY KEY,    -- portalın benzersiz kimliği
    title       TEXT NOT NULL,       -- ekrandaki ad (tür ekiyle)
    text        TEXT NOT NULL,       -- adın aranabilir hali (tür eki yok)
    individual  INTEGER NOT NULL,    -- bireysel girişimci mi (Ա/Ձ)
    first_query TEXT NOT NULL,
    uncapped    INTEGER NOT NULL DEFAULT 0,  -- en az bir kez 200 sınırına takılmamış bir aramada görüldü
    first_seen  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS control_hits (
    uid   TEXT NOT NULL,
    title TEXT NOT NULL,
    query TEXT NOT NULL,
    PRIMARY KEY (uid, query)
);
-- Detay sayfası çekilen kayıtlar (vergi numarasıyla tamamlama aşaması hangi numaraların görüldüğünü buradan bilir)
CREATE TABLE IF NOT EXISTS details (
    uid                 TEXT PRIMARY KEY,
    registration_number TEXT,
    tax_id              TEXT,
    fetched_at          TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def item_fields(title: str) -> tuple[str, bool]:
    """Ekrandaki addan (aranabilir metin, bireysel mi)."""
    name, code = split_title(title)
    return search_text(name), code == INDIVIDUAL_CODE


class DiscoveryStore:
    """Bulma durumunun SQLite dosyası."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")  # elektrik kesilse de tamamlanan arama kaybolmasın
        self.db.executescript(_SCHEMA)
        if self.get_meta("created_at") is None:
            with self.db:
                self.db.execute("INSERT INTO meta VALUES ('created_at', ?)", (_now(),))

    def close(self) -> None:
        self.db.close()

    # --- meta ---
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, value))

    # --- aramalar ---
    def done_queries(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT query FROM queries")}

    def capped_queries(self, skip_phase: str | None = None) -> list[str]:
        """200 sınırına takılan aramalar (istenirse bir aşamanınkiler hariç)."""
        rows = self.db.execute("SELECT query, phase FROM queries WHERE reported >= ? ORDER BY query",
                               (MAX_SEARCH_RESULTS,))
        return [q for q, phase in rows if phase != skip_phase]

    def record(self, query: str, phase: str, result: SearchResult, control: bool = False) -> int:
        """Bir aramanın sonucunu ve tamamlandığını tek işlemde yazar; yeni kayıt sayısını döndürür."""
        now = _now()
        with self.db:  # tek işlem: ya hepsi ya hiçbiri
            if control:
                self.db.executemany(
                    "INSERT OR IGNORE INTO control_hits (uid, title, query) VALUES (?, ?, ?)",
                    [(h.uid, h.title, query) for h in result.hits],
                )
                new = 0
            else:
                uids = [h.uid for h in result.hits]
                known = {r[0] for r in self.db.execute(
                    f"SELECT uid FROM items WHERE uid IN ({','.join('?' * len(uids))})", uids)} if uids else set()
                rows = []
                for h in result.hits:
                    text, individual = item_fields(h.title)
                    rows.append((h.uid, h.title, text, int(individual), query, int(not result.capped), now))
                # Ad değişmişse en son görülen ad saklanır.
                self.db.executemany(
                    """INSERT INTO items (uid, title, text, individual, first_query, uncapped, first_seen)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(uid) DO UPDATE SET title = excluded.title, text = excluded.text,
                           individual = excluded.individual, uncapped = MAX(items.uncapped, excluded.uncapped)""",
                    rows,
                )
                new = len(set(uids) - known)
            self.db.execute(
                "INSERT INTO queries (query, phase, reported, hits, new, done_at) VALUES (?, ?, ?, ?, ?, ?)",
                (query, phase, result.reported_count, len(result.hits), new, now),
            )
        return new

    # --- kayıtlar ---
    def item_count(self, individual: bool | None = None) -> int:
        if individual is None:
            return self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        return self.db.execute("SELECT COUNT(*) FROM items WHERE individual = ?", (int(individual),)).fetchone()[0]

    def iter_texts(self, include_individuals: bool) -> Iterator[str]:
        sql = "SELECT text FROM items" + ("" if include_individuals else " WHERE individual = 0")
        yield from (r[0] for r in self.db.execute(sql))

    def has_uids(self, uids: Iterable[str]) -> set[str]:
        uids = list(uids)
        found: set[str] = set()
        for i in range(0, len(uids), 900):  # SQLite parametre sınırı
            chunk = uids[i:i + 900]
            found |= {r[0] for r in self.db.execute(
                f"SELECT uid FROM items WHERE uid IN ({','.join('?' * len(chunk))})", chunk)}
        return found

    def control_sample(self) -> dict[str, str]:
        """Kontrol örneği: 200 sınırına takılmamış kontrol aramalarının bulduğu kayıtlar (uid -> ad)."""
        rows = self.db.execute(
            """SELECT c.uid, c.title FROM control_hits c JOIN queries q ON q.query = c.query
               WHERE q.reported < ?""", (MAX_SEARCH_RESULTS,))
        return dict(rows.fetchall())

    def merge_control(self) -> int:
        """Kontrol aramalarının sonuçlarını kayıt listesine ekler; eklenen yeni kayıt sayısını döndürür."""
        before = self.item_count()
        now = _now()
        rows = self.db.execute(
            """SELECT c.uid, c.title, c.query, q.reported FROM control_hits c JOIN queries q ON q.query = c.query
               ORDER BY c.query""").fetchall()
        with self.db:
            for uid, title, query, reported in rows:
                text, individual = item_fields(title)
                self.db.execute(
                    """INSERT INTO items (uid, title, text, individual, first_query, uncapped, first_seen)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(uid) DO UPDATE SET uncapped = MAX(items.uncapped, excluded.uncapped)""",
                    (uid, title, text, int(individual), query, int(reported < MAX_SEARCH_RESULTS), now),
                )
        return self.item_count() - before

    # --- detaylar ---
    def detail_uids(self, include_individuals: bool, after: str | None) -> list[str]:
        """Detayı çekilecek kayıtlar, kimliğe göre sıralı (after verilirse ondan sonrakiler)."""
        sql = "SELECT uid FROM items WHERE uid > ?" + ("" if include_individuals else " AND individual = 0")
        return [r[0] for r in self.db.execute(sql + " ORDER BY uid", (after or "",))]

    def item_title(self, uid: str) -> str | None:
        row = self.db.execute("SELECT title FROM items WHERE uid = ?", (uid,)).fetchone()
        return row[0] if row else None

    def add_item(self, uid: str, title: str, query: str) -> None:
        """Arama motoru dışında bulunan bir kaydı ekler (ör. vergi numarasıyla tamamlama)."""
        text, individual = item_fields(title)
        with self.db:
            self.db.execute(
                """INSERT INTO items (uid, title, text, individual, first_query, uncapped, first_seen)
                   VALUES (?, ?, ?, ?, ?, 1, ?) ON CONFLICT(uid) DO NOTHING""",
                (uid, title, text, int(individual), query, _now()),
            )

    def mark_detail(self, uid: str, registration_number: str | None, tax_id: str | None) -> None:
        with self.db:
            self.db.execute(
                """INSERT INTO details (uid, registration_number, tax_id, fetched_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(uid) DO UPDATE SET registration_number = excluded.registration_number,
                       tax_id = excluded.tax_id, fetched_at = excluded.fetched_at""",
                (uid, registration_number, tax_id, _now()),
            )

    def has_detail(self, uid: str) -> bool:
        return self.db.execute("SELECT 1 FROM details WHERE uid = ?", (uid,)).fetchone() is not None

    def detail_tax_ids(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT tax_id FROM details WHERE tax_id IS NOT NULL")}

    def phase_summary(self) -> dict[str, dict]:
        rows = self.db.execute(
            "SELECT phase, COUNT(*), SUM(reported >= ?), SUM(new) FROM queries GROUP BY phase ORDER BY phase",
            (MAX_SEARCH_RESULTS,))
        return {p: {"queries": n, "capped": c or 0, "new_items": s or 0} for p, n, c, s in rows}


# --- aday aramaların üretimi -------------------------------------------------------------------------

def armenian_trigrams(text: str) -> set[str]:
    """Metindeki ardışık üç Ermeni harfinden oluşan parçalar."""
    out: set[str] = set()
    for run in _ARMENIAN_RUN.findall(text):
        out.update(run[i:i + 3] for i in range(len(run) - 2))
    return out


def continuations(capped: Iterable[str], texts: Iterable[str]) -> set[str]:
    """200 sınırına takılan her arama için, adlarda o aramadan hemen sonra gelen karakterle uzatılmış aramalar.

    Sonraki karakter boşluksa ondan sonraki karakter de eklenir (arama boşlukla bitemez). Ad aramayla bitiyorsa
    o geçiş için uzatma yoktur. Verimlilik: aramalar ilk üç karakterlerine göre indekslenir; her ad tek geçişte
    taranır.
    """
    by_prefix: dict[str, list[str]] = defaultdict(list)
    for q in capped:
        if len(q) >= MIN_QUERY_LENGTH:
            by_prefix[q[:3]].append(q)
    if not by_prefix:
        return set()
    out: set[str] = set()
    for text in texts:
        for i in range(len(text) - 2):
            for q in by_prefix.get(text[i:i + 3], ()):
                end = i + len(q)
                if end >= len(text) or not text.startswith(q, i):
                    continue
                ext = q + text[end]
                if text[end] == " ":
                    if end + 1 >= len(text):
                        continue
                    ext += text[end + 1]
                out.add(ext)
    return out


def control_queries(exclude: set[str]) -> list[str]:
    """Kontrol örneği için sabit tohumlu rastgele Ermeni harf üçlüleri (plan aramalarıyla çakışmayanlar)."""
    rng = random.Random(CONTROL_SEED)
    pool = [a + b + c for a in ARMENIAN_LETTERS for b in ARMENIAN_LETTERS for c in ARMENIAN_LETTERS]
    rng.shuffle(pool)
    return [q for q in pool if q not in exclude][:CONTROL_SIZE]


# --- motor ------------------------------------------------------------------------------------------

class Discovery:
    def __init__(
        self,
        store: DiscoveryStore,
        search: SearchFn,
        queries_legal: list[str],
        queries_individual: list[str],
        include_individuals: bool = False,
        deep: bool = False,
        stop_snowball: bool = False,
        stats: Counter | None = None,
        logger: logging.Logger | None = None,
    ):
        self.store = store
        self.search = search
        self.queries_legal = queries_legal
        self.queries_individual = queries_individual
        self.include_individuals = include_individuals
        self.deep = deep
        self.stop_snowball = stop_snowball
        self.stats = stats if stats is not None else Counter()
        self.log = logger or log
        self._done = store.done_queries()
        self._since_log = 0

    # --- tek arama ---
    def _run_query(self, query: str, phase: str, control: bool = False) -> None:
        query = search_text(query)
        if len(query) < MIN_QUERY_LENGTH or query in self._done:
            return
        result = self.search(query)
        new = self.store.record(query, phase, result, control=control)
        self._done.add(query)
        self.stats[f"am_queries_{phase}"] += 1
        self.stats[f"am_new_items_{phase}"] += new
        if result.capped:
            self.stats[f"am_capped_{phase}"] += 1
        self._since_log += 1
        if self._since_log >= PROGRESS_EVERY:
            self._since_log = 0
            self.log.info("AM bulma [%s]: %d arama yapıldı, toplam %d kayıt (%d bireysel)", phase,
                          len(self._done), self.store.item_count(), self.store.item_count(individual=True))

    def _run_all(self, queries: Iterable[str], phase: str, control: bool = False) -> int:
        n = 0
        for q in queries:
            before = len(self._done)
            self._run_query(q, phase, control)
            n += len(self._done) - before
        return n

    # --- aşamalar ---
    def run(self) -> dict:
        self.phase_plan()
        self.phase_control()
        if self.store.get_meta("control_merged") is None:
            # Kontrol örneği henüz ayrı: sonuçları listeye katılmamıştır; kontrol aramaları tamamlanmış sayıldığı
            # için kartopu onları tekrar yapmaz; 200 sınırına takılanlar da uzatılmaz.
            self.phase_snowball(skip_capped_phase=PHASE_CONTROL)
            coverage = self.measure_coverage()
            self.stats["am_control_merged_new_items"] += self.store.merge_control()
            self.store.set_meta("control_merged", _now())
        else:
            coverage = json.loads(self.store.get_meta("coverage") or "{}")
        # Kontrol sonuçları eklendikten sonra (ve sonraki çalıştırmalarda) kartopu yeni adaylarla tamamlanır.
        self.phase_snowball()
        if self.deep:
            self.phase_extend(PHASE_DEEP, initial=[
                a + b + c for a in ARMENIAN_LETTERS for b in ARMENIAN_LETTERS for c in ARMENIAN_LETTERS])
        summary = {"phases": self.store.phase_summary(), "items": self.store.item_count(),
                   "individual_items": self.store.item_count(individual=True),
                   "coverage": {k: coverage.get(k) for k in ("sample", "found", "ratio")}}
        self.store.set_meta("last_summary", json.dumps(summary, ensure_ascii=False))
        self.log.info("AM bulma bitti: %s", summary)
        return summary

    def phase_plan(self) -> None:
        self._run_all(self.queries_legal, PHASE_PLAN)
        if self.include_individuals:
            self._run_all(self.queries_individual, PHASE_PLAN)

    def phase_control(self) -> None:
        plan = {search_text(q) for q in (*self.queries_legal, *self.queries_individual)}
        self._run_all(control_queries(exclude=plan), PHASE_CONTROL, control=True)

    def phase_snowball(self, skip_capped_phase: str | None = None) -> None:
        if self.stop_snowball:
            self.log.info("AM bulma [snowball]: stop_snowball açık; kalan turlar atlandı")
            return
        self.phase_extend(PHASE_SNOWBALL, initial=[], trigrams_from_items=True, skip_capped_phase=skip_capped_phase)

    def phase_extend(self, phase: str, initial: list[str], trigrams_from_items: bool = False,
                     skip_capped_phase: str | None = None) -> None:
        """Yeni aday kalmayana kadar tur tur arar: (bulunan adlardaki harf üçlüleri) + (uzatmalar)."""
        self._run_all(initial, phase)
        round_no = 0
        while True:
            round_no += 1
            candidates: set[str] = set()
            if trigrams_from_items:
                for text in self.store.iter_texts(self.include_individuals):
                    candidates |= armenian_trigrams(text)
            capped = self.store.capped_queries(skip_phase=skip_capped_phase)
            candidates |= continuations(capped, self.store.iter_texts(self.include_individuals))
            todo = sorted(candidates - self._done)
            self.log.info("AM bulma [%s] tur %d: %d yeni aday arama", phase, round_no, len(todo))
            if not todo:
                break
            self._run_all(todo, phase)
            self.stats[f"am_rounds_{phase}"] = round_no

    def measure_coverage(self) -> dict:
        """Kontrol örneğinin (kartopu bu aramaları yapmadan) ne kadarının bulunduğu."""
        sample = self.store.control_sample()
        if not self.include_individuals:
            sample = {u: t for u, t in sample.items() if not item_fields(t)[1]}
        found = self.store.has_uids(sample)
        coverage = {"sample": len(sample), "found": len(found),
                    "ratio": round(len(found) / len(sample), 4) if sample else None}
        missing = sorted(sample[u] for u in set(sample) - found)[:20]
        self.store.set_meta("coverage", json.dumps({**coverage, "missing_examples": missing}, ensure_ascii=False))
        self.stats["am_coverage_sample"] = coverage["sample"]
        self.stats["am_coverage_found"] = coverage["found"]
        self.log.info("AM kapsam tahmini: kontrol örneğindeki %d kaydın %d'i bulundu (%s)",
                      coverage["sample"], coverage["found"], coverage["ratio"])
        return coverage


