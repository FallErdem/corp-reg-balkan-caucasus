"""Her ülke modülünün uyacağı ortak arayüz.

Bir ülke modülü yalnızca şunu yapar: kaynağından veriyi okur ve `CompanyRecord` üretir.
Veritabanına yazma, değişiklik tespiti, checkpoint kaydı ve hata yönetimi `runner` tarafından
ülkeden bağımsız olarak yapılır. Böylece bir ülkenin kaynağı değişirse yalnız o modül etkilenir.

Checkpoint (kaldığı yerden devam):
Modül, ilerlemesini kaydetmek istediği noktada bir `CheckpointMark` üretir (yield). Runner,
o ana kadar gelen kayıtları veritabanına yazdıktan SONRA bu işareti aynı işlemde (transaction)
kaydeder. Böylece checkpoint hiçbir zaman henüz yazılmamış kayıtların önüne geçmez.
Bir sonraki çalıştırmada modül `ctx.get_checkpoint(task)` ile kaldığı yeri okur.
`state=None` olan işaret checkpoint'i siler (tarama bitti demektir).
`final=True` olan işaret ise hemen değil, çalıştırma tüm kontrollerden (atlanan kayıt oranı,
görünmeyen kayıt işaretlemesi) başarıyla geçtikten SONRA kaydedilir. "Bu dosya işlendi" gibi,
bir sonraki çalıştırmanın işi atlamasına yol açan işaretler için kullanılır: çalıştırma başarısız
olursa iş tamamlanmış sayılmaz ve bir sonraki çalıştırma yeniden dener.

Kaynakta artık görünmeyen kayıtlar:
Modül, kaynağın TAM listesini baştan sona dolaştığında bir `SnapshotComplete(started_at)` üretir.
`started_at`, o tam taramanın başladığı andır (tarama birden çok çalıştırmaya yayıldıysa ilk
çalıştırmanın zamanı; modül bunu checkpoint'inde saklar). Runner, o ülkenin bu tarihten beri
görülmemiş kayıtlarını `missing_since` ile işaretler. Tam liste vermeyen modül bunu üretmez.

Kayıt bazında hata toleransı:
Kaynaktaki tek bir bozuk kayıt tüm çalıştırmayı durdurmamalı. Modüller her kaydı
`ctx.safe_record(lambda: ..., source_id=...)` ile oluşturur; hata olursa kayıt atlanır, sayılır
ve ilk birkaç hata örneği run istatistiklerine yazılır. Atlanan kayıt oranı çok yükselirse
(kaynağın biçimi değişmiş olabilir) runner çalıştırmayı "failed" sayar.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import ClassVar, NamedTuple

from corpreg.config import Settings, SourceConfig
from corpreg.http import HttpClient
from corpreg.records import CompanyRecord

MAX_ERROR_SAMPLES = 20


class CheckpointMark(NamedTuple):
    task: str
    state: dict | None
    final: bool = False


class SnapshotComplete(NamedTuple):
    started_at: datetime


Item = CompanyRecord | CheckpointMark | SnapshotComplete


@dataclass
class FetchContext:
    country: str
    http: HttpClient
    settings: Settings
    config: SourceConfig
    checkpoints: dict[str, dict] = field(default_factory=dict)
    run_started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    stats: Counter = field(default_factory=Counter)  # modülün kendi sayaçları (ör. "skipped")
    error_samples: list[dict] = field(default_factory=list)
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("corpreg"))

    def get_checkpoint(self, task: str) -> dict | None:
        return self.checkpoints.get(task)

    def safe_record(
        self, build: Callable[[], CompanyRecord], source_id: str | None = None
    ) -> CompanyRecord | None:
        """Kaydı oluşturmayı dener; hata olursa atlar, sayar ve örnek saklar."""
        try:
            return build()
        except Exception as e:  # noqa: BLE001 - tek kayıt tüm çalıştırmayı durdurmasın
            self.stats["skipped"] += 1
            if len(self.error_samples) < MAX_ERROR_SAMPLES:
                self.error_samples.append({"source_id": source_id, "error": repr(e)[:500]})
            self.log.warning("%s: kayıt atlandı (%s): %r", self.country, source_id, e)
            return None


class CountryFetcher(ABC):
    code: ClassVar[str]
    source_name: ClassVar[str]

    def http_headers(self, settings: Settings) -> dict[str, str]:
        """Kaynağın istediği ek başlıklar (ör. API anahtarı)."""
        return {}

    @abstractmethod
    def iter_full(self, ctx: FetchContext) -> Iterator[Item]:
        """Kaynaktaki tüm kayıtları üretir."""

    def iter_incremental(self, ctx: FetchContext) -> Iterator[Item]:
        """Yalnız yeni/değişmiş olabilecek kayıtları üretir.

        Varsayılan: tam liste. Tam listeyi tek dosyada veren kaynaklarda (ör. aylık dosya)
        bu yeterlidir; değişmeyen kayıtlar zaten content_hash ile ayıklanıp yazılmaz.
        """
        return self.iter_full(ctx)

    def iter_by_ids(self, ctx: FetchContext, ids: Iterable[str]) -> Iterator[Item]:
        """Verilen kayıt numaralarını kaynaktan anında tazeler (--refresh-ids)."""
        raise NotImplementedError(f"{self.code} modülü kimlik listesiyle tazelemeyi desteklemiyor")
