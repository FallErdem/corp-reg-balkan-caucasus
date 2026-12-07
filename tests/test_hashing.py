from corpreg.hashing import content_hash, strip_keys
from corpreg.records import CompanyRecord, OfficerRecord


def make(**kw) -> CompanyRecord:
    base = dict(country="RS", registration_number="07461429", legal_name="ПОШТА", source_name="APR")
    return CompanyRecord(**(base | kw))


def test_same_content_same_hash():
    assert content_hash(make()) == content_hash(make())


def test_field_change_changes_hash():
    assert content_hash(make()) != content_hash(make(legal_name="ДРУГО"))


def test_officer_order_does_not_matter():
    a, b = OfficerRecord(name="A"), OfficerRecord(name="B")
    assert content_hash(make(officers=[a, b])) == content_hash(make(officers=[b, a]))


def test_raw_change_changes_hash():
    assert content_hash(make(raw={"x": 1})) != content_hash(make(raw={"x": 2}))


def test_strip_keys_nested():
    data = {"entryDate": "now", "a": [{"entryDate": "now", "b": 1}], "c": {"entryDate": 1, "d": 2}}
    assert strip_keys(data, {"entryDate"}) == {"a": [{"b": 1}], "c": {"d": 2}}


def test_record_id_and_validation():
    assert make(registration_number=" 123 ").record_id == "RS:123"
    import pytest

    with pytest.raises(ValueError):
        make(status="yasak-durum")


def test_nul_chars_and_whitespace_are_cleaned():
    r = make(legal_name="  ABC\x00 ", city="   ", raw={"ad": "x\x00y", "l": ["\x00"]},
             officers=[OfficerRecord(name=" Ana\x00 ")])
    assert r.legal_name == "ABC"
    assert r.city is None
    assert r.raw == {"ad": "xy", "l": [""]}  # raw yalnız NUL'dan temizlenir, başka değişmez
    assert r.officers[0].name == "Ana"
