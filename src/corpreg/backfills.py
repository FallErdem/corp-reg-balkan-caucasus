"""Kod değişikliğiyle eklenen türetilmiş alanları mevcut kayıtlara tek seferde işler.

Neden gerekli: bir ülke modülü yeni bir alanı (ör. vergi numarası) türetmeye başladığında bu alan
content_hash'e de girer. Hiçbir şey yapılmazsa bir sonraki çalıştırmada TÜM kayıtlar "değişmiş"
görünür ve her biri için company_history'ye gereksiz bir satır yazılır (kaynakta değişen bir şey
yokken). Bu modül alanı veritabanında doğrudan doldurur ve content_hash'i yeniden hesaplar.

Güvenlik kuralı: kayıt, ham verisinden (raw) yeniden üretilir ve yeni alan çıkarıldığında eski
content_hash'i birebir vermesi gerekir. Vermezse (kaynakta gerçekten değişen bir şey var ya da kod
başka bir yerde de değişmiş) kayda dokunulmaz; o kayıt bir sonraki çalıştırmada normal yoldan
(geçmişe yazılarak) güncellenir.
"""

from __future__ import annotations

import logging
from collections import Counter

from sqlalchemy import text
from sqlalchemy.engine import Connection

from corpreg.config import Settings, SourceConfig
from corpreg.countries.base import FetchContext
from corpreg.hashing import content_hash

log = logging.getLogger(__name__)

BATCH = 5000


def backfill_ge_tax_id(conn: Connection) -> Counter:
    """Gürcistan kayıtlarının vergi numarasını doldurur (bkz. countries/ge.py: tax_id_for)."""
    from corpreg.countries.ge import GeorgiaFetcher  # migration dışında da çağrılabilsin

    fetcher = GeorgiaFetcher()
    ctx = FetchContext(country="GE", http=None, settings=Settings(_env_file=None), config=SourceConfig())
    stats: Counter = Counter()
    last_id = ""
    while True:
        rows = conn.execute(
            text(
                "SELECT record_id, raw, content_hash FROM companies "
                "WHERE country = 'GE' AND tax_id IS NULL AND record_id > :last "
                "ORDER BY record_id LIMIT :n"
            ),
            {"last": last_id, "n": BATCH},
        ).all()
        if not rows:
            break
        last_id = rows[-1].record_id
        updates = []
        for record_id, raw, stored_hash in rows:
            try:
                rec = fetcher._to_record(ctx, raw)
            except Exception:  # noqa: BLE001 - üretilemeyen kayda dokunulmaz
                stats["skipped_unbuildable"] += 1
                continue
            if rec.tax_id is None:
                stats["no_tax_id"] += 1
                continue
            if content_hash(rec.model_copy(update={"tax_id": None})) != stored_hash:
                stats["skipped_hash_mismatch"] += 1
                continue
            updates.append({"id": record_id, "tax_id": rec.tax_id, "hash": content_hash(rec)})
        if updates:
            conn.execute(
                text("UPDATE companies SET tax_id = :tax_id, content_hash = :hash WHERE record_id = :id"),
                updates,
            )
            stats["updated"] += len(updates)
        log.info("GE vergi numarası: %s", dict(stats))
    return stats
