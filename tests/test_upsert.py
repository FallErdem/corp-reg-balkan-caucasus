from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from corpreg.db.models import Company, CompanyHistory, Officer
from corpreg.records import CompanyRecord, OfficerRecord
from corpreg.upsert import apply_batch

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def rec(reg="1", **kw) -> CompanyRecord:
    base = dict(country="RS", registration_number=reg, legal_name="Firma", source_name="APR",
                officers=[OfficerRecord(name="Ana", share_percent=50)])
    return CompanyRecord(**(base | kw))


def write(sf, records, now):
    with sf() as s:
        stats = apply_batch(s, records, now)
        s.commit()
    return stats


def test_insert_then_unchanged(session_factory):
    assert write(session_factory, [rec("1"), rec("2")], T0)["inserted"] == 2

    later = T0 + timedelta(days=7)
    stats = write(session_factory, [rec("1"), rec("2")], later)
    assert stats["unchanged"] == 2 and stats["inserted"] == 0 and stats["updated"] == 0

    with session_factory() as s:
        c = s.get(Company, "RS:1")
        assert c.first_seen_at == T0 and c.last_changed_at == T0 and c.last_seen_at == later
        assert s.scalar(select(func.count()).select_from(CompanyHistory)) == 0


def test_change_writes_history_and_replaces_officers(session_factory):
    write(session_factory, [rec("1")], T0)
    later = T0 + timedelta(days=30)
    changed = rec("1", legal_name="Yeni Ad", officers=[OfficerRecord(name="Veli")])
    assert write(session_factory, [changed], later)["updated"] == 1

    with session_factory() as s:
        c = s.get(Company, "RS:1")
        assert c.legal_name == "Yeni Ad" and c.last_changed_at == later
        assert [o.name for o in c.officers] == ["Veli"]
        assert s.scalar(select(func.count()).select_from(Officer)) == 1

        h = s.scalars(select(CompanyHistory)).one()
        assert h.snapshot["legal_name"] == "Firma"
        assert h.snapshot["officers"][0]["name"] == "Ana"
        assert set(h.changed_fields) == {"legal_name", "officers"}
        assert h.valid_from == T0 and h.valid_to == later


def test_numeric_share_does_not_cause_false_change(session_factory):
    # share_percent veritabanında Numeric saklanır; tekrar gelince "değişti" sayılmamalı
    write(session_factory, [rec("1")], T0)
    assert write(session_factory, [rec("1")], T0 + timedelta(days=1))["unchanged"] == 1


def test_duplicates_in_batch_last_wins(session_factory):
    stats = write(session_factory, [rec("1", legal_name="A"), rec("1", legal_name="B")], T0)
    assert stats["inserted"] == 1 and stats["duplicates_in_batch"] == 1
    with session_factory() as s:
        assert s.get(Company, "RS:1").legal_name == "B"


def test_utf8_scripts_roundtrip(session_factory):
    names = ["ΕΛΛΗΝΙΚΗ Α.Ε.", "ПОШТА СРБИЈЕ", "ЕВРОПАЛЕ 2017", "შპს სილქნეტი", "«ՅՈՒՔՈՄ» ՓԲԸ"]
    write(session_factory, [rec(str(i), legal_name=n) for i, n in enumerate(names)], T0)
    with session_factory() as s:
        assert [s.get(Company, f"RS:{i}").legal_name for i in range(5)] == names


def test_financials_merge_by_year(session_factory):
    from corpreg.db.models import Financial
    from corpreg.records import FinancialRecord

    def with_fin(*fins):
        return rec("1", officers=[], financials=list(fins))

    write(session_factory, [with_fin(FinancialRecord(year=2025, revenue=100, currency="RSD"))], T0)
    # kaynak artık yalnız 2026'yı veriyor -> 2025 korunmalı
    write(session_factory, [with_fin(FinancialRecord(year=2026, revenue=120, currency="RSD"))], T0 + timedelta(days=30))
    # 2026 düzeltildi -> aynı satır güncellenmeli, yeni satır açılmamalı
    stats = write(session_factory, [with_fin(FinancialRecord(year=2026, revenue=125, currency="RSD"))], T0 + timedelta(days=60))
    assert stats["updated"] == 1
    with session_factory() as s:
        rows = s.scalars(select(Financial).order_by(Financial.year)).all()
        assert [(f.year, float(f.revenue)) for f in rows] == [(2025, 100), (2026, 125)]
        last = s.scalars(select(CompanyHistory).order_by(CompanyHistory.id.desc())).first()
        assert last.changed_fields == ["financials"]
