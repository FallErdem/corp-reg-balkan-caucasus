"""Bulgaristan: günlük dosyalarda olmayan alanların Ticaret Sicili portalından tamamlanması.

Neden: günlük dosyalar (bg_parse.py) yalnız 2021'den beri yapılan değişiklikleri içerir. 2021'den önce yazılıp sonra
değişmemiş alanlar (adres, yönetici, ortak, sermaye...) bu dosyalarda yoktur. Sicilin kendi portalı (EPZEU) şirketin
bugünkü halini gösterir; bu modül o sayfanın kullandığı isteği şirket şirket, yavaşça yapar.

İstek (sayfanın kendisi de bunu yapar; inceleme 2026-12-09):
    GET https://portal.registryagency.bg/CR/api/Deeds/{EIK}?entryDate=<şu an, ISO>&loadFieldsFromAllLegalForms=false
Cevap JSON: bölümler -> alt kayıtlar -> gruplar -> alanlar. Her alanın `fieldIdent` değeri günlük XML'deki
FieldIdent ile aynıdır (00050 = Seat, 00070 = Managers...); değeri `htmlData` içinde ekranda görünen HTML olarak gelir
(İngilizce sayfa etiketleriyle: "Country:", "City/Village:", "Portion of shareholding:"...). Burada yalnız ana bölüm
(subUICType 1) kullanılır.

Hız: portal dakikada ~5 isteğin üstünde "çok fazla istek" (429) uyarısı veriyor. Sayfanın kodu her cevaptaki
X-ContextLimiter-Token başlığını saklayıp sonraki isteğe ekliyor; burada da aynısı yapılır (değer üretilmez, yalnız
sunucunun verdiği geri gönderilir). Varsayılan hız dakikada 4 istek, üst sınır 5. 429/5xx/bağlantı hatasında beklenip
(her seferinde iki katı) aynı şirket yeniden denenir; arka arkaya çok kez olursa bu çalıştırmada portala son verilir.
Kimlik doğrulama, CAPTCHA ya da başka bir koruma aşılmaz: 401/403 gelirse portal adımı durur.

Birleştirme (merge): portal bilgisi ayrı saklanır (state.sqlite -> portal tablosu; rebuild_state bunu silmez) ve kayıt
üretilirken şirketin günlük dosyalardan çıkan haliyle birleştirilir:
- Alan günlük dosyalarda yoksa portaldaki kullanılır.
- İkisinde de varsa sicile daha sonra yazılmış olan (FieldEntryDate) kullanılır; eşitse günlük dosyadaki (daha ayrıntılı).
- Günlük dosyalarda olup portalda olmayan alan, portal sorgusundan ÖNCE yazılmışsa atılır (sonradan silinmiş demektir;
  ör. aradaki bir dosya eksik olduğu için silinmesi görülmemiş eski ortak listesi). Sorgudan sonra yazılmışsa kalır.
Portalda kişilerin kimlik numarası görünmez; tüzel kişilerde EIK görünür ("UIC/PIC 202615492").
"""

from __future__ import annotations

import copy
import html
import re
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from corpreg.countries import bg_parse as bp
from corpreg.http import CertificateVerificationError, HttpClient, RetryableHTTPError

PORTAL = "https://portal.registryagency.bg"
API_URL = PORTAL + "/CR/api/Deeds/{uic}"
TOKEN_HEADER = "X-ContextLimiter-Token"
MAIN_SECTION = 1  # cevaptaki subUICType: 1 = ana bilgiler ("Main circumstances")
MAX_REQUESTS_PER_MINUTE = 5
NOT_FOUND_STATUSES = {400, 404, 410}
REFUSED_STATUSES = {401, 403}

try:
    SOFIA = ZoneInfo("Europe/Sofia")
except ZoneInfoNotFoundError:  # saat dilimi verisi olmayan sistemler: kış saati (fark en çok 1 saat)
    SOFIA = timezone(timedelta(hours=2))

# fieldIdent -> günlük XML'deki alan adı (yalnız ana bölümde saklanan alanlar)
FIELD_TAGS = {
    "00030": "LegalForm", "00040": "Transliteration", "00050": "Seat", "00060": "SubjectOfActivity",
    "00061": "SubjectOfActivityNKID", "00070": "Managers", "00090": "ChairMan", "00100": "Representatives",
    "00103": "Representatives103", "00110": "WayOfRepresentation", "00120": "BoardOfDirectors",
    "00125": "ManagementBodies12d", "00130": "BoardOfManagers", "00135": "BoardOfTrusties13g",
    "00140": "SupervisingBoard", "00150": "ControllingBoard", "00152": "VerificationCommission15b",
    "00180": "PhysicalPersonTrader", "00190": "Partners", "00200": "UnlimitedLiabilityPartners",
    "00210": "LimitedLiabilityPartners", "00230": "SoleCapitalOwner", "00260": "CessationOfTrade",
    "00270": "AddemptionOfTrader", "00310": "Funds", "00320": "DepositedFunds",
}
PORTAL_TAGS = set(FIELD_TAGS.values())
CURRENCIES = {"€": "EUR", "EUR": "EUR", "лв.": "BGN", "лв": "BGN", "BGN": "BGN"}


class PortalBusy(Exception):
    """Geçici sorun (429, 5xx, bağlantı): beklenip yeniden denenir."""


class PortalRefused(Exception):
    """Portal isteği reddetti (401/403) ya da TLS doğrulanamadı: portal adımı durur."""


# --- HTML -> metin -----------------------------------------------------------------------------------------

_HR = re.compile(r"<hr\b[^>]*>", re.IGNORECASE)
_BLOCK = re.compile(r"<div\b[^>]*record-container[^>]*>(.*?)</div>", re.IGNORECASE | re.DOTALL)
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\xa0]+")


def _lines(fragment: str) -> list[str]:
    text = html.unescape(_TAG.sub("", _BR.sub("\n", fragment)))
    return [ln for ln in (_SPACES.sub(" ", x).strip() for x in text.split("\n")) if ln]


def records(html_data: str | None) -> list[list[list[str]]]:
    """Alanın kayıtları (<hr> ile ayrılır); her kayıt bir ya da birkaç kutu, her kutu satırlar."""
    out = []
    for part in _HR.split(html_data or ""):
        boxes = [_lines(b) for b in _BLOCK.findall(part)]
        if not boxes and _lines(part):
            boxes = [_lines(part)]
        boxes = [b for b in boxes if b]
        if boxes:
            out.append(boxes)
    return out


def _all_lines(html_data: str | None) -> list[str]:
    return [ln for rec in records(html_data) for box in rec for ln in box]


# --- alan değerleri (bg_parse._value ile aynı biçimde) --------------------------------------------------------

_MONEY = re.compile(r"^\s*([\d\s.,]*\d)\s*(\S+)?\s*$")


def money(text: str | None) -> tuple[str | None, str | None]:
    m = _MONEY.match(text or "")
    if not m:
        return None, None
    amount = re.sub(r"\s", "", m.group(1))
    cur = m.group(2)
    return amount, CURRENCIES.get(cur, cur) if cur else None


_PERSON_KEYS = ("Country:", "Portion of shareholding:", "Position:")
_UIC = re.compile(r"^UIC/PIC\s*:?\s*(\S+)")


def person(line: str) -> dict | None:
    """"АД ИМЕ, UIC/PIC 202615492, Country: БЪЛГАРИЯ, Portion of shareholding: 700.00 €" -> sözlük."""
    if "Country:" not in line and "UIC/PIC" not in line:
        return None  # kişi değil (ör. "Date of expiration of the mandate: ...")
    name_parts: list[str] = []
    p: dict = {"name": None, "indent": None, "indent_type": None, "country": None, "position": None,
               "registration_number": None, "record_id": None, "record_incoming": None}
    keyed = False
    for piece in line.split(", "):
        piece = piece.strip()
        m = _UIC.match(piece)
        if m:
            p["indent"], p["indent_type"], keyed = m.group(1), "UIC", True
        elif piece.startswith("Country:"):
            p["country"], keyed = piece[len("Country:"):].strip() or None, True
        elif piece.startswith("Portion of shareholding:"):
            p["share"], p["share_currency"] = money(piece[len("Portion of shareholding:"):])
            keyed = True
        elif piece.startswith("Position:"):
            p["position"], keyed = piece[len("Position:"):].strip() or None, True
        elif not keyed:
            name_parts.append(piece)
    p["name"] = ", ".join(x for x in name_parts if x) or None
    return p if p["name"] else None


def people(html_data: str | None) -> list[dict]:
    out = []
    body = None  # yönetim organının adı alanın ilk kutusunda bir kez yazılır, sonraki kişilerin hepsi için geçerli
    for rec in records(html_data):
        for box in rec:
            for line in box:
                if line.startswith("Name of the management body:"):
                    body = line.split(":", 1)[1].strip() or None
                    continue
                p = person(line)
                if p:
                    if body:
                        p["body"] = body
                    out.append(p)
    return out


_CONTACT = re.compile(r"\s*\b(Phone|Fax|Email address|E-mail|Web page|Website|URL):\s*")
_CONTACT_KEYS = {"Phone": "Phone", "Email address": "EMail", "E-mail": "EMail", "Web page": "URL",
                 "Website": "URL", "URL": "URL"}
_STREET_PARTS = {"bl.": "Block", "ent.": "Entrance", "fl.": "Floor", "ap.": "Apartment"}


def seat(html_data: str | None) -> dict:
    addr: dict = {}
    contacts: dict = {"Phone": None, "EMail": None, "URL": None}
    other: list[str] = []
    for line in _all_lines(html_data):
        parts = _CONTACT.split(line)
        line = parts[0].strip()
        for key, value in zip(parts[1::2], parts[2::2]):
            if key in _CONTACT_KEYS and value.strip():
                contacts[_CONTACT_KEYS[key]] = value.strip()
        if not line:
            continue
        if line.startswith("Country:"):
            addr["Country"] = line[len("Country:"):].strip() or None
        elif line.startswith(("Region:", "Municipality:")):
            for piece in line.split(", "):
                key, _, value = piece.partition(":")
                if key.strip() == "Region":
                    addr["District"] = value.strip() or None
                elif key.strip() == "Municipality":
                    addr["Municipality"] = value.strip() or None
        elif line.startswith("City/Village:"):
            place, _, post = line[len("City/Village:"):].partition(", p.c.")
            addr["Settlement"], addr["PostCode"] = place.strip() or None, post.strip() or None
        elif line.startswith("str."):
            pieces = [x.strip() for x in line[len("str."):].split(", ")]
            street, _, number = pieces[0].partition(" № ")
            extra = []
            for piece in pieces[1:]:
                key, _, value = piece.partition(" ")
                if key in _STREET_PARTS and value:
                    addr[_STREET_PARTS[key]] = value.strip()
                else:
                    extra.append(piece)
            addr["Street"] = ", ".join(x for x in [street.strip(), *extra] if x) or None
            addr["StreetNumber"] = number.strip() or None
        elif line.startswith("ж.к."):
            addr["HousingEstate"] = line[len("ж.к."):].strip() or None
        else:
            other.append(line)  # ör. "р-н Аспарухово" (günlük dosyalarda da Area böyle)
    if other:
        addr["Area"] = ", ".join(other)
    if addr.get("Country") and addr["Country"].upper() != "БЪЛГАРИЯ":
        addr["IsForeign"] = "true"
    keys = ("Country", "IsForeign", "District", "Municipality", "Settlement", "Area", "PostCode", "ForeignPlace",
            "HousingEstate", "Street", "StreetNumber", "Block", "Entrance", "Floor", "Apartment")
    full = {k: addr.get(k) for k in keys}
    return {"address": full if any(full.values()) else None, "contacts": contacts}


_NKID_CODE = re.compile(r"group:\s*(\d+(?:\.\d+)*)")
_NKID_TEXT = re.compile(r"^class of [^:]*:\s*(.+)$")


def value(tag: str, html_data: str | None) -> dict | None:
    if (bp.MAIN, tag) in bp.OFFICER_ROLES:
        found = people(html_data)
        return {"people": found} if found else None
    if tag == "Seat":
        v = seat(html_data)
        return v if v["address"] else None
    lines = _all_lines(html_data)
    if not lines:
        return None
    text = " ".join(lines)
    if tag == "LegalForm":
        return {"text": text, "code": None}
    if tag == "SubjectOfActivityNKID":
        code = next((m.group(1) for ln in lines if (m := _NKID_CODE.search(ln))), None)
        name = next((m.group(1).strip() for ln in lines if (m := _NKID_TEXT.match(ln))), None)
        return {"code": code, "text": name} if code else None
    if tag in ("Funds", "DepositedFunds"):
        amount, cur = money(text)
        return {"amount": amount, "currency": cur} if amount else None
    return {"text": text}


def _dt(v: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if v else None
    except ValueError:
        return None


def slim(data: dict) -> dict:
    """Saklanacak kısım: şirket bilgileri ve ana bölümün alanları (fieldIdent, HTML, tarih)."""
    fields, main = [], False
    for section in data.get("sections") or []:
        for sub in section.get("subDeeds") or []:
            if sub.get("subUICType") != MAIN_SECTION:
                continue
            main = True
            for group in sub.get("groups") or []:
                for f in group.get("fields") or []:
                    fields.append({k: f.get(k) for k in ("fieldIdent", "nameCode", "htmlData", "fieldEntryDate",
                                                         "fieldEntryNumber")})
    return {"uic": data.get("uic"), "companyName": data.get("companyName"), "fullName": data.get("fullName"),
            "deedStatus": data.get("deedStatus"), "legalForm": data.get("legalForm"),
            "entryDate": data.get("entryDate"), "main": main, "fields": fields}


def portal_fields(data: dict) -> list[bp.FieldChange]:
    out = []
    for f in data.get("fields") or []:
        tag = FIELD_TAGS.get(str(f.get("fieldIdent") or ""))
        if tag is None:
            continue
        v = value(tag, f.get("htmlData"))
        if v is None:
            continue
        out.append(bp.FieldChange(section=bp.MAIN, sub_uic="", tag=tag, op="Portal",
                                  entry_number=f.get("fieldEntryNumber"), entry_date=_dt(f.get("fieldEntryDate")),
                                  value=v))
    return out


def local_time(checked_at: str) -> datetime | None:
    """Sorgu zamanı (UTC, ISO) -> günlük dosyalardaki gibi Sofya yerel saati, saat dilimi bilgisi olmadan."""
    when = _dt(checked_at)
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(SOFIA).replace(tzinfo=None)


def merge(st: bp.CompanyState, data: dict, checked_at: str) -> bp.CompanyState:
    """Günlük dosyalardan çıkan hal + portal (kurallar modül açıklamasında). Verilen hal değişmez, kopyası döner."""
    out = copy.copy(st)
    out.fields = dict(st.fields)
    out.portal_checked = checked_at
    out.name = st.name or data.get("companyName")
    new = {(c.section, c.sub_uic, c.tag): c for c in portal_fields(data)}
    # Portal cevabında hiç geçmeyen alanlar (çözülemeyen bir değer "yok" sayılmaz)
    shown = {FIELD_TAGS.get(str(f.get("fieldIdent") or "")) for f in data.get("fields") or []}
    checked = local_time(checked_at)
    if data.get("main") and checked:
        for key, cur in list(out.fields.items()):
            if (key[0] == bp.MAIN and key[2] in PORTAL_TAGS and key[2] not in shown and cur.entry_date
                    and cur.entry_date < checked):
                del out.fields[key]
    for key, ch in new.items():
        cur = out.fields.get(key)
        if cur is None or (ch.entry_date and cur.entry_date and ch.entry_date > cur.entry_date):
            out.fields[key] = ch
    return out


# --- istemci ---------------------------------------------------------------------------------------------------

class PortalClient:
    """Portala sırayla, yavaş istek yapar. Hız sınırı verilen HttpClient'ın ayarından gelir (en çok 5/dk)."""

    def __init__(self, client: HttpClient, now=lambda: datetime.now(UTC)):
        self.client = client
        self.token = ""
        self._now = now

    def close(self) -> None:
        self.client.close()

    def fetch(self, uic: str) -> dict | None:
        """Şirketin portaldaki hali (slim); şirket yoksa None."""
        now = self._now().astimezone(UTC)
        params = {"entryDate": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
                  "loadFieldsFromAllLegalForms": "false"}
        headers = {"Accept": "application/json, text/plain, */*",
                   "Referer": bp.PORTAL_REPORT_URL.format(uic=uic)}
        if self.token:
            headers[TOKEN_HEADER] = self.token
        try:
            resp = self.client.get(API_URL.format(uic=uic), params=params, headers=headers)
        except RetryableHTTPError as e:
            self._note(e.response)
            raise PortalBusy(f"HTTP {e.response.status_code}") from e
        except httpx.HTTPStatusError as e:
            self._note(e.response)
            if e.response.status_code in NOT_FOUND_STATUSES:
                return None
            if e.response.status_code in REFUSED_STATUSES:
                raise PortalRefused(f"HTTP {e.response.status_code}") from e
            raise PortalBusy(f"HTTP {e.response.status_code}") from e
        except CertificateVerificationError as e:
            raise PortalRefused(str(e)) from e
        except httpx.TransportError as e:
            raise PortalBusy(f"bağlantı hatası: {e!r}") from e
        self._note(resp)
        if not resp.content.strip():
            return None  # boş cevap: şirket yok
        try:
            data = resp.json()
        except ValueError as e:
            # Ör. bir giriş/hata sayfasına yönlendirme: beklemekle düzelmez, portal adımı durur
            raise PortalRefused(f"JSON olmayan cevap ({resp.headers.get('content-type')}, {resp.url})") from e
        if not isinstance(data, dict) or not data.get("uic"):
            return None
        return slim(data)

    def _note(self, resp: httpx.Response) -> None:
        token = resp.headers.get(TOKEN_HEADER)
        if token:
            self.token = token
