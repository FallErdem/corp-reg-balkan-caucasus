"""Dışa aktarma: yapay kayıtlarla. Kaynaklara istek atılmaz."""

import csv
import json
from datetime import date, datetime, timedelta, timezone

from typer.testing import CliRunner

import corpreg.cli as cli
from corpreg import export as exporting
from corpreg.records import CompanyRecord, FinancialRecord, OfficerRecord
from corpreg.upsert import apply_batch

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def rec(reg, country="GE", **kw) -> CompanyRecord:
    base = dict(country=country, registration_number=reg, legal_name=f"შპს {reg}", legal_name_latin=f"Shps {reg}",
                status="active", source_name="test")
    return CompanyRecord(**{**base, **kw})


def load(sf, records, now=NOW):
    with sf() as s:
        apply_batch(s, records, now)
        s.commit()


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_sample_is_fixed_mixed_and_includes_history(session_factory, tmp_path):
    load(session_factory, [rec(f"2000000{i:02d}") for i in range(30)])
    load(session_factory, [rec("200000007", status="inactive")], NOW + timedelta(days=1))  # geçmiş oluşur
    with session_factory() as s:
        first = exporting.sample_ids(s, "GE", 10)
        assert exporting.sample_ids(s, "GE", 10) == first  # her çalıştırmada aynı
        assert first == sorted(first) and len(first) == 10
        assert "GE:200000007" in first  # geçmişi olan kayıt bilerek eklenir
        assert first != [f"GE:2000000{i:02d}" for i in range(10)]  # "ilk 10" değil, karışık

        result = exporting.export_country(s, "GE", tmp_path, 10)
    assert (result.companies, result.with_history) == (10, 1)
    docs = {d["record_id"]: d for d in read_jsonl(result.jsonl_path)}
    (old,) = docs["GE:200000007"]["history"]
    assert old["snapshot"]["status"] == "active" and "status" in old["changed_fields"]
    assert docs["GE:200000007"]["status"] == "inactive"


def test_jsonl_nests_related_records_and_csv_has_company_fields(session_factory, tmp_path):
    load(session_factory, [rec(
        "200000001", incorporation_date=date(2001, 2, 3), tax_id="200000001", raw={"Legal_Code": "200000001"},
        officers=[OfficerRecord(name="გიორგი", name_latin="Giorgi", role="დირექტორი", share_percent=33.33)],
        financials=[FinancialRecord(year=2025, currency="GEL", revenue=1500, employees=4)],
    )])
    with session_factory() as s:
        result = exporting.export_country(s, "GE", tmp_path, 100)
    (doc,) = read_jsonl(result.jsonl_path)
    assert doc["incorporation_date"] == "2001-02-03" and doc["raw"] == {"Legal_Code": "200000001"}
    assert doc["officers"][0] | {"raw": None} == {
        "name": "გიორგი", "name_latin": "Giorgi", "role": "დირექტორი", "is_legal_entity": None, "person_key": None,
        "share_percent": 33.33, "start_date": None, "end_date": None, "raw": None}
    assert doc["financials"][0]["revenue"] == 1500 and doc["financials"][0]["year"] == 2025
    assert doc["announcements"] == [] and doc["history"] == []
    assert "გიორგი" in result.jsonl_path.read_text(encoding="utf-8")  # \u kaçışı yok, okunur

    raw_csv = result.csv_path.read_bytes()
    assert raw_csv.startswith(b"\xef\xbb\xbf")  # Excel için BOM
    (row,) = csv.DictReader(raw_csv.decode("utf-8-sig").splitlines())
    assert list(row) == exporting.COMPANY_FIELDS
    assert row["legal_name"] == "შპს 200000001" and row["missing_since"] == ""


def test_limit_zero_exports_everything_in_batches(session_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(exporting, "BATCH_SIZE", 2)
    load(session_factory, [rec(f"2000000{i:02d}") for i in range(5)] + [rec("12345678", country="RS")])
    with session_factory() as s:
        result = exporting.export_country(s, "GE", tmp_path, 0)
    assert result.jsonl_path.name == "GE_full.jsonl"
    assert [d["record_id"] for d in read_jsonl(result.jsonl_path)] == [f"GE:2000000{i:02d}" for i in range(5)]


def test_cli_exports_each_country_and_skips_empty(session_factory, tmp_path, monkeypatch):
    load(session_factory, [rec("200000001")])
    monkeypatch.setattr(cli, "_session_factory", lambda: session_factory)
    out = CliRunner().invoke(cli.app, ["export", "-o", str(tmp_path)])
    assert out.exit_code == 0, out.output
    assert "[GE] 1 kayıt" in out.output and "[AM] veri yok" in out.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["GE_sample.csv", "GE_sample.jsonl"]


def test_cli_gzip_full_export(session_factory, tmp_path, monkeypatch):
    import gzip

    load(session_factory, [rec("200000001"), rec("200000002")])
    monkeypatch.setattr(cli, "_session_factory", lambda: session_factory)
    out = CliRunner().invoke(cli.app, ["export", "-c", "GE", "-n", "0", "--gzip", "-o", str(tmp_path)])
    assert out.exit_code == 0, out.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["GE_full.csv.gz", "GE_full.jsonl.gz"]
    with gzip.open(tmp_path / "GE_full.jsonl.gz", "rt", encoding="utf-8") as f:
        assert [json.loads(line)["registration_number"] for line in f] == ["200000001", "200000002"]
    with gzip.open(tmp_path / "GE_full.csv.gz", "rt", encoding="utf-8-sig", newline="") as f:
        assert [row["legal_name"] for row in csv.DictReader(f)] == ["შპს 200000001", "შპს 200000002"]
