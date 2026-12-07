"""Bir ülke modülünü çalıştırıp sonuçlarını veritabanına yazan ortak akış.

Akış:
1. `runs` tablosuna "running" durumunda bir satır açılır.
2. Ülkenin checkpoint'leri okunur ve modüle verilir.
3. Modülün ürettiği kayıtlar `batch_size` kadar birikince veritabanına yazılır ve commit edilir.
   Modül bir CheckpointMark ürettiğinde, önce bekleyen kayıtlar yazılır, sonra checkpoint aynı
   işlemde kaydedilir.
4. Sonunda `runs` satırı "success" (ya da hata varsa "failed") olarak kapatılır.

Bir ülkede hata olursa yalnız o ülkenin çalıştırması "failed" olur; o ana kadar yazılan kayıtlar
ve checkpoint korunur, diğer ülkeler etkilenmez.
"""

from __future__ import annotations

import logging
import traceback
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from corpreg.config import AppConfig, Settings
from corpreg.countries import load_all
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext
from corpreg.db.models import Checkpoint, Run
from corpreg.http import HttpClient
from corpreg.records import CompanyRecord
from corpreg.upsert import apply_batch

log = logging.getLogger(__name__)

MODES = ("full", "incremental", "refresh")


@dataclass
class RunResult:
    country: str
    mode: str
    status: str
    stats: dict
    error: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _save_checkpoint(session: Session, country: str, mark: CheckpointMark) -> None:
    if mark.state is None:
        session.execute(
            delete(Checkpoint).where(Checkpoint.country == country, Checkpoint.task == mark.task)
        )
        return
    stmt = pg_insert(Checkpoint).values(country=country, task=mark.task, state=mark.state)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Checkpoint.country, Checkpoint.task],
        set_={"state": stmt.excluded.state, "updated_at": _now()},
    )
    session.execute(stmt)


def _load_checkpoints(session: Session, country: str) -> dict[str, dict]:
    rows = session.execute(
        select(Checkpoint.task, Checkpoint.state).where(Checkpoint.country == country)
    ).all()
    return {task: state for task, state in rows}


def run_country(
    code: str,
    mode: str,
    settings: Settings,
    app_cfg: AppConfig,
    session_factory: sessionmaker[Session],
    *,
    ids: Iterable[str] | None = None,
    fetcher: CountryFetcher | None = None,
    http: HttpClient | None = None,
) -> RunResult:
    if mode not in MODES:
        raise ValueError(f"geçersiz mod: {mode}")

    stats: Counter = Counter()
    with session_factory() as s:
        run = Run(country=code, mode=mode, status="running", started_at=_now(), stats={})
        s.add(run)
        s.commit()
        run_id = run.id

    error: str | None = None
    interrupted = False
    try:
        if fetcher is None:
            registry = load_all()
            if code not in registry:
                raise RuntimeError(f"{code} için ülke modülü henüz yok")
            fetcher = registry[code]()
        cfg = app_cfg.for_country(code, settings.http_proxy_url)
        own_http = http is None
        http = http or HttpClient(cfg, headers=fetcher.http_headers(settings))
        try:
            with session_factory() as s:
                checkpoints = _load_checkpoints(s, code)
            ctx = FetchContext(
                country=code, http=http, settings=settings, config=cfg, checkpoints=checkpoints
            )
            if mode == "full":
                items = fetcher.iter_full(ctx)
            elif mode == "incremental":
                items = fetcher.iter_incremental(ctx)
            else:
                items = fetcher.iter_by_ids(ctx, list(ids or []))

            buffer: list[CompanyRecord] = []

            def flush(mark: CheckpointMark | None = None) -> None:
                if not buffer and mark is None:
                    return
                with session_factory() as s:
                    stats.update(apply_batch(s, buffer, _now()))
                    if mark is not None:
                        _save_checkpoint(s, code, mark)
                    s.commit()
                stats["fetched"] += len(buffer)
                buffer.clear()
                log.info("%s: %s", code, dict(stats))

            for item in items:
                if isinstance(item, CheckpointMark):
                    flush(item)
                else:
                    buffer.append(item)
                    if len(buffer) >= cfg.batch_size:
                        flush()
            flush()
            stats.update(ctx.stats)
            stats["http_requests"] = http.request_count
        finally:
            if own_http:
                http.close()
    except KeyboardInterrupt:
        # Ctrl+C: kayıtlar ve checkpoint korunur; bir sonraki çalıştırma kaldığı yerden devam eder
        interrupted = True
        error = "Kullanıcı tarafından durduruldu (Ctrl+C)"
    except Exception as e:  # noqa: BLE001 - hata run kaydına yazılır, çağıran karar verir
        error = f"{e!r}\n{traceback.format_exc()}"
        log.error("%s çalıştırması başarısız: %r", code, e)

    status = "interrupted" if interrupted else ("failed" if error else "success")
    with session_factory() as s:
        run = s.get(Run, run_id)
        run.status = status
        run.finished_at = _now()
        run.stats = dict(stats)
        run.error = error
        s.commit()
    if interrupted:
        raise KeyboardInterrupt
    return RunResult(country=code, mode=mode, status=status, stats=dict(stats), error=error)


def run_many(
    codes: Iterable[str],
    mode: str,
    settings: Settings,
    app_cfg: AppConfig,
    session_factory: sessionmaker[Session],
) -> list[RunResult]:
    """Ülkeleri sırayla çalıştırır; biri başarısız olsa da diğerlerine devam eder."""
    return [run_country(c, mode, settings, app_cfg, session_factory) for c in codes]
