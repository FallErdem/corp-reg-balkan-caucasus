"""Bulgaristan Ticaret Sicili günlük XML dosyalarının çözümü (data.egov.bg, Агенция по вписванията).

Dosya biçimi (2021'den beri her gün bir dosya; incelenen örnek: 07.12.2026):

    <Message><Body><Deeds>
      <Deed UIC="..." CompanyName="..." LegalForm="EOOD" DeedStatus="N" GUID="...">   <- bir şirkete yapılan bir işlem
        <IncomingPackageInfo PackageType="New|ForChange|Preregistration|Transformation" .../>
        <SubDeed SubUICType="MainCircumstances" SubUIC="0016">                          <- bölüm
          <Seat FieldOperation="Add" FieldIdent="00050" FieldEntryDate="..."> ... </Seat>  <- alan
          <Partners FieldOperation="Erase" FieldIdent="00190" .../>
      ...

Dosyalar şirketlerin son halini değil, o gün sicile işlenen DEĞİŞİKLİKLERİ içerir. Şirketin güncel hali, dosyalar
eskiden yeniye sırayla uygulanarak çıkarılır (CompanyState.apply). Kurallar (örnek dosyadan doğrulandı):

- "Add" alanın YENİ DEĞERİNİN TAMAMIDIR, üzerine yazılır. Liste alanlarında da böyle: yönetici değişikliğinde
  "Managers Add" yeni listenin tamamını taşır; değişmeyen eski yöneticiler de içindedir (eski kayıt numaralarıyla).
  "Current" de aynı şekilde işlenir.
- "Erase" alanı boşaltır (ör. ortaklı şirket tek ortaklıya dönüşünce "Partners Erase" + "SoleCapitalOwner Add").
- Deed'in kendi nitelikleri (unvan, hukuki tür kodu, DeedStatus) her işlemde güncel haliyle gelir.
- İşlemler dosya içinde zaman sırasındadır (FieldEntryNumber artan).

Sicilde 2021'den önce yapılıp sonra hiç değişmemiş alanlar (ör. 2015'ten beri aynı adres) bu dosyalarda yoktur;
2008-2020 dönemi kaynakta ZIP olarak listelenip indirilemediği için bu alanlar boş kalır.

DeedStatus: N ve E görülen faal kayıtlar; C ve L yalnız şirket silinirken (AddemptionOfTrader) görüldü. Kodların
resmi açıklamasını bulamadık; durum bu yüzden alanlardan çıkarılır (status_for), kod status_detail'de saklanır.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from corpreg.records import AnnouncementRecord, CompanyRecord, OfficerRecord
from corpreg.translit import to_latin

COUNTRY = "BG"
SOURCE_NAME = "Търговски регистър (Агенция по вписванията), data.egov.bg"

MAIN = "MainCircumstances"
LIQUIDATION = "B6_Liquidation"
BANKRUPTCY = "Bankruptcy"
PROCURA = "B1_Procura"
ACTUAL_OWNER = "B7_ActualOwner"
ANNOUNCEMENT = "G1_ActAnnouncement"

# Kişi taşıyan alanlar: (bölüm, alan) -> rol (sicildeki Bulgarca adı). Haciz, rehin, devir gibi bölümlerdeki kişiler
# şirketin yöneticisi/ortağı olmadığı için alınmaz.
OFFICER_ROLES: dict[tuple[str, str], str] = {
    (MAIN, "Managers"): "Управител",
    (MAIN, "SoleCapitalOwner"): "Едноличен собственик на капитала",
    (MAIN, "Partners"): "Съдружник",
    (MAIN, "UnlimitedLiabilityPartners"): "Неограничено отговорен съдружник",  # СД/КД
    (MAIN, "LimitedLiabilityPartners"): "Ограничено отговорен съдружник",      # КД
    (MAIN, "ChairMan"): "Председател",
    (MAIN, "PhysicalPersonTrader"): "Едноличен търговец",
    (MAIN, "Representatives"): "Представител",
    (MAIN, "Representatives103"): "Представител",
    (MAIN, "BoardOfDirectors"): "Член на съвета на директорите",
    (MAIN, "BoardOfManagers"): "Член на управителния съвет",
    (MAIN, "SupervisingBoard"): "Член на надзорния съвет",
    (MAIN, "ControllingBoard"): "Член на контролния съвет",
    (MAIN, "ManagementBodies12d"): "Член на управителен орган",
    (MAIN, "BoardOfTrusties13g"): "Член на настоятелството",
    (MAIN, "VerificationCommission15b"): "Член на проверителната комисия",
    (LIQUIDATION, "Liquidators"): "Ликвидатор",
    (BANKRUPTCY, "Trustees"): "Синдик",
    (PROCURA, "Procurators"): "Прокурист",
    (ACTUAL_OWNER, "ActualOwners"): "Действителен собственик",
}
# Saklanan diğer alanlar (yalnız ihtiyaç duyulanlar; bellek için tümü tutulmaz)
KEPT_FIELDS = {
    (MAIN, "Company"), (MAIN, "Transliteration"), (MAIN, "LegalForm"), (MAIN, "Seat"), (MAIN, "UIC"),
    (MAIN, "SubjectOfActivity"), (MAIN, "SubjectOfActivityNKID"), (MAIN, "Funds"), (MAIN, "DepositedFunds"),
    (MAIN, "WayOfRepresentation"), (MAIN, "AddemptionOfTrader"), (MAIN, "CessationOfTrade"),
    (LIQUIDATION, "TermsOfLiquidation"),
} | set(OFFICER_ROLES)
# Birden çok örneği olabilen bölümler (her biri ayrı SubUIC ile): alan anahtarına SubUIC de girer
MULTI_INSTANCE = {PROCURA}
# Tasfiye/iflas bölümleri birer olay kaydıdır (iflas davası açıldı, iflas kararı, durduruldu, yeniden açıldı...).
# Bölümdeki son olay bir "bitiş" olayı değilse şirket o süreçte sayılır.
PROCEEDING_SECTIONS = (BANKRUPTCY, LIQUIDATION)
END_EVENT_WORDS = ("Stop", "Terminat", "Lift", "End")  # ör. StopOfLiquidation
DISSOLVED_CODES = {"C", "L"}
ACTIVE_CODES = {"N", "E"}
SETTLEMENT_PREFIXES = ("гр. ", "с. ", "к.к. ", "м. ")
RESOURCE_URL = "https://data.egov.bg/data/resourceView/{uri}"
PORTAL_REPORT_URL = "https://portal.registryagency.bg/CR/en/Reports/ActiveConditionTabResult?uic={uic}"

# Hukuki tür kodu (Deed'in LegalForm niteliği) -> sicildeki Bulgarca adı. Çoğu, dosyalardaki LegalForm alanında kodla
# birlikte geçen adlardan (Code/Text) çıkarıldı (2021 ve 2026 dosyaları). SD, K ve KCHT'nin adı dosyalarda görülmedi;
# bu kodlu kayıtların unvanlarından doğrulandı: SD "... И СИЕ" (събирателно дружество), K "... КООПЕРАЦИЯ",
# KCHT "... - клон България". Anlamı doğrulanamayan kodlar (ör. IAD) olduğu gibi bırakılır.
LEGAL_FORMS = {
    "ET": "Едноличен търговец",
    "SD": "Събирателно дружество",
    "KD": "Командитно дружество",
    "OOD": "Дружество с ограничена отговорност",
    "EOOD": "Еднолично дружество с ограничена отговорност",
    "AD": "Акционерно дружество",
    "EAD": "Еднолично акционерно дружество",
    "DPK": "Дружество с променлив капитал",
    "EDPK": "Еднолично дружество с променлив капитал",
    "K": "Кооперация",
    "KCHT": "Клон на чуждестранен търговец",
    "ASSOC": "Сдружение",
    "FOUND": "Фондация",
    "CC": "Народно читалище",
}


@dataclass
class FieldChange:
    section: str
    sub_uic: str
    tag: str
    op: str  # Add | Erase | Current
    entry_number: str | None
    entry_date: datetime | None
    value: dict | None  # alanın sade hali (Erase'de None)


@dataclass
class Deed:
    uic: str
    company_name: str | None
    legal_form_code: str | None
    status_code: str | None
    package_type: str | None
    incoming_number: str | None
    guid: str | None
    changes: list[FieldChange]
    statements: list[dict]  # yayımlanan belgeler (yıllık mali tablo vb.)
    events: list[tuple[str, str, datetime | None]] = field(default_factory=list)  # (bölüm, olay, tarih)


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _text(el: ET.Element | None, tag: str) -> str | None:
    if el is None:
        return None
    v = el.findtext(tag)
    v = v.strip() if v else ""
    return v or None


def _person(el: ET.Element) -> dict | None:
    name = _text(el, "Name")
    if not name:
        return None
    return {
        "name": name,
        "indent": _text(el, "Indent"),
        "indent_type": _text(el, "IndentType"),
        "country": _text(el, "CountryName"),
        "position": (el.get("Position") or "").strip() or None,
        "registration_number": (el.get("RegistrationNumber") or "").strip() or None,
    }


def _address(el: ET.Element | None) -> dict | None:
    if el is None:
        return None
    keys = ("Country", "IsForeign", "District", "Municipality", "Settlement", "Area", "PostCode", "ForeignPlace",
            "HousingEstate", "Street", "StreetNumber", "Block", "Entrance", "Floor", "Apartment")
    addr = {k: _text(el, k) for k in keys}
    return addr if any(addr.values()) else None


def _people(field_el: ET.Element) -> list[dict]:
    """Alanın içindeki kişiler (Person/Subject); her öğe kendi kaydının ek bilgileriyle (pay vb.)."""
    out = []
    for item in field_el:
        holders = [x for x in item.iter() if x.tag in ("Person", "Subject")]
        if item.tag in ("Person", "Subject"):
            holders = [item]
        for h in holders:
            p = _person(h)
            if p is None:
                continue
            p["record_id"] = item.get("RecordID") or field_el.get("RecordID")
            p["record_incoming"] = item.get("RecordIncomingNumber") or field_el.get("RecordIncomingNumber")
            if item.get("share"):
                p["share"], p["share_currency"] = item.get("share"), item.get("currency")
            out.append(p)
            break  # bir öğede birden çok kişi bloğu varsa ilk dolu olan (ör. Representative: Subject + boş Person)
    if field_el.tag == "ManagementBodies12d":
        mandate = field_el.find("ManagementBody12dMandate")
        authority = mandate.get("ManagementAuthority") if mandate is not None else None
        for p in out:
            p["body"] = authority
    return out


def _value(section: str, tag: str, el: ET.Element) -> dict:
    """Alanı sade bir sözlüğe çevirir (XML öğesi bellekte tutulmaz)."""
    text = (el.text or "").strip() or None
    if (section, tag) in OFFICER_ROLES:
        return {"people": _people(el)}
    if tag == "Seat":
        return {"address": _address(el.find("Address")),
                "contacts": {k: _text(el.find("Contacts"), k) for k in ("Phone", "EMail", "URL")}}
    if tag == "LegalForm":
        return {"text": el.get("Text"), "code": el.get("Code")}
    if tag == "UIC":
        return {"uic": el.get("uic"), "is_new": el.get("IsNew") == "true"}
    if tag == "SubjectOfActivityNKID":
        return {"code": el.get("codeNkid"), "text": el.get("textNkid")}
    if tag in ("Funds", "DepositedFunds"):
        # 2026 dosyalarında currency="EUR"; daha eskilerde para birimi yerine euro="0" (lev) / "1" (avro) var
        euro = {"0": "BGN", "1": "EUR"}.get(el.get("euro") or "")
        return {"amount": text, "currency": el.get("currency") or euro}
    if tag == "WayOfRepresentation":
        return {"text": text}
    if tag == "TermsOfLiquidation":
        return {"term": el.get("TermType")}
    return {"text": text}


def _statements(sub: ET.Element, entry_date: datetime | None) -> list[dict]:
    out = []
    for container in sub:
        if not container.tag.startswith("Statements") or container.get("FieldOperation") == "Erase":
            continue
        when = _dt(container.get("FieldEntryDate")) or entry_date
        for st in container:
            out.append({
                "act_id": st.get("ActID"), "type": st.get("ActModeText"), "description": st.get("Description") or None,
                "year": st.get("ActYear") or None, "act_date": st.get("ActDate") or None,
                "entry_date": when, "personal_data_erased": st.get("ActWithErasedPersonalData") == "1",
            })
    return out


def _deed(el: ET.Element) -> Deed:
    pkg = el.find("IncomingPackageInfo")
    changes: list[FieldChange] = []
    statements: list[dict] = []
    events: list[tuple[str, str, datetime | None]] = []
    for sub in el.findall("SubDeed"):
        section, sub_uic = sub.get("SubUICType") or "", sub.get("SubUIC") or ""
        if section == ANNOUNCEMENT:
            statements.extend(_statements(sub, None))
            continue
        for f in sub:
            op = f.get("FieldOperation") or "Add"
            if section in PROCEEDING_SECTIONS and op != "Erase":
                events.append((section, f.tag, _dt(f.get("FieldEntryDate"))))
            if (section, f.tag) not in KEPT_FIELDS:
                continue
            changes.append(FieldChange(
                section=section, sub_uic=sub_uic if section in MULTI_INSTANCE else "", tag=f.tag, op=op,
                entry_number=f.get("FieldEntryNumber"), entry_date=_dt(f.get("FieldEntryDate")),
                value=None if op == "Erase" else _value(section, f.tag, f),
            ))
    return Deed(
        uic=el.get("UIC", "").strip(), company_name=(el.get("CompanyName") or "").strip() or None,
        legal_form_code=el.get("LegalForm") or None, status_code=el.get("DeedStatus") or None,
        package_type=pkg.get("PackageType") if pkg is not None else None,
        incoming_number=pkg.get("IncomingNumber") if pkg is not None else None,
        guid=el.get("GUID"), changes=changes, statements=statements, events=events,
    )


def iter_deeds(source: str | Path | bytes) -> Iterator[Deed]:
    """Dosyadaki işlemler, dosyadaki sırayla. UIC'si olmayan boş <Deed/> öğeleri atlanır.

    Dosya parça parça okunur; büyük dosyalarda bellek şişmez."""
    stream = io.BytesIO(source) if isinstance(source, bytes) else open(source, "rb")  # noqa: SIM115
    with stream:
        depth = 0
        for event, el in ET.iterparse(stream, events=("start", "end")):
            if el.tag != "Deed":
                continue
            if event == "start":
                depth += 1
                continue
            depth -= 1
            if depth == 0:
                if el.get("UIC"):
                    yield _deed(el)
                el.clear()


@dataclass
class CompanyState:
    """Bir şirketin, uygulanan işlemlere göre güncel hali."""

    uic: str
    name: str | None = None
    legal_form_code: str | None = None
    status_code: str | None = None
    fields: dict[tuple[str, str, str], FieldChange] = field(default_factory=dict)
    statements: dict[str, dict] = field(default_factory=dict)  # act_id -> belge
    proceedings: dict[str, tuple[str, datetime | None]] = field(default_factory=dict)  # bölüm -> son olay
    registered_on: date | None = None  # sicile ilk kayıt (yalnız bu dosyalarda görülen yeni kayıtlar)
    first_seen: datetime | None = None
    last_entry: datetime | None = None
    deeds: int = 0
    last_resource: str | None = None  # şirketi en son değiştiren günlük dosyanın data.egov.bg kimliği
    # Sicil portalından ne zaman sorgulandığı. Saklanmaz: portal bilgisi ayrı tutulur, kayıt üretilirken
    # bg_portal.merge ile eklenir.
    portal_checked: str | None = None

    # --- saklama (Bulgaristan modülü durumu SQLite'ta tutar) ---
    def to_json(self) -> dict:
        def iso(v):
            return v.isoformat() if v else None

        return {
            "uic": self.uic, "name": self.name, "legal_form_code": self.legal_form_code,
            "status_code": self.status_code,
            "fields": [[c.section, c.sub_uic, c.tag, c.op, c.entry_number, iso(c.entry_date), c.value]
                       for c in self.fields.values()],
            "statements": {k: {**v, "entry_date": iso(v.get("entry_date"))} for k, v in self.statements.items()},
            "proceedings": {k: [tag, iso(when)] for k, (tag, when) in self.proceedings.items()},
            "registered_on": iso(self.registered_on), "first_seen": iso(self.first_seen),
            "last_entry": iso(self.last_entry), "deeds": self.deeds, "last_resource": self.last_resource,
        }

    @classmethod
    def from_json(cls, d: dict) -> CompanyState:
        st = cls(uic=d["uic"], name=d.get("name"), legal_form_code=d.get("legal_form_code"),
                 status_code=d.get("status_code"), deeds=d.get("deeds", 0), last_resource=d.get("last_resource"))
        for section, sub_uic, tag, op, number, when, value in d.get("fields", []):
            st.fields[(section, sub_uic, tag)] = FieldChange(section, sub_uic, tag, op, number, _dt(when), value)
        st.statements = {k: {**v, "entry_date": _dt(v.get("entry_date"))} for k, v in d.get("statements", {}).items()}
        st.proceedings = {k: (tag, _dt(when)) for k, (tag, when) in d.get("proceedings", {}).items()}
        st.registered_on = date.fromisoformat(d["registered_on"]) if d.get("registered_on") else None
        st.first_seen, st.last_entry = _dt(d.get("first_seen")), _dt(d.get("last_entry"))
        return st

    def apply(self, deed: Deed) -> None:
        self.deeds += 1
        self.name = deed.company_name or self.name
        self.legal_form_code = deed.legal_form_code or self.legal_form_code
        self.status_code = deed.status_code or self.status_code
        for ch in deed.changes:
            key = (ch.section, ch.sub_uic, ch.tag)
            if ch.op == "Erase":
                self.fields.pop(key, None)
            else:
                self.fields[key] = ch
                if ch.tag == "UIC" and ch.value and ch.value.get("is_new") and ch.entry_date:
                    self.registered_on = ch.entry_date.date()
            if ch.entry_date:
                self.first_seen = min(self.first_seen or ch.entry_date, ch.entry_date)
                self.last_entry = max(self.last_entry or ch.entry_date, ch.entry_date)
        for section, tag, when in deed.events:
            self.proceedings[section] = (tag, when)
        for st in deed.statements:
            if st.get("act_id"):
                self.statements[st["act_id"]] = st
            if st.get("entry_date"):
                self.last_entry = max(self.last_entry or st["entry_date"], st["entry_date"])

    def get(self, section: str, tag: str) -> dict | None:
        ch = self.fields.get((section, "", tag))
        return ch.value if ch else None

    def in_proceeding(self, section: str) -> bool:
        last = self.proceedings.get(section)
        return bool(last) and not any(w in last[0] for w in END_EVENT_WORDS)


def replay(deeds: Iterable[Deed], states: dict[str, CompanyState] | None = None) -> dict[str, CompanyState]:
    """İşlemleri sırayla uygular; verilen sözlük (önceki günlerin hali) güncellenir."""
    states = {} if states is None else states
    for d in deeds:
        st = states.get(d.uic)
        if st is None:
            st = states[d.uic] = CompanyState(uic=d.uic)
        st.apply(d)
    return states


# --- Ortak şemaya dönüşüm -------------------------------------------------------------------------------

def status_for(st: CompanyState) -> str:
    if st.status_code in DISSOLVED_CODES or st.get(MAIN, "AddemptionOfTrader"):
        return "dissolved"
    if st.in_proceeding(BANKRUPTCY):
        return "bankruptcy"
    # Tasfiye bölümünde olay varsa son olay belirler (StopOfLiquidation: tasfiye durduruldu); yoksa şirketin
    # sona erdirilmesi (CessationOfTrade) tasfiyenin başladığı anlamına gelir.
    if st.in_proceeding(LIQUIDATION) or (LIQUIDATION not in st.proceedings and st.get(MAIN, "CessationOfTrade")):
        return "liquidation"
    if st.status_code in ACTIVE_CODES:
        return "active"
    return "unknown"


def city_of(settlement: str | None) -> str | None:
    if not settlement:
        return None
    for prefix in SETTLEMENT_PREFIXES:
        if settlement.startswith(prefix):
            return settlement[len(prefix):].strip() or None
    return settlement


def format_address(a: dict | None) -> str | None:
    if not a:
        return None
    street = " ".join(x for x in (a.get("Street"), a.get("StreetNumber")) if x)
    parts = [
        a.get("PostCode") and a.get("Settlement") and f"{a['PostCode']} {a['Settlement']}" or a.get("Settlement"),
        a.get("Area"),
        a.get("HousingEstate") and f"ж.к. {a['HousingEstate']}",
        street or None,
        a.get("Block") and f"бл. {a['Block']}",
        a.get("Entrance") and f"вх. {a['Entrance']}",
        a.get("Floor") and f"ет. {a['Floor']}",
        a.get("Apartment") and f"ап. {a['Apartment']}",
        a.get("ForeignPlace"),
        a.get("Country") if a.get("IsForeign") == "true" else None,
    ]
    text = ", ".join(p for p in parts if p)
    return text or None


def _float(v: str | None) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


BGN_PER_EUR = 1.95583  # avroya geçişin (01.01.2026) sabit dönüşüm kuru


def _in_eur(amount: float | None, currency: str | None) -> float | None:
    """Tutarı avroya çevirir. Para birimi yazılmamışsa lev sayılır: 2026 öncesi dosyalarda tutarlar levdir ve
    para birimi yazılmaz (sermayede euro="0", ortak payında hiçbir şey)."""
    if amount is None:
        return None
    currency = currency or "BGN"
    if currency == "EUR":
        return amount
    if currency == "BGN":
        return amount / BGN_PER_EUR
    return None


def _share_percent(amount: float | None, currency: str, capital: float, capital_cur: str) -> float | None:
    """Ortağın payının sermayeye oranı (%).

    Sermaye avroya geçişte avroya çevrilip kuruşa yuvarlanarak yeniden yazıldı; ortak payları ise çoğu şirkette eski
    (lev) haliyle duruyor. Para birimleri farklıysa ikisi de avroya çevrilir; sermayenin kuruşa yuvarlanmasından
    gelen küçük fark (en çok yarım kuruş) %100'ü aşıyorsa %100 sayılır. Pay bundan da büyükse (sermaye sonradan
    azalmış, pay listesi eski kalmış) oran yazılmaz; tutar raw'da kalır."""
    if amount is None:
        return None
    if currency == capital_cur:
        share, limit = amount / capital * 100, 100.0
    else:
        amount_eur, capital_eur = _in_eur(amount, currency), _in_eur(capital, capital_cur)
        if amount_eur is None or not capital_eur:
            return None
        share = amount_eur / capital_eur * 100
        limit = 100 * (1 + 0.005 / capital_eur)
    if share > limit + 1e-9:
        return None
    return round(min(share, 100.0), 4)


def officers_of(st: CompanyState) -> list[OfficerRecord]:
    funds = st.get(MAIN, "Funds") or {}
    capital, capital_cur = _float(funds.get("amount")), funds.get("currency") or "BGN"
    out: list[OfficerRecord] = []
    for (section, _sub, tag), ch in st.fields.items():
        role = OFFICER_ROLES.get((section, tag))
        if role is None or not ch.value:
            continue
        for p in ch.value.get("people", []):
            legal = p.get("indent_type") == "UIC"
            share = None
            if tag == "SoleCapitalOwner":
                share = 100.0
            elif tag == "Partners" and capital:
                share = _share_percent(_float(p.get("share")), p.get("share_currency") or "BGN", capital, capital_cur)
            out.append(OfficerRecord(
                name=p["name"], name_latin=to_latin(p["name"], "bg"),
                role=p.get("body") or p.get("position") or role,
                is_legal_entity=legal,
                person_key=f"BG:{p['indent']}" if p.get("indent") else None,
                share_percent=share,
                raw={k: v for k, v in p.items() if v is not None and k not in ("name",)} | {"field": tag},
            ))
    return out


def announcements_of(st: CompanyState) -> list[AnnouncementRecord]:
    out = []
    order = sorted(st.statements.items(), key=lambda kv: (str(kv[1].get("entry_date")), str(kv[1].get("year")), kv[0]))
    for act_id, s in order:
        title = " ".join(x for x in (s.get("description") or s.get("type"), s.get("year")) if x)
        out.append(AnnouncementRecord(
            announcement_date=s["entry_date"].date() if s.get("entry_date") else None,
            type=s.get("type"), title=title or None, external_id=act_id,
            raw={k: v for k, v in s.items() if k not in ("entry_date",) and v not in (None, "")},
        ))
    return out


def legal_form_of(st: CompanyState) -> str | None:
    """Sicildeki Bulgarca adı; kodu bilinmiyorsa alandaki ad, o da yoksa kodun kendisi."""
    text = (st.get(MAIN, "LegalForm") or {}).get("text")
    return LEGAL_FORMS.get(st.legal_form_code or "") or text or st.legal_form_code


def to_record(st: CompanyState, source_url: str | None = None) -> CompanyRecord:
    seat = st.get(MAIN, "Seat") or {}
    address = seat.get("address")
    nkid = st.get(MAIN, "SubjectOfActivityNKID") or {}
    legal_form = st.get(MAIN, "LegalForm") or {}
    funds = st.get(MAIN, "Funds") or {}
    raw = {
        "deed_status": st.status_code,
        "legal_form_code": st.legal_form_code,
        "legal_form_text": legal_form.get("text"),
        "name_latin_registered": (st.get(MAIN, "Transliteration") or {}).get("text"),
        "capital": funds.get("amount"), "capital_currency": funds.get("currency"),
        "subject_of_activity": (st.get(MAIN, "SubjectOfActivity") or {}).get("text"),
        "way_of_representation": (st.get(MAIN, "WayOfRepresentation") or {}).get("text"),
        "liquidation_term": (st.get(LIQUIDATION, "TermsOfLiquidation") or {}).get("term"),
        "last_proceeding_events": {sec: {"event": tag, "date": when.date().isoformat() if when else None}
                                   for sec, (tag, when) in st.proceedings.items()} or None,
        "address": address,
        "contacts": {k: v for k, v in (seat.get("contacts") or {}).items() if v} or None,
        "first_seen": st.first_seen.isoformat() if st.first_seen else None,
        "last_entry": st.last_entry.isoformat() if st.last_entry else None,
        "deeds_seen": st.deeds,
        "portal_checked": st.portal_checked,
        "portal_url": PORTAL_REPORT_URL.format(uic=st.uic) if st.portal_checked else None,
    }
    return CompanyRecord(
        country=COUNTRY,
        registration_number=st.uic,
        # EIK aynı zamanda vergi kimlik numarasıdır (KDV numarası "BG" + EIK)
        tax_id=st.uic,
        legal_name=st.name,
        # Sicilin "Transliteration" alanı (şirketin kendi seçtiği Latin/İngilizce ad) karşılaştırıldı: 2021 ve 2026
        # dosyalarındaki 7.132 şirketin yalnız %6,8'inde var, çoğunda "LTD" gibi ek ve tırnak, bazılarında Kiril harf
        # var. Bu yüzden ana alanda resmi transliterasyon, sicilin adı raw["name_latin_registered"] içinde.
        legal_name_latin=to_latin(st.name, "bg"),
        legal_form=legal_form_of(st),
        status=status_for(st),
        status_detail=st.status_code,
        incorporation_date=st.registered_on,
        activity_code=nkid.get("code"),
        activity_scheme="NKID" if nkid.get("code") else None,
        activity_description=nkid.get("text"),
        address_full=format_address(address),
        city=city_of(address.get("Settlement") if address else None),
        source_name=SOURCE_NAME,
        source_url=source_url or (RESOURCE_URL.format(uri=st.last_resource) if st.last_resource
                                  else raw["portal_url"]),
        raw={k: v for k, v in raw.items() if v not in (None, "", {})},
        officers=officers_of(st),
        announcements=announcements_of(st),
    )
