"""Ermenistan (AM): Adalet Bakanlığı Tüzel Kişiler Devlet Sicili Ajansı'nın portalı, https://e-register.moj.am

Resmi API ya da toplu indirme yok. Portal iki tür HTML sayfası veriyor:
- /hy/search/companies?query=...  : ada (ya da tam vergi/kayıt numarasına) göre arama. En fazla 200 sonuç,
                                    sayfalama yok; 200'ü aşan aramada alfabetik ilk 200 kayıt gelir.
- /hy/companies/{benzersiz kimlik} : bir kaydın ücretsiz bilgileri (kayıt no, tarih, vergi no, adres, durum).
Ermenice sayfalar kullanılır: adı kaynağın kendi dilinde ve tür ekiyle (ör. «ԱԼՈՒԹՐԵՅԴ» ՍՊԸ) veriyor. İngilizce
sayfa aynı alanları verir; tek farkı varsa resmi İngilizce addır (çoğu kayıtta yok), bu yüzden çekilmez.

Portalın arama kuralları (doğrulama 2026-12-08):
- Arama yalnız adda yapılır; adın sonundaki tür eki (ՍՊԸ, Ա/Ձ ...) aranabilir metnin parçası değildir.
- Noktalama ve tire boşluğa dönüşür ("ԲԻԹԼԻՍ-21" kaydı "ԲԻԹԼԻՍ 21" ile bulunur), büyük/küçük harf fark etmez.
- En az 3 karakter gerekir; daha kısa aramalar boş döner.
- Aynı anda iki istek gelirse ikincisi 429 alır; sıralı isteklerde dakikada ~90 isteğe kadar sorun yok.

Dosyanın ilk bölümü yalnız sayfaları okur (ağ erişimi yok); sonundaki ülke modülü taramayı yürütür.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from html.parser import HTMLParser

import httpx

from corpreg.countries import register
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext, Item, SnapshotComplete
from corpreg.records import CompanyRecord
from corpreg.translit import to_latin

BASE_URL = "https://e-register.moj.am"
SEARCH_PATH = "/hy/search/companies"
COMPANY_PATH = "/hy/companies/{uid}"
SOURCE_NAME = "Armenia State Register of Legal Entities (e-register.moj.am)"
MIN_QUERY_LENGTH = 3
MAX_SEARCH_RESULTS = 200

# Adın sonuna portalın eklediği tür kodları. Gerçek taramada görülenler (doğrulama 2026-12-08, ~56 bin kayıt);
# kayıtların ~%0,1'inde kod yok, tür adı yazıyla yazılmış (o kayıtlarda legal_form boş kalır).
# Burada olmayan bir kod gelirse yine tür olarak alınır ve "unknown_legal_form_code" sayacı artar.
INDIVIDUAL_CODE = "Ա/Ձ"  # անհատ ձեռնարկատեր: bireysel girişimci
KNOWN_FORM_CODES = frozenset({
    "Ա/Ձ", "ՍՊԸ", "ՓԲԸ", "ԲԲԸ", "ՀԿ", "ԱՍ", "ԱՐՀԿ", "ՀՄ", "Դ/Ձ", "ՀՄԴ", "ՀՈԱԿ", "ԻԱՄ", "Ա/Կ",
    "ՊՈԱԿ", "Պ/Ձ", "Ս/Կ", "Լ(Տ)Ը", "Գ/ԿՏ", "ԿԿ", "Գ/Կ", "ՊՄ", "Ը/Ձ", "ՀՄՏ", "ՋԸ", "ԻԿ", "ԳՄ",
    "ԿՍ", "ՏՍ", "ԼՄ", "ԱԱՊ", "ՈԱԿ", "Կ(Տ)Ը", "ԱՀ", "ԳԱՁ", "ԱԿՄ", "ՓՊ", "ՊՄՏ", "ՓՁ",
})
# Tür kodu biçimi: Ermeni büyük harfleri, "/" ve parantez; en fazla 6 karakter.
_FORM_CODE_RE = re.compile(r"^[Ա-Ֆ/()]{2,6}$")

# Şirket sayfasındaki alan etiketleri (Ermenice sayfa)
LABEL_STATUS = "Կարգավիճակ"
LABEL_REG_NUMBER = "Գրանցման համար"
LABEL_REG_DATE = "Գրանցման ամսաթիվ"
LABEL_REG_BODY = "Գրանցող մարմին"
LABEL_TAX_ID = "ՀՎՀՀ"
LABEL_UNIQUE_ID = "Եզակի նույնականացուցիչ (ՁԿԴ)"
LABEL_ADDRESS = "Գտնվելու վայր"
LABEL_DECLARATIONS = "Իրական շահառուի հայտարարագրեր"  # gerçek faydalanıcı beyanları
KNOWN_LABELS = frozenset({
    LABEL_STATUS, LABEL_REG_NUMBER, LABEL_REG_DATE, LABEL_REG_BODY, LABEL_TAX_ID, LABEL_UNIQUE_ID,
    LABEL_ADDRESS, LABEL_DECLARATIONS,
})

# Durum metinleri. "Faal" ve "faaliyeti sona ermiş" metinleri gerçek sayfalardan alındı. Tasfiye sürecindeki
# bir kaydın metni henüz görülmedi; "լուծարման գործընթաց" (tasfiye süreci) geçen ve faal metni olmayan her
# metin liquidation sayılır. Başka her metin "unknown" olur, sayılır ve örneği saklanır.
STATUS_ACTIVE_TEXT = (
    "Լուծարման գործընթացում գտնվելու կամ գործունեության (գոյության) դադարման մասին պետական միասնական "
    "գրանցամատյանում տեղեկություններ գրառված չեն։"
)
STATUS_TERMINATED_TEXT = "Գործունեությունը դադարեցված է"
_LIQUIDATION_RE = re.compile(r"լուծարման\s+գործընթաց", re.IGNORECASE)

_RESULT_COUNT_RE = re.compile(r"\((\d+)\)")
_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
_POSTCODE_RE = re.compile(r"^\d{4}$")
_COMPANY_HREF_RE = re.compile(r"^/hy/companies/(\d+)$")


class PageFormatError(RuntimeError):
    """Sayfa beklenen biçimde değil (portal değişmiş olabilir)."""


# --- küçük HTML ağacı -------------------------------------------------------------------------------
# Standart kütüphanenin HTMLParser'ı ile sayfayı basit bir ağaca çeviririz; yeni bağımlılık gerekmez.

_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list[_Node | str] = field(default_factory=list)
    parent: _Node | None = None

    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())

    def text(self) -> str:
        parts: list[str] = []
        stack: list[_Node | str] = [self]
        while stack:
            n = stack.pop()
            if isinstance(n, str):
                parts.append(n)
            elif n.tag not in ("script", "style"):
                stack.extend(reversed(n.children))
        return " ".join(" ".join(parts).split())

    def iter(self, tag: str | None = None):
        for c in self.children:
            if isinstance(c, _Node):
                if tag is None or c.tag == tag:
                    yield c
                yield from c.iter(tag)

    def find(self, tag: str, cls: str | None = None, label: str | None = None) -> _Node | None:
        for n in self.iter(tag):
            if (cls is None or cls in n.classes()) and (label is None or n.attrs.get("aria-label") == label):
                return n
        return None


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {})
        self._cur = self.root

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, {k: v or "" for k, v in attrs}, parent=self._cur)
        self._cur.children.append(node)
        if tag not in _VOID:
            self._cur = node

    def handle_startendtag(self, tag, attrs):
        self._cur.children.append(_Node(tag, {k: v or "" for k, v in attrs}, parent=self._cur))

    def handle_endtag(self, tag):
        # Açık etiketlerden eşleşeni bul ve ona kadar kapat (hatalı iç içe geçmelere dayanıklı).
        n = self._cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self._cur = n.parent

    def handle_data(self, data):
        self._cur.children.append(data)


def _parse_html(html: str) -> _Node:
    b = _TreeBuilder()
    b.feed(html)
    b.close()
    main = b.root.find("main")
    if main is None:
        raise PageFormatError("sayfada <main> bölümü yok")
    return main


# --- arama sonucu -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class SearchHit:
    uid: str      # portalın benzersiz kimliği (sayfa adresindeki sayı)
    title: str    # adın ekrandaki hali, tür ekiyle (ör. «ԱԼՈՒԹՐԵՅԴ» ՍՊԸ)


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    reported_count: int  # portalın "sonuç sayısı" (en fazla MAX_SEARCH_RESULTS)

    @property
    def capped(self) -> bool:
        """Sonuçlar 200 sınırına takıldı mı (eşleşen kayıtların bir kısmı görünmüyor olabilir)."""
        return self.reported_count >= MAX_SEARCH_RESULTS


def parse_search(html: str) -> SearchResult:
    """Arama sayfasını okur. Sonuç yoksa portal sayı başlığını hiç göstermez; o zaman 0 döner."""
    main = _parse_html(html)
    section = main.find("section", label="Company search results")
    if section is None:
        if main.find("search-input") is None:
            raise PageFormatError("arama sayfası tanınmadı (arama kutusu yok)")
        return SearchResult([], 0)
    hits: list[SearchHit] = []
    seen: set[str] = set()
    for a in section.iter("a"):
        m = _COMPANY_HREF_RE.match(a.attrs.get("href", ""))
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        hits.append(SearchHit(uid=m.group(1), title=a.text()))
    h2 = section.find("h2")
    count = _RESULT_COUNT_RE.search(h2.text()) if h2 else None
    if count is None:
        raise PageFormatError("arama sonuç sayısı okunamadı")
    reported = int(count.group(1))
    if reported != len(hits) and len(hits) != MAX_SEARCH_RESULTS:
        raise PageFormatError(f"arama sonuç sayısı ({reported}) ile listelenen kayıt sayısı ({len(hits)}) uyuşmuyor")
    return SearchResult(hits, reported)


# --- ad ve tür kodu ---------------------------------------------------------------------------------

def split_title(title: str) -> tuple[str, str | None]:
    """Ekrandaki addan portalın eklediği tür kodunu ayırır: ('«ԱԼՈՒԹՐԵՅԴ»', 'ՍՊԸ').

    Kod, son kelimedir ve tür kodu biçimindedir. Önünde ayraç olarak tire olabilir ("... - Ա/Ձ").
    Kod biçimine uymayan son kelime adın parçası sayılır ve kod None döner.
    """
    title = " ".join(title.split())
    name, _, last = title.rpartition(" ")
    if not name or not _FORM_CODE_RE.match(last):
        return title, None
    name = re.sub(r"\s+-$", "", name).strip()
    return name, last


def is_individual(title: str) -> bool:
    return split_title(title)[1] == INDIVIDUAL_CODE


def search_text(name: str) -> str:
    """Bir adın portalda aranabilir hali: büyük harf, noktalama -> boşluk, tek boşluk."""
    text = re.sub(r"[^\w ]|_", " ", name.upper())
    return " ".join(text.split())


# --- şirket sayfası ---------------------------------------------------------------------------------

@dataclass
class CompanyPage:
    title: str
    status_text: str | None
    fields: dict[str, str]                # etiket -> değer (bilinmeyen etiketler dahil)
    declarations: list[str]               # gerçek faydalanıcı beyanlarının tarih-saatleri
    restricted: bool                      # "ՈՒՇԱԴՐՈՒԹՅՈՒՆ. Կիրառված է սահմանափակում" uyarısı var mı
    restriction_text: str | None = None


def parse_company(html: str) -> CompanyPage:
    main = _parse_html(html)
    head = main.find("div", cls="company-title")
    if head is None or head.find("h4") is None:
        raise PageFormatError("şirket sayfasında başlık bölümü yok")
    title = head.find("h4").text()

    fields: dict[str, str] = {}
    declarations: list[str] = []
    for dl in main.iter("dl"):
        label: str | None = None
        for node in dl.children:
            if not isinstance(node, _Node):
                continue
            if node.tag == "dt":
                label = node.text()
            elif node.tag == "dd" and label is not None:
                if label == LABEL_DECLARATIONS:
                    declarations = _DATETIME_RE.findall(node.text())
                    fields[label] = ", ".join(declarations)
                else:
                    fields[label] = node.text()
                label = None
    if LABEL_REG_NUMBER not in fields or LABEL_UNIQUE_ID not in fields:
        raise PageFormatError(f"şirket sayfasında zorunlu alanlar yok (bulunan etiketler: {sorted(fields)})")

    blocked = main.find("div", cls="company-blocked")
    return CompanyPage(
        title=title,
        status_text=fields.get(LABEL_STATUS),
        fields=fields,
        declarations=declarations,
        restricted=blocked is not None,
        restriction_text=blocked.text() if blocked is not None else None,
    )


def map_status(text: str | None) -> str:
    if not text:
        return "unknown"
    text = " ".join(text.split())
    if text == STATUS_ACTIVE_TEXT:
        return "active"
    if text == STATUS_TERMINATED_TEXT:
        return "dissolved"
    if _LIQUIDATION_RE.search(text):
        return "liquidation"
    return "unknown"


def parse_date(value: str | None) -> date | None:
    """Portalın 'GG-AA-YYYY' biçimindeki tarihi."""
    if not value:
        return None
    m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", value.strip())
    if not m:
        raise ValueError(f"tanınmayan tarih biçimi: {value!r}")
    return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))


def city_from_address(address: str | None) -> str | None:
    """Adresteki şehir: 4 haneli posta kodundan hemen önceki parça.

    Biçim: '<sokak>, <no>, <yapı>, <daire>, <ŞEHİR>, <POSTA KODU>, <BÖLGE>, ՀՀ'. Posta kodu yoksa None.
    """
    if not address:
        return None
    parts = [p.strip() for p in address.split(",")]
    for i, p in enumerate(parts):
        if _POSTCODE_RE.match(p) and i > 0 and parts[i - 1]:
            return parts[i - 1]
    return None


# ====================================================================================================
# Ülke modülü: bulma -> detay -> vergi numarasıyla tamamlama
# ====================================================================================================
#
# Tam tarama dört aşamadan geçer; hangi aşamada olduğu Postgres'teki "scan" checkpoint'inde tutulur:
#   discovery : am_discovery ile kayıtların kimlik ve adları bulunur (durum: data/am/discovery.sqlite)
#   details   : her kaydın Ermenice sayfası çekilir ve CompanyRecord üretilir. İmleç (son işlenen kimlik)
#               checkpoint'e yazılır; runner kayıtları veritabanına yazdıktan SONRA kaydettiği için kesintide
#               en fazla son DETAIL_CHECKPOINT_EVERY kayıt yeniden çekilir, kayıt kaybolmaz.
#   tins      : SRC'de olup detaylarda görülmeyen vergi numaraları tek tek aranır (kesin eşleşme). Böylece adı
#               aramayla ayırt edilemeyen (çok yaygın adlı) kayıtlar da bulunur. Bulunan her yeni kayıt hemen
#               (checkpoint'le birlikte) yazılır, bulma dosyasındaki işareti ondan sonra konur; kesintide kaybolmaz.
#   finishing : tarama tamamlandı; runner görünmeyen kayıtları işaretler, checkpoint silinir.
#
# Seçenekler (config.yaml -> countries.AM.options):
#   include_individuals (false): bireysel girişimciler (Ա/Ձ) de alınsın mı
#   deep (false)               : derin mod (tüm Ermeni harf üçlüleri; ~55 bin ek arama)
#   stop_snowball (false)      : kartopunun kalan turlarını atlayıp detay aşamasına geçer. Checkpoint'e yazılmaz,
#                                her çalıştırmada config'den okunur.
# Seçenekler tarama başlarken checkpoint'e yazılır; tarama ortasında değişirse bir sonraki tam taramada uygulanır.
#
# incremental modu şimdilik tam taramayla aynıdır (yarım kalan taramaya devam eder ya da yenisini başlatır):
# portalda "son kayıtlar" listesi olmadığından yalnız yeni kayıtları bulmanın yolu henüz belirlenmedi.

SCAN_TASK = "scan"
STORE_FILE = "discovery.sqlite"
DETAIL_CHECKPOINT_EVERY = 500
TIN_CHECKPOINT_EVERY = 200
_TAX_ID_RE = re.compile(r"^\d{8}$")


def company_url(uid: str) -> str:
    return BASE_URL + COMPANY_PATH.format(uid=uid)


def build_record(uid: str, page: CompanyPage, stats=None) -> CompanyRecord:
    """Ermenice şirket sayfasından CompanyRecord."""
    name, code = split_title(page.title)
    if code is not None and code not in KNOWN_FORM_CODES and stats is not None:
        stats["unknown_legal_form_code"] += 1
    status = map_status(page.status_text)
    if status == "unknown" and stats is not None:
        stats["unknown_status"] += 1
    tax = (page.fields.get(LABEL_TAX_ID) or "").strip()
    if tax and not _TAX_ID_RE.match(tax):
        if stats is not None:
            stats["invalid_tax_id"] += 1
        tax = ""
    address = page.fields.get(LABEL_ADDRESS)
    unknown_labels = sorted(set(page.fields) - KNOWN_LABELS)
    if unknown_labels and stats is not None:
        stats["unknown_page_fields"] += 1
    return CompanyRecord(
        country="AM",
        registration_number=page.fields[LABEL_REG_NUMBER],
        tax_id=tax or None,
        legal_name=name,
        legal_name_latin=to_latin(name, "hy"),
        legal_form=code,
        status=status,
        status_detail=page.status_text,
        incorporation_date=parse_date(page.fields.get(LABEL_REG_DATE)),
        address_full=address,
        city=city_from_address(address),
        source_name=SOURCE_NAME,
        source_url=company_url(uid),
        raw={
            "unique_id": uid,
            "title": page.title,
            "fields": page.fields,
            "beneficial_owner_declarations": page.declarations,
            "restricted": page.restricted,
            "restriction_text": page.restriction_text,
        },
    )


@register
class ArmeniaFetcher(CountryFetcher):
    code = "AM"
    source_name = SOURCE_NAME

    # --- portal erişimi ---
    @staticmethod
    def _search(ctx: FetchContext, query: str) -> SearchResult:
        return parse_search(ctx.http.get(BASE_URL + SEARCH_PATH, params={"query": query}).text)

    @staticmethod
    def _page_html(ctx: FetchContext, uid: str) -> str | None:
        """Şirket sayfası; portalda artık yoksa (404) None."""
        try:
            return ctx.http.get(company_url(uid)).text
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                ctx.stats["detail_not_found"] += 1
                return None
            raise

    def _record(self, ctx: FetchContext, store, uid: str, mark: bool = True) -> CompanyRecord | None:
        """Kaydın sayfasını çekip CompanyRecord üretir. mark=True ise bulma dosyasında "detayı çekildi"
        diye işaretler; False ise işaretlemeyi çağıran yapar (bkz. _tin_phase)."""
        html = self._page_html(ctx, uid)
        if html is None:
            return None
        rec = ctx.safe_record(lambda: build_record(uid, parse_company(html), ctx.stats), source_id=uid)
        if mark or rec is None:
            self._mark(store, uid, rec)
        return rec

    @staticmethod
    def _mark(store, uid: str, rec: CompanyRecord | None) -> None:
        store.mark_detail(uid, rec.registration_number if rec else None, rec.tax_id if rec else None)

    # --- tarama durumu ---
    @staticmethod
    def _remove_store(path) -> None:
        for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            p.unlink(missing_ok=True)

    def _open_scan(self, ctx: FetchContext):
        """(bulma dosyası, checkpoint durumu) — gerekirse yeni tarama başlatır."""
        from corpreg.countries.am_discovery import DiscoveryStore

        path = ctx.settings.data_dir / "am" / STORE_FILE
        cp = ctx.get_checkpoint(SCAN_TASK)
        if path.exists():
            store = DiscoveryStore(path)
            if cp is None and store.get_meta("completed_at"):
                store.close()  # önceki tarama tamamlanmış: dosyası silinir, yeni tarama başlar
                self._remove_store(path)
                store = None
            elif cp is not None and store.get_meta("created_at") != cp.get("store_created_at"):
                ctx.log.warning("AM: bulma dosyası checkpoint'teki taramaya ait değil; tarama baştan başlıyor")
                store.close()
                self._remove_store(path)
                store, cp = None, None
        else:
            store = None
            if cp is not None:
                ctx.log.warning("AM: checkpoint var ama bulma dosyası (%s) yok; tarama baştan başlıyor", path)
                cp = None
        store = store or DiscoveryStore(path)

        opts = ctx.config.options
        wanted = {"include_individuals": bool(opts.get("include_individuals", False)),
                  "deep": bool(opts.get("deep", False))}
        if cp is None:
            cp = {"phase": "discovery", "started_at": ctx.run_started_at.isoformat(),
                  "store_created_at": store.get_meta("created_at"), **wanted}
        elif any(cp.get(k) != v for k, v in wanted.items()):
            ctx.log.warning("AM: seçenekler değişmiş (%s -> %s); bu tarama başladığı ayarlarla sürüyor, "
                            "değişiklik bir sonraki tam taramada uygulanacak",
                            {k: cp.get(k) for k in wanted}, wanted)
        return store, cp

    # --- çalışma modları ---
    def iter_full(self, ctx: FetchContext) -> Iterator[Item]:
        from corpreg.countries.am_discovery import Discovery
        from corpreg.reference.am_seed import load_seed

        store, cp = self._open_scan(ctx)
        include = bool(cp["include_individuals"])
        try:
            if cp["phase"] == "discovery":
                seed = load_seed()
                summary = Discovery(
                    store, lambda q: self._search(ctx, q), seed.queries_legal, seed.queries_individual,
                    include_individuals=include, deep=bool(cp["deep"]),
                    stop_snowball=bool(ctx.config.options.get("stop_snowball", False)),
                    stats=ctx.stats, logger=ctx.log,
                ).run()
                cp = {**cp, "phase": "details", "cursor": None, "coverage": summary["coverage"],
                      "discovered": summary["items"]}
                yield CheckpointMark(SCAN_TASK, cp)

            if cp["phase"] == "details":
                uids = store.detail_uids(include, after=cp.get("cursor"))
                ctx.log.info("AM: %d kaydın detayı çekilecek", len(uids))
                for i, uid in enumerate(uids, 1):
                    rec = self._record(ctx, store, uid)
                    if rec is not None:
                        yield rec
                    if i % DETAIL_CHECKPOINT_EVERY == 0:
                        yield CheckpointMark(SCAN_TASK, {**cp, "cursor": uid})
                cp = {**cp, "phase": "tins", "tin_index": 0}
                yield CheckpointMark(SCAN_TASK, cp)

            if cp["phase"] == "tins":
                yield from self._tin_phase(ctx, store, cp, include)
                cp = {**cp, "phase": "finishing"}
                yield CheckpointMark(SCAN_TASK, cp)

            # finishing
            ratio = (cp.get("coverage") or {}).get("ratio")
            if ratio is not None:  # runner sayaçları toplar: yalnız sayı yazılabilir
                ctx.stats["am_coverage_ratio"] = ratio
            store.set_meta("completed_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
            yield SnapshotComplete(datetime.fromisoformat(cp["started_at"]))
            # Checkpoint yalnız çalıştırma başarılı olursa silinir; olmazsa bir sonraki çalıştırma yalnız bu son
            # adımı tekrarlar (kayıtları yeniden çekmez).
            yield CheckpointMark(SCAN_TASK, None, final=True)
        finally:
            store.close()

    def _tin_phase(self, ctx: FetchContext, store, cp: dict, include: bool) -> Iterator[Item]:
        from corpreg.reference.am_seed import load_seed

        seed = load_seed()
        tins = sorted(seed.tins_legal + (seed.tins_individual if include else []))
        seen = store.detail_tax_ids()
        start = int(cp.get("tin_index") or 0)
        for i in range(start, len(tins)):
            tin = tins[i]
            if tin not in seen:
                ctx.stats["am_tin_searched"] += 1
                result = self._search(ctx, tin)
                if not result.hits:
                    ctx.stats["am_tin_not_found"] += 1
                for hit in result.hits:
                    if store.has_detail(hit.uid) or (is_individual(hit.title) and not include):
                        continue
                    store.add_item(hit.uid, hit.title, query=tin)
                    rec = self._record(ctx, store, hit.uid, mark=False)
                    if rec is not None:
                        ctx.stats["am_tin_new_records"] += 1
                        yield rec
                        # Bu aşamada kaldığı yer kayıtlardan değil bulma dosyasındaki işaretlerden anlaşılır:
                        # işaretli kayıt bir daha çekilmez. Bu yüzden kayıt önce veritabanına yazılır
                        # (checkpoint ile birlikte), işaret ancak ondan SONRA konur. Arada kesilirse kayıt
                        # işaretsiz kalır ve bir sonraki çalıştırma bu vergi numarasından devam edip onu
                        # yeniden çeker. (tin_index=i: bu numaranın diğer sonuçları da yeniden kontrol edilir.)
                        yield CheckpointMark(SCAN_TASK, {**cp, "tin_index": i})
                        self._mark(store, hit.uid, rec)
            if (i + 1) % TIN_CHECKPOINT_EVERY == 0:
                yield CheckpointMark(SCAN_TASK, {**cp, "tin_index": i + 1})

    def iter_by_ids(self, ctx: FetchContext, ids: Iterable[str]) -> Iterator[Item]:
        """Kayıt numaralarını (ör. 264.110.1271002) portalda kesin eşleşmeyle arayıp tazeler."""
        for wanted in dict.fromkeys(i.strip() for i in ids if i.strip()):
            found = False
            for hit in self._search(ctx, wanted).hits:
                html = self._page_html(ctx, hit.uid)
                if html is None:
                    continue
                page = parse_company(html)
                if page.fields.get(LABEL_REG_NUMBER) != wanted:
                    continue
                rec = ctx.safe_record(lambda p=page, u=hit.uid: build_record(u, p, ctx.stats), source_id=wanted)
                if rec is not None:
                    found = True
                    yield rec
            if not found:
                ctx.stats["ids_not_found"] += 1
