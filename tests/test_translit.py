import pytest

from corpreg.translit import to_latin


def test_serbian_cyrillic_all_caps_company_name():
    assert to_latin("ПОШТА СРБИЈЕ ДРУШТВО С ОГРАНИЧЕНОМ ОДГОВОРНОШЋУ, БЕОГРАД", "sr") == (
        "POŠTA SRBIJE DRUŠTVO S OGRANIČENOM ODGOVORNOŠĆU, BEOGRAD"
    )


def test_digraphs_in_all_caps_words_are_fully_uppercase():
    # Kütüphane tek başına "DžEJ", "LjUBAV", "NjIVA" üretir; düzeltilmiş hali:
    assert to_latin("ЏЕЈ ЉУБАВ ЊИВА", "sr") == "DŽEJ LJUBAV NJIVA"


def test_title_case_digraphs_stay_title_case():
    assert to_latin("Љубав Њива Џеј", "sr") == "Ljubav Njiva Džej"


def test_mixed_script_and_latin_parts_are_kept():
    assert to_latin("LabCore д.о.о. Београд", "sr") == "LabCore d.o.o. Beograd"
    assert to_latin("DRUŠTVO ZA TRGOVINU ПРОМЕТ doo", "sr") == "DRUŠTVO ZA TRGOVINU PROMET doo"


def test_cyrillic_homoglyph_inside_latin_word_is_fixed():
    # Gerçek APR kaydı: "LISА" içindeki "А" Kiril harfi (U+0410)
    name = "PROIZVODNO TRGOVINSKO PREDUZEĆE LISА PRODUKT DOO, LISA"
    assert to_latin(name, "sr") == "PROIZVODNO TRGOVINSKO PREDUZEĆE LISA PRODUKT DOO, LISA"


def test_digits_punctuation_and_none():
    assert to_latin("ЕВРОПА 2017 (ГРАД) - 5", "sr") == "EVROPA 2017 (GRAD) - 5"
    assert to_latin(None, "sr") is None


def test_unsupported_language_raises():
    with pytest.raises(ValueError):
        to_latin("x", "xx")


@pytest.mark.parametrize(
    "src, expected",
    [
        ("შპს ერთიგონი", "Shps Ertigoni"),
        ("წყალტუბო", "Tsqaltubo"),  # წ→ts, ყ→q, ტ→t (kesme işaretsiz ulusal sistem)
        ("ჭიათურა", "Chiatura"),
        ("ქუთაისი", "Kutaisi"),
        ("ფოთი", "Poti"),
        ("ღვინო ჟინვალი ძველი ხაშური ჯავა ჰერეთი", "Ghvino Zhinvali Dzveli Khashuri Java Hereti"),
        ("ᲡᲐᲥᲐᲠᲗᲕᲔᲚᲝ", "Sakartvelo"),  # Mtavruli harfler
        ('შპს "Google საქართველო" 2024', 'Shps "Google Sakartvelo" 2024'),  # Latin kısım değişmez
    ],
)
def test_georgian_national_system(src, expected):
    assert to_latin(src, "ka") == expected


# Ermenice: Latin yazılışı bilinen gerçek adlar (BGN/PCGN, kesme işaretsiz)
@pytest.mark.parametrize(
    ("hy", "latin"),
    [
        ("Երևան", "Yerevan"), ("Գյումրի", "Gyumri"), ("Վանաձոր", "Vanadzor"), ("Ծաղկաձոր", "Tsaghkadzor"),
        ("Եղեգնաձոր", "Yeghegnadzor"), ("Չարենցավան", "Charentsavan"), ("Ստեփանավան", "Stepanavan"),
        ("Վաղարշապատ", "Vagharshapat"), ("Իջևան", "Ijevan"), ("Ջերմուկ", "Jermuk"),
        ("Հովհաննիսյան", "Hovhannisyan"), ("Խաչատրյան", "Khachatryan"), ("Հարությունյան", "Harutyunyan"),
        ("Մկրտչյան", "Mkrtchyan"), ("Գևորգյան", "Gevorgyan"), ("Ղազարյան", "Ghazaryan"),
        ("Արդշինբանկ", "Ardshinbank"), ("Զանգեզուր", "Zangezur"),
    ],
)
def test_armenian_known_names(hy, latin):
    assert to_latin(hy, "hy") == latin


def test_armenian_rules_and_case():
    assert to_latin("ԶԱՆԳԵԶՈՒՐԻ ՊՂՆՁԱՄՈԼԻԲԴԵՆԱՅԻՆ ԿՈՄԲԻՆԱՏ", "hy") == "ZANGEZURI PGHNDZAMOLIBDENAYIN KOMBINAT"
    assert to_latin("Ոսկեհատ", "hy") == "Voskehat"  # ո kelime başında "vo"
    assert to_latin("ով", "hy") == "ov"  # istisna
    assert to_latin("և", "hy") == "yev" and to_latin("Սևան", "hy") == "Sevan"
    assert to_latin("Երեւան", "hy") == "Yerevan"  # և'nin "եւ" yazımı
    assert to_latin('"ՅՈՒՔՈՄ" ՍՊԸ', "hy") == '"YUKOM" SPY'
    assert to_latin("Ucom 2026", "hy") == "Ucom 2026"  # Latin kısımlara dokunulmaz


@pytest.mark.parametrize(
    "text, lang, expected",
    [
        ("შპს GDG & СOMPANY", "ka", "Shps GDG & COMPANY"),  # Latin kelimede Kiril "С": görünüşü aynı Latin harf
        ("შპს Pi El Si PLС", "ka", "Shps Pi El Si PLC"),
        ("ООО Рога", "ka", "OOO Roga"),                     # tamamen Kiril kelime: Rusça okunuş
        ("ჩღჩ Μცზ", "ka", "Chghch Mtsz"),                    # Yunan harfi
        ("«ԱԼՖԱ» СОMPANY", "hy", "«ALFA» COMPANY"),
        ("Ωμέγα", "ka", "Omega"),                            # vurgulu Yunan harfi
    ],
)
def test_stray_cyrillic_and_greek_letters(text, lang, expected):
    assert to_latin(text, lang) == expected
