"""Ermenistan başlangıç verisi (SRC listelerinden arama planı). İnternet gerektirmez.

Excel dosyaları testte yapay olarak üretilir; gerçek kişi bilgisi içermez.
"""

import openpyxl
import pytest

from corpreg.countries.am import search_text
from corpreg.reference import am_seed
from corpreg.reference.am_seed import (
    INDIVIDUAL,
    LEGAL,
    Taxpayer,
    build_plan,
    build_seed,
    classify,
    greedy_cover,
    load_seed,
    normalize_name,
    rare_grams,
    read_workbook,
    write_seed,
)


def _xlsx(path, sheets: dict[str, list[list]]):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


# --- dosya okuma ------------------------------------------------------------------------------------

def test_read_workbook_finds_header_after_title_rows(tmp_path):
    path = _xlsx(tmp_path / "a.xlsx", {
        "Cank": [
            ["Ցանկ"],
            ["Հարկային մարմնի կողմից հաշվառումից հանման ենթակա հարկ վճարողներ"],
            ["Հ/Հ", "ՀՎՀՀ", "Հարկ վճարող", "Կազմակերպաիրավական տեսակ"],
            [1, "00822152", "«ՕՐԻՆԱԿ ԱՌԵՎՏՈՒՐ»", "Սահմանափակ պատասխանատվությամբ ընկերություն (ՍՊԸ)"],
            [2, 822153, "ՕՐԻՆԱԿ ԱՆՀԱՏ", "Անհատ ձեռնարկատեր (ԱՁ)"],  # sayı olarak: baştaki sıfırlar silinmiş
            [3, "1234", "«ԿԱՐՃ ՀԱՄԱՐ»", "ՍՊԸ"],                       # geçersiz vergi numarası
            [4, "00822154", "LATIN ONLY", "ՍՊԸ"],                        # Ermenice ad yok
            [5, "00822155", "ՕՐԻՆԱԿ ԸՆՏԱՆԵԿԱՆ", "Անհատական (ընտանեկան) ձեռնարկություն"],
        ],
        "notes": [["Տ Ե Ղ Ե Կ Ա Ն Ք"], ["Ընդամենը", 48214]],  # tablo değil: atlanır
    })
    tps: dict[str, Taxpayer] = {}
    assert read_workbook(path, tps) == 3
    assert set(tps) == {"00822152", "00822153", "00822155"}
    assert classify(tps["00822152"]) == LEGAL
    assert classify(tps["00822153"]) == INDIVIDUAL
    # Eski tip "bireysel (aile) işletmesi" bir tüzel kişi türüdür, bireysel girişimci değildir.
    assert classify(tps["00822155"]) == LEGAL


def test_read_workbook_merges_names_across_files(tmp_path):
    tps: dict[str, Taxpayer] = {}
    header = ["NN", "ՀՎՀՀ-ն", "Կազմակերպության անվանումը կամ անհատ ձեռնարկատիրոջ անունը, ազգանունը"]
    read_workbook(_xlsx(tmp_path / "a.xlsx", {"s": [header, [1, "01000001", "«ՀԻՆ ԱՆՈՒՆ»"]]}), tps)
    read_workbook(_xlsx(tmp_path / "b.xlsx", {"s": [header, [1, "01000001", "«ՆՈՐ ԱՆՈՒՆ» ՍՊԸ"]]}), tps)
    assert tps["01000001"].names == {"«ՀԻՆ ԱՆՈՒՆ»", "«ՆՈՐ ԱՆՈՒՆ» ՍՊԸ"}


@pytest.mark.parametrize(
    "names, votes, expected",
    [
        ({"«ՕՐԻՆԱԿ»"}, {}, LEGAL),                      # tırnaklı ad
        ({"ՕՐԻՆԱԿ ԱՌԵՎՏՈՒՐ ՍՊԸ"}, {}, LEGAL),           # tüzel kişi eki
        ({"ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ Ա/Ձ"}, {}, INDIVIDUAL),        # bireysel girişimci eki
        ({"«Ա.Ա.ԱՎԹԱՆԴԻԼՅԱՆ» Ա/Ձ"}, {}, INDIVIDUAL),     # tırnaklı ama bireysel eki var
        ({"ՄԱՆՅԱ ՍԱՐԳՍՅԱՆ"}, {}, INDIVIDUAL),            # ek ya da tırnak yok: kişi adı
        ({"ՄԱՆՅԱ ՍԱՐԳՍՅԱՆ"}, {LEGAL: 2, INDIVIDUAL: 1}, LEGAL),  # tür sütunu tahminin önüne geçer
    ],
)
def test_classify(names, votes, expected):
    tp = Taxpayer(names=set(names))
    tp.form_votes.update(votes)
    assert classify(tp) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        ("«ԲԻԹԼԻՍ-21» ՍՊԸ", "ԲԻԹԼԻՍ 21"),
        ("ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ Ա/Ձ", "ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ"),
        ("ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ ԱՁ", "ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ"),
        ("ԳԱԳԻԿ ԱՐԱՄ", "ԳԱԳԻԿ ԱՐԱՄ"),          # son kelime tür kodu değil: silinmez
        ("«ՀԱՅԱՆՏԱՌ» ՊՓԲԸ ՓԲԸ", "ՀԱՅԱՆՏԱՌ ՊՓԲԸ"),
        ("Մանյա Սարգսյան", "ՄԱՆՅԱ ՍԱՐԳՍՅԱՆ"),
    ],
)
def test_normalize_name(name, expected):
    assert normalize_name(name) == expected


# --- arama planı ------------------------------------------------------------------------------------

def test_rare_grams_skips_extensions_of_rare_grams():
    # ԱԲԳ (1,2) ve ԲԳԴ (1,3) sık; ԲԳԶ (2) ve ԵԲԳ (3) nadir.
    texts = {"1": {"ԱԲԳԴ"}, "2": {"ԱԲԳԶ"}, "3": {"ԵԲԳԴ"}}
    rare = rare_grams(texts, rare_max=1)
    assert "ԱԲԳ" not in rare and "ԲԳԴ" not in rare
    assert rare["ԲԳԶ"] == {"2"} and rare["ԵԲԳ"] == {"3"}
    # 1 numaranın tek nadir parçası 4 harfli: baş (ԱԲԳ) ve son (ԲԳԴ) alt-parçaları sık olduğu için uzatıldı.
    assert rare["ԱԲԳԴ"] == {"1"}
    # Nadir bir parçayı içeren uzun parçalar aday yapılmaz (kısa olan daha geniş kapsar).
    assert "ԱԲԳԶ" not in rare and "ԵԲԳԴ" not in rare


def test_rare_grams_include_word_boundaries():
    texts = {"1": {"ԱՐԱ ՄԱՐ"}, "2": {"ԱՐԱ ԳԱԼ"}}
    rare = rare_grams(texts, rare_max=1)
    assert "Ա Մ" in rare and "Ա Գ" in rare   # kelime arası boşluklu parçalar aday olur
    assert all(g == g.strip() for g in rare)  # boşlukla başlayan/biten parça yok


def test_greedy_cover_is_minimal_and_deterministic():
    cand = {"ԱԱԱ": {"1", "2", "3"}, "ԲԲԲ": {"1"}, "ԳԳԳ": {"4"}, "ԴԴԴ": {"4"}}
    chosen, covered = greedy_cover(cand, {"1", "2", "3", "4"})
    assert chosen == ["ԱԱԱ", "ԳԳԳ"]  # eşitlikte alfabetik
    assert covered == {"1", "2", "3", "4"}


def test_build_plan_covers_every_taxpayer_with_a_rare_gram():
    tps = {
        "00000001": Taxpayer(names={"«ԱՐՄԱՎԻՐ ՇԻՆ» ՍՊԸ"}),
        "00000002": Taxpayer(names={"«ԱՐՄԱՎԻՐ ՏՐԱՆՍ» ՍՊԸ"}),
        "00000003": Taxpayer(names={"«ԳՅՈՒՄՐԻ ՇԻՆ» ՓԲԸ"}),
        "00000004": Taxpayer(names={"ԽԱՉԱՏՐՅԱՆ ԱՐԱՄ Ա/Ձ"}),
        "00000005": Taxpayer(names={"ՍԱՐԳՍՅԱՆ ԱՐԱՄ Ա/Ձ"}),
    }
    plan = build_plan(tps, rare_max=1)
    assert plan["tins"] == {LEGAL: ["00000001", "00000002", "00000003"], INDIVIDUAL: ["00000004", "00000005"]}
    for tin, tp in tps.items():
        text = normalize_name(next(iter(tp.names)))
        queries = plan["queries"][LEGAL] + (plan["queries"][INDIVIDUAL] if tin in plan["tins"][INDIVIDUAL] else [])
        assert any(q in text for q in queries), tin
    assert all(search_text(q) == q and len(q) >= 3 for qs in plan["queries"].values() for q in qs)
    assert build_plan(tps, rare_max=1) == plan  # aynı girdi -> aynı plan


def test_build_plan_leaves_names_without_rare_gram_to_tax_number_lookup():
    # Aynı ad üç vergi numarasında: hiçbir parçası nadir değil, arama eklenmez (numarayla aranacak).
    tps = {f"0000000{i}": Taxpayer(names={"«ՄԱՍԻՍ» ՍՊԸ"}) for i in range(1, 4)}
    plan = build_plan(tps, rare_max=2)
    assert plan["queries"][LEGAL] == []
    assert plan["stats"]["legal_without_rare_gram"] == 3


def test_seed_roundtrip(tmp_path):
    header = ["Հ/Հ", "ՀՎՀՀ", "Անվանում", "Կազմակերպաիրավական տեսակ"]
    _xlsx(tmp_path / "src.xlsx", {"Sheet1": [
        header,
        [1, "02000001", "«ԱԼՖԱ ԹՐԵՅԴ»", "ՍՊԸ"],
        [2, "02000002", "ՕՐԻՆԱԿ ԱՆՀԱՏ", "Անհատ ձեռնարկատեր (ԱՁ)"],
    ]})
    seed = build_seed(tmp_path, rare_max=1)
    out = tmp_path / "seed.json.gz"
    write_seed(seed, out)
    loaded = load_seed(out)
    assert loaded.tins_legal == ["02000001"] and loaded.tins_individual == ["02000002"]
    assert loaded.queries_legal == seed["queries"][LEGAL]
    assert seed["source_files"][0]["file"] == "src.xlsx" and seed["source_files"][0]["rows"] == 2


def test_load_seed_rejects_unknown_version(tmp_path):
    out = tmp_path / "seed.json.gz"
    write_seed({"version": 999, "queries": {}, "tins": {}, "generated_on": "x"}, out)
    with pytest.raises(ValueError):
        load_seed(out)


# --- repodaki gerçek plan dosyası ---------------------------------------------------------------------

def test_shipped_seed_is_consistent():
    seed = load_seed(am_seed.SEED_PATH)
    assert len(seed.queries_legal) > 10_000 and len(seed.queries_individual) > 5_000
    assert len(seed.tins_legal) > 50_000 and len(seed.tins_individual) > 100_000
    queries = seed.queries_legal + seed.queries_individual
    assert len(set(queries)) == len(queries)
    assert all(len(q) >= 3 and search_text(q) == q for q in queries)
    tins = seed.tins_legal + seed.tins_individual
    assert all(len(t) == 8 and t.isdigit() for t in tins)
    assert not set(seed.tins_legal) & set(seed.tins_individual)
