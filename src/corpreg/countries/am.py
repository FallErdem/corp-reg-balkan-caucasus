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

Bu dosyanın bu bölümü yalnız sayfaları okur (ağ erişimi yok); tarama ve kayıt üretimi sonraki bölümlerde.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser

BASE_URL = "https://e-register.moj.am"
SEARCH_PATH = "/hy/search/companies"
COMPANY_PATH = "/hy/companies/{uid}"
SOURCE_NAME = "Armenia State Register of Legal Entities (e-register.moj.am)"
MIN_QUERY_LENGTH = 3
MAX_SEARCH_RESULTS = 200

# Adın sonuna portalın eklediği tür kodları (doğrulama 2026-12-08: ~5.400 adın tamamı bunlardan biriyle bitiyor).
# Burada olmayan bir kod gelirse yine tür olarak alınır ve "unknown_legal_form_code" sayacı artar.
INDIVIDUAL_CODE = "Ա/Ձ"  # անհատ ձեռնարկատեր: bireysel girişimci
KNOWN_FORM_CODES = frozenset({
    "Ա/Ձ", "ՍՊԸ", "ՓԲԸ", "ԲԲԸ", "ՀԿ", "ԱՍ", "ԱՐՀԿ", "ՀՄ", "Դ/Ձ", "ՀՄԴ", "ՀՈԱԿ", "ԻԱՄ", "Ա/Կ",
    "ՊՈԱԿ", "Պ/Ձ", "Ս/Կ", "Լ(Տ)Ը", "Գ/ԿՏ", "ԿԿ", "Գ/Կ", "ՊՄ", "Ը/Ձ", "ՀՄՏ", "ՋԸ", "ԻԿ", "ԳՄ",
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
