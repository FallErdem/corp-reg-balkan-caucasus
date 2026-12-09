"""Veritabanındaki kayıtları dosyaya aktarır. Kaynaklara istek atmaz, veritabanına yazmaz.

Her ülke için iki dosya yazılır:
  <ÜLKE>_sample.jsonl / <ÜLKE>_full.jsonl : bir satır bir şirket; yöneticiler/ortaklar, ilanlar, finansallar,
                                          değişiklik geçmişi ve kaynağın ham kaydı (raw) iç içe
  <ÜLKE>_sample.csv   / <ÜLKE>_full.csv   : yalnız şirket alanları (Excel'de açılsın diye UTF-8 BOM'lu)

Örnek (limit > 0): kayıtlar kayıt numarasının md5 özetine göre sıralanıp seçilir. Böylece her çalıştırmada
aynı kayıtlar gelir ama eski/yeni, aktif/pasif karışık olur. Örneğin ~%10'u değişiklik geçmişi olan
kayıtlardan seçilir (varsa), company_history örnekte görünsün diye.
"""

from __future__ import annotations

import csv
import gzip
import json
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from corpreg.db.models import Company, CompanyHistory

BATCH_SIZE = 1000
HISTORY_SHARE = 0.1

COMPANY_FIELDS = [
    "record_id", "country", "registration_number", "tax_id", "legal_name", "legal_name_latin", "legal_form",
    "status", "status_detail", "incorporation_date", "activity_code", "activity_scheme", "activity_description",
    "address_full", "city", "source_name", "source_url", "first_seen_at", "last_seen_at", "last_changed_at",
    "missing_since",
]
OFFICER_FIELDS = ["name", "name_latin", "role", "is_legal_entity", "person_key", "share_percent", "start_date",
                  "end_date", "raw"]
ANNOUNCEMENT_FIELDS = ["announcement_date", "type", "title", "url", "external_id", "raw"]
FINANCIAL_FIELDS = ["year", "currency", "unit_multiplier", "total_assets", "equity", "loss", "revenue",
                    "net_profit", "net_loss", "employees", "raw"]


@dataclass
class ExportResult:
    country: str
    companies: int
    with_history: int
    jsonl_path: Path
    csv_path: Path


def _plain(value):
    """JSON/CSV'ye yazılabilir değer: tarih ISO metni, Decimal tam sayıysa int, değilse float."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _fields(obj, names: list[str]) -> dict:
    return {n: _plain(getattr(obj, n)) for n in names}


def sample_ids(session: Session, country: str, limit: int) -> list[str]:
    """Sabit, karışık örnek: önce geçmişi olan kayıtlardan ~%10, kalanı diğerlerinden; kayıt numarasına göre sıralı."""
    with_history = session.scalars(text(
        "SELECT c.record_id FROM companies c WHERE c.country = :c "
        "AND EXISTS (SELECT 1 FROM company_history h WHERE h.record_id = c.record_id) "
        "ORDER BY md5(c.record_id) LIMIT :n"), {"c": country, "n": max(1, int(limit * HISTORY_SHARE))}).all()
    rest = session.scalars(text(
        "SELECT record_id FROM companies WHERE country = :c AND NOT (record_id = ANY(:skip)) "
        "ORDER BY md5(record_id) LIMIT :n"), {"c": country, "skip": list(with_history),
                                              "n": limit - len(with_history)}).all()
    return sorted([*with_history, *rest])


def _batches(session: Session, country: str, ids: list[str] | None) -> Iterator[list[Company]]:
    """Şirketleri ilişkili kayıtlarıyla 1000'erli gruplar halinde verir (tüm veri belleğe alınmaz)."""
    query = select(Company).options(
        selectinload(Company.officers), selectinload(Company.announcements), selectinload(Company.financials)
    ).order_by(Company.record_id).limit(BATCH_SIZE)
    if ids is not None:
        for i in range(0, len(ids), BATCH_SIZE):
            yield list(session.scalars(query.where(Company.record_id.in_(ids[i:i + BATCH_SIZE]))))
            session.expunge_all()
        return
    last = ""
    while True:
        batch = list(session.scalars(query.where(Company.country == country, Company.record_id > last)))
        if not batch:
            return
        yield batch
        last = batch[-1].record_id
        session.expunge_all()


def _history(session: Session, record_ids: list[str]) -> dict[str, list[dict]]:
    rows = session.scalars(select(CompanyHistory).where(CompanyHistory.record_id.in_(record_ids))
                           .order_by(CompanyHistory.record_id, CompanyHistory.valid_from))
    out: dict[str, list[dict]] = defaultdict(list)
    for h in rows:
        out[h.record_id].append({"valid_from": _plain(h.valid_from), "valid_to": _plain(h.valid_to),
                                 "changed_fields": h.changed_fields, "snapshot": h.snapshot})
    return out


def company_document(company: Company, history: list[dict]) -> dict:
    """Bir şirketin JSONL satırı: şirket alanları + iç içe ilişkili kayıtlar + kaynağın ham kaydı."""
    officers = sorted(company.officers, key=lambda o: o.id)
    announcements = sorted(company.announcements, key=lambda a: a.id)
    return {
        **_fields(company, COMPANY_FIELDS),
        "officers": [_fields(o, OFFICER_FIELDS) for o in officers],
        "announcements": [_fields(a, ANNOUNCEMENT_FIELDS) for a in announcements],
        "financials": [_fields(f, FINANCIAL_FIELDS) for f in company.financials],
        "history": history,
        "raw": company.raw,
    }


def _open_text(path: Path, compress: bool, encoding: str, newline: str):
    if compress:
        return gzip.open(path, "wt", encoding=encoding, newline=newline)
    return path.open("w", encoding=encoding, newline=newline)


def export_country(session: Session, country: str, out_dir: Path, limit: int,
                   compress: bool = False) -> ExportResult | None:
    """Bir ülkeyi dışa aktarır; ülkede kayıt yoksa None. limit=0: tüm kayıtlar. compress: gzip (.gz)."""
    if session.scalar(text("SELECT 1 FROM companies WHERE country = :c LIMIT 1"), {"c": country}) is None:
        return None
    ids = sample_ids(session, country, limit) if limit > 0 else None
    kind = "sample" if limit > 0 else "full"
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = ".gz" if compress else ""
    jsonl_path, csv_path = out_dir / f"{country}_{kind}.jsonl{ext}", out_dir / f"{country}_{kind}.csv{ext}"
    count = with_history = 0
    with _open_text(jsonl_path, compress, "utf-8", "\n") as fj, \
            _open_text(csv_path, compress, "utf-8-sig", "") as fc:
        writer = csv.DictWriter(fc, fieldnames=COMPANY_FIELDS)
        writer.writeheader()
        for batch in _batches(session, country, ids):
            history = _history(session, [c.record_id for c in batch])
            for company in batch:
                doc = company_document(company, history.get(company.record_id, []))
                fj.write(json.dumps(doc, ensure_ascii=False, default=_plain) + "\n")
                writer.writerow({k: doc[k] for k in COMPANY_FIELDS})
                count += 1
                with_history += bool(doc["history"])
    return ExportResult(country, count, with_history, jsonl_path, csv_path)
