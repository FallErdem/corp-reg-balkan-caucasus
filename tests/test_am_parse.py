"""Ermenistan sayfa ayrıştırıcıları. İnternet gerektirmez.

Örnek sayfalar portaldan kaydedildi (2026-12-08). company_llc.html ve search_one.html gerçek şirket sayfalarıdır
(sicilde herkese açık bilgi). company_ie.html gerçek bir bireysel girişimci sayfasının yapısını taşır, ama
ad, adres, vergi ve kayıt numarası yapay değerlerle değiştirilmiştir.
"""

from datetime import date
from pathlib import Path

import pytest

from corpreg.countries.am import (
    STATUS_ACTIVE_TEXT,
    STATUS_TERMINATED_TEXT,
    PageFormatError,
    city_from_address,
    is_individual,
    map_status,
    parse_company,
    parse_date,
    parse_search,
    search_text,
    split_title,
)

FIX = Path(__file__).resolve().parent / "fixtures" / "am"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _search_page(articles: str, count: int | None) -> str:
    """Gerçek arama sayfasının sonuç bölümünü verilen içerikle değiştirir."""
    html = read("search_one.html")
    start = html.index('<section class="standard-viewport-section" aria-label="Company search results">')
    end = html.index("</section>", start) + len("</section>")
    if count is None:
        return html[:start] + html[end:]
    section = (
        '<section class="standard-viewport-section" aria-label="Company search results">'
        f"<h2>Որոնման արդյունքների քանակը՝ ({count})</h2>{articles}</section>"
    )
    return html[:start] + section + html[end:]


def _article(uid: int, title: str) -> str:
    return f'<article class="company-search-result"><a href="/hy/companies/{uid}"><h4>{title}</h4></a></article>'


# --- arama ------------------------------------------------------------------------------------------

def test_search_one_result():
    res = parse_search(read("search_one.html"))
    assert res.reported_count == 1
    assert not res.capped
    assert [(h.uid, h.title) for h in res.hits] == [("53584247", "«ԱԼՈՒԹՐԵՅԴ» ՍՊԸ")]


def test_search_no_results_has_no_count_header():
    res = parse_search(_search_page("", None))
    assert res.hits == [] and res.reported_count == 0 and not res.capped


def test_search_capped_at_200():
    articles = "".join(_article(1000 + i, f"«ՕՐԻՆԱԿ {i}» ՍՊԸ") for i in range(200))
    res = parse_search(_search_page(articles, 200))
    assert len(res.hits) == 200 and res.capped


def test_search_count_mismatch_is_format_error():
    with pytest.raises(PageFormatError):
        parse_search(_search_page(_article(1, "«Ա» ՍՊԸ"), 5))


def test_search_page_without_main_is_format_error():
    with pytest.raises(PageFormatError):
        parse_search("<html><body><p>bakım çalışması</p></body></html>")


# --- şirket sayfası ---------------------------------------------------------------------------------

def test_company_llc_fields():
    page = parse_company(read("company_llc.html"))
    assert page.title == "«ԱԼՈՒԹՐԵՅԴ» ՍՊԸ"
    assert page.fields["Գրանցման համար"] == "264.110.1271002"
    assert page.fields["Գրանցման ամսաթիվ"] == "20-10-2022"
    assert page.fields["ՀՎՀՀ"] == "01046298"
    assert page.fields["Եզակի նույնականացուցիչ (ՁԿԴ)"] == "53584247"
    assert page.fields["Գտնվելու վայր"] == "Ա. ՏԻԳՐԱՆՅԱՆ Փ., 5/1, ՇԵՆՔ, 4 ԲՆ., ԵՐԵՎԱՆ, 0021, ԵՐԵՎԱՆ, ՀՀ"
    assert page.declarations == ["2023-03-07 17:55", "2024-02-26 15:35", "2025-02-17 11:07", "2026-02-13 17:57"]
    assert page.restricted and "սահմանափակում" in page.restriction_text
    assert map_status(page.status_text) == "active"


def test_company_individual_fields():
    page = parse_company(read("company_ie.html"))
    assert page.title == "ԱՆՈՒՆ ԱԶԳԱՆՈՒՆՅԱՆ ՀԱՅՐԱՆՈՒՆԻ Ա/Ձ"
    assert is_individual(page.title)
    assert page.fields["Գրանցման համար"] == "67.9999999"
    assert page.declarations == []
    assert not page.restricted and page.restriction_text is None
    assert map_status(page.status_text) == "active"


def test_company_terminated_status():
    html = read("company_llc.html").replace(STATUS_ACTIVE_TEXT, STATUS_TERMINATED_TEXT)
    page = parse_company(html)
    assert page.status_text == STATUS_TERMINATED_TEXT
    assert map_status(page.status_text) == "dissolved"


def test_company_without_required_fields_is_format_error():
    html = read("company_llc.html").replace("Գրանցման համար", "Նոր դաշտ")
    with pytest.raises(PageFormatError):
        parse_company(html)


@pytest.mark.parametrize(
    "text, expected",
    [
        (STATUS_ACTIVE_TEXT, "active"),
        ("  " + STATUS_ACTIVE_TEXT.replace(" ", "\n  ") + " ", "active"),  # satır sonları/boşluklar önemsiz
        (STATUS_TERMINATED_TEXT, "dissolved"),
        ("Գտնվում է լուծարման գործընթացում", "liquidation"),
        ("Վերակազմակերպման գործընթացում", "unknown"),  # tanınmayan metin
        (None, "unknown"),
        ("", "unknown"),
    ],
)
def test_map_status(text, expected):
    assert map_status(text) == expected


# --- ad, tür kodu, aranabilir metin ------------------------------------------------------------------

@pytest.mark.parametrize(
    "title, name, code",
    [
        ("«ԱԼՈՒԹՐԵՅԴ» ՍՊԸ", "«ԱԼՈՒԹՐԵՅԴ»", "ՍՊԸ"),
        ("«ԱՄԿԱ ԹՐԵՅԴ ՍՊԸ» ՍՊԸ", "«ԱՄԿԱ ԹՐԵՅԴ ՍՊԸ»", "ՍՊԸ"),  # adın içinde de ՍՊԸ geçebilir
        ("ԲԱՅՐԱՄԴՈՒՐԴԻԵՎԱ ՇԱՍԵՆԵՄ - Ա/Ձ", "ԲԱՅՐԱՄԴՈՒՐԴԻԵՎԱ ՇԱՍԵՆԵՄ", "Ա/Ձ"),
        ("«ԲԻԹԼԻՍ» Լ(Տ)Ը", "«ԲԻԹԼԻՍ»", "Լ(Տ)Ը"),
        ("«ՎԱՎԱ» ՍՊԸ ", "«ՎԱՎԱ»", "ՍՊԸ"),
        ("AKVA GROUP LLC", "AKVA GROUP LLC", None),  # Latin harfli son kelime tür kodu sayılmaz
        ("ՍՊԸ", "ՍՊԸ", None),  # tek kelime: ad olarak kalır
    ],
)
def test_split_title(title, name, code):
    assert split_title(title) == (name, code)


def test_is_individual():
    assert is_individual("ԱՆՈՒՆ ԱԶԳԱՆՈՒՆՅԱՆ Ա/Ձ")
    assert not is_individual("«ՎԵԴԻ ՖԵՐՄԵՐ» ՀԿ")


@pytest.mark.parametrize(
    "name, expected",
    [
        ("«ԲԻԹԼԻՍ-21»", "ԲԻԹԼԻՍ 21"),
        ("«ՀԱՅԱՆՏԱՌ Ա.Ա.Մ. ՎԱՅՔԻ»", "ՀԱՅԱՆՏԱՌ Ա Ա Մ ՎԱՅՔԻ"),
        ("«Լիմիթլես ասեթ մենեջմենթ»", "ԼԻՄԻԹԼԵՍ ԱՍԵԹ ՄԵՆԵՋՄԵՆԹ"),
        ("«12 ՔՈԴԵՐՍ_ՔԵՓԻԹԼ»", "12 ՔՈԴԵՐՍ ՔԵՓԻԹԼ"),
    ],
)
def test_search_text(name, expected):
    assert search_text(name) == expected


# --- tarih ve şehir ---------------------------------------------------------------------------------

def test_parse_date():
    assert parse_date("20-10-2022") == date(2022, 10, 20)
    assert parse_date(None) is None and parse_date("") is None
    with pytest.raises(ValueError):
        parse_date("2022-10-20")


@pytest.mark.parametrize(
    "address, city",
    [
        ("Ա. ՏԻԳՐԱՆՅԱՆ Փ., 5/1, ՇԵՆՔ, 4 ԲՆ., ԵՐԵՎԱՆ, 0021, ԵՐԵՎԱՆ, ՀՀ", "ԵՐԵՎԱՆ"),
        ("ԱՆԴՐԱՆԻԿԻ, 7, ՏՈՒՆ, ԳՈՐԻՍ, 3201, ՍՅՈՒՆԻՔ, RA", "ԳՈՐԻՍ"),
        ("ԴԱՎԹԱՇԵՆ 4Թ.44-30, ՉԿԱ, ԵՐԵՎԱՆ, 0054, ԵՐԵՎԱՆ, RA", "ԵՐԵՎԱՆ"),
        ("ԱՌԱՆՑ ՓՈՍՏԱՅԻՆ ԻՆԴԵՔՍԻ, ԵՐԵՎԱՆ", None),
        (None, None),
    ],
)
def test_city_from_address(address, city):
    assert city_from_address(address) == city
