"""Bulgaristan sicil portalı: HTML alanlarının çözümü, günlük dosya haliyle birleştirme ve istemci (internet gerekmez).

HTML örnekleri portalın gerçek cevaplarından (09.12.2026; portal_209053718.json da gerçek cevaptan kısaltıldı).
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from corpreg.config import SourceConfig
from corpreg.countries import bg_parse as bp
from corpreg.countries import bg_portal as bgp
from corpreg.http import HttpClient

FIX = Path(__file__).resolve().parent / "fixtures" / "bg"
SAMPLE = json.loads((FIX / "portal_209053718.json").read_text(encoding="utf-8"))
C = "<div class='record-container record-container--preview'><p class='field-text'>{}</p></div>"
HR = "<hr class='hr--report' />"


def field(ident, html, entry="2026-12-07T08:03:09"):
    return {"fieldIdent": ident, "htmlData": html, "fieldEntryDate": entry, "fieldEntryNumber": "x"}


# --- çözüm ---------------------------------------------------------------------------------------------------

def test_seat_with_area_floor_apartment_and_contacts():
    html = next(f["htmlData"] for f in bgp.slim(SAMPLE)["fields"] if f["fieldIdent"] == "00050")
    v = bgp.value("Seat", html)
    a = v["address"]
    assert (a["Country"], a["District"], a["Municipality"]) == ("БЪЛГАРИЯ", "Варна", "Варна")
    assert (a["Settlement"], a["PostCode"], a["Area"]) == ("гр. Варна", "9000", "р-н Аспарухово")
    assert (a["Street"], a["StreetNumber"], a["Floor"], a["Apartment"]) == ("ул. Моряшка", "23", "7", "55")
    assert a["IsForeign"] is None
    assert v["contacts"] == {"Phone": "0895003162", "EMail": "c.penchew@gmail.com", "URL": None}
    # Günlük dosyadaki adresle aynı biçimde yazılır
    assert bp.format_address(a) == "9000 гр. Варна, р-н Аспарухово, ул. Моряшка 23, ет. 7, ап. 55"
    assert bp.city_of(a["Settlement"]) == "Варна"


def test_seat_without_prefix_and_quotes():
    a = bgp.value("Seat", C.format('Country: БЪЛГАРИЯ<br/>Region: Перник, Municipality: Перник<br />'
                                   'City/Village: Перник, p.c. 2304<br/>str. Стадион &quot;Металург&quot; '))["address"]
    assert (a["Settlement"], a["PostCode"], a["Street"], a["StreetNumber"]) == ("Перник", "2304", 'Стадион "Металург"',
                                                                                None)


def test_people_partners_owner_board_and_management_body():
    partners = bgp.value("Partners", C.format("Светослав Веселинов Пенчев, Country: БЪЛГАРИЯ, Portion of shareholding: "
                                              "5.00 €") + HR + C.format("Б, Country: БЪЛГАРИЯ, Portion of shareholding: "
                                                                        "2 500.00 лв."))["people"]
    assert [(p["name"], p["share"], p["share_currency"], p["indent"]) for p in partners] == [
        ("Светослав Веселинов Пенчев", "5.00", "EUR", None), ("Б", "2500.00", "BGN", None)]

    owner = bgp.value("SoleCapitalOwner", C.format("БЛУМЕН ЦАЙТ, UIC/PIC 202615492, Country: БЪЛГАРИЯ"))["people"][0]
    assert (owner["name"], owner["indent"], owner["indent_type"], owner["country"]) == (
        "БЛУМЕН ЦАЙТ", "202615492", "UIC", "БЪЛГАРИЯ")

    # Yönetim kurulu: ilk kutuda görev süresi yazıyor (kişi değil)
    board = bgp.value("BoardOfDirectors", C.format("Date of expiration of the mandate: 19.11.2029 y. ")
                      + C.format("НАДЕЖДА СЛАВЧЕВА МАРУДОВА, Country: БЪЛГАРИЯ") + HR
                      + C.format("ПЛАМЕН КИРИЛОВ СЕМЕРДЖИЕВ, Country: БЪЛГАРИЯ"))["people"]
    assert [p["name"] for p in board] == ["НАДЕЖДА СЛАВЧЕВА МАРУДОВА", "ПЛАМЕН КИРИЛОВ СЕМЕРДЖИЕВ"]

    # Sivil toplum kuruluşu: organın adı bir kez yazılır, bütün üyeler için geçerli
    body = bgp.value("ManagementBodies12d", C.format("manner of determination of the mandate: за срок от 4 години<br/>"
                                                     "Name of the management body: Управителен съвет<br/>")
                     + C.format("Първан Димитров Първанов, Country: БЪЛГАРИЯ") + HR
                     + C.format("Димитър Йосифов Борисов, Country: БЪЛГАРИЯ"))["people"]
    assert [(p["name"], p["body"]) for p in body] == [("Първан Димитров Първанов", "Управителен съвет"),
                                                      ("Димитър Йосифов Борисов", "Управителен съвет")]

    rep = bgp.value("Representatives103", C.format("ПЪРВАН ДИМИТРОВ ПЪРВАНОВ, Country: БЪЛГАРИЯ, "
                                                   "Position: Председател на УС"))["people"][0]
    assert rep["position"] == "Председател на УС"


def test_other_values():
    assert bgp.value("Funds", C.format("100000.00 €")) == {"amount": "100000.00", "currency": "EUR"}
    assert bgp.value("SubjectOfActivityNKID", C.format("NCEА group: 01.16<br/>class of NCEА: Отглеждане на "
                                                       "влакнодайни култури")) == {
        "code": "01.16", "text": "Отглеждане на влакнодайни култури"}
    assert bgp.value("WayOfRepresentation", C.format("otherwise:<br />заедно и поотделно")) == {
        "text": "otherwise: заедно и поотделно"}
    assert bgp.value("LegalForm", C.format("Акционерно дружество")) == {"text": "Акционерно дружество", "code": None}
    assert bgp.value("Managers", C.format("")) is None
    assert bgp.money("abc") == (None, None)


def test_slim_keeps_only_main_section():
    s = bgp.slim(SAMPLE)
    assert s["uic"] == "209053718" and s["main"] is True
    idents = [f["fieldIdent"] for f in s["fields"]]
    assert "1001AJ" not in idents and {"00050", "00070", "00190", "00310"} <= set(idents)
    tags = {c.tag for c in bgp.portal_fields(s)}
    assert {"Seat", "Managers", "Partners", "Funds", "DepositedFunds", "LegalForm", "WayOfRepresentation"} <= tags
    assert "UIC" not in tags and "Company" not in tags  # sicil numarası ve unvan günlük dosyadan/işlemden gelir


# --- birleştirme -----------------------------------------------------------------------------------------------

def _daily(tag, value, when):
    return bp.FieldChange(bp.MAIN, "", tag, "Add", "n", datetime.fromisoformat(when), value)


def test_merge_fills_missing_prefers_newer_and_drops_erased():
    st = bp.CompanyState(uic="209053718", name="Смарт Софтуер Груп", status_code="E")
    st.fields[(bp.MAIN, "", "Managers")] = _daily("Managers", {"people": [{"name": "ESKİ"}]}, "2022-01-01T10:00:00")
    st.fields[(bp.MAIN, "", "Funds")] = _daily("Funds", {"amount": "10", "currency": "EUR"}, "2026-12-07T08:03:09")
    st.fields[(bp.MAIN, "", "SoleCapitalOwner")] = _daily("SoleCapitalOwner", {"people": [{"name": "SİLİNMİŞ"}]},
                                                          "2023-05-05T10:00:00")
    st.fields[(bp.MAIN, "", "CessationOfTrade")] = _daily("CessationOfTrade", {"text": "x"}, "2026-12-10T09:00:00")
    st.fields[(bp.LIQUIDATION, "", "TermsOfLiquidation")] = _daily("TermsOfLiquidation", {"term": "t"},
                                                                    "2020-01-01T00:00:00")
    m = bgp.merge(st, bgp.slim(SAMPLE), "2026-12-09T12:00:00+00:00")

    assert m.fields[(bp.MAIN, "", "Seat")].op == "Portal"  # günlük dosyalarda yoktu
    assert m.fields[(bp.MAIN, "", "Managers")].op == "Portal"  # portaldaki daha yeni
    assert m.fields[(bp.MAIN, "", "Funds")].op == "Add"  # aynı tarih: günlük dosyadaki kalır
    assert (bp.MAIN, "", "SoleCapitalOwner") not in m.fields  # sorgudan önce yazılmış, portalda yok: silinmiş
    assert (bp.MAIN, "", "CessationOfTrade") in m.fields  # sorgudan sonra yazılmış: kalır
    assert (bp.LIQUIDATION, "", "TermsOfLiquidation") in m.fields  # portaldan alınmayan bölüm: dokunulmaz
    assert m.portal_checked == "2026-12-09T12:00:00+00:00"
    assert (bp.MAIN, "", "Seat") not in st.fields  # verilen hal değişmedi

    rec = bp.to_record(m)
    assert rec.city == "Варна" and rec.address_full.startswith("9000 гр. Варна")
    assert rec.raw["portal_url"].endswith("uic=209053718") and rec.raw["contacts"]["EMail"] == "c.penchew@gmail.com"
    partners = [o for o in rec.officers if o.raw["field"] == "Partners"]
    assert [o.share_percent for o in partners] == [50.0, 50.0]  # pay / sermaye (ikisi de avro)
    assert {o.name for o in rec.officers if o.raw["field"] == "Managers"} == {
        "Светослав Веселинов Пенчев", "Цветомир Веселинов Пенчев"}


def test_merge_keeps_daily_field_when_portal_value_cannot_be_read():
    st = bp.CompanyState(uic="1")
    st.fields[(bp.MAIN, "", "Seat")] = _daily("Seat", {"address": {"Settlement": "гр. Русе"}}, "2021-03-01T10:00:00")
    # Portal alanı gösteriyor ama değeri okunamıyor (boş): "silinmiş" sayılmaz, günlük dosyadaki kalır
    data = {"main": True, "fields": [field("00050", C.format(""), "2026-01-01T00:00:00")]}
    assert bgp.merge(st, data, "2026-12-09T12:00:00+00:00").fields[(bp.MAIN, "", "Seat")].op == "Add"


def test_portal_only_company_and_dissolved_on_portal():
    data = {"companyName": "ЯНА", "main": True, "fields": [
        field("00030", C.format("Акционерно дружество")),
        field("00270", C.format("Заличаване на търговеца")),
    ]}
    rec = bp.to_record(bgp.merge(bp.CompanyState(uic="123456789"), data, "2026-12-09T12:00:00+00:00"))
    assert rec.legal_name == "ЯНА" and rec.legal_form == "Акционерно дружество" and rec.status == "dissolved"
    assert rec.source_url == bp.PORTAL_REPORT_URL.format(uic="123456789")


def test_local_time_is_sofia_time():
    assert bgp.local_time("2026-12-09T12:00:00+00:00") == datetime(2026, 12, 9, 14, 0)  # kış: UTC+2
    assert bgp.local_time("2026-07-01T12:00:00+00:00") == datetime(2026, 7, 1, 15, 0)  # yaz: UTC+3


# --- istemci ---------------------------------------------------------------------------------------------------

class FakeEpzeu:
    def __init__(self, replies):
        self.replies = list(replies)  # (durum, gövde, başlıklar)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        status, body, headers = self.replies.pop(0)
        if isinstance(body, (dict, list)) or body is None:
            return httpx.Response(status, json=body, headers=headers)
        return httpx.Response(status, text=body, headers=headers)


def client(fake, waits=None):
    cfg = SourceConfig(requests_per_minute=4, max_retries=0)
    now = [0.0]  # sahte saat: yalnız beklerken ilerler

    def sleep(seconds):
        if waits is not None:
            waits.append(seconds)
        now[0] += seconds

    http = HttpClient(cfg, transport=httpx.MockTransport(fake), sleep=sleep, clock=lambda: now[0])
    return bgp.PortalClient(http, now=lambda: datetime(2026, 12, 9, 10, 0, 0, 123000, tzinfo=UTC))


def test_client_echoes_limiter_token_and_paces_requests():
    fake = FakeEpzeu([(200, SAMPLE, {"X-ContextLimiter-Token": "t1"}),
                      (200, SAMPLE, {"X-ContextLimiter-Token": "t2"}),
                      (200, SAMPLE, {})])
    waits: list[float] = []
    pc = client(fake, waits)
    for _ in range(3):
        assert pc.fetch("209053718")["uic"] == "209053718"
    tokens = [r.headers.get("X-ContextLimiter-Token") for r in fake.requests]
    assert tokens == [None, "t1", "t2"]  # sunucunun verdiği geri gönderilir, kendimiz üretmeyiz
    assert pc.token == "t2"  # başlık gelmeyen cevap saklananı silmez
    r = fake.requests[0]
    assert r.url.path == "/CR/api/Deeds/209053718"
    assert r.url.params["entryDate"] == "2026-12-09T10:00:00.123Z"
    assert r.url.params["loadFieldsFromAllLegalForms"] == "false"
    assert waits == [15, 15]  # dakikada 4 istek: iki istek arası 15 sn


@pytest.mark.parametrize(("status", "body", "expected"), [
    (429, "Too many", bgp.PortalBusy),
    (503, "down", bgp.PortalBusy),
    (403, "Forbidden", bgp.PortalRefused),
    (200, "<html>giriş</html>", bgp.PortalRefused),
])
def test_client_errors(status, body, expected):
    with pytest.raises(expected):
        client(FakeEpzeu([(status, body, {"content-type": "text/html"})])).fetch("209053718")


@pytest.mark.parametrize(("status", "body"), [(404, "Not found"), (400, "Bad"), (200, None), (200, {})])
def test_client_not_found(status, body):
    assert client(FakeEpzeu([(status, body, {})])).fetch("209053718") is None


def test_client_connection_error_is_busy():
    def boom(request):
        raise httpx.ConnectError("bağlantı yok", request=request)

    with pytest.raises(bgp.PortalBusy):
        client(boom).fetch("209053718")
