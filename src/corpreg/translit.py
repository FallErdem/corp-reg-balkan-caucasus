"""Latin harflere transliterasyon.

Sırpça: `cyrtranslit` kütüphanesi (MIT). Eşlemesi Sırpçanın resmi Latin alfabesiyle (Gaj alfabesi)
birebir aynıdır: ш→š, ћ→ć, ђ→đ, љ→lj, њ→nj, џ→dž ...

Kütüphane harf harf çevirdiği için büyük harfli kelimelerde çift harfleri "Lj", "Nj", "Dž"
biçiminde üretir (ör. "ЏЕЈ" → "DžEJ"). Şirket adları çoğunlukla büyük harf olduğundan burada
kelime bazında düzeltiyoruz: kaynak kelimenin tüm harfleri büyükse, çıktı da tamamen büyük yapılır
("DŽEJ"). Latin harfli kısımlara dokunulmaz; Latin kelimelerin içine karışmış Kiril harfler
(ör. "LISА" içindeki Kiril "А") de Latin'e çevrilmiş olur.
"""

from __future__ import annotations

import re

import cyrtranslit

SUPPORTED = {"sr"}
_WORD = re.compile(r"\w+")


def to_latin(text: str | None, lang: str) -> str | None:
    if text is None:
        return None
    if lang not in SUPPORTED:
        raise ValueError(f"desteklenmeyen dil: {lang!r} (desteklenenler: {sorted(SUPPORTED)})")

    def convert(match: re.Match) -> str:
        word = match.group(0)
        out = cyrtranslit.to_latin(word, lang)
        letters = [c for c in word if c.isalpha()]
        if len(letters) >= 2 and all(c.isupper() for c in letters):
            return out.upper()
        return out

    return _WORD.sub(convert, text)
