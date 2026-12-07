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
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import ClassVar, NamedTuple

from corpreg.config import Settings, SourceConfig
from corpreg.http import HttpClient
from corpreg.records import CompanyRecord


class CheckpointMark(NamedTuple):
    task: str
    state: dict | None


Item = CompanyRecord | CheckpointMark


@dataclass
class FetchContext:
    country: str
    http: HttpClient
    settings: Settings
    config: SourceConfig
    checkpoints: dict[str, dict] = field(default_factory=dict)
    stats: Counter = field(default_factory=Counter)  # modülün kendi sayaçları (ör. "skipped")
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("corpreg"))

    def get_checkpoint(self, task: str) -> dict | None:
        return self.checkpoints.get(task)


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
