"""Bulgaristan günlük XML çözümü. Örnek: 07.12.2026 günlük dosyasından seçilmiş 15 gerçek işlem
(tests/fixtures/bg; gerçek faydalanıcı ve prokurist adresleri çıkarıldı) + ikinci gün için elle yazılmış işlemler."""

from datetime import date
from pathlib import Path

from corpreg.countries import bg_parse as bp

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "bg" / "daily_20261207_sample.xml"


def day1() -> dict[str, bp.CompanyState]:
    return bp.replay(bp.iter_deeds(FIXTURE))


def record(states, uic):
    return bp.to_record(states[uic], source_url="https://data.egov.bg/data/resourceView/x")


def officers(rec):
    return [(o.role, o.name, o.share_percent) for o in rec.officers]


# İkinci gün: elle yazılmış işlemler (biçim gerçek dosyadakiyle aynı)
DAY2 = (FIXTURE.parent / "daily_day2_synthetic.xml").read_bytes()


def test_reads_deeds_and_skips_nested_empty_deed_elements():
    deeds = list(bp.iter_deeds(FIXTURE))
    assert len(deeds) == 15  # UIC alanının içindeki boş <BulstatDeed><Deed/> öğeleri işlem sayılmaz
    assert len({d.uic for d in deeds}) == 14  # bir şirkete aynı gün iki işlem
    assert {d.package_type for d in deeds} >= {"New", "ForChange"}


def test_new_company_record():
    rec = record(day1(), "209053691")
    assert (rec.country, rec.registration_number, rec.legal_name, rec.legal_name_latin) == (
        "BG", "209053691", "ДИМОВ 2026", "DIMOV 2026")
    assert (rec.legal_form, rec.status, rec.status_detail) == (
        "Еднолично дружество с ограничена отговорност", "active", "N")
    assert rec.raw["legal_form_code"] == "EOOD" and rec.tax_id == "209053691"  # EIK = vergi numarası
    assert rec.incorporation_date == date(2026, 12, 7)  # UIC alanı IsNew="true": sicile ilk kayıt
    assert rec.address_full == "5000 гр. Велико Търново, ул. ОХРИД 1"
    assert rec.city == "Велико Търново"
    assert officers(rec) == [("Управител", "ЦОНКО ХРИСТОВ ДИМОВ", None),
                             ("Едноличен собственик на капитала", "ЦОНКО ХРИСТОВ ДИМОВ", 100.0)]
    o = rec.officers[0]
    assert o.name_latin == "TSONKO HRISTOV DIMOV" and o.is_legal_entity is False
    assert o.person_key == "BG:cd97b41762a82907f584a759e543fab24551bc6eea38b26924dbbd758bd37cd3"  # kaynaktaki hash
    assert rec.officers[1].person_key == o.person_key  # aynı kişi: iki rolde aynı anahtar
    assert rec.source_name == bp.SOURCE_NAME and rec.raw["capital_currency"] == "EUR"
    assert [a.type for a in rec.announcements] == ["Актуален дружествен договор/учредителен акт/устав"]


def test_erase_and_full_list_replacement():
    st = day1()
    # Ortaklı şirketten tek ortaklıya: Partners Erase + SoleCapitalOwner Add
    assert [r for r, _, _ in officers(record(st, "205188241"))] == ["Управител", "Едноличен собственик на капитала"]
    # "Managers Add" yeni listenin tamamı: listede yalnız 2014'ten kalan eski kayıt var
    assert officers(record(st, "202920316")) == [("Управител", "Мартин Атанасов Янков", None)]


def test_partner_shares_from_capital():
    rec = record(day1(), "825383087")  # sermaye 2500 EUR; paylar 700 + 700 + 1100
    assert [o.share_percent for o in rec.officers] == [28.0, 28.0, 44.0]
    assert rec.officers[2].raw["share"] == "1100.00"


def test_partner_shares_with_capital_converted_to_euro():
    # Sermaye avroya geçişte avro olarak yeniden yazılmış, paylar 2021 dosyasından (para birimi yazılmamış: lev)
    st = bp.CompanyState(uic="1", name="Х")
    st.fields[(bp.MAIN, "", "Funds")] = bp.FieldChange(bp.MAIN, "", "Funds", "Add", "n", None,
                                                        {"amount": "5112.92", "currency": "EUR"})
    st.fields[(bp.MAIN, "", "Partners")] = bp.FieldChange(bp.MAIN, "", "Partners", "Add", "n", None, {"people": [
        {"name": "А", "share": "7000.00", "share_currency": None},
        {"name": "Б", "share": "3000.00", "share_currency": None},
        {"name": "В", "share": "99999.00", "share_currency": None},  # sermayeden büyük: oran yazılmaz
    ]})
    assert [o.share_percent for o in bp.to_record(st).officers] == [70.0, 30.0, None]
    # Sermaye de levse (eski dosya, euro="0") oran doğrudan
    st.fields[(bp.MAIN, "", "Funds")].value.update(amount="10000.00", currency="BGN")
    assert [o.share_percent for o in bp.to_record(st).officers][:2] == [70.0, 30.0]


def test_share_percent_rounding_and_inconsistent_shares():
    # 2 lev sermaye avroya 1,02 € diye yuvarlanmış; tek ortağın 2 levlik payı %100 sayılır (yuvarlama farkı)
    assert bp._share_percent(2.0, "BGN", 1.02, "EUR") == 100.0
    assert bp._share_percent(1.0, "BGN", 1.02, "EUR") == 50.1267
    # Aynı para biriminde pay sermayeden büyükse oran yazılmaz
    assert bp._share_percent(100.01, "EUR", 100.0, "EUR") is None
    assert bp._share_percent(100.0, "EUR", 100.0, "EUR") == 100.0
    # Avroya çevrilince yuvarlamayla açıklanamayacak kadar büyükse de yazılmaz
    assert bp._share_percent(3.0, "BGN", 1.02, "EUR") is None


def test_statuses():
    st = day1()
    assert record(st, "202738630").status == "dissolved"   # DeedStatus C + AddemptionOfTrader
    assert record(st, "814201195").status == "dissolved"   # DeedStatus L (tek tacir siliniyor)
    liq = record(st, "207916318")
    assert liq.status == "liquidation" and officers(liq)[0][0] == "Ликвидатор"
    bankrupt = record(st, "200731861")
    assert bankrupt.status == "bankruptcy"
    assert bankrupt.raw["last_proceeding_events"]["Bankruptcy"]["event"] == "ReOpenProceedings"


def test_other_roles():
    st = day1()
    assert officers(record(st, "209055021")) == [("Едноличен търговец", "Дженифър Александрова Стоилкова", None)]
    assert officers(record(st, "205373934"))[0][0] == "Прокурист"
    assert officers(record(st, "203574970"))[0][0] == "Действителен собственик"
    board = [r for r, _, _ in officers(record(st, "209054407"))]
    assert board.count("Член на съвета на директорите") == 3
    chitalishte = record(st, "000404060")  # читалище: sicildeki görev adı rol olarak alınır
    assert ("Председател", "Людмила Иванова Банчева", None) in officers(chitalishte)
    assert chitalishte.city == "Божурлук"  # "с." (köy) öneki şehir adından atılır


def test_annual_reports_become_announcements():
    rec = record(day1(), "202299133")
    titles = [a.title for a in rec.announcements]
    assert "Годишен финансов отчет 2022" in titles
    assert all(a.external_id and a.announcement_date == date(2026, 12, 7) for a in rec.announcements)


def test_replay_next_day_applies_changes_on_top():
    st = day1()
    bp.replay(bp.iter_deeds(DAY2), st)
    dimov = record(st, "209053691")
    assert dimov.address_full == "1164 гр. София, р-н Лозенец, бул. Черни връх 25, ет. 3"
    assert dimov.city == "София"
    # Yöneticiler yeni listeyle değişti; değişmeyen alan (tek ortak) önceki günden kaldı
    assert officers(dimov) == [("Управител", "ИВАН ПЕТРОВ", None),
                               ("Едноличен собственик на капитала", "ЦОНКО ХРИСТОВ ДИМОВ", 100.0)]
    assert dimov.incorporation_date == date(2026, 12, 7)
    assert record(st, "205188241").status == "dissolved"
    stopped = record(st, "207916318")  # tasfiye durduruldu, tasfiye memuru silindi
    assert stopped.status == "active" and stopped.officers == []
    assert st["209053691"].deeds == 2


def test_legal_form_names():
    st = day1()
    assert record(st, "000404060").legal_form == "Народно читалище"   # kod CC
    assert record(st, "814201195").legal_form == "Едноличен търговец"  # kod ET
    unknown = bp.CompanyState(uic="123456789", name="ТРАНСИНВЕСТМЪНТ", legal_form_code="IAD", status_code="N")
    assert bp.to_record(unknown).legal_form == "IAD"  # anlamı doğrulanamayan kod olduğu gibi


def test_state_survives_json_round_trip():
    import json

    st = day1()
    bp.replay(bp.iter_deeds(DAY2), st)
    for uic, state in st.items():
        state.last_resource = "abc"
        again = bp.CompanyState.from_json(json.loads(json.dumps(state.to_json(), ensure_ascii=False)))
        assert bp.to_record(again) == bp.to_record(state), uic
    assert bp.to_record(st["209053691"]).source_url == "https://data.egov.bg/data/resourceView/abc"
