"""Kayıtları veritabanına yazma: yalnız yeni veya değişen kayıtlar yazılır.

Bir grup (batch) kayıt için:
- Veritabanında yoksa            -> eklenir                                  (inserted)
- Var ve content_hash aynıysa    -> yalnız last_seen_at güncellenir           (unchanged)
- Var ve content_hash farklıysa  -> eski hali company_history'ye kopyalanır,
                                    satır yeni değerlerle güncellenir         (updated)
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from corpreg.db.models import Announcement, Company, CompanyHistory, Officer
from corpreg.hashing import canonical_json, content_hash
from corpreg.records import CompanyRecord

# Şartname alanları (companies tablosundaki sıradan sütunlar)
FIELDS = (
    "country",
    "registration_number",
    "tax_id",
    "legal_name",
    "legal_name_latin",
    "legal_form",
    "status",
    "status_detail",
    "incorporation_date",
    "activity_code",
    "activity_description",
    "address_full",
    "city",
    "source_name",
    "source_url",
)
OFFICER_FIELDS = tuple(f for f in Officer.__table__.columns.keys() if f not in ("id", "record_id"))
ANNOUNCEMENT_FIELDS = tuple(
    f for f in Announcement.__table__.columns.keys() if f not in ("id", "record_id")
)


def _officers(record: CompanyRecord) -> list[Officer]:
    return [Officer(**o.model_dump(include=set(OFFICER_FIELDS))) for o in record.officers]


def _announcements(record: CompanyRecord) -> list[Announcement]:
    return [
        Announcement(**a.model_dump(include=set(ANNOUNCEMENT_FIELDS))) for a in record.announcements
    ]


def _json_safe(value):
    if isinstance(value, Decimal):
        return float(value)
    return value.isoformat() if hasattr(value, "isoformat") else value


def snapshot_of(company: Company) -> dict:
    """Veritabanındaki bir şirketin tam halini (geçmişe yazmak için) JSON'a çevirir."""
    snap = {f: _json_safe(getattr(company, f)) for f in FIELDS}
    snap["raw"] = company.raw
    snap["officers"] = [
        {f: _json_safe(getattr(o, f)) for f in OFFICER_FIELDS} for o in company.officers
    ]
    snap["announcements"] = [
        {f: _json_safe(getattr(a, f)) for f in ANNOUNCEMENT_FIELDS} for a in company.announcements
    ]
    return snap


def _changed_fields(old: dict, record: CompanyRecord) -> list[str]:
    """Eski ve yeni hal arasında hangi alanların değiştiğini listeler (geçmiş kaydı için)."""
    new = record.model_dump(mode="json")
    changed = [k for k in (*FIELDS, "raw") if old.get(k) != new.get(k)]
    for key in ("officers", "announcements"):
        if sorted(map(canonical_json, old[key])) != sorted(map(canonical_json, new[key])):
            changed.append(key)
    return changed


def apply_batch(session: Session, records: list[CompanyRecord], now: datetime) -> Counter:
    """Bir grup kaydı yazar ve istatistik döndürür. Commit'i çağıran yapar."""
    stats: Counter = Counter()
    if not records:
        return stats

    # Aynı grup içinde aynı kayıt birden fazla gelirse sonuncusu geçerli olur
    by_id: dict[str, CompanyRecord] = {}
    for r in records:
        if r.record_id in by_id:
            stats["duplicates_in_batch"] += 1
        by_id[r.record_id] = r
    hashes = {rid: content_hash(r) for rid, r in by_id.items()}

    existing = dict(
        session.execute(
            select(Company.record_id, Company.content_hash).where(
                Company.record_id.in_(list(by_id))
            )
        ).all()
    )

    unchanged = [rid for rid in by_id if rid in existing and existing[rid] == hashes[rid]]
    changed = [rid for rid in by_id if rid in existing and existing[rid] != hashes[rid]]
    new = [rid for rid in by_id if rid not in existing]

    if unchanged:
        session.execute(
            update(Company)
            .where(Company.record_id.in_(unchanged))
            .values(last_seen_at=now, missing_since=None)
        )
        stats["unchanged"] += len(unchanged)

    for rid in new:
        r = by_id[rid]
        session.add(
            Company(
                record_id=rid,
                **{f: getattr(r, f) for f in FIELDS},
                raw=r.raw,
                content_hash=hashes[rid],
                first_seen_at=now,
                last_seen_at=now,
                last_changed_at=now,
                officers=_officers(r),
                announcements=_announcements(r),
            )
        )
        stats["inserted"] += 1

    if changed:
        rows = session.scalars(
            select(Company)
            .where(Company.record_id.in_(changed))
            .options(selectinload(Company.officers), selectinload(Company.announcements))
        ).all()
        for company in rows:
            r = by_id[company.record_id]
            old = snapshot_of(company)
            session.add(
                CompanyHistory(
                    record_id=company.record_id,
                    content_hash=company.content_hash,
                    snapshot=old,
                    changed_fields=_changed_fields(old, r),
                    valid_from=company.last_changed_at,
                    valid_to=now,
                )
            )
            for f in FIELDS:
                setattr(company, f, getattr(r, f))
            company.raw = r.raw
            company.content_hash = hashes[company.record_id]
            company.last_seen_at = now
            company.last_changed_at = now
            company.missing_since = None
            company.officers = _officers(r)
            company.announcements = _announcements(r)
        stats["updated"] += len(rows)

    session.flush()
    return stats
