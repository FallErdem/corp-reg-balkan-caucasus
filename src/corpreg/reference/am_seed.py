"""Ermenistan taramasının başlangıç verisi: SRC (Devlet Gelir Komitesi) mükellef listelerinden arama planı.

Neden gerekli: Ermenistan sicil portalında "tüm kayıtları listele" yok; yalnız ada göre arama var ve bir arama
en fazla 200 sonuç veriyor. Hangi kelimelerle aranacağını bilmek için SRC'nin yayımladığı mükellef listelerindeki
adları kullanırız (https://www.src.am , "Information on taxpayers" bölümü; Excel dosyaları). Bu listeler vergi
numarası, ad ve bazılarında hukuki tür içerir.

Üretilen dosya (am_seed.json.gz, repoda):
- queries.legal      : tüzel kişileri kapsayan aramalar
- queries.individual : bireysel girişimciler için EK aramalar (tüzel aramalarının kapsamadıklarını kapsar)
- tins.legal / tins.individual : SRC'deki vergi numaraları (tarama sonunda bulunamayanlar numarayla aranır)

Arama seçimi:
1. Adlar portalın kurallarıyla normalleştirilir (tür eki atılır, noktalama boşluk olur, büyük harf).
2. Adlarda geçen parçalar (3+ karakter, kelime arası boşluk dahil) sayılır. Bir parça en fazla RARE_MAX
   vergi numarasının adında geçiyorsa "nadir" sayılır. Portalda aynı parça SRC'ye göre ~3 kat fazla kayıtta
   geçtiği için (doğrulama 2026-12-08) RARE_MAX=40, portalın 200 sonuç sınırının altında kalacak şekilde seçildi.
3. Kademeli sayım: bir parça zaten nadirse ondan uzun parçalara bakılmaz (kısa olan uzunun bulduğu her kaydı
   zaten bulur). Yalnız sık geçen parçalar bir karakter uzatılır.
4. Açgözlü küme örtüsü: her adımda en çok yeni vergi numarasını kapsayan nadir parça seçilir. Eşitlikte
   alfabetik sıra kullanılır; böylece aynı girdiden hep aynı plan çıkar.
5. Hiç nadir parçası olmayan adlar (ör. "ՀՐԱԶԴԱՆ", "ՄԱՍԻՍ" gibi çok yaygın adlar) için arama eklenmez:
   adın tamamıyla arama portalda 200 sınırına takılıyor (doğrulama 2026-12-08: 20 örneğin 18'i), yani bulmayı
   garanti etmiyor. Bu kayıtlar taramanın sonunda vergi numarasıyla (kesin eşleşme) aranır.

Yeniden üretmek için: SRC Excel dosyalarını bir klasöre indirip
    python -m corpreg.reference.am_seed <klasör>
Eski .xls biçimindeki dosyalar için `pip install xlrd` gerekir (yalnız üretimde; tarama sırasında gerekmez).
Mevcut dosya 2026-12-08'de, SRC sitesinden 3 Aralık 2026'da toplanmış 109 Excel dosyasından üretildi (dosyalar
github.com/opendataam/arm-tax-major arşivinden alındı; her dosyanın SHA-256 özeti plan dosyasında saklıdır).
"""

from __future__ import annotations

import gzip
import hashlib
import heapq
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import islice
from pathlib import Path

log = logging.getLogger(__name__)

SEED_PATH = Path(__file__).with_name("am_seed.json.gz")
SEED_VERSION = 1
RARE_MAX = 40
MIN_GRAM = 3
MAX_GRAM = 40
LEGAL, INDIVIDUAL = "legal", "individual"

_TIN_RE = re.compile(r"^\d{8}$")
_ARMENIAN_RE = re.compile(r"[Ա-և]")
_HEADER_SCAN_ROWS = 15
# Sütun başlıkları (SRC dosyalarında görülen biçimler, doğrulama 2026-12-08)
_TIN_HEADER = re.compile(r"ՀՎՀՀ")
_NAME_HEADER = re.compile(r"անվանում|հարկ\s+վճարող$", re.IGNORECASE)
_FORM_HEADER = re.compile(r"կազմակերպաիրավական", re.IGNORECASE)
# Tür sütununda bireysel girişimciyi gösteren ifadeler. "Անհատական (ընտանեկան) ձեռնարկություն" (eski tip
# bireysel/aile işletmesi) bir tüzel kişi türüdür, bireysel girişimci DEĞİLDİR; bu yüzden tam ifade aranır.
_INDIVIDUAL_FORM = re.compile(r"անհատ\s+ձեռնարկատեր|^\s*\(?Ա/?Ձ\)?\s*$|\(Ա/?Ձ\)", re.IGNORECASE)
# Tür sütunu olmayan dosyalarda addan tahmin: tırnaklı ya da tüzel kişi eki taşıyan adlar tüzel kişidir.
_SRC_FORM_CODES = ("ՍՊԸ", "ՓԲԸ", "ԲԲԸ", "ՀԿ", "ՀՄԴ", "ՊՈԱԿ", "ՀՈԱԿ", "Ա/Կ", "Գ/Կ", "Ս/Կ", "Պ/Ձ", "Դ/Ձ", "ԱՍ",
                   "ԱՐՀԿ", "ՀՄ", "ԻԱՄ")
_LEGAL_HINT = re.compile(r"[«»\"<>]|\b(?:" + "|".join(map(re.escape, _SRC_FORM_CODES)) + r")\b|ՀԻՄՆԱԴՐԱՄ|ԸՆԿԵՐՈՒԹՅՈՒՆ")
_INDIVIDUAL_SUFFIX = re.compile(r"(?:\bԱ/?Ձ|ԱՆՀԱՏ\.?\s*ՁԵՌՆԱՐԿ\.?)\s*$")


# --- SRC dosyalarını okuma ----------------------------------------------------------------------------

@dataclass
class Taxpayer:
    names: set[str] = field(default_factory=set)         # ham adlar (farklı dosyalarda farklı olabilir)
    form_votes: Counter = field(default_factory=Counter)  # tür sütunundan: legal / individual


def normalize_name(name: str) -> str:
    """SRC adını portalın aranabilir biçimine çevirir: sondaki tür ekleri atılır, noktalama boşluk olur."""
    # Döngüsel içe aktarmayı önlemek için burada (am modülü de bu dosyayı kullanacak).
    from corpreg.countries.am import search_text

    text = search_text(name)
    words = text.split()
    codes = {search_text(c) for c in (*_SRC_FORM_CODES, "Ա/Ձ")} | {"ԱՁ"}
    # "Ա/Ձ" gibi kodlar normalleşince "Ա Ձ" olur: sondaki iki/tek kelimelik kod parçalarını at
    changed = True
    while changed and len(words) > 1:
        changed = False
        for code in codes:
            parts = code.split()
            if len(words) > len(parts) and words[-len(parts):] == parts:
                words = words[: -len(parts)]
                changed = True
    return " ".join(words)


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _tin(value) -> str | None:
    text = _cell(value)
    if text.isdigit() and 6 <= len(text) <= 8:  # Excel baştaki sıfırları sayıya çevirince silebiliyor
        text = text.zfill(8)
    return text if _TIN_RE.match(text) else None


def _iter_sheets(path: Path):
    """Bir Excel dosyasının sayfalarını satır listeleri olarak verir (.xlsx ve eski .xls)."""
    if path.suffix.lower() == ".xls":
        import xlrd  # yalnız eski biçim için gerekir

        for sh in xlrd.open_workbook(str(path)).sheets():
            yield sh.name, (sh.row_values(r) for r in range(sh.nrows))
    else:
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                yield ws.title, ws.iter_rows(values_only=True)
        finally:
            wb.close()


def _find_header(rows: list[list]) -> tuple[int, int, int, int | None] | None:
    """(başlık satırı, vergi no sütunu, ad sütunu, tür sütunu) ya da tablo değilse None."""
    for r, row in enumerate(rows):
        cells = [_cell(c) for c in row]
        tin = [i for i, c in enumerate(cells) if c and len(c) < 80 and _TIN_HEADER.search(c)]
        name = [i for i, c in enumerate(cells) if c and len(c) < 120 and _NAME_HEADER.search(c)]
        if tin and name:
            form = [i for i, c in enumerate(cells) if c and _FORM_HEADER.search(c)]
            return r, tin[0], name[0], (form[0] if form else None)
    return None


def read_workbook(path: Path, taxpayers: dict[str, Taxpayer]) -> int:
    """Bir SRC dosyasındaki (vergi no, ad, tür) satırlarını okur; okunan satır sayısını döndürür.

    Başlığında vergi no ve ad sütunu olan tablo sayfaları okunur; diğerleri (ör. şirket başına dikey
    bilgi sayfaları) atlanır.
    """
    count = 0
    for title, rows in _iter_sheets(path):
        rows = iter(rows)
        head = [list(r) for r in islice(rows, _HEADER_SCAN_ROWS)]
        found = _find_header(head)
        if found is None:
            log.debug("%s / %s: tablo başlığı yok, atlandı", path.name, title)
            continue
        h, tin_col, name_col, form_col = found
        for row in (*head[h + 1:], *rows):
            row = list(row)
            if len(row) <= max(tin_col, name_col):
                continue
            tin, name = _tin(row[tin_col]), _cell(row[name_col])
            if not tin or not _ARMENIAN_RE.search(name):
                continue
            tp = taxpayers.setdefault(tin, Taxpayer())
            tp.names.add(name)
            if form_col is not None and form_col < len(row) and (form := _cell(row[form_col])):
                tp.form_votes[INDIVIDUAL if _INDIVIDUAL_FORM.search(form) else LEGAL] += 1
            count += 1
    return count


def classify(tp: Taxpayer) -> str:
    """Tür sütunu varsa oy çokluğu; yoksa addan tahmin (tırnak / tüzel kişi eki -> tüzel)."""
    if tp.form_votes:
        return INDIVIDUAL if tp.form_votes[INDIVIDUAL] > tp.form_votes[LEGAL] else LEGAL
    names = [" ".join(n.upper().split()) for n in tp.names]
    if any(_INDIVIDUAL_SUFFIX.search(n) for n in names):
        return INDIVIDUAL
    return LEGAL if any(_LEGAL_HINT.search(n) for n in names) else INDIVIDUAL


# --- arama planı ------------------------------------------------------------------------------------

def _grams(text: str, length: int) -> set[str]:
    return {
        g for i in range(len(text) - length + 1)
        if (g := text[i:i + length])[0] != " " and g[-1] != " "
    }


def rare_grams(texts: dict[str, set[str]], rare_max: int = RARE_MAX) -> dict[str, set[str]]:
    """Nadir parçalar -> o parçayı adında taşıyan vergi numaraları (kademeli sayım, bkz. modül açıklaması).

    texts: vergi no -> normalleştirilmiş adlar
    """
    result: dict[str, set[str]] = {}
    frequent: set[str] = set()  # şimdiye kadar sık bulunan parçalar (tüm uzunluklar)

    def dominated(g: str) -> bool:
        # Parçanın bir karakter kısaltılmış baş/son hali (sondaki boşluk atılarak) sık değilse, bu parça
        # nadir bir kısa parçayı içerir: o kısa parça daha geniş kapsar, uzun olana gerek yok.
        for sub in (g[:-1].rstrip(), g[1:].lstrip()):
            if len(sub) >= MIN_GRAM and sub not in frequent:
                return True
        return False

    for length in range(MIN_GRAM, MAX_GRAM + 1):
        owners: dict[str, set[str]] = defaultdict(set)
        for tin, names in texts.items():
            for text in names:
                for g in _grams(text, length):
                    if length > MIN_GRAM and dominated(g):
                        continue
                    owners[g].add(tin)
        new_frequent = 0
        for g, tins in owners.items():
            if len(tins) <= rare_max:
                result[g] = tins
            else:
                frequent.add(g)
                new_frequent += 1
        if not new_frequent:
            break
    return result


def greedy_cover(candidates: dict[str, set[str]], targets: set[str]) -> tuple[list[str], set[str]]:
    """targets'taki vergi numaralarını kapsayan küçük bir parça listesi (açgözlü küme örtüsü)."""
    cand = {g: tins & targets for g, tins in candidates.items()}
    heap = [(-len(t), g) for g, t in cand.items() if t]
    heapq.heapify(heap)
    covered: set[str] = set()
    chosen: list[str] = []
    while heap:
        neg, g = heapq.heappop(heap)
        gain = len(cand[g] - covered)
        if gain == 0:
            continue
        if gain < -neg:  # kazanç azalmış: güncel değerle sıraya geri koy
            heapq.heappush(heap, (-gain, g))
            continue
        covered |= cand[g]
        chosen.append(g)
    return chosen, covered


def build_plan(taxpayers: dict[str, Taxpayer], rare_max: int = RARE_MAX) -> dict:
    kinds = {tin: classify(tp) for tin, tp in taxpayers.items()}
    texts: dict[str, set[str]] = {}
    for tin, tp in taxpayers.items():
        norm = {t for n in tp.names if len(t := normalize_name(n)) >= MIN_GRAM}
        if norm:
            texts[tin] = norm
    candidates = rare_grams(texts, rare_max)
    legal = {t for t in texts if kinds[t] == LEGAL}
    individual = {t for t in texts if kinds[t] == INDIVIDUAL}

    q_legal, cov_legal = greedy_cover(candidates, legal)
    # Tüzel kişi aramaları bazı bireyselleri de bulur; bireysel planı yalnız kalanları kapsar.
    by_legal_queries = set().union(*(candidates[g] for g in q_legal)) if q_legal else set()
    q_ind, cov_ind = greedy_cover(candidates, individual - by_legal_queries)
    return {
        "queries": {LEGAL: q_legal, INDIVIDUAL: q_ind},
        "tins": {
            LEGAL: sorted(t for t, k in kinds.items() if k == LEGAL),
            INDIVIDUAL: sorted(t for t, k in kinds.items() if k == INDIVIDUAL),
        },
        "stats": {
            "taxpayers": len(taxpayers),
            "with_searchable_name": len(texts),
            "legal": len(legal),
            "individual": len(individual),
            # Nadir parçası olmayan (adı çok yaygın) kayıtlar: aramayla ayırt edilemez, vergi numarasıyla bulunur.
            "legal_without_rare_gram": len(legal - cov_legal),
            "individual_without_rare_gram": len(individual - by_legal_queries - cov_ind),
            "rare_max": rare_max,
        },
    }


def build_seed(folder: Path, rare_max: int = RARE_MAX) -> dict:
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".xlsx", ".xls"))
    if not files:
        raise FileNotFoundError(f"{folder} içinde Excel dosyası yok")
    taxpayers: dict[str, Taxpayer] = {}
    sources = []
    for p in files:
        try:
            rows = read_workbook(p, taxpayers)
        except Exception as e:  # noqa: BLE001 - tek bozuk dosya tüm üretimi durdurmasın; kayda geçer
            log.warning("%s okunamadı: %r", p.name, e)
            rows = None
        sources.append({"file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "rows": rows})
    plan = build_plan(taxpayers, rare_max)
    return {"version": SEED_VERSION, "generated_on": date.today().isoformat(), "source": "SRC (src.am) mükellef listeleri",
            "source_files": sources, **plan}


def write_seed(seed: dict, path: Path = SEED_PATH) -> None:
    data = json.dumps(seed, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    with gzip.GzipFile(path, "wb", mtime=0) as f:  # mtime=0: aynı içerik -> aynı dosya
        f.write(data)


# --- okuma (tarama sırasında) -------------------------------------------------------------------------

@dataclass(frozen=True)
class AmSeed:
    queries_legal: list[str]
    queries_individual: list[str]
    tins_legal: list[str]
    tins_individual: list[str]
    generated_on: str


def load_seed(path: Path = SEED_PATH) -> AmSeed:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("version") != SEED_VERSION:
        raise ValueError(f"{path.name}: desteklenmeyen sürüm {data.get('version')!r}")
    return AmSeed(
        queries_legal=data["queries"][LEGAL],
        queries_individual=data["queries"][INDIVIDUAL],
        tins_legal=data["tins"][LEGAL],
        tins_individual=data["tins"][INDIVIDUAL],
        generated_on=data["generated_on"],
    )


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("kullanım: python -m corpreg.reference.am_seed <SRC Excel klasörü>", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    seed = build_seed(Path(argv[0]))
    write_seed(seed)
    s = seed["stats"]
    print(f"{SEED_PATH} yazıldı: {len(seed['queries'][LEGAL])} tüzel + {len(seed['queries'][INDIVIDUAL])} bireysel arama, "
          f"{s['legal']} tüzel + {s['individual']} bireysel vergi numarası")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
