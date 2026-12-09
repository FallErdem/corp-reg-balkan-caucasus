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


# --- Bulgarca: 2009 Transliterasyon Yasası --------------------------------------------------------------
@pytest.mark.parametrize(
    "bg, latin",
    [
        # Şirket adları: sicildeki gerçek kayıtlar (07.12.2026 günlük dosyası)
        ("ЖЕЛЕЗОПЪТ", "ZHELEZOPAT"),                       # ж->zh, ъ->a; tamamı büyük: çift harf de büyük
        ("ХАМЪРС КРЕДИТ КОНСУЛТ", "HAMARS KREDIT KONSULT"), # х->h, ъ->a
        ("ДОКТОР ПРИВЕ- АМБУЛАТОРИЯ", "DOKTOR PRIVE- AMBULATORIA"),  # kelime sonu "ия" -> "ia"
        ("ИНСТИТУТ ЗА ОБЩЕСТВЕНИ ПОЛИТИКИ", "INSTITUT ZA OBSHTESTVENI POLITIKI"),  # щ->sht
        ("ЦАРЕВБРОД", "TSAREVBROD"),                       # ц->ts
        ("ИК ЖЕЛЬО УЧКОВ", "IK ZHELYO UCHKOV"),             # ьо -> yo, ч -> ch
        ("ВЯРА М-ИНВЕСТ", "VYARA M-INVEST"),               # я -> ya (kelime ortasında)
        ("УЧИЛИЩНО НАСТОЯТЕЛСТВО-СТЕФАН КАРАДЖА", "UCHILISHTNO NASTOYATELSTVO-STEFAN KARADZHA"),  # дж -> dzh
        ("Диджитъл Ауто Маркет", "Didzhital Auto Market"),  # küçük harfli kelimeler: yalnız baş harf büyük
        # Yer ve kişi adları (yasadaki örnekler)
        ("София", "Sofia"), ("Тракия", "Trakia"), ("Мария", "Maria"), ("ЮЛИЯ", "YULIA"),
        ("гр. Велико Търново", "gr. Veliko Tarnovo"),
        ("Жеко Щерев", "Zheko Shterev"),                    # büyük harf çift harfe dönüşünce: Zh, Sht
        ("Йордан Йовков", "Yordan Yovkov"),                 # й -> y, йо -> yo
    ],
)
def test_bulgarian_streamlined_system(bg, latin):
    assert to_latin(bg, "bg") == latin


def test_bulgarian_special_cases():
    assert to_latin("България", "bg") == "Bulgaria"        # ülkenin adı: gelenek (ъ->a kuralının istisnası)
    assert to_latin("МС Капитал БЪЛГАРИЯ", "bg") == "MS Kapital BULGARIA"
    assert to_latin("Ия", "bg") == "Ia"                    # tek başına "ия" de kelime sonu sayılır
    assert to_latin("ИЯСЕН", "bg") == "IYASEN"             # kelime ortasındaki "ия" kuralın dışında
    assert to_latin("2Б2Е груп", "bg") == "2B2E grup"      # rakamlarla karışık Kiril
    assert to_latin("„НИКИ 0882“ Ltd.", "bg") == "„NIKI 0882“ Ltd."  # Latin kısımlar ve noktalama korunur


def test_bulgarian_homoglyphs_and_foreign_letters():
    assert to_latin("СOMPANY Груп", "bg") == "COMPANY Grup"  # Latin kelimedeki Kiril "С" -> Latin "C"
    assert to_latin("ДЕЛЯНА APT", "bg") == "DELYANA APT"     # Latin harfli kelimeye dokunulmaz
    assert to_latin("Ωμέγα ООД", "bg") == "Omega OOD"         # Yunan harfi
    assert to_latin("Ёлка", "bg") == "Yolka"                  # Bulgarcada olmayan Kiril harf
    # Çoğu Kiril olan kelimede baştaki Latin "E" (sicilde gerçek kayıt): Kiril harfler yine çevrilir
    assert to_latin("EКСЕЛЕНСИ", "bg") == "EKSELENSI"
    assert to_latin("ЛOНДОН", "bg") == "LONDON"               # Latin "O" karışmış Kiril kelime
