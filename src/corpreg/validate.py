"""`corpreg validate`: toplanan verinin kalite kontrolü ve doğrulama özeti.

Kaynaklara istek atmaz, veritabanına yazmaz; yalnız okur. Ülke başına şunlara bakar:
- Hacim ve tazelik: kayıt sayısı, durum dağılımı, kaynakta artık görünmeyenler, son çalıştırmalar.
- Boş/bozuk alanlar: alan doluluğu (kaynağın hiç vermediği alanlar "kaynakta yok" diye ayrı gösterilir),
  kayıt ve vergi numarasının ülkeye özgü biçimi.
- UTF-8 / alfabe bozulması: yanlış kodlama izleri (ör. "Ã©", "Ð¡", "áƒ"), görünmez kontrol karakterleri,
  "�" karakteri; Latin harfli adda orijinal alfabeden harf kalması (çeviri hatası).
- Mükerrer kayıtlar: aynı vergi numarası birden çok kayıtta; aynı ad + kuruluş tarihi + şehir.
- Tarih/sayı biçimleri: gelecekte ya da 1850'den önce kuruluş tarihi; 0-100 dışında hisse oranı;
  finansallarda negatif çalışan sayısı, makul aralık dışında yıl.

Her kontrol bir seviye alır: TAMAM, BİLGİ (sayı verilir, değerlendirme gerekmez), UYARI (incelenmeli ama
beklenebilir), HATA (eşik aşıldı). HATA varsa komut 1 koduyla çıkar.

Rapor repoya girer (şartname: "kısa bir doğrulama özeti ekle"). Sorunlu kayıtlardan örnekler, kayıt kimliği ve sorunlu
değerle birlikte gösterilir. Bir ülkenin kontrolü beklenmedik bir hatayla çalışamazsa raporda belirtilir ve diğer
ülkelere devam edilir.

Ülke başına tablo tek sorguda taranır (sayımlar FILTER ifadeleriyle): Gürcistan'daki 1,16 milyon kayıt için her
kontrolde tabloyu baştan okumamak için.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from corpreg import COUNTRY_CODES

OK, INFO, WARN, ERROR = "TAMAM", "BİLGİ", "UYARI", "HATA"
_LEVEL_ORDER = {OK: 0, INFO: 0, WARN: 1, ERROR: 2}
MAX_EXAMPLES = 5
MIN_YEAR = 1850

# Doluluğu raporlanan alanlar (sütun -> rapordaki adı)
FIELDS = {
    "tax_id": "vergi no",
    "legal_name": "ad",
    "legal_name_latin": "Latin harfli ad",
    "legal_form": "hukuki tür",
    "status": "durum",
    "incorporation_date": "kuruluş tarihi",
    "activity_code": "faaliyet kodu",
    "address_full": "adres",
    "city": "şehir",
}
# Bunlar her kayıtta dolu olmalı: doluluk eşiğin altındaysa UYARI.
CORE_FIELDS = {"legal_name": 0.99, "status": 0.99}

# PostgreSQL düzenli ifadeleri (\uXXXX kaçışları PostgreSQL'de desteklenir).
# Yanlış kodlama: UTF-8 baytlarının Latin-1/Windows-1252 diye okunmasıyla oluşan diziler. Bir öncü karakter
# (Â Ã Ð Ñ Ô Õ Ö × Ø: Latin aksanlı, Kiril, Ermeni harflerin ilk baytı) ve ardından Latin-1 aralığında
# (U+0080-U+00BF) ya da Windows-1252'nin bu baytlara koyduğu işaretlerden (€ ‚ ƒ ... ž Ÿ) biri gelir; ör. "Ð" + "ž"
# bozulmuş Kiril "О"dur. Ayrıca Gürcü harflerin bozulmuş başı (á + ƒ/‚), "â€" dizisi, BOM ve "�" (U+FFFD).
MOJIBAKE_RE = (
    r"[\u00C2\u00C3\u00D0\u00D1\u00D4\u00D5\u00D6\u00D7\u00D8]"
    r"[\u0080-\u00BF\u20AC\u201A\u0192\u201E\u2026\u2020\u2021\u02C6\u2030\u0160\u2039\u0152\u017D\u2018\u2019\u201C\u201D\u2022\u2013\u2014\u02DC\u2122\u0161\u203A\u0153\u017E\u0178]"
    r"|\u00E1[\u0192\u201A]|\u00E2\u20AC|\u00EF\u00BB\u00BF|\uFFFD"
)
CONTROL_RE = r"[\u0001-\u0008\u000B\u000C\u000E-\u001F\u007F]"
# Latin harfli alanda bulunmaması gereken alfabeler: Yunan, Kiril, Ermeni, Gürcü (Mkhedruli ve Mtavruli)
NON_LATIN_RE = r"[\u0370-\u03FF\u0400-\u04FF\u0530-\u058F\u10A0-\u10FF\u1C90-\u1CBF]"


@dataclass(frozen=True)
class CountryRules:
    registration_re: str | None = None   # kayıt numarası biçimi (None: kontrol yok)
    registration_note: str = ""
    tax_re: str | None = None            # vergi numarası biçimi
    tax_note: str = ""
    absent: frozenset[str] = frozenset()  # kaynağın hiç vermediği alanlar
    # Kaynağın kendisinde olduğu doğrulanmış sorunlar: kontrol adı -> açıklama. Bu kontroller raporda kalır ama
    # en fazla UYARI olur (veri değiştirilmez; sorun bizim okuma/yazma aşamamızdan gelmiyor).
    source_notes: dict[str, str] = field(default_factory=dict)


RULES: dict[str, CountryRules] = {
    "RS": CountryRules(
        registration_re=r"^\d{8}$", registration_note="APR matični broj (8 hane)",
        absent=frozenset({"tax_id", "address_full"}),  # açık veride PIB ve sokak adresi yok
    ),
    "GE": CountryRules(
        # Doğrulama 2026-12-08: 9 hane (sicil kodu, 712 bin); bireysel girişimcilerde 10 hane (eski kod, 134 bin) ya da
        # 11 hane (313 bin; %99,98'i kişinin kişisel numarası). Bunların dışında 23 kayıt var (inceleme 2026-12-08):
        # numara kaynaktaki Legal_Code ile aynı; hepsi pasif, vergi numarası ve hukuki türü boş.
        registration_re=r"^\d{9,11}$",
        registration_note="9 hane; bireysel girişimcide 10-11 hane. Kaynakta bu biçime uymayan az sayıda eski kayıt "
                          "var: hepsi pasif, vergi numarası ve hukuki türü boş; numara kaynaktaki gibi bırakıldı",
        tax_re=r"^(\d{9}|\d{11})$", tax_note="9 haneli kimlik kodu ya da bireysel girişimcide 11 haneli kişisel numara",
        source_notes={
            # Geostat API'nin kendi cevabında da aynı (doğrulama 2026-12-08, ör. 100009214 ve 204779597).
            "Kodlama bozulması: adres": "kaynakta da böyle (Geostat API): ev numarası önündeki işaret 'Â¿' olarak "
                                        "geliyor; değiştirilmedi",
            "Kodlama bozulması: ad": "kaynakta da böyle (Geostat API): „ “ tırnakları 'â€ž ... â€œ' olarak geliyor; "
                                     "değiştirilmedi",
            "Kodlama bozulması: Latin harfli ad": "kaynaktaki bozuk tırnaklar ('â€ž ... â€œ') ad çevrilirken aynen kalıyor",
        },
    ),
    "BG": CountryRules(
        # EIK (ЕИК): 9 hane; şube ve benzeri alt birimlerde 13 hane. EIK aynı zamanda vergi numarasıdır.
        registration_re=r"^(\d{9}|\d{13})$", registration_note="EIK (9 hane; alt birimlerde 13 hane)",
        tax_re=r"^(\d{9}|\d{13})$", tax_note="EIK ile aynı",
    ),
    "AM": CountryRules(
        registration_re=r"^\d+(\.\d+){1,2}$", registration_note="ofis.tür.sıra (bireyselde ofis.sıra)",
        tax_re=r"^\d{8}$", tax_note="8 hane (ՀՎՀՀ)",
        absent=frozenset({"activity_code"}),  # portalın ücretsiz bölümünde faaliyet kodu yok
    ),
}


@dataclass
class Check:
    group: str
    name: str
    result: str
    level: str
    note: str = ""
    examples: list[tuple[str, str]] = field(default_factory=list)  # (kayıt kimliği, sorunlu değer)


@dataclass
class CountryReport:
    country: str
    total: int
    checks: list[Check] = field(default_factory=list)
    error: str | None = None  # kontrol çalıştırılamadıysa nedeni

    @property
    def worst(self) -> str:
        if self.error:
            return ERROR
        return max((c.level for c in self.checks), key=_LEVEL_ORDER.get, default=OK)

    def count(self, level: str) -> int:
        return sum(c.level == level for c in self.checks) + (1 if self.error and level == ERROR else 0)


COUNTRY_NAMES = {"GR": "Yunanistan", "RS": "Sırbistan", "BG": "Bulgaristan", "GE": "Gürcistan", "AM": "Ermenistan"}
MAX_VALUE_LEN = 90


def _num(n: int) -> str:
    """Türkçe binlik ayracı: 1.164.125"""
    return f"{n:,}".replace(",", ".")


def _pct(n: int, total: int) -> str:
    """Türkçe yüzde: %99,8; çok küçük ama sıfır olmayan oranlar <%0,1"""
    if not total:
        return "-"
    p = n / total * 100
    if 0 < p < 0.1:
        return "<%0,1"
    return f"%{p:.1f}".replace(".", ",")


def _ratio_level(bad: int, total: int, error_ratio: float = 0.01) -> str:
    """0 -> TAMAM; az -> UYARI; oran error_ratio'yu aşarsa HATA."""
    if bad == 0:
        return OK
    return ERROR if total and bad / total > error_ratio else WARN


def _examples(session: Session, country: str, where: str, value: str, params: dict | None = None) -> list[tuple[str, str]]:
    """Koşula uyan ilk birkaç kayıt: (kayıt kimliği, sorunlu sütunun değeri)."""
    rows = session.execute(
        text(f"SELECT record_id, ({value})::text FROM companies WHERE country = :c AND ({where}) "
             "ORDER BY record_id LIMIT :n"),
        {"c": country, "n": MAX_EXAMPLES, **(params or {})},
    )
    return [(rid, (v or "")[:MAX_VALUE_LEN]) for rid, v in rows]


# --- kontroller ----------------------------------------------------------------------------------------
# Grup adları raporda bölüm başlığı olur; sıra da buradaki sıradır.
G_VOLUME, G_EMPTY, G_FORMAT, G_ENCODING, G_DUPLICATE, G_NUMBERS, G_RUNS = (
    "Hacim", "Boş alanlar", "Biçim", "UTF-8 / alfabe", "Mükerrer kayıtlar", "Tarih ve sayılar", "Çalıştırmalar")
GROUP_ORDER = (G_VOLUME, G_EMPTY, G_FORMAT, G_ENCODING, G_DUPLICATE, G_NUMBERS, G_RUNS)
# Kodlama bozulması aranan metin alanları
ENCODING_FIELDS = ("legal_name", "legal_name_latin", "address_full", "legal_form", "city")


def _company_aggregates(session: Session, country: str, rules: CountryRules) -> dict:
    """Ülkenin tüm sayımları tek taramada."""
    cols = ["count(*) AS total",
            "count(*) FILTER (WHERE missing_since IS NOT NULL) AS missing",
            "count(*) FILTER (WHERE incorporation_date > CURRENT_DATE) AS future_date",
            f"count(*) FILTER (WHERE incorporation_date < DATE '{MIN_YEAR}-01-01') AS old_date"]
    for col in FIELDS:
        cols.append(f"count({col}) AS filled_{col}")
    for col in ENCODING_FIELDS:
        cols.append(f"count(*) FILTER (WHERE {col} ~ :mojibake) AS mojibake_{col}")
        cols.append(f"count(*) FILTER (WHERE {col} ~ :control) AS control_{col}")
    cols.append("count(*) FILTER (WHERE legal_name_latin ~ :nonlatin) AS nonlatin_latin")
    if rules.registration_re:
        cols.append("count(*) FILTER (WHERE registration_number !~ :reg_re) AS bad_registration")
    if rules.tax_re:
        cols.append("count(*) FILTER (WHERE tax_id IS NOT NULL AND tax_id !~ :tax_re) AS bad_tax")
    sql = f"SELECT {', '.join(cols)} FROM companies WHERE country = :c"
    params = {"c": country, "mojibake": MOJIBAKE_RE, "control": CONTROL_RE, "nonlatin": NON_LATIN_RE,
              "reg_re": rules.registration_re, "tax_re": rules.tax_re}
    return dict(session.execute(text(sql), params).mappings().one())



def _volume_checks(session: Session, country: str, agg: dict) -> list[Check]:
    total = agg["total"]
    statuses = session.execute(
        text("SELECT coalesce(status, 'boş') AS s, count(*) FROM companies WHERE country = :c "
             "GROUP BY 1 ORDER BY 2 DESC"), {"c": country}).all()
    history = session.scalar(
        text("SELECT count(*) FROM company_history h JOIN companies c USING (record_id) WHERE c.country = :c"),
        {"c": country})
    out = [Check(G_VOLUME, "Kayıt sayısı", _num(total), INFO)]
    for status, n in statuses:
        out.append(Check(G_VOLUME, f"Durum: {status}", f"{_num(n)} ({_pct(n, total)})", INFO))
    out.append(Check(G_VOLUME, "Kaynakta artık görünmeyen", f"{_num(agg['missing'])} ({_pct(agg['missing'], total)})",
                     INFO, "son tam taramada görülmeyen kayıtlar; silinmez, işaretlenir"))
    out.append(Check(G_VOLUME, "Değişiklik geçmişi (company_history)", f"{_num(history)} satır", INFO))
    return out


def _completeness_checks(agg: dict, rules: CountryRules) -> list[Check]:
    total = agg["total"]
    out = []
    for col, label in FIELDS.items():
        filled = agg[f"filled_{col}"]
        if col in rules.absent:
            level, note = (INFO, "kaynakta yok") if filled == 0 else (WARN, "kaynakta olmaması beklenen alan dolu")
        elif col in CORE_FIELDS:
            level = OK if total and filled / total >= CORE_FIELDS[col] else WARN
            note = f"her kayıtta olmalı (eşik %{CORE_FIELDS[col] * 100:.0f})"
        else:
            level, note = INFO, ""
        out.append(Check(G_EMPTY, label.capitalize(), f"{_pct(filled, total)} dolu", level, note))
    return out


def _format_checks(session: Session, country: str, agg: dict, rules: CountryRules) -> list[Check]:
    total = agg["total"]
    out = []
    if rules.registration_re:
        bad = agg["bad_registration"]
        out.append(Check(G_FORMAT, "Kayıt numarası", f"{_num(bad)} kayıt uymuyor ({_pct(bad, total)})",
                         _ratio_level(bad, total), f"beklenen: {rules.registration_note}",
                         _examples(session, country, "registration_number !~ :r", "registration_number",
                                   {"r": rules.registration_re}) if bad else []))
    if rules.tax_re:
        bad = agg["bad_tax"]
        out.append(Check(G_FORMAT, "Vergi numarası", f"{_num(bad)} kayıt uymuyor ({_pct(bad, total)})",
                         _ratio_level(bad, total), f"beklenen: {rules.tax_note}",
                         _examples(session, country, "tax_id IS NOT NULL AND tax_id !~ :r", "tax_id",
                                   {"r": rules.tax_re}) if bad else []))
    future, old = agg["future_date"], agg["old_date"]
    out.append(Check(G_NUMBERS, "Gelecekte kuruluş tarihi", f"{_num(future)} kayıt", ERROR if future else OK, "",
                     _examples(session, country, "incorporation_date > CURRENT_DATE", "incorporation_date")
                     if future else []))
    out.append(Check(G_NUMBERS, f"{MIN_YEAR} öncesi kuruluş tarihi", f"{_num(old)} kayıt", WARN if old else OK,
                     "kaynağın 'bilinmiyor' yerine koyduğu tarih olabilir" if old else "",
                     _examples(session, country, f"incorporation_date < DATE '{MIN_YEAR}-01-01'", "incorporation_date")
                     if old else []))
    return out


def _encoding_checks(session: Session, country: str, agg: dict) -> list[Check]:
    total = agg["total"]
    out = []
    for col in ENCODING_FIELDS:
        label = FIELDS.get(col, col)
        bad = agg[f"mojibake_{col}"]
        out.append(Check(G_ENCODING, f"Kodlama bozulması: {label}", f"{_num(bad)} kayıt",
                         _ratio_level(bad, total, 0.001), "",
                         _examples(session, country, f"{col} ~ :p", col, {"p": MOJIBAKE_RE}) if bad else []))
        ctrl = agg[f"control_{col}"]
        if ctrl:
            out.append(Check(G_ENCODING, f"Görünmez kontrol karakteri: {label}", f"{_num(ctrl)} kayıt", WARN, "",
                             _examples(session, country, f"{col} ~ :p", col, {"p": CONTROL_RE})))
    bad = agg["nonlatin_latin"]
    out.append(Check(G_ENCODING, "Latin harfli adda Latin olmayan harf", f"{_num(bad)} kayıt", ERROR if bad else OK,
                     "çeviride atlanan harf" if bad else "",
                     _examples(session, country, "legal_name_latin ~ :p", "legal_name_latin", {"p": NON_LATIN_RE})
                     if bad else []))
    return out


def _duplicate_checks(session: Session, country: str) -> list[Check]:
    def groups(key_sql: str, where: str) -> tuple[int, int, list[tuple[str, str]]]:
        base = f"FROM companies WHERE country = :c AND {where} GROUP BY {key_sql} HAVING count(*) > 1"
        n_groups, n_records = session.execute(
            text(f"SELECT count(*), coalesce(sum(n), 0) FROM (SELECT count(*) AS n {base}) d"), {"c": country}).one()
        examples = []
        if n_groups:
            rows = session.execute(text(
                f"SELECT ({key_sql})::text AS k, string_agg(record_id, ', ' ORDER BY record_id) {base} "
                "ORDER BY count(*) DESC, 1 LIMIT :n"), {"c": country, "n": MAX_EXAMPLES})
            examples = [(ids if len(ids) <= MAX_VALUE_LEN else ids[:MAX_VALUE_LEN] + "…", key) for key, ids in rows]
        return n_groups, n_records, examples

    tax_groups, tax_records, tax_ex = groups("tax_id", "tax_id IS NOT NULL")
    name_groups, name_records, name_ex = groups(
        "concat_ws(' | ', legal_name, incorporation_date, city)", "legal_name IS NOT NULL AND incorporation_date IS NOT NULL")
    return [
        Check(G_DUPLICATE, "Aynı kayıt numarası", "0", OK, "veritabanında birincil anahtar: tekrar edemez"),
        Check(G_DUPLICATE, "Aynı vergi numarası birden çok kayıtta",
              f"{_num(tax_groups)} numara, {_num(tax_records)} kayıt", INFO if tax_groups else OK,
              "aynı kişinin birden çok bireysel girişimi, şubeler gibi meşru durumlar olabilir" if tax_groups else "",
              tax_ex),
        Check(G_DUPLICATE, "Aynı ad + kuruluş tarihi + şehir", f"{_num(name_groups)} grup, {_num(name_records)} kayıt",
              INFO if name_groups else OK,
              "olası mükerrer; farklı kayıt numaralı ayrı tüzel kişiler de olabilir" if name_groups else "", name_ex),
    ]


def _related_checks(session: Session, country: str) -> list[Check]:
    out = []
    off = session.execute(text(
        "SELECT count(*) AS n, count(*) FILTER (WHERE share_percent < 0 OR share_percent > 100) AS bad_share "
        "FROM officers o JOIN companies c USING (record_id) WHERE c.country = :c"), {"c": country}).one()
    if off.n:
        over = session.scalar(text(
            "SELECT count(*) FROM (SELECT o.record_id FROM officers o JOIN companies c USING (record_id) "
            "WHERE c.country = :c AND o.share_percent IS NOT NULL GROUP BY o.record_id "
            "HAVING sum(o.share_percent) > 100.5) s"), {"c": country})
        out.append(Check(G_NUMBERS, "Hisse oranı 0-100 dışında", f"{_num(off.bad_share)} kişi",
                         ERROR if off.bad_share else OK))
        out.append(Check(G_NUMBERS, "Hisse toplamı %100'ü aşan şirket", f"{_num(over)} şirket", INFO if over else OK,
                         "kaynak eski ve yeni ortakları birlikte verebilir" if over else ""))
    fin = session.execute(text(
        "SELECT count(*) AS n, count(*) FILTER (WHERE employees < 0) AS neg_emp, "
        "count(*) FILTER (WHERE year < 1990 OR year > :y) AS bad_year "
        "FROM financials f JOIN companies c USING (record_id) WHERE c.country = :c"),
        {"c": country, "y": date.today().year}).one()
    if fin.n:
        out.append(Check(G_NUMBERS, "Finansal: negatif çalışan sayısı", f"{_num(fin.neg_emp)} satır",
                         ERROR if fin.neg_emp else OK))
        out.append(Check(G_NUMBERS, "Finansal: 1990 öncesi ya da gelecek yıl", f"{_num(fin.bad_year)} satır",
                         WARN if fin.bad_year else OK))
    return out


def _run_checks(session: Session, country: str) -> list[Check]:
    last = session.execute(text(
        "SELECT mode, status, started_at FROM runs WHERE country = :c ORDER BY started_at DESC LIMIT 1"),
        {"c": country}).first()
    if last is None:
        return [Check(G_RUNS, "Son çalıştırma", "yok", INFO)]
    out = [Check(G_RUNS, "Son çalıştırma", f"{last.mode}, {last.status}, {last.started_at:%d.%m.%Y %H:%M}",
                 WARN if last.status == "failed" else INFO)]
    success = session.execute(text(
        "SELECT mode, finished_at, stats FROM runs WHERE country = :c AND status = 'success' AND mode <> 'refresh' "
        "ORDER BY finished_at DESC LIMIT 1"), {"c": country}).first()
    if success is not None:
        stats = success.stats or {}
        skipped, fetched = stats.get("skipped", 0), stats.get("fetched", 0)
        out.append(Check(G_RUNS, "Son başarılı tarama", f"{success.mode}, {success.finished_at:%d.%m.%Y %H:%M}", INFO))
        out.append(Check(G_RUNS, "Atlanan (bozuk) kayıt", f"{_num(skipped)} / {_num(skipped + fetched)}",
                         _ratio_level(skipped, skipped + fetched, 0.05)))
        if "am_coverage_ratio" in stats:
            ratio = stats["am_coverage_ratio"]
            out.append(Check(G_RUNS, "Kapsam tahmini (kontrol örneği)", _pct(round(ratio * 1000), 1000),
                             OK if ratio >= 0.95 else WARN, "kartopu sonunda kontrol örneğinin bulunan oranı"))
    # Başarıyla biten bir çalıştırmadan kalan kayıt yarım tarama değildir: RS, işlediği dosyanın
    # tarihini artımlı güncelleme için checkpoints tablosunda kalıcı olarak tutar.
    tasks = [r[0] for r in session.execute(text("SELECT task FROM checkpoints WHERE country = :c"), {"c": country})]
    if tasks and last.status != "success":
        out.append(Check(G_RUNS, "Devam eden tarama", ", ".join(tasks), INFO,
                         "yarım kalan tarama var; sayılar tamamlanmamış bir taramaya ait olabilir"))
    return out


def validate_country(session: Session, country: str) -> CountryReport | None:
    rules = RULES.get(country, CountryRules())
    agg = _company_aggregates(session, country, rules)
    if not agg["total"]:
        return None
    report = CountryReport(country, agg["total"])
    report.checks += _volume_checks(session, country, agg)
    report.checks += _completeness_checks(agg, rules)
    report.checks += _format_checks(session, country, agg, rules)
    report.checks += _encoding_checks(session, country, agg)
    report.checks += _duplicate_checks(session, country)
    report.checks += _related_checks(session, country)
    report.checks += _run_checks(session, country)
    for c in report.checks:
        note = rules.source_notes.get(c.name)
        if note and c.level in (WARN, ERROR):
            c.level, c.note = WARN, (f"{c.note}; {note}" if c.note else note)
    return report


def validate(session: Session, countries: list[str] | None = None) -> list[CountryReport]:
    """Ülkeleri sırayla kontrol eder. Bir ülkenin kontrolü hata verirse raporda belirtilir, diğerlerine devam edilir."""
    reports = []
    for code in countries or COUNTRY_CODES:
        try:
            r = validate_country(session, code)
        except Exception as e:  # noqa: BLE001 - bir ülke patlarsa diğerleri yine kontrol edilsin
            session.rollback()
            r = CountryReport(code, 0, error=f"{type(e).__name__}: {e}".splitlines()[0][:300])
        if r is not None:
            reports.append(r)
    return reports


# --- çıktı ---------------------------------------------------------------------------------------------

_ICON = {OK: "✓", INFO: "·", WARN: "⚠", ERROR: "✗"}


def _title(code: str) -> str:
    return f"{COUNTRY_NAMES.get(code, code)} ({code})"


def _issues(r: CountryReport) -> list[Check]:
    return [c for c in r.checks if c.level in (WARN, ERROR)]


def format_summary(reports: list[CountryReport], empty: list[str]) -> str:
    """Ekran için kısa özet."""
    lines = []
    for r in reports:
        if r.error:
            lines.append(f"{_title(r.country):<17} ✗ kontrol çalıştırılamadı: {r.error}")
            continue
        lines.append(f"{_title(r.country):<17} {_num(r.total):>12} kayıt   {_ICON[r.worst]} {r.worst:<6}"
                     f" ({r.count(ERROR)} hata, {r.count(WARN)} uyarı)")
        for c in _issues(r):
            lines.append(f"    {_ICON[c.level]} {c.name}: {c.result}")
    for code in empty:
        lines.append(f"{_title(code):<17} {'veri yok':>12}")
    return "\n".join(lines)


def _cell(text_: str) -> str:
    return text_.replace("|", "\\|").replace("\n", " ")


def format_markdown(reports: list[CountryReport], empty: list[str], generated_at: datetime | None = None) -> str:
    generated_at = generated_at or datetime.now(timezone.utc)
    out = [
        "# Doğrulama Özeti",
        "",
        f"_Oluşturma: {generated_at:%d.%m.%Y %H:%M} (UTC), `corpreg validate` komutuyla._",
        "",
        "Her ülkenin verisi şu açılardan kontrol edildi: boş ve bozuk alanlar, UTF-8 / alfabe bozulması, mükerrer "
        "kayıtlar, tarih ve sayı biçimleri. Seviyeler: ✓ sorun yok · bilgi ⚠ uyarı (incelenmeli, beklenebilir) "
        "✗ hata (eşik aşıldı).",
        "",
        "## Genel bakış",
        "",
        "| Ülke | Kayıt | Sonuç | Hata | Uyarı |",
        "|---|---:|:---:|---:|---:|",
    ]
    for r in reports:
        out.append(f"| {_title(r.country)} | {_num(r.total)} | {_ICON[r.worst]} | {r.count(ERROR)} | {r.count(WARN)} |")
    for code in empty:
        out.append(f"| {_title(code)} | – | veri yok | – | – |")

    for r in reports:
        out += ["", f"## {_title(r.country)}", ""]
        if r.error:
            out += [f"✗ **Kontrol çalıştırılamadı:** {_cell(r.error)}"]
            continue
        out += [f"**{_num(r.total)} kayıt.**", "", "### Dikkat edilecekler", ""]
        issues = _issues(r)
        if not issues:
            out.append("Uyarı ya da hata yok.")
        for c in issues:
            line = f"- {_ICON[c.level]} **{c.name}:** {c.result}"
            out.append(line + (f" — {c.note}" if c.note else ""))
            out += [f"  - `{rid}`: {_cell(val)}" for rid, val in c.examples]
        for group in GROUP_ORDER:
            rows = [c for c in r.checks if c.group == group]
            if not rows:
                continue
            out += ["", f"### {group}", "", "| | Kontrol | Sonuç | Not |", "|:---:|---|---|---|"]
            for c in rows:
                out.append(f"| {_ICON[c.level]} | {_cell(c.name)} | {_cell(c.result)} | {_cell(c.note)} |")
            # Sorun olmayan ama örneği olan bilgi satırları (ör. mükerrer gruplar) tablonun altında listelenir.
            for c in rows:
                if c.examples and c.level == INFO:
                    out += ["", f"_{c.name}, örnekler:_", ""]
                    out += [f"- {_cell(val)} → {_cell(rid)}" for rid, val in c.examples]
    return "\n".join(out) + "\n"


def has_errors(reports: list[CountryReport]) -> bool:
    return any(r.worst == ERROR for r in reports)


def write_report(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
