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

SUPPORTED = {"sr", "ka"}
_WORD = re.compile(r"\w+")

_KA = {
    "ა": "a", "ბ": "b", "გ": "g", "დ": "d", "ე": "e", "ვ": "v", "ზ": "z", "თ": "t", "ი": "i",
    "კ": "k", "ლ": "l", "მ": "m", "ნ": "n", "ო": "o", "პ": "p", "ჟ": "zh", "რ": "r", "ს": "s",
    "ტ": "t", "უ": "u", "ფ": "p", "ქ": "k", "ღ": "gh", "ყ": "q", "შ": "sh", "ჩ": "ch", "ც": "ts",
    "ძ": "dz", "წ": "ts", "ჭ": "ch", "ხ": "kh", "ჯ": "j", "ჰ": "h",
}
_MTAVRULI_OFFSET = ord("Ა") - ord("ა")  # U+1C90 - U+10D0


def _ka_word(word: str) -> str:
    out = []
    georgian = False
    for ch in word:
        if "\u1c90" <= ch <= "\u1cbf":
            ch = chr(ord(ch) - _MTAVRULI_OFFSET)
        if ch in _KA:
            out.append(_KA[ch])
            georgian = True
        else:
            out.append(ch)
    result = "".join(out)
    return result[:1].upper() + result[1:] if georgian else result


def to_latin(text: str | None, lang: str) -> str | None:
    if text is None:
        return None
    if lang not in SUPPORTED:
        raise ValueError(f"desteklenmeyen dil: {lang!r} (desteklenenler: {sorted(SUPPORTED)})")

    if lang == "ka":
        return _WORD.sub(lambda m: _ka_word(m.group(0)), text)

    def convert(match: re.Match) -> str:
        word = match.group(0)
        out = cyrtranslit.to_latin(word, lang)
        letters = [c for c in word if c.isalpha()]
        if len(letters) >= 2 and all(c.isupper() for c in letters):
            return out.upper()
        return out

    return _WORD.sub(convert, text)
