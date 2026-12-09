"""Arayüzün veritabanı sorguları. Yalnız okur."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlencode

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from corpreg import COUNTRY_CODES
from corpreg.db.models import Company, CompanyHistory, Officer, Run
from corpreg.upsert import snapshot_of
from corpreg.web.labels import latin

PAGE_SIZE = 50
COUNT_CAP = 1000          # sonuç sayısı bundan fazlaysa "1000+" gösterilir (büyük sayımlar yavaş)
DOWNLOAD_CAP = 10_000     # arama sonuçlarını indirirken en fazla bu kadar satır
MIN_NAME_QUERY = 3        # trigram index 3 karakterden kısa metinde işe yaramaz
RELATED_LIMIT = 20        # bağlantılı şirketler: kişi başına en fazla
STATS_TTL = 300           # genel bakış istatistikleri bu kadar saniye önbellekte tutulur
NUMBER_RE = re.compile(r"^[0-9][0-9./-]*$")

STATUS_LABELS = {
    "active": "Aktif", "inactive": "Pasif", "liquidation": "Tasfiyede", "bankruptcy": "İflas",
    "dissolved": "Kapanmış", "unknown": "Bilinmiyor",
}
SORTS = {
    "ad": ("Ada göre (A-Z)", [Company.legal_name, Company.record_id]),
    "yeni": ("En yeni kuruluş", [Company.incorporation_date.desc().nulls_last(), Company.record_id]),
    "eski": ("En eski kuruluş", [Company.incorporation_date.asc().nulls_last(), Company.record_id]),
    "no": ("Kayıt numarasına göre", [Company.record_id]),
}


@dataclass
class SearchFilters:
    q: str = ""
    country: str = ""
    status: str = ""
    legal_form: str = ""
    city: str = ""
    year_from: int | None = None
    year_to: int | None = None
    sort: str = ""

    def query_string(self, **override) -> str:
        """Sayfalama / sıralama / indirme bağlantıları için URL parametreleri (boş olanlar yazılmaz)."""
        values = {"q": self.q, "country": self.country, "status": self.status, "legal_form": self.legal_form,
                  "city": self.city, "year_from": self.year_from, "year_to": self.year_to, "sort": self.sort,
                  **override}
        return urlencode({k: v for k, v in values.items() if v not in (None, "")})

    @property
    def advanced(self) -> bool:
        return bool(self.legal_form or self.city or self.year_from or self.year_to or self.sort)


@dataclass
class SearchResult:
    rows: list[Company] = field(default_factory=list)
    total: int = 0
    capped: bool = False          # total, COUNT_CAP ile sınırlandı mı
    page: int = 1
    message: str | None = None    # kullanıcıya gösterilecek uyarı (ör. çok kısa arama)

    @property
    def has_next(self) -> bool:
        return self.page * PAGE_SIZE < self.total


def _name_matches(pattern: str, *columns):
    """Ad, aranan metni içeriyor mu: büyük/küçük harf ve işaret farkı gözetilmez ("cacak" -> "Čačak").
    Index'ler aynı ifade üzerine kurulu (migration 0007)."""
    folded = func.f_unaccent(pattern)
    return or_(*(func.f_unaccent(c).ilike(folded) for c in columns))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _conditions(f: SearchFilters, cities: list[str] | None = None) -> tuple[list, list, str | None]:
    """Filtrelerden WHERE koşulları, sıralama ve (varsa) kullanıcı uyarısı.

    cities: şehir filtresine uyan şehirlerin kaynaktaki yazımları (matching_cities); None ise şehir filtresi yok.
    """
    q = f.q.strip()
    conditions = []
    if f.country:
        conditions.append(Company.country == f.country)
    if f.status:
        conditions.append(Company.status == f.status)
    if f.legal_form:
        conditions.append(Company.legal_form == f.legal_form)
    if cities is not None:
        conditions.append(Company.city.in_(cities) if cities else False)
    if f.year_from:
        conditions.append(Company.incorporation_date >= date(f.year_from, 1, 1))
    if f.year_to:
        conditions.append(Company.incorporation_date <= date(f.year_to, 12, 31))
    order = SORTS["no"][1]
    if q and NUMBER_RE.match(q):
        countries = [f.country] if f.country else list(COUNTRY_CODES)
        conditions.append(or_(Company.record_id.in_([f"{c}:{q}" for c in countries]), Company.tax_id == q))
    elif q:
        if len(q) < MIN_NAME_QUERY:
            return conditions, order, f"Ad araması için en az {MIN_NAME_QUERY} karakter yazın."
        pattern = f"%{_escape_like(q)}%"
        conditions.append(_name_matches(pattern, Company.legal_name, Company.legal_name_latin))
        order = SORTS["ad"][1]
    if f.sort in SORTS:
        order = SORTS[f.sort][1]
    return conditions, order, None


def search_companies(session: Session, filters: SearchFilters | None = None, page: int = 1, **kw) -> SearchResult:
    """Ada (yerel ya da Latin), kayıt numarasına ya da vergi numarasına göre arar; filtreler ve sıralama.

    Yalnız rakam (ve . / -) içeren metin numara sayılır: kayıt numarası ya da vergi numarası tam eşleşir.
    Diğer metinler adın içinde aranır (büyük/küçük harf ve işaret farkı gözetilmez: "cacak" -> "Čačak").
    Metin boşsa filtrelere uyan tüm kayıtlar.
    """
    f = filters or SearchFilters(**kw)
    page = max(page, 1)
    conditions, order, message = _conditions(f, _cities_for(session, f))
    if message:
        return SearchResult(page=page, message=message)
    matching = select(Company.record_id).where(*conditions)
    total = session.scalar(select(func.count()).select_from(matching.limit(COUNT_CAP + 1).subquery()))
    rows = session.scalars(
        select(Company).where(*conditions).order_by(*order).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ).all()
    return SearchResult(rows=list(rows), total=min(total, COUNT_CAP), capped=total > COUNT_CAP, page=page)


def search_for_download(session: Session, filters: SearchFilters) -> list[Company]:
    """İndirme için: aynı filtreler ve sıralama, en fazla DOWNLOAD_CAP kayıt."""
    conditions, order, message = _conditions(filters, _cities_for(session, filters))
    if message:
        return []
    return list(session.scalars(select(Company).where(*conditions).order_by(*order).limit(DOWNLOAD_CAP)))


def _cities_for(session: Session, f: SearchFilters) -> list[str] | None:
    return matching_cities(session, f.city, f.country) if f.city.strip() else None


def city_options(session: Session, country: str = "") -> list[dict]:
    """Şehirler (çoktan aza): kaynaktaki yazım, Latin harfli hali, ülke, kayıt sayısı. Önbellekte tutulur."""
    cached = _stats_cache.get("cities")
    if not cached or time.monotonic() - cached[0] >= STATS_TTL:
        rows = session.execute(select(Company.country, Company.city, func.count()).where(Company.city.is_not(None))
                               .group_by(Company.country, Company.city).order_by(func.count().desc())).all()
        options = [{"value": city, "latin": latin(city, c), "country": c, "n": n} for c, city, n in rows]
        cached = (time.monotonic(), options)
        _stats_cache["cities"] = cached
    return [o for o in cached[1] if not country or o["country"] == country]


def matching_cities(session: Session, text_: str, country: str = "") -> list[str]:
    """Şehir filtresine uyan şehirler: yerel yazımda ya da Latin harfli halinde metin geçenler (büyük/küçük harf
    fark etmez). Örn. "tbilisi" -> ["ქ. თბილისი", ...]."""
    needle = text_.strip().casefold()
    return sorted({o["value"] for o in city_options(session, country)
                   if o["value"] == text_.strip() or needle in o["value"].casefold()
                   or (o["latin"] and needle in o["latin"].casefold())})


def legal_forms(session: Session, country: str = "") -> list[tuple[str, str, int]]:
    """Filtre listesi için hukuki türler: (ülke, tür, kayıt sayısı), çoktan aza (en fazla 80)."""
    query = select(Company.country, Company.legal_form, func.count()).where(Company.legal_form.is_not(None))
    if country:
        query = query.where(Company.country == country)
    return [tuple(r) for r in session.execute(
        query.group_by(Company.country, Company.legal_form).order_by(func.count().desc()).limit(80))]


# --- şirket sayfası ---
def get_company(session: Session, record_id: str) -> Company | None:
    return session.scalars(select(Company).where(Company.record_id == record_id).options(
        selectinload(Company.officers), selectinload(Company.announcements), selectinload(Company.financials),
    )).first()


def company_history(session: Session, company: Company) -> list[dict]:
    """Değişiklik geçmişi, yeniden eskiye. Her değişiklikte alanın eski ve yeni değeri.

    Geçmiş tablosu yalnız ESKİ hali saklar; yeni değer bir sonraki geçmiş kaydında ya da güncel kayıtta durur.
    `company` ilişkili kayıtlarıyla yüklenmiş olmalı (get_company).
    """
    entries = session.scalars(select(CompanyHistory).where(CompanyHistory.record_id == company.record_id)
                              .order_by(CompanyHistory.valid_from)).all()
    current = snapshot_of(company)
    out = []
    for i, entry in enumerate(entries):
        newer = entries[i + 1].snapshot if i + 1 < len(entries) else current
        changes, other = [], []
        for name in entry.changed_fields:
            if name in newer and not isinstance(entry.snapshot.get(name), list | dict):
                changes.append({"field": name, "old": entry.snapshot.get(name), "new": newer.get(name)})
            else:
                other.append(name)  # officers, announcements, financials, raw: ayrıntısı eski halde
        out.append({"valid_from": entry.valid_from, "valid_to": entry.valid_to, "changes": changes,
                    "other": other, "snapshot": entry.snapshot})
    return list(reversed(out))


def related_companies(session: Session, company: Company) -> dict:
    """Bağlantılı şirketler.

    same_tax_id      : aynı vergi numaralı diğer kayıtlar
    by_officer       : her kişi için aynı ülkede aynı adı (kaynakta kişi kimliği varsa aynı kimliği) taşıyan kişinin
                       yer aldığı diğer şirketler. Yalnız ad eşleşmesi aynı adlı farklı kişileri de getirebilir.
    officer_companies: tüzel kişi ortağın adı sicildeki bir şirketin adıyla birebir aynıysa o şirket
    """
    same_tax = []
    if company.tax_id:
        same_tax = list(session.scalars(select(Company).where(
            Company.tax_id == company.tax_id, Company.record_id != company.record_id).limit(RELATED_LIMIT)))
    by_officer: dict[str, dict] = {}
    officer_companies: dict[str, Company] = {}
    for o in company.officers:
        if o.name in by_officer or o.name in officer_companies:
            continue
        match = Officer.person_key == o.person_key if o.person_key else Officer.name == o.name
        rows = session.execute(
            select(Company, Officer.role).join(Officer, Officer.record_id == Company.record_id)
            .where(match, Company.country == company.country, Company.record_id != company.record_id)
            .order_by(Company.legal_name, Company.record_id).limit(RELATED_LIMIT + 1)
        ).all()
        if rows:
            by_officer[o.name] = {"by_key": bool(o.person_key), "more": len(rows) > RELATED_LIMIT,
                                  "rows": rows[:RELATED_LIMIT]}
        if o.is_legal_entity:
            target = session.scalars(select(Company).where(
                Company.legal_name == o.name, Company.record_id != company.record_id).limit(1)).first()
            if target is not None:
                officer_companies[o.name] = target
    return {"same_tax_id": same_tax, "by_officer": by_officer, "officer_companies": officer_companies}


# --- kişi arama ---
def search_people(session: Session, q: str, country: str = "", limit: int = 300) -> tuple[list[dict], str | None]:
    """Yönetici / ortak adına göre arar; aynı kişinin kayıtları (ülke + kişi kimliği ya da ad) gruplanır."""
    q = q.strip()
    if not q:
        return [], None
    if len(q) < MIN_NAME_QUERY:
        return [], f"Kişi araması için en az {MIN_NAME_QUERY} karakter yazın."
    pattern = f"%{_escape_like(q)}%"
    query = (select(Officer, Company).join(Company, Company.record_id == Officer.record_id)
             .where(_name_matches(pattern, Officer.name, Officer.name_latin))
             .order_by(Officer.name, Company.legal_name, Officer.id).limit(limit))
    if country:
        query = query.where(Company.country == country)
    people: dict[tuple, dict] = {}
    found = 0
    for officer, company in session.execute(query):
        found += 1
        key = (company.country, officer.person_key or officer.name)
        person = people.setdefault(key, {"name": officer.name, "name_latin": officer.name_latin,
                                         "country": company.country, "is_legal_entity": officer.is_legal_entity,
                                         "companies": []})
        person["companies"].append({"company": company, "role": officer.role, "share": officer.share_percent})
    message = f"İlk {limit} eşleşme gösteriliyor; aramayı daraltın." if found >= limit else None
    return list(people.values()), message


# --- son değişiklikler ve taramalar ---
def recent_changes(session: Session, country: str = "", field_name: str = "", limit: int = 100) -> list[dict]:
    """En son değişen şirketler: geçmiş kaydının tarihi, değişen alanlar, şirketin güncel hali."""
    query = (select(CompanyHistory, Company).join(Company, Company.record_id == CompanyHistory.record_id)
             .order_by(CompanyHistory.valid_to.desc(), CompanyHistory.id.desc()).limit(limit))
    if country:
        query = query.where(Company.country == country)
    if field_name:
        query = query.where(CompanyHistory.changed_fields.contains([field_name]))
    return [{"history": h, "company": c} for h, c in session.execute(query)]


def change_fields(session: Session) -> list[str]:
    """Geçmişte görülen değişen alan adları (filtre listesi için)."""
    return list(session.scalars(text(
        "SELECT DISTINCT jsonb_array_elements_text(changed_fields) AS f FROM company_history ORDER BY f")))


def list_runs(session: Session, country: str = "", limit: int = 200) -> list[Run]:
    query = select(Run).order_by(Run.started_at.desc(), Run.id.desc()).limit(limit)
    if country:
        query = query.where(Run.country == country)
    return list(session.scalars(query))


# --- genel bakış istatistikleri ---
_stats_cache: dict[str, tuple[float, dict]] = {}


def overview_stats(session: Session, use_cache: bool = True) -> dict:
    """Ülke başına durum dağılımı, kuruluş yılları, en sık hukuki türler ve şehirler, kişi ve geçmiş sayıları.

    Büyük tabloda birkaç saniye sürebildiği için STATS_TTL saniye önbellekte tutulur.
    """
    cached = _stats_cache.get("overview")
    if use_cache and cached and time.monotonic() - cached[0] < STATS_TTL:
        return cached[1]
    stats: dict = {"statuses": {}, "years": {}, "forms": {}, "cities": {}, "officers": {}, "history": {}}
    for country, status, n in session.execute(
        select(Company.country, Company.status, func.count()).group_by(Company.country, Company.status)
        .order_by(Company.country, func.count().desc())
    ):
        stats["statuses"].setdefault(country, []).append((status or "unknown", n))
    year = func.extract("year", Company.incorporation_date)
    for country, y, n in session.execute(
        select(Company.country, year, func.count()).where(Company.incorporation_date.is_not(None))
        .group_by(Company.country, year).order_by(Company.country, year)
    ):
        stats["years"].setdefault(country, []).append((int(y), n))
    for key, column in (("forms", Company.legal_form), ("cities", Company.city)):
        ranked = (select(Company.country, column.label("v"), func.count().label("n"),
                         func.row_number().over(partition_by=Company.country, order_by=func.count().desc())
                         .label("r"))
                  .where(column.is_not(None)).group_by(Company.country, column).subquery())
        for country, value, n in session.execute(
            select(ranked.c.country, ranked.c.v, ranked.c.n).where(ranked.c.r <= 8)
            .order_by(ranked.c.country, ranked.c.n.desc())
        ):
            stats[key].setdefault(country, []).append((value, n))
    for key, model in (("officers", Officer), ("history", CompanyHistory)):
        for country, n in session.execute(
            select(Company.country, func.count()).join(model, model.record_id == Company.record_id)
            .group_by(Company.country)
        ):
            stats[key][country] = n
    _stats_cache["overview"] = (time.monotonic(), stats)
    return stats


def clear_stats_cache() -> None:
    _stats_cache.clear()


def year_bars(years: list[tuple[int, int]], first: int = 1990) -> dict:
    """Kuruluş yılı grafiği için: `first` öncesi tek sütunda toplanır; yükseklik en büyük değere oranla (0-1)."""
    before = sum(n for y, n in years if y < first)
    bars = [(str(y), n) for y, n in years if y >= first]
    if before:
        bars.insert(0, (f"<{first}", before))
    peak = max((n for _, n in bars), default=0)
    return {"bars": [(label, n, n / peak if peak else 0) for label, n in bars], "peak": peak}
