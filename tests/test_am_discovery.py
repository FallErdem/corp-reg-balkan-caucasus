"""Ermenistan bulma motoru: gerçek portalın arama kurallarını taklit eden sahte portalla. İnternet gerektirmez.

Sahte portal: arama adın aranabilir halinde (tür eki hariç, noktalama boşluk) alt dize olarak yapılır; sonuçlar
ekrandaki ada göre alfabetik sıralanır ve en fazla CAP tanesi döner. CAP aşılırsa portal gibi "200" bildirir.
Adlar yapaydır.
"""

from collections import Counter

import pytest

from corpreg.countries import am_discovery
from corpreg.countries.am import (
    PageFormatError,
    SearchHit,
    SearchResult,
    search_text,
    split_title,
)
from corpreg.countries.am_discovery import (
    PHASE_CONTROL,
    PHASE_DEEP,
    PHASE_PLAN,
    PHASE_SNOWBALL,
    Discovery,
    DiscoveryStore,
    armenian_trigrams,
    continuations,
)

CAP = 5


class FakePortal:
    def __init__(self, titles: dict[str, str], cap: int = CAP):
        self.titles = titles  # uid -> ekrandaki ad
        self.cap = cap
        self.calls: Counter = Counter()
        self.fail_after: int | None = None

    def search(self, query: str) -> SearchResult:
        if self.fail_after is not None and sum(self.calls.values()) >= self.fail_after:
            raise KeyboardInterrupt  # çalıştırmanın ortada kesilmesi
        self.calls[query] += 1
        matches = sorted(
            ((t, u) for u, t in self.titles.items() if query in search_text(split_title(t)[0])),
        )
        hits = [SearchHit(uid=u, title=t) for t, u in matches[: self.cap]]
        reported = 200 if len(matches) > self.cap else len(matches)
        return SearchResult(hits, reported)


@pytest.fixture(autouse=True)
def small_control(monkeypatch):
    monkeypatch.setattr(am_discovery, "CONTROL_SIZE", 3)


def make(tmp_path, portal, legal=(), individual=(), **kw):
    store = DiscoveryStore(tmp_path / "d.sqlite")
    return store, Discovery(store, portal.search, list(legal), list(individual), **kw)


# --- yardımcı fonksiyonlar --------------------------------------------------------------------------

def test_armenian_trigrams():
    assert armenian_trigrams("ԱԲԳԴ 12 ԵԶ ABC") == {"ԱԲԳ", "ԲԳԴ"}


def test_continuations_follow_real_next_character():
    texts = ["ԱՐՄԱՆ ՇԻՆ", "ԱՐՄԵՆ", "ԱՐՄ", "ԿԱՐՄԻՐ"]
    assert continuations(["ԱՐՄ"], texts) == {"ԱՐՄԱ", "ԱՐՄԵ", "ԱՐՄԻ"}  # "ԱՐՄ" adı bitiyor: uzatma yok
    assert continuations(["ԱՐՄԱՆ"], texts) == {"ԱՐՄԱՆ Շ"}  # boşluktan sonra bir karakter daha
    assert continuations([], texts) == set()


# --- aşamalar ---------------------------------------------------------------------------------------

def test_plan_phase_records_items_and_query_state(tmp_path):
    portal = FakePortal({"1": "«ԱԼՖԱ ՇԻՆ» ՍՊԸ", "2": "«ԲԵՏԱ ՇԻՆ» ՍՊԸ", "3": "ՕՐԻՆԱԿ ԱՆՈՒՆ Ա/Ձ"})
    store, d = make(tmp_path, portal, legal=["ՇԻՆ"])
    d.phase_plan()
    assert store.item_count() == 2 and store.done_queries() == {"ՇԻՆ"}
    row = store.db.execute("SELECT title, text, individual, first_query, uncapped FROM items WHERE uid='1'").fetchone()
    assert row == ("«ԱԼՖԱ ՇԻՆ» ՍՊԸ", "ԱԼՖԱ ՇԻՆ", 0, "ՇԻՆ", 1)


def test_individual_plan_queries_only_when_enabled(tmp_path):
    portal = FakePortal({"1": "ՕՐԻՆԱԿ ԱՆՈՒՆ Ա/Ձ"})
    store, d = make(tmp_path, portal, legal=[], individual=["ՕՐԻՆԱԿ"])
    d.phase_plan()
    assert store.item_count() == 0
    store2 = DiscoveryStore(tmp_path / "e.sqlite")
    Discovery(store2, portal.search, [], ["ՕՐԻՆԱԿ"], include_individuals=True).phase_plan()
    assert store2.item_count(individual=True) == 1


def test_resume_never_repeats_a_completed_query(tmp_path):
    titles = {str(i): f"«ՇԻՆ{chr(0x531 + i)}ԱՐ» ՍՊԸ" for i in range(20)}
    portal = FakePortal(titles, cap=100)
    queries = [search_text(f"ՇԻՆ{chr(0x531 + i)}") for i in range(20)]
    store, d = make(tmp_path, portal, legal=queries)
    portal.fail_after = 7
    with pytest.raises(KeyboardInterrupt):
        d.phase_plan()
    assert len(store.done_queries()) == 7
    store.close()
    portal.fail_after = None
    store, d = make(tmp_path, portal, legal=queries)  # aynı dosya: kaldığı yerden
    d.phase_plan()
    assert len(store.done_queries()) == 20 and store.item_count() == 20
    assert max(portal.calls.values()) == 1  # hiçbir arama iki kez yapılmadı


def test_snowball_finds_names_outside_the_plan(tmp_path):
    # Plan yalnız "ԱԼՖԱ"yı arıyor; "ԱԼՖԱ ԿՈՆՍԱԼԹ"tan çıkan "ԿՈՆ" üçlüsü "ԿՈՆԴԻՏԵՐ"i bulur.
    portal = FakePortal({"1": "«ԱԼՖԱ ԿՈՆՍԱԼԹ» ՍՊԸ", "2": "«ԿՈՆԴԻՏԵՐ» ՍՊԸ", "3": "«ՈՒՐԻՇ ԲԱՆ» ՍՊԸ"})
    store, d = make(tmp_path, portal, legal=["ԱԼՖԱ"])
    d.phase_plan()
    d.phase_snowball()
    assert store.has_uids(["1", "2"]) == {"1", "2"}
    assert "3" not in store.has_uids(["3"])  # hiçbir ortak üçlüsü yok: kartopu bulamaz (derin mod bulur)


def test_capped_query_is_extended_with_observed_continuations(tmp_path):
    # "ՇԻՆ" 7 kayıtta geçiyor, sınır 5: alfabetik ilk 5 gelir. Gelen adlardaki devam karakterleri
    # ("ՇԻՆԱ...", "ՇԻՆԲ...") ile uzatılan aramalar geri kalanları bulur.
    titles = {"1": "«ՇԻՆԱ 1» ՍՊԸ", "2": "«ՇԻՆԱ 2» ՍՊԸ", "3": "«ՇԻՆԱ 3» ՍՊԸ", "4": "«ՇԻՆԱ 4» ՍՊԸ",
              "5": "«ՇԻՆԲ 5» ՍՊԸ", "6": "«ՇԻՆԲ 6» ՍՊԸ", "7": "«ՇԻՆԲ 7» ՍՊԸ"}
    portal = FakePortal(titles)
    store, d = make(tmp_path, portal, legal=["ՇԻՆ"])
    d.phase_plan()
    assert store.item_count() == 5
    d.phase_snowball()
    assert store.item_count() == 7
    assert {"ՇԻՆԱ", "ՇԻՆԲ"} <= store.done_queries()


def test_individual_names_do_not_generate_queries_when_disabled(tmp_path):
    portal = FakePortal({"1": "«ԱԼՖԱ» ՍՊԸ", "2": "ԱԼՖԱՅԱՆ ԳՈՌ Ա/Ձ", "3": "ԳՈՌԻՍՅԱՆ ՍՈՒՐԵՆ Ա/Ձ"})
    store, d = make(tmp_path, portal, legal=["ԱԼՖԱ"])
    d.phase_plan()          # bireysel kayıt da listeye girer (aramaya kendiliğinden geldi)
    d.phase_snowball()
    assert store.has_uids(["1", "2"]) == {"1", "2"}
    assert "ԳՈՌ" not in store.done_queries()  # bireyselin adından arama üretilmedi
    assert "3" not in store.has_uids(["3"])


def test_run_measures_coverage_on_held_out_control_sample(tmp_path, monkeypatch):
    # Kontrol üçlüsü "ԶԶԶ": sonuçları kartopu bitene kadar listeye katılmaz, kapsam ondan önce ölçülür.
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: ["ԶԶԶ"])
    titles = {"1": "«ԱԼՖԱ ԶԶԶ» ՍՊԸ",   # plan bulur, kontrol de bulur
              "2": "«ԶԶԶՈՒՐ» ՍՊԸ",     # yalnız kontrol bulur (kartopu "ԶԶԶ"yı tekrar aramaz)
              "3": "«ԲԵՏԱ» ՍՊԸ"}
    portal = FakePortal(titles)
    store, d = make(tmp_path, portal, legal=["ԱԼՖԱ", "ԲԵՏԱ"])
    summary = d.run()
    assert summary["coverage"] == {"sample": 2, "found": 1, "ratio": 0.5}
    assert store.item_count() == 3  # ölçümden sonra kontrol sonuçları listeye eklendi
    assert store.get_meta("control_merged") is not None
    # Tekrar çalıştırma kapsamı yeniden hesaplamaz (kontrol kayıtları artık listede: sahte %100 olmamalı).
    store.close()
    store, d = make(tmp_path, portal, legal=["ԱԼՖԱ", "ԲԵՏԱ"])
    assert d.run()["coverage"] == {"sample": 2, "found": 1, "ratio": 0.5}
    assert max(portal.calls.values()) == 1


def test_deep_mode_finds_isolated_names(tmp_path, monkeypatch):
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: [])
    monkeypatch.setattr(am_discovery, "ARMENIAN_LETTERS", "ԱԲԳՈՒՐԻՇ ".replace(" ", ""))  # küçük alfabe
    portal = FakePortal({"1": "«ԱԲԳ» ՍՊԸ", "2": "«ՈՒՐԻՇ» ՍՊԸ"})
    store, d = make(tmp_path, portal, legal=["ԱԲԳ"])
    d.run()
    assert store.has_uids(["2"]) == set()
    store.close()
    store, d = make(tmp_path, portal, legal=["ԱԲԳ"], deep=True)
    summary = d.run()
    assert store.has_uids(["2"]) == {"2"}
    assert summary["phases"][PHASE_DEEP]["queries"] > 0


def test_phase_summary_and_stats(tmp_path, monkeypatch):
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: ["ՕՕՕ"])
    portal = FakePortal({"1": "«ԱԼՖԱ» ՍՊԸ"})
    stats = Counter()
    store = DiscoveryStore(tmp_path / "d.sqlite")
    summary = Discovery(store, portal.search, ["ԱԼՖԱ"], [], stats=stats).run()
    assert summary["phases"][PHASE_PLAN] == {"queries": 1, "capped": 0, "new_items": 1}
    assert summary["phases"][PHASE_CONTROL]["queries"] == 1
    assert PHASE_SNOWBALL in summary["phases"]
    assert stats["am_queries_plan"] == 1


def test_format_error_stops_without_marking_query_done(tmp_path):
    def broken(query):
        raise PageFormatError("portal değişmiş")

    store = DiscoveryStore(tmp_path / "d.sqlite")
    with pytest.raises(PageFormatError):
        Discovery(store, broken, ["ԱԼՖԱ"], []).phase_plan()
    assert store.done_queries() == set() and store.item_count() == 0


def test_renamed_item_keeps_latest_title(tmp_path):
    portal = FakePortal({"1": "«ՀԻՆ ԱՆՈՒՆ» ՍՊԸ"})
    store, d = make(tmp_path, portal, legal=["ՀԻՆ"])
    d.phase_plan()
    portal.titles["1"] = "«ՆՈՐ ԱՆՈՒՆ» ՍՊԸ"
    Discovery(store, portal.search, ["ՆՈՐ"], []).phase_plan()
    assert store.db.execute("SELECT title, first_query FROM items WHERE uid='1'").fetchone() == ("«ՆՈՐ ԱՆՈՒՆ» ՍՊԸ", "ՀԻՆ")
    assert store.item_count() == 1


def test_capped_control_queries_are_not_extended_before_coverage_is_measured(tmp_path, monkeypatch):
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: ["ԶԶԶ"])
    seen_capped: list[list[str]] = []
    real = am_discovery.continuations

    def spy(capped, texts):
        capped = list(capped)
        seen_capped.append(capped)
        return real(capped, texts)

    monkeypatch.setattr(am_discovery, "continuations", spy)
    titles = {str(i): f"«ԶԶԶ{chr(0x531 + i)}» ՍՊԸ" for i in range(8)}  # "ԶԶԶ" 8 kayıtta: sınıra takılır
    titles["x"] = "«ԱԼՖԱ» ՍՊԸ"
    store, d = make(tmp_path, FakePortal(titles), legal=["ԱԼՖԱ"])
    d.run()
    first_snowball, *later = seen_capped
    assert "ԶԶԶ" not in first_snowball            # ölçümden önceki kartopu: kontrol araması uzatılmaz
    assert any("ԶԶԶ" in c for c in later)         # kontrol sonuçları eklendikten sonra uzatılabilir


def test_stop_snowball_skips_remaining_rounds(tmp_path, monkeypatch):
    # Kartopu "ԿՈՆԴԻՏԵՐ"i bulurdu; stop_snowball açıkken tur yapılmaz, kapsam ölçülür ve bulma biter.
    monkeypatch.setattr(am_discovery, "control_queries", lambda exclude: ["ԶԶԶ"])
    portal = FakePortal({"1": "«ԱԼՖԱ ԿՈՆՍԱԼԹ» ՍՊԸ", "2": "«ԿՈՆԴԻՏԵՐ» ՍՊԸ"})
    store, d = make(tmp_path, portal, legal=["ԱԼՖԱ"], stop_snowball=True)
    summary = d.run()
    assert store.has_uids(["1", "2"]) == {"1"}
    assert set(portal.calls) == {"ԱԼՖԱ", "ԶԶԶ"}
    assert PHASE_SNOWBALL not in summary["phases"]
    assert store.get_meta("control_merged") is not None
