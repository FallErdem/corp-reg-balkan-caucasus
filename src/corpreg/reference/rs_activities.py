"""Sırbistan faaliyet sınıflandırması: KD 2010 ve KD 2025 kod -> ad listeleri.

Kaynak: Sırbistan İstatistik Kurumu'nun (Републички завод за статистику) resmi
"Tabela veza klasifikacija KD2010 i KD2025" dosyası. Bu dosyanın iki sayfası var:
  "KD2010 - KD2025": КД2010 | Назив КД2010 | КД2025 | Назив КД2025
  "KD2025 - KD2010": КД2025 | Назив КД2025 | КД2010 | Назив КД2010
İki sınıflandırmanın tüm kodları ve resmi (Kiril) adları bu dosyada bulunur.

Neden iki liste? KD 2025, 1 Ocak 2027'de KD 2010'un yerini alıyor ve APR kayıtlı kodları
kendiliğinden yenisine çeviriyor. 30.11.2026 tarihli APR açık veri dosyası şimdiden büyük
ölçüde KD 2025 kodlarını içeriyor, ama henüz çevrilmemiş birkaç KD 2010 kodu da var. Aynı kod
numarası iki listede farklı anlama gelebiliyor (ör. 49.31). Bu yüzden hangi listenin kullanıldığı
tarihten değil VERİDEN anlaşılır (bkz. `default_scheme` ve `resolve`).

Dosya çalışma anında indirilir ve `data/reference/` altında saklanır (30 günde bir yenilenir).
İndirilemezse eldeki kopya kullanılır; hiç yoksa açıklamalar boş kalır, çalıştırma durmaz.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl

from corpreg.http import HttpClient

log = logging.getLogger(__name__)

TABELA_VEZA_URL = "https://www.stat.gov.rs/media/421935/tabela-veza-kd2010-i-kd2025.xlsx"
CACHE_NAME = "rs_tabela_veza_kd2010_kd2025.xlsx"
MAX_AGE_SECONDS = 30 * 24 * 3600

KD2010 = "KD2010"
KD2025 = "KD2025"
_HEADER_2010_FIRST = ("КД2010", "Назив КД2010", "КД2025", "Назив КД2025")
_HEADER_2025_FIRST = ("КД2025", "Назив КД2025", "КД2010", "Назив КД2010")


def normalize_code(code: object) -> str | None:
    """'01.11' -> '0111' (APR kodları noktasız ve 4 hanelidir)."""
    if not isinstance(code, str):
        return None
    digits = re.sub(r"\D", "", code)
    if not digits:
        return None
    return digits.zfill(4)


def _clean_name(name: object) -> str | None:
    if name is None:
        return None
    text = re.sub(r"\s+", " ", str(name)).strip()
    return text or None


@dataclass
class RsActivityReference:
    kd2010: dict[str, str] = field(default_factory=dict)
    kd2025: dict[str, str] = field(default_factory=dict)

    @property
    def only_kd2010(self) -> set[str]:
        return set(self.kd2010) - set(self.kd2025)

    @property
    def only_kd2025(self) -> set[str]:
        return set(self.kd2025) - set(self.kd2010)

    def default_scheme(self, codes: Iterable[str]) -> str:
        """Dosyanın genel olarak hangi listeyi kullandığı: yalnız KD 2025'te olan en az bir kod
        varsa dosya KD 2025'e geçirilmiş demektir; yoksa KD 2010."""
        only25 = self.only_kd2025
        return KD2025 if any(c in only25 for c in codes) else KD2010

    def resolve(self, code: str | None, default_scheme: str) -> tuple[str | None, str | None]:
        """Bir kod için (sınıflandırma, ad) döndürür.

        - Kod yalnız bir listede varsa o liste kesindir.
        - Kod iki listede de varsa dosyanın genel listesi (default_scheme) kullanılır.
        - Kod hiçbir listede yoksa (None, None).
        """
        if not code:
            return None, None
        in10, in25 = code in self.kd2010, code in self.kd2025
        if in10 and in25:
            scheme = default_scheme
        elif in10:
            scheme = KD2010
        elif in25:
            scheme = KD2025
        else:
            return None, None
        return scheme, (self.kd2010 if scheme == KD2010 else self.kd2025)[code]


def parse_tabela_veza(path: Path) -> RsActivityReference:
    ref = RsActivityReference()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = ws.iter_rows(values_only=True)
            header = next(rows, None)
            if not header:
                continue
            header = tuple(_clean_name(h) for h in header[:4])
            if header == _HEADER_2010_FIRST:
                cols = {KD2010: (0, 1), KD2025: (2, 3)}
            elif header == _HEADER_2025_FIRST:
                cols = {KD2025: (0, 1), KD2010: (2, 3)}
            else:
                continue
            for row in rows:
                for scheme, (ci, ni) in cols.items():
                    if len(row) <= ni:
                        continue
                    code, name = normalize_code(row[ci]), _clean_name(row[ni])
                    if code and name:
                        target = ref.kd2010 if scheme == KD2010 else ref.kd2025
                        target.setdefault(code, name)
    finally:
        wb.close()
    if not ref.kd2010 or not ref.kd2025:
        raise ValueError(f"{path}: beklenen KD2010/KD2025 sütunları bulunamadı")
    return ref


def load_reference(data_dir: Path, http: HttpClient, url: str = TABELA_VEZA_URL) -> RsActivityReference | None:
    path = data_dir / "reference" / CACHE_NAME
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < MAX_AGE_SECONDS
    if not fresh:
        tmp = path.with_name(path.stem + ".download.xlsx")  # openpyxl uzantıya bakar: .xlsx olmalı
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(http.get(url).content)
            parse_tabela_veza(tmp)  # bozuk/eksik dosya eldeki iyi kopyanın üzerine yazılmasın
            tmp.replace(path)
            log.info("RS faaliyet sınıflandırması indirildi: %s", path)
        except Exception as e:  # noqa: BLE001 - referans olmadan da çalışılabilir
            tmp.unlink(missing_ok=True)
            log.warning("RS faaliyet sınıflandırması indirilemedi (%s)%s", e,
                        "; eldeki kopya kullanılıyor" if path.exists() else "")
            if not path.exists():
                return None
    try:
        return parse_tabela_veza(path)
    except Exception as e:  # noqa: BLE001
        log.warning("RS faaliyet sınıflandırması okunamadı (%r)", e)
        return None
