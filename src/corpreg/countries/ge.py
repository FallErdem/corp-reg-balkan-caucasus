"""Gürcistan (GE): Geostat (Gürcistan Ulusal İstatistik Ofisi) iş kaydı (Business Register).

Kaynak: https://br.geostat.ge sitesinin kullandığı açık API, https://br-api.geostat.ge/api
- /documents/export : arama sonucunu CSV olarak verir; filtresiz çağrıldığında kayıttaki tüm ekonomik
                      birimler (şirketler, bireysel girişimciler, dernekler, kamu kurumları...) tek
                      yanıtta gelir (~1,16 milyon satır, ~1 GB, birkaç dakika).
- /documents        : aynı arama, sayfalı JSON. Burada yalnız toplam kayıt sayısını öğrenmek için
                      (indirmenin eksiksiz olduğunu kontrol etmek) kullanılır.
Kullanım şartları (https://www.geostat.ge/en/page/monacemta-gamoyenebis-pirobebi): veriler izin
almadan, ticari ya da ticari olmayan amaçla kullanılabilir; Geostat kaynak olarak gösterilmelidir.

Neden sayfalı JSON değil de tek CSV: JSON sayfaları sabit bir sıralama olmadan (OFFSET) geliyor; bir
saat süren 234 sayfalık tarama sırasında kayıt eklenirse sayfalar kayar ve bazı kayıtlar atlanabilir.
CSV dışa aktarımı tek bir sorgunun sonucudur (tutarlı bir anlık görüntü) ve çok daha hızlıdır.

Çalışma biçimi:
- full / incremental: kaynakta "şu tarihten sonra değişenler" filtresi yok; iki modda da dosyanın
  tamamı indirilir, değişmeyen kayıtlar content_hash ile ayıklanır (yalnız değişenler yazılır).
- Kaldığı yerden devam: indirilen dosya data/ge/ altında tutulur ve işlenen satır sayısı checkpoint'e
  yazılır. Çalıştırma kesilirse bir sonraki çalıştırma dosyayı yeniden indirmeden kaldığı satırdan
  devam eder (dosya MAX_RESUME_AGE'den eskiyse baştan indirilir). Tarama bitince dosya silinir.
- refresh: istenen her kimlik kodu için dışa aktarım uç noktası `identificationNumber` filtresiyle çağrılır.

Alan notları:
- Dil: kaynağın kendi dili (Gürcüce) saklanır; şirket adı ayrıca Latin harflere çevrilir.
- Bilinmeyen değerler NULL saklanır (arayüzde/dışa aktarımda "Bilinmiyor" gösterilir); kaynağın
  orijinal değeri (ör. faaliyet "Z", tarih "1900-01-01") raw içinde kalır.
- CSV'deki "Legal_Form_ID" sütunu (adına rağmen) hukuki biçimin adını içerir.
- Yöneticiler: "Head" (ხელმძღვანელი) ve "Partner" (პარტნიორი) alanlarından. Ortaklar
  "Ad-50.0 / Ad" biçimindedir; tire sonrası sayı hisse oranıdır, olmayabilir. Kaynak eski ve yeni
  ortakları tarihsiz olarak aynı listede verebilir; bu yüzden bir şirketin hisse toplamı %100'ü
  aşabilir (doğrulama 2026-12-08: ~950 şirket). Bu kaynağın verisidir, düzeltilmez.
- Vergi numarası kaynakta ayrı bir sütun değil; Gürcistan Vergi Kanunu md. 66'ya göre türetilir
  (bkz. tax_id_for): sicile kayıtlı birimlerde sicilin verdiği 9 haneli kimlik kodu, Gürcü vatandaşı
  bireysel girişimcilerde kimlik kartındaki 11 haneli kişisel numara (Personal_no).
"""

from __future__ import annotations

import csv
import io
import re
import time
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from pathlib import Path

from corpreg.countries import register
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext, Item, SnapshotComplete
from corpreg.records import CompanyRecord, OfficerRecord
from corpreg.translit import to_latin

API_URL = "https://br-api.geostat.ge/api"
EXPORT_URL = f"{API_URL}/documents/export"
DOCUMENTS_URL = f"{API_URL}/documents"
PUBLIC_URL = "https://br.geostat.ge/?identificationNumber={code}"
SOURCE_NAME = "Geostat Business Register"
SNAPSHOT_TASK = "snapshot"
LANG = "ge"

EXPORT_FILE = "br_export.csv"
CHECKPOINT_EVERY = 20_000  # satır
MAX_RESUME_AGE = 2 * 24 * 3600  # saniye
# İndirilen satır sayısı, API'nin bildirdiği toplamdan en fazla bu kadar az olabilir. Sayım ile indirme
# arasındaki birkaç dakikada kayda eklenen/çıkan birimler için küçük bir pay; yarım kalmış bir indirmede
# fark binlerce/yüzbinlerce satır olur.
MAX_MISSING_ROWS = 100

REQUIRED_COLUMNS = {"Legal_Code", "Full_Name", "Legal_Form_ID", "ISActive"}
STATUS_MAP = {"აქტიური": "active", "არააქტიური": "inactive"}
PLACEHOLDERS = {"უცნობი", "გაურკვეველი"}  # "bilinmiyor", "belirsiz"
UNKNOWN_ACTIVITY = {"Z"}  # kaynakta "საქმიანობა უცნობია" (faaliyet bilinmiyor)
# Kaynağın "tarih bilinmiyor" yerine koyduğu değerler. Doğrulama (2026-12-07): bu tarihlerdeki kayıtların
# hepsi pasif; aralarında 1917'de var olmayan hukuki biçimler (limited şirket, bireysel girişimci) var.
PLACEHOLDER_DATES = {"1900-01-01", "1917-01-01"}
IE_FORM = "ინდივიდუალური მეწარმე"  # bireysel girişimci
ROLE_HEAD = "ხელმძღვანელი"
ROLE_PARTNER = "პარტნიორი"
_SHARE_RE = re.compile(r"^(.*\S)\s*-\s*(\d+(?:\.\d+)?)$")
# Kişiler " / " (boşluklu) ile ayrılır. Boşluksuz "/" adın parçasıdır: ör. "ი/მ" (bireysel
# girişimci kısaltması), "ACDI/VOCA" (doğrulama 2026-12-08: 645 kayıtta adın içinde "/" var).
_PEOPLE_SEP_RE = re.compile(r"\s+/\s+")
MAX_SHARE = 100.0


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return None if not value or value in PLACEHOLDERS else value


def tax_id_for(row: dict) -> str | None:
    """Vergi numarası (Gürcistan Vergi Kanunu md. 66).

    - Gürcü vatandaşı bireysel girişimci: kimlik kartındaki 11 haneli kişisel numara.
    - Diğer birimler (ve kişisel numarası olmayan, ör. yabancı bireysel girişimci): sicilin verdiği
      9 haneli kimlik kodu.
    Biçime uymayan değerler vergi numarası sayılmaz (None); orijinali raw içinde kalır.
    """
    if _clean(row.get("Legal_Form_ID")) == IE_FORM:
        personal = (row.get("Personal_no") or "").strip()
        if re.fullmatch(r"\d{11}", personal):
            return personal
    code = (row.get("Legal_Code") or "").strip()
    return code if re.fullmatch(r"\d{9}", code) else None


def parse_people(text: str | None, role: str, with_share: bool) -> list[OfficerRecord]:
    """'Ad Soyad-50.0 /  Ad Soyad' gibi bir alanı kişilere ayırır (aynı kişi aynı payla iki kez yazılmışsa bir kez).

    Tire sonrası sayı yalnız 0-100 arasındaysa hisse sayılır; daha büyükse (ör. "შპს ხიდი-2006",
    "მულტიკ-7777") adın parçasıdır ve ad olduğu gibi kalır.
    """
    people: list[OfficerRecord] = []
    seen: set[tuple] = set()
    for part in _PEOPLE_SEP_RE.split(text or ""):
        part = part.strip()
        if not part:
            continue
        name, share = part, None
        if with_share and (m := _SHARE_RE.match(part)) and float(m.group(2)) <= MAX_SHARE:
            name, share = m.group(1), float(m.group(2))
        key = (name, share)
        if key in seen:
            continue
        seen.add(key)
        people.append(
            OfficerRecord(name=name, name_latin=to_latin(name, "ka"), role=role, share_percent=share, raw={"text": part})
        )
    return people


@register
class GeorgiaFetcher(CountryFetcher):
    code = "GE"
    source_name = SOURCE_NAME

    # --- çalışma modları ---
    def iter_full(self, ctx: FetchContext) -> Iterator[Item]:
        path = ctx.settings.data_dir / "ge" / EXPORT_FILE
        cp = ctx.get_checkpoint(SNAPSHOT_TASK) or {}
        resumable = (
            cp.get("rows_done") is not None
            and path.exists()
            and time.time() - path.stat().st_mtime < MAX_RESUME_AGE
        )
        if resumable:
            rows_done = int(cp["rows_done"])
            started_at = datetime.fromisoformat(cp["started_at"])
            expected = cp.get("expected_total")
            ctx.stats["resumed_from_row"] = rows_done
            ctx.log.info("GE: önceki taramanın dosyasından %d. satırdan devam ediliyor", rows_done)
        else:
            rows_done, started_at = 0, ctx.run_started_at
            expected = self._expected_total(ctx)
            size = ctx.http.download(EXPORT_URL, path, params={"lang": LANG})
            ctx.log.info("GE: dışa aktarım indirildi (%.0f MB, kaynağın bildirdiği toplam %s)", size / 1e6, expected)

        total = self._check_file(path, expected)
        state = {"started_at": started_at.isoformat(), "expected_total": expected}
        if not resumable:
            yield CheckpointMark(SNAPSHOT_TASK, {**state, "rows_done": 0})

        seen: set[str] = set()
        with path.open(encoding="utf-8-sig", newline="") as f:
            for i, row in enumerate(csv.DictReader(f)):
                if i < rows_done:
                    continue
                code = (row.get("Legal_Code") or "").strip()
                if code in seen:
                    ctx.stats["duplicate_registration_number"] += 1
                seen.add(code)
                rec = ctx.safe_record(lambda: self._to_record(ctx, row), source_id=code or f"satır {i + 2}")
                if rec is not None:
                    yield rec
                if (i + 1) % CHECKPOINT_EVERY == 0:
                    yield CheckpointMark(SNAPSHOT_TASK, {**state, "rows_done": i + 1})

        ctx.stats["source_rows"] = total
        yield CheckpointMark(SNAPSHOT_TASK, None)  # tarama bitti
        yield SnapshotComplete(started_at)
        path.unlink(missing_ok=True)

    def iter_by_ids(self, ctx: FetchContext, ids: Iterable[str]) -> Iterator[Item]:
        for wanted in dict.fromkeys(i.strip() for i in ids if i.strip()):
            # Tam taramadaki gibi utf-8-sig: yanıt BOM ile başlarsa ilk sütunun adı bozulmasın
            # (yoksa "Legal_Code" bulunamaz ve her kod "bulunamadı" sayılır).
            resp = ctx.http.get(EXPORT_URL, params={"lang": LANG, "identificationNumber": wanted})
            text = resp.content.decode("utf-8-sig")
            rows = [r for r in csv.DictReader(io.StringIO(text)) if (r.get("Legal_Code") or "").strip() == wanted]
            if not rows:
                ctx.stats["ids_not_found"] += 1
            for row in rows:
                rec = ctx.safe_record(lambda: self._to_record(ctx, row), source_id=wanted)
                if rec is not None:
                    yield rec

    # --- iç işleyiş ---
    @staticmethod
    def _expected_total(ctx: FetchContext) -> int | None:
        data = ctx.http.get_json(DOCUMENTS_URL, params={"lang": LANG, "page": 1, "limit": 1})
        try:
            return int(data["pagination"]["total"])
        except (KeyError, TypeError, ValueError):
            ctx.log.warning("GE: kaynağın toplam kayıt sayısı okunamadı; eksiksizlik kontrolü yapılmayacak")
            return None

    @staticmethod
    def _check_file(path: Path, expected: int | None) -> int:
        """Sütunları ve satır sayısını kontrol eder; dosya eksik ya da biçim değişmişse çalıştırmayı durdurur."""
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
            if missing:
                raise RuntimeError(f"Geostat CSV biçimi değişmiş: eksik sütunlar {sorted(missing)}")
            total = sum(1 for _ in reader)
        if expected and total < expected - MAX_MISSING_ROWS:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"Geostat dışa aktarımı eksik: {total} satır geldi, kaynak {expected} bildiriyor")
        return total

    def _to_record(self, ctx: FetchContext, row: dict) -> CompanyRecord:
        code = row["Legal_Code"].strip()
        name = row["Full_Name"]
        status_text = _clean(row.get("ISActive"))
        status = STATUS_MAP.get(status_text or "")
        if status is None:
            ctx.stats["unknown_status"] += 1
            status = "unknown"

        activity = _clean(row.get("Activity_2_Code"))
        if activity in UNKNOWN_ACTIVITY:
            activity = None

        region = _clean(row.get("Region_name"))
        # Tbilisi bölge statüsündedir: belediye sütununda ilçe adı ("ნაძალადევის რაიონი") yazar.
        city = region if region and region.startswith("ქ. ") else _clean(row.get("City_name"))

        founded = _clean(row.get("Init_Reg_date"))
        if founded and founded[:10] in PLACEHOLDER_DATES:
            ctx.stats["placeholder_incorporation_date"] += 1
            founded = None
        return CompanyRecord(
            country="GE",
            registration_number=code,
            tax_id=tax_id_for(row),
            legal_name=name,
            legal_name_latin=to_latin(name, "ka"),
            legal_form=_clean(row.get("Legal_Form_ID")),
            status=status,
            status_detail=status_text,
            incorporation_date=date.fromisoformat(founded[:10]) if founded else None,
            activity_code=activity,
            activity_scheme="NACE2" if activity else None,
            activity_description=_clean(row.get("Activity_2_Name")) if activity else None,
            address_full=_clean(row.get("Address")),
            city=city,
            source_name=SOURCE_NAME,
            source_url=PUBLIC_URL.format(code=code),
            raw=dict(row),
            officers=parse_people(row.get("Head"), ROLE_HEAD, with_share=False)
            + parse_people(row.get("Partner"), ROLE_PARTNER, with_share=True),
        )
