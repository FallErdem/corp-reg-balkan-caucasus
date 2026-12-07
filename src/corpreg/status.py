"""`corpreg status`: ülke başına veri ve çalıştırma özeti."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from corpreg import COUNTRY_CODES
from corpreg.db.models import Checkpoint, Company, Run


def collect_status(session: Session, modules: dict[str, str]) -> list[dict]:
    """modules: ülke kodu -> modül durumu ("hazır", "henüz yok", "HATA")"""
    counts = {
        country: (total, active, missing)
        for country, total, active, missing in session.execute(
            select(
                Company.country,
                func.count(),
                func.count().filter(Company.status == "active"),
                func.count().filter(Company.missing_since.is_not(None)),
            ).group_by(Company.country)
        )
    }
    out = []
    for code in COUNTRY_CODES:
        last = session.scalars(
            select(Run).where(Run.country == code).order_by(Run.started_at.desc()).limit(1)
        ).first()
        last_success = session.scalar(
            select(func.max(Run.finished_at)).where(Run.country == code, Run.status == "success")
        )
        checkpoints = session.scalars(select(Checkpoint.task).where(Checkpoint.country == code)).all()
        total, active, missing = counts.get(code, (0, 0, 0))
        out.append(
            {
                "country": code,
                "module": modules.get(code, "henüz yok"),
                "total": total,
                "active": active,
                "missing": missing,
                "last_run": None
                if last is None
                else {
                    "mode": last.mode,
                    "status": last.status,
                    "started_at": last.started_at,
                    "finished_at": last.finished_at,
                    "inserted": last.stats.get("inserted", 0),
                    "updated": last.stats.get("updated", 0),
                    "unchanged": last.stats.get("unchanged", 0),
                    "skipped": last.stats.get("skipped", 0),
                },
                "last_success_at": last_success,
                "checkpoints": list(checkpoints),
            }
        )
    return out


def _fmt(dt: datetime | None) -> str:
    return dt.astimezone().strftime("%Y-%m-%d %H:%M") if dt else "-"


def format_status(rows: list[dict]) -> str:
    lines = [
        f"{'ÜLKE':<5}{'MODÜL':<11}{'KAYIT':>9}{'AKTİF':>9}{'GÖRÜNMEYEN':>12}  "
        f"{'SON ÇALIŞTIRMA':<17}{'DURUM':<12}{'+YENİ/~DEĞİŞEN/=AYNI/!ATLANAN':<30}{'SON BAŞARILI':<17}DEVAM EDEN TARAMA"
    ]
    for r in rows:
        lr = r["last_run"]
        if lr:
            when = _fmt(lr["started_at"]) + f" {lr['mode'][:4]}"
            counts = f"+{lr['inserted']} ~{lr['updated']} ={lr['unchanged']} !{lr['skipped']}"
            status = lr["status"]
        else:
            when, counts, status = "-", "-", "-"
        lines.append(
            f"{r['country']:<5}{r['module']:<11}{r['total']:>9}{r['active']:>9}{r['missing']:>12}  "
            f"{when:<17}{status:<12}{counts:<30}{_fmt(r['last_success_at']):<17}"
            f"{', '.join(r['checkpoints']) or '-'}"
        )
    return "\n".join(lines)
