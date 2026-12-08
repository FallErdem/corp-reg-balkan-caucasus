"""Sırbistan (RS): APR (Agencija za privredne registre) açık verisi.

Kaynaklar (lisans: Srpska licenca za otvorene podatke - SODL, kaynak gösterilerek serbest kullanım):
- Şirketler:      https://openapi.apr.gov.rs/api/opendata/companies
  Tüm aktif / tasfiyede / zorunlu tasfiyede / iflasta şirketlerin tek JSON dosyası, ayda bir güncellenir.
  Biçim: {"DatumPreseka": "YYYY-MM-DD", "Podaci": {"<matični broj>": {...}, ...}}
- Finansallar:    https://openapi.apr.gov.rs/api/opendata/companies/financial-statements
  Şirket başına son yılın temel göstergeleri (tutarlar BİN DİNAR).
- Faaliyet adları: Sırbistan İstatistik Kurumu, KD2010-KD2025 eşleme tablosu (bkz. reference/rs_activities.py)

Açık veride OLMAYANLAR (bilerek boş bırakılır): vergi numarası (PIB), sokak adresi (yalnız belediye var),
yöneticiler, ilanlar, silinmiş şirketler. APR'nin arama portalı bu bilgileri gösteriyor ama portal
script/araçla veri indirmeyi açıkça yasaklıyor; bu yüzden kullanılmıyor.

Çalışma biçimi:
- full:        iki dosya indirilir, tüm şirketler işlenir, kaynakta artık olmayanlar işaretlenir.
- incremental: önce şirket dosyasının yalnız ilk birkaç KB'ı okunur; içindeki tarih (DatumPreseka)
               son başarılı çalıştırmadakiyle aynıysa dosya değişmemiştir, tamamı indirilmez.
               Farklıysa "full" ile aynı işlem yapılır (değişmeyen kayıtlar content_hash ile ayıklanır).
- refresh:     APR'de şirket bazında açık uç nokta olmadığı için dosya indirilir ve yalnız istenen
               kayıt numaraları işlenir.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from datetime import date

from corpreg.countries import register
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext, Item, SnapshotComplete
from corpreg.records import CompanyRecord, FinancialRecord
from corpreg.reference.rs_activities import TABELA_VEZA_URL, RsActivityReference, load_reference
from corpreg.translit import to_latin

COMPANIES_URL = "https://openapi.apr.gov.rs/api/opendata/companies"
FINANCIALS_URL = "https://openapi.apr.gov.rs/api/opendata/companies/financial-statements"
SOURCE_NAME = "APR Open Data - Registar privrednih društava"
SNAPSHOT_TASK = "snapshot"

STATUS_MAP = {
    "Активан": "active",
    "У ликвидацији": "liquidation",
    "У принудној ликвидацији": "liquidation",
    "У стечају": "bankruptcy",
}

_DATE_RE = re.compile(rb'"DatumPreseka"\s*:\s*"(\d{4}-\d{2}-\d{2})"')


def _podaci(data: object, what: str) -> tuple[str | None, dict]:
    if not isinstance(data, dict) or not isinstance(data.get("Podaci"), dict):
        raise RuntimeError(f"APR {what} yanıtı beklenen biçimde değil ('Podaci' sözlüğü yok)")
    return data.get("DatumPreseka"), data["Podaci"]


def normalize_mb(value: str) -> str:
    """Matični broj 8 hanelidir; kullanıcı baştaki sıfırları yazmamış olabilir."""
    return value.strip().zfill(8)


@register
class SerbiaFetcher(CountryFetcher):
    code = "RS"
    source_name = SOURCE_NAME

    # --- çalışma modları ---
    def iter_full(self, ctx: FetchContext) -> Iterator[Item]:
        yield from self._iter_snapshot(ctx)

    def iter_incremental(self, ctx: FetchContext) -> Iterator[Item]:
        last = ctx.get_checkpoint(SNAPSHOT_TASK) or {}
        if last.get("companies_date") and last.get("financials_date"):
            current = (self._peek_date(ctx, COMPANIES_URL), self._peek_date(ctx, FINANCIALS_URL))
            if current == (last["companies_date"], last["financials_date"]):
                ctx.stats["source_unchanged"] = 1
                ctx.log.info("RS: APR dosyaları değişmemiş (DatumPreseka=%s), indirme atlandı", current[0])
                return
        yield from self._iter_snapshot(ctx)

    @staticmethod
    def _peek_date(ctx: FetchContext, url: str) -> str | None:
        """Dosyanın yalnız başını okuyup DatumPreseka tarihini döndürür (bulunamazsa None)."""
        match = _DATE_RE.search(ctx.http.get_prefix(url, 4096))
        return match.group(1).decode() if match else None

    def iter_by_ids(self, ctx: FetchContext, ids: Iterable[str]) -> Iterator[Item]:
        wanted = {normalize_mb(i) for i in ids if i.strip()}
        yield from self._iter_snapshot(ctx, only=wanted)

    # --- iç işleyiş ---
    def _iter_snapshot(self, ctx: FetchContext, only: set[str] | None = None) -> Iterator[Item]:
        companies_date, companies = _podaci(ctx.http.get_json(COMPANIES_URL), "şirket")
        # Finans dosyası olmadan devam edilmez: aksi halde o ay tüm kayıtlar "finansalı kaybolmuş"
        # görünür ve gereksiz geçmiş kayıtları oluşur. Hata çalıştırmayı "failed" yapar, sonra tekrar denenir.
        financials_date, financials = _podaci(ctx.http.get_json(FINANCIALS_URL), "finansal")

        # Faaliyet sınıflandırması olmadan devam edilmez: aksi halde faaliyet adı/sınıflandırması
        # boş yazılır, tablo sonradan gelince tüm kayıtlar "değişmiş" görünür ve gereksiz geçmiş
        # kayıtları oluşur. (İndirme başarısız olsa da eldeki kopya varsa o kullanılır; bu hata
        # yalnız elde hiç kopya yokken olur.)
        ref = load_reference(ctx.settings.data_dir, ctx.http)
        if ref is None:
            raise RuntimeError(
                "RS faaliyet sınıflandırma tablosu indirilemedi ve elde kopyası yok "
                f"({TABELA_VEZA_URL}). Bağlantıyı kontrol edip tekrar çalıştırın."
            )
        default_scheme = ref.default_scheme(
            str(row.get("SifraDelatnosti")) for row in companies.values() if isinstance(row, dict)
        )
        ctx.log.info("RS: dosyanın faaliyet sınıflandırması %s olarak belirlendi", default_scheme)

        targets = companies if only is None else {mb: companies[mb] for mb in only if mb in companies}
        if only is not None:
            ctx.stats["ids_not_found"] = len(only - set(companies))

        for mb, row in targets.items():
            rec = ctx.safe_record(
                lambda: self._to_record(ctx, mb, row, financials.get(mb), ref, default_scheme),
                source_id=mb,
            )
            if rec is not None:
                yield rec

        if only is None:
            ctx.stats["financials_without_company"] = len(set(financials) - set(companies))
            # final=True: dosya tarihi yalnız çalıştırma başarıyla biterse kaydedilir; aksi halde
            # bir sonraki incremental çalıştırma aynı dosyayı "işlendi" sanıp atlamaz.
            yield CheckpointMark(
                SNAPSHOT_TASK,
                {"companies_date": companies_date, "financials_date": financials_date},
                final=True,
            )
            yield SnapshotComplete(ctx.run_started_at)

    def _to_record(
        self,
        ctx: FetchContext,
        mb: str,
        row: dict,
        fin: dict | None,
        ref: RsActivityReference | None,
        default_scheme: str | None,
    ) -> CompanyRecord:
        name = row["PoslovnoIme"]
        status_text = row.get("NazivStatus")
        status = STATUS_MAP.get(status_text)
        if status is None:
            ctx.stats["unknown_status"] += 1
            status = "unknown"

        code = row.get("SifraDelatnosti")
        code = str(code) if code is not None else None
        scheme, description = ref.resolve(code, default_scheme) if ref else (None, None)
        if ref and code and scheme is None:
            ctx.stats["unknown_activity_code"] += 1

        founded = row.get("DatumOsnivanja")
        return CompanyRecord(
            country="RS",
            registration_number=mb,
            tax_id=None,  # PIB açık veride yok
            legal_name=name,
            legal_name_latin=to_latin(name, "sr"),
            legal_form=row.get("NazivPravneForme"),
            status=status,
            status_detail=status_text,
            incorporation_date=date.fromisoformat(founded) if founded else None,
            activity_code=code,
            activity_scheme=scheme,
            activity_description=description,
            address_full=None,  # açık veride yalnız belediye var
            city=row.get("NazivOpstine"),
            source_name=SOURCE_NAME,
            source_url=COMPANIES_URL,
            raw=dict(row),
            financials=[self._to_financial(fin)] if fin else [],
        )

    @staticmethod
    def _to_financial(fin: dict) -> FinancialRecord:
        # Alanlar APR açıklamasındaki resmi rapor satırlarıdır (AOP); tutarlar bin dinardır.
        return FinancialRecord(
            year=int(fin["GodinaFi"]),
            currency="RSD",
            unit_multiplier=1000,
            total_assets=fin.get("PoslovnaImovina"),  # Poslovna imovina - Ukupna aktiva (AOP 0059)
            equity=fin.get("Kapital"),  # Kapital (AOP 0401)
            loss=fin.get("Gubitak"),  # Gubitak (AOP 0412)
            revenue=fin.get("UkupniPrihodi"),  # Ukupni prihodi (AOP 1043)
            net_profit=fin.get("NetoDobitak"),  # Neto dobitak (AOP 1055)
            net_loss=fin.get("NetoGubitak"),  # Neto gubitak (AOP 1056)
            employees=fin.get("ProsecanBrojZaposlenih"),  # Prosečan broj zaposlenih (AOP 9005)
            raw=dict(fin),
        )
