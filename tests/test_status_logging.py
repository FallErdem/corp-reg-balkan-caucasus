"""Ekstra 3 (status komutu) ve Ekstra 6 (log dosyası)."""

import logging
from datetime import datetime, timezone

from corpreg.db.models import Checkpoint, Company, Run
from corpreg.logging_setup import setup_logging
from corpreg.status import collect_status, format_status

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _company(reg, status=None, missing=None):
    return Company(record_id=f"RS:{reg}", country="RS", registration_number=reg, source_name="t",
                   status=status, raw={}, content_hash="x", first_seen_at=NOW, last_seen_at=NOW,
                   last_changed_at=NOW, missing_since=missing)


def test_collect_status(session_factory):
    with session_factory() as s:
        s.add_all([_company("1", "active"), _company("2", "active"), _company("3", "liquidation", NOW)])
        s.add(Run(country="RS", mode="full", status="success", started_at=NOW, finished_at=NOW,
                  stats={"inserted": 3, "unchanged": 0}))
        s.add(Checkpoint(country="GE", task="pages", state={"next_page": 7}))
        s.commit()
        rows = {r["country"]: r for r in collect_status(s, {"RS": "hazır"})}

    rs, ge = rows["RS"], rows["GE"]
    assert (rs["total"], rs["active"], rs["missing"]) == (3, 2, 1)
    assert rs["last_run"]["status"] == "success" and rs["last_run"]["inserted"] == 3
    assert rs["last_success_at"] == NOW and rs["module"] == "hazır"
    assert ge["total"] == 0 and ge["last_run"] is None and ge["checkpoints"] == ["pages"]

    text = format_status(list(rows.values()))
    assert "RS" in text and "+3" in text and "pages" in text


def test_log_file_is_written(tmp_path):
    log_file = setup_logging(tmp_path / "logs")
    logging.getLogger("corpreg.test").info("deneme satırı ğüşıöç")
    for h in logging.getLogger().handlers:
        h.flush()
    assert "deneme satırı ğüşıöç" in log_file.read_text(encoding="utf-8")


def test_unwritable_log_dir_does_not_crash(tmp_path):
    blocker = tmp_path / "dosya"
    blocker.write_text("x")
    assert setup_logging(blocker / "logs") is None  # klasör oluşturulamaz, program çalışmaya devam eder
