"""İçerik özeti (content_hash): bir kaydın değişip değişmediğini anlamak için.

Kaydın tüm içeriği (şartname alanları + ham veri + kişiler + ilanlar) sabit bir sırayla JSON'a
çevrilir ve SHA-256 özeti alınır. Özet aynıysa kayıt değişmemiştir.

İki önemli kural:
1. Liste sırası değişikliği "değişiklik" sayılmaz: kaynak yöneticileri bir gün A,B diğer gün
   B,A sırasıyla verebilir. Bu yüzden kişi ve ilan listeleri özetlenmeden önce sıralanır.
2. Her istekte değişen alanlar (ör. sorgu zamanı) özete girmemelidir; aksi halde her kayıt her
   çalıştırmada "değişmiş" görünür. Ülke modülleri bu alanları `strip_keys` ile temizler.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from corpreg.records import CompanyRecord


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def content_hash(record: CompanyRecord) -> str:
    payload = record.model_dump(mode="json")
    payload["officers"] = sorted(payload["officers"], key=canonical_json)
    payload["announcements"] = sorted(payload["announcements"], key=canonical_json)
    payload["financials"] = sorted(payload["financials"], key=canonical_json)
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def strip_keys(data: Any, keys: set[str]) -> Any:
    """İç içe dict/list yapısından verilen anahtarları (her seviyede) çıkarır."""
    if isinstance(data, dict):
        return {k: strip_keys(v, keys) for k, v in data.items() if k not in keys}
    if isinstance(data, list):
        return [strip_keys(v, keys) for v in data]
    return data
