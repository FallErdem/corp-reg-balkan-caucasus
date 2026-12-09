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

Bulgarca: 2009 Transliterasyon Yasası (Закон за транслитерацията; BM'nin de önerdiği "Streamlined System").
ж→zh, х→h, ц→ts, ч→ch, ш→sh, щ→sht, ъ→a, ь→y, ю→yu, я→ya; kelime sonundaki "ия" → "ia" (София → Sofia);
ülkenin adı gelenekle "Bulgaria" yazılır (yasanın 6. maddesi). Sırpçadaki gibi tamamı büyük harfli kelimelerde
çift harfler de büyük olur ("ЖЕЛЕЗОПЪТ" → "ZHELEZOPAT"). Harfleri çoğunlukla Latin olan kelimedeki Kiril harf
görünüşü aynı Latin harfe çevrilir ("СOMPANY" → "COMPANY"); çoğunlukla Kiril olan kelimedeki Latin harf olduğu gibi
kalır, Kiril harfler çevrilir ("EКСЕЛЕНСИ" → "EKSELENSI").

Gürcüce ve Ermenice adlara karışmış Kiril ve Yunan harfleri de çevrilir (doğrulama özeti 2026-12-08: Gürcistan'da 11
kayıt). Latin harfli bir kelimenin içindeki Kiril harf, görünüşü aynı Latin harfe çevrilir (kaynakta "СOMPANY"
yazılmış, Latin "C" yerine Kiril "С"; Rusça okunuşla "SOMPANY" olurdu). Tamamen Kiril kelimeler Rusça okunuşla
çevrilir ("ООО" -> "OOO"). Yunan harfleri ELOT 743'ün temel eşlemesiyle çevrilir.
"""

from __future__ import annotations

import re
import unicodedata

import cyrtranslit

SUPPORTED = {"sr", "ka", "hy", "bg"}
_WORD = re.compile(r"\w+")

_KA = {
    "ა": "a", "ბ": "b", "გ": "g", "დ": "d", "ე": "e", "ვ": "v", "ზ": "z", "თ": "t", "ი": "i",
    "კ": "k", "ლ": "l", "მ": "m", "ნ": "n", "ო": "o", "პ": "p", "ჟ": "zh", "რ": "r", "ს": "s",
    "ტ": "t", "უ": "u", "ფ": "p", "ქ": "k", "ღ": "gh", "ყ": "q", "შ": "sh", "ჩ": "ch", "ც": "ts",
    "ძ": "dz", "წ": "ts", "ჭ": "ch", "ხ": "kh", "ჯ": "j", "ჰ": "h",
}
_MTAVRULI_OFFSET = ord("Ა") - ord("ა")  # U+1C90 - U+10D0

# Gürcüce/Ermenice metne karışmış harfler için
_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_LATIN = re.compile(r"[A-Za-z]")
_GREEK = re.compile(r"[\u0370-\u03FF\u1F00-\u1FFF]")
# Latin harfle aynı görünen Kiril harfler (Latin kelimenin içinde kullanılır)
_CYRILLIC_LOOKALIKE = str.maketrans("АВЕКМНОРСТУХаеорсухІіЈјЅѕ", "ABEKMHOPCTYXaeopcyxIiJjSs")
_GREEK_BASE = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i", "θ": "th", "ι": "i", "κ": "k",
    "λ": "l", "μ": "m", "ν": "n", "ξ": "x", "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t",
    "υ": "y", "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o",
}


def _greek_char(ch: str) -> str:
    base = unicodedata.normalize("NFD", ch)[0].lower()  # vurgu işaretleri atılır (ά -> α)
    out = _GREEK_BASE.get(base, "")
    return out.upper() if ch.isupper() else out


def _stray_to_latin(text: str) -> str:
    """Gürcüce/Ermenice çeviriden sonra kalan Kiril ve Yunan harflerini Latin'e çevirir."""
    if not (_CYRILLIC.search(text) or _GREEK.search(text)):
        return text

    def word(m: re.Match) -> str:
        w = m.group(0)
        if _CYRILLIC.search(w):
            w = w.translate(_CYRILLIC_LOOKALIKE) if _LATIN.search(w) else cyrtranslit.to_latin(w, "ru")
        return _GREEK.sub(lambda g: _greek_char(g.group(0)), w)

    return _WORD.sub(word, text)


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


_BG = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ь": "y", "ю": "yu", "я": "ya",
    # Bulgarca alfabede olmayan ama kaynaklarda görülebilen Kiril harfler (Rusça/Ukraynaca/Sırpça adlar)
    "ё": "yo", "ы": "y", "э": "e", "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ј": "y", "ђ": "dj", "ћ": "c",
    "љ": "lj", "њ": "nj", "џ": "dzh", "ѝ": "i",
}


def _bg_word(word: str) -> str:
    cyr = len(_CYRILLIC.findall(word))
    if not cyr:
        return word
    lat = len(_LATIN.findall(word))
    if lat >= cyr:  # Latin kelimeye karışmış Kiril harf: görünüşü aynı Latin harf ("СOMPANY" -> "COMPANY")
        word = word.translate(_CYRILLIC_LOOKALIKE)
        if not _CYRILLIC.search(word):
            return word
    low = word.lower()
    if low == "българия":
        pieces, cases = ["bulgaria"], [word[0].isupper()]
    else:
        # Kiril harfler çevrilir, diğerleri (Latin harf, rakam) olduğu gibi kalır ("EКСЕЛЕНСИ" -> "EKSELENSI")
        pieces = [_BG.get(ch, ch) if _CYRILLIC.match(ch) else word[i] for i, ch in enumerate(low)]
        if low.endswith("ия"):
            pieces[-1] = "a"  # kelime sonundaki "ия" -> "ia"
        cases = [ch.isupper() for ch in word]
    letters = [c for c in word if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return "".join(pieces).upper()
    # Büyük harf çift harfe dönüşürse yalnız ilk harfi büyük olur (Жеко -> Zheko)
    return "".join(p[:1].upper() + p[1:] if up else p for p, up in zip(pieces, cases))


def to_latin(text: str | None, lang: str) -> str | None:
    if text is None:
        return None
    if lang not in SUPPORTED:
        raise ValueError(f"desteklenmeyen dil: {lang!r} (desteklenenler: {sorted(SUPPORTED)})")

    if lang == "ka":
        return _stray_to_latin(_WORD.sub(lambda m: _ka_word(m.group(0)), text))
    if lang == "hy":
        return _stray_to_latin(_WORD.sub(lambda m: _hy_word(m.group(0)), text))
    if lang == "bg":
        return _stray_to_latin(_WORD.sub(lambda m: _bg_word(m.group(0)), text))

    def convert(match: re.Match) -> str:
        word = match.group(0)
        out = cyrtranslit.to_latin(word, lang)
        letters = [c for c in word if c.isalpha()]
        if len(letters) >= 2 and all(c.isupper() for c in letters):
            return out.upper()
        return out

    return _WORD.sub(convert, text)
