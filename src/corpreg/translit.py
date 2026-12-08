"""Latin harflere transliterasyon.

Sırpça: `cyrtranslit` kütüphanesi (MIT). Eşlemesi Sırpçanın resmi Latin alfabesiyle (Gaj alfabesi)
birebir aynıdır: ш→š, ћ→ć, ђ→đ, љ→lj, њ→nj, џ→dž ...

Kütüphane harf harf çevirdiği için büyük harfli kelimelerde çift harfleri "Lj", "Nj", "Dž"
biçiminde üretir (ör. "ЏЕЈ" → "DžEJ"). Şirket adları çoğunlukla büyük harf olduğundan burada
kelime bazında düzeltiyoruz: kaynak kelimenin tüm harfleri büyükse, çıktı da tamamen büyük yapılır
("DŽEJ"). Latin harfli kısımlara dokunulmaz; Latin kelimelerin içine karışmış Kiril harfler
(ör. "LISА" içindeki Kiril "А") de Latin'e çevrilmiş olur.

Gürcüce: ulusal transliterasyon sistemi (2002), kesme işaretsiz.

Ermenice: BGN/PCGN (1981), kesme işaretsiz (Gürcüceyle aynı yaklaşım). Gerçek 52 adla yapılan
karşılaştırmada (2026-12-08) şehir, soyadı ve şirketlerin bilinen Latin yazılışlarının 49'unu verdi;
ISO 9985 yalnız 23'ünü. Ermenistan'ın 2011 ulusal taslak sistemi de kesmeler atılınca ը dışında aynıdır.
Kurallar: ե kelime başında ve ünlüden sonra "ye"; ո kelime başında "vo" (ով hariç); ու "u";
և (ve "եւ") kelime başında/tek başına ve ünlüden sonra "yev", diğer yerlerde "ev".
"""

from __future__ import annotations

import re

import cyrtranslit

SUPPORTED = {"sr", "ka", "hy"}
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


_HY = {
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e", "զ": "z", "է": "e", "ը": "y", "թ": "t",
    "ժ": "zh", "ի": "i", "լ": "l", "խ": "kh", "ծ": "ts", "կ": "k", "հ": "h", "ձ": "dz", "ղ": "gh",
    "ճ": "ch", "մ": "m", "յ": "y", "ն": "n", "շ": "sh", "ո": "o", "չ": "ch", "պ": "p", "ջ": "j",
    # ւ normalde yalnız ու / և içinde geçer (BGN tablosunda tek başına karşılığı yok); eski yazımda tek
    # başına görülürse "v" okunur.
    "ռ": "rr", "ս": "s", "վ": "v", "տ": "t", "ր": "r", "ց": "ts", "ւ": "v", "փ": "p", "ք": "k",
    "օ": "o", "ֆ": "f",
}
_HY_VOWELS = set("աեէըիոօ")


def _hy_word(word: str) -> str:
    low = word.lower().replace("եւ", "և")
    out: list[str] = []
    armenian = False
    prev_vowel = False
    i = 0
    while i < len(low):
        ch = low[i]
        start = not out
        if ch == "ո" and low[i + 1 : i + 2] == "ւ":
            out.append("u")
            armenian, prev_vowel, i = True, True, i + 2
            continue
        if ch == "ե":
            out.append("ye" if start or prev_vowel else "e")
        elif ch == "ո":
            out.append("vo" if start and low != "ով" else "o")
        elif ch == "և":
            out.append("yev" if start or prev_vowel else "ev")
        elif ch in _HY:
            out.append(_HY[ch])
        else:
            out.append(word[i])  # Ermenice olmayan karakter olduğu gibi
            prev_vowel = False
            i += 1
            continue
        armenian = True
        prev_vowel = ch in _HY_VOWELS
        i += 1
    result = "".join(out)
    if not armenian:
        return result
    letters = [c for c in word if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return result.upper()
    return result[:1].upper() + result[1:] if word[:1].isupper() else result


def to_latin(text: str | None, lang: str) -> str | None:
    if text is None:
        return None
    if lang not in SUPPORTED:
        raise ValueError(f"desteklenmeyen dil: {lang!r} (desteklenenler: {sorted(SUPPORTED)})")

    if lang == "ka":
        return _WORD.sub(lambda m: _ka_word(m.group(0)), text)
    if lang == "hy":
        return _WORD.sub(lambda m: _hy_word(m.group(0)), text)

    def convert(match: re.Match) -> str:
        word = match.group(0)
        out = cyrtranslit.to_latin(word, lang)
        letters = [c for c in word if c.isalpha()]
        if len(letters) >= 2 and all(c.isupper() for c in letters):
            return out.upper()
        return out

    return _WORD.sub(convert, text)
