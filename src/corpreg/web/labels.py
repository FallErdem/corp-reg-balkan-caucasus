"""Arayüzde gösterilen Latin harfli karşılıklar ve hukuki türlerin Türkçe anlamları.

Hukuki tür, şehir gibi değerler veritabanında kaynaktaki yazımıyla durur (Gürcü, Ermeni, Kiril harfleri).
Arayüz bunların üstüne Latin harfli halini yazar; sık görülen hukuki türlere kısa bir Türkçe anlam ekler.
"""

from __future__ import annotations

from functools import lru_cache

from corpreg.translit import SUPPORTED, to_latin

# Ülke -> transliterasyon dili (translit.py'nin desteklediği diller)
LANGUAGES = {"GE": "ka", "AM": "hy", "RS": "sr", "BG": "bg"}

# Hukuki türlerin Türkçe anlamı: ülke -> {kaynaktaki yazım: anlam}. Bilinmeyen türlerde anlam gösterilmez.
# Liste veritabanındaki gerçek değerlerden çıkarıldı (2026-12-08); Ermenistan'da yalnız anlamından emin olunan kodlar.
LEGAL_FORM_MEANINGS: dict[str, dict[str, str]] = {
    "GE": {
        "ინდივიდუალური მეწარმე": "Bireysel girişimci",
        "შეზღუდული პასუხისმგებლობის საზოგადოება": "Limited şirket (LLC)",
        "არასამეწარმეო (არაკომერციული) იურიდიული პირი": "Kâr amacı gütmeyen tüzel kişi",
        "კოოპერატივი": "Kooperatif",
        "ამხანაგობა": "Adi ortaklık",
        "სააქციო საზოგადოება": "Anonim şirket (JSC)",
        "საჯარო სამართლის იურიდიული პირი": "Kamu hukuku tüzel kişisi",
        "სოლიდარული პასუხისმგებლობის საზოგადოება": "Kollektif şirket",
        "უცხოური საწარმოს ფილიალი": "Yabancı şirket şubesi",
        "სახელმწიფო დაწესებულება": "Devlet kurumu",
        "სხვა": "Diğer",
        "ადგილობრივი თვითმმართველობის ორგანო": "Yerel yönetim organı",
        "უცხოური არასამეწარმეო იურიდიული პირის ფილიალი": "Yabancı kâr amacı gütmeyen kuruluş şubesi",
        "კომანდიტური საზოგადოება": "Komandit şirket",
        "პოლიტიკური ორგანიზაცია": "Siyasi örgüt",
        "დიპლომატი": "Diplomatik temsil",
        "უცხოური საწარმოს მუდმივი დაწესებულება": "Yabancı şirketin daimi işyeri",
        "ფილიალი": "Şube",
        "წარმომადგენლობა": "Temsilcilik",
    },
    "RS": {
        "Друштво са ограниченом одговорношћу": "Limited şirket (DOO)",
        "Задруга": "Kooperatif",
        "Представништво страног привредног друштва": "Yabancı şirket temsilciliği",
        "Огранак страног привредног друштва": "Yabancı şirket şubesi",
        "Акционарско друштво": "Anonim şirket (AD)",
        "Ортачко друштво": "Kollektif şirket (OD)",
        "Јавно предузеће": "Kamu iktisadi kuruluşu",
        "Друштвено предузеће": "Toplumsal mülkiyetli işletme",
        "Командитно друштво": "Komandit şirket (KD)",
        "Отворено акционарско друштво": "Halka açık anonim şirket",
        "Задружни савез": "Kooperatifler birliği",
        "Друго": "Diğer",
        "Затворено акционарско друштво": "Kapalı anonim şirket",
    },
    "AM": {
        "ՍՊԸ": "Limited şirket (LLC)",
        "ԲԲԸ": "Açık anonim şirket",
        "ՓԲԸ": "Kapalı anonim şirket",
        "Ա/Ձ": "Bireysel girişimci",
        "ՀԿ": "Sivil toplum kuruluşu",
        "ՀՄ": "Vakıf",
        "ՊՈԱԿ": "Devlet kâr amacı gütmeyen kuruluşu",
        "ՀՈԱԿ": "Belediye kâr amacı gütmeyen kuruluşu",
    },
    # Bulgaristan: sicilin Bulgarca hukuki tür adları (bg_parse.LEGAL_FORMS)
    "BG": {
        "Еднолично дружество с ограничена отговорност": "Tek ortaklı limited şirket (EOOD)",
        "Дружество с ограничена отговорност": "Limited şirket (OOD)",
        "Акционерно дружество": "Anonim şirket (AD)",
        "Еднолично акционерно дружество": "Tek ortaklı anonim şirket (EAD)",
        "Едноличен търговец": "Şahıs işletmesi (tek tacir, ET)",
        "Събирателно дружество": "Kollektif şirket (SD)",
        "Командитно дружество": "Komandit şirket (KD)",
        "Дружество с променлив капитал": "Değişken sermayeli şirket (DPK)",
        "Еднолично дружество с променлив капитал": "Tek ortaklı değişken sermayeli şirket (EDPK)",
        "Кооперация": "Kooperatif",
        "Клон на чуждестранен търговец": "Yabancı şirket şubesi",
        "Сдружение": "Dernek",
        "Фондация": "Vakıf",
        "Народно читалище": "Halk kültür merkezi (çitalişte)",
    },
}


@lru_cache(maxsize=20_000)
def latin(value: str | None, country: str) -> str | None:
    """Değerin Latin harfli hali; zaten Latin harfliyse ya da dil desteklenmiyorsa None."""
    lang = LANGUAGES.get(country)
    if not value or lang not in SUPPORTED:
        return None
    converted = to_latin(value, lang)
    return converted if converted != value else None


def legal_form_meaning(value: str | None, country: str) -> str | None:
    if not value:
        return None
    return LEGAL_FORM_MEANINGS.get(country, {}).get(value)
