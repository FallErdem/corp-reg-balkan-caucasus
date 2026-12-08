"""Bir ülke modülünü çalıştırıp sonuçlarını veritabanına yazan ortak akış.

Akış:
1. Ülke için kilit alınır: aynı ülke aynı anda iki kez çalışamaz (zamanlayıcı bir çalıştırma
   bitmeden yenisini başlatırsa kaynağa iki kat istek gitmesin). Kilit alınamazsa çalıştırma
   "skipped" olarak kaydedilir. Kilit alınınca, önceki süreç beklenmedik şekilde öldüğü için
   "running" durumunda kalmış eski kayıtlar "interrupted" yapılır.
2. `runs` tablosuna "running" durumunda bir satır açılır; ülkenin checkpoint'leri okunur.
3. Modülün ürettiği kayıtlar `batch_size` kadar birikince veritabanına yazılır ve commit edilir.
   Modül bir CheckpointMark ürettiğinde, önce bekleyen kayıtlar yazılır, sonra checkpoint aynı
   işlemde kaydedilir. `final=True` olan checkpoint'ler ise ancak 4. ve 5. adımlar başarılı
   olursa kaydedilir.
4. Modül SnapshotComplete ürettiyse (kaynağın tam listesi dolaşıldı) ve çalıştırma başarılıysa,
   bu taramada görülmeyen kayıtlar `missing_since` ile işaretlenir.
5. Atlanan kayıt oranı eşiği aşarsa çalıştırma "failed" sayılır (kaynağın biçimi değişmiş olabilir).
   Kaldığı yerden devam eden taramalarda oran taramanın tamamı üzerinden hesaplanır: sayaçlar her
   checkpoint'le birlikte TOTALS_TASK'a yazılır, çalıştırma başarıyla bitince silinir. (Yoksa sonda
   başarısız olan bir taramanın ikinci denemesi yalnız son adımı yapıp sıfır kayıtla "başarılı" olurdu.)
6. `runs` satırı "success" / "failed" / "interrupted" olarak kapatılır.

Bir ülkede hata olursa yalnız o ülkenin çalıştırması "failed" olur; o ana kadar yazılan kayıtlar
ve checkpoint korunur, diğer ülkeler etkilenmez.
"""

from __future__ import annotations

import logging
import traceback
import zlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from corpreg.config import AppConfig, Settings, SourceConfig
from corpreg.countries import load_all
from corpreg.countries.base import CheckpointMark, CountryFetcher, FetchContext, SnapshotComplete
from corpreg.db.models import Checkpoint, Company, Run
from corpreg.http import HttpClient
from corpreg.records import CompanyRecord
from corpreg.upsert import apply_batch

log = logging.getLogger(__name__)

MODES = ("full", "incremental", "refresh")
MIN_RECORDS_FOR_SKIP_CHECK = 20
TOTALS_TASK = "_skip_totals"  # yarım kalan taramanın önceki çalıştırmalarındaki kayıt/atlanan sayıları


@dataclass
class RunResult:
    country: str
    mode: str
    status: str
    stats: dict
    error: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def lock_key(code: str) -> int:
    """Ülke kodundan sabit bir PostgreSQL kilit numarası üretir."""
    return zlib.crc32(f"corpreg:{code}".encode())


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


def _mark_missing(session: Session, code: str, since: datetime, cfg: SourceConfig, stats: Counter) -> None:
    """Tam taramada (since'ten beri) görülmeyen kayıtları işaretler."""
    seen = session.scalar(
        select(func.count()).where(Company.country == code, Company.last_seen_at >= since)
    )
    present_before = session.scalar(
        select(func.count()).where(Company.country == code, Company.missing_since.is_(None))
    )
    if present_before and seen < cfg.min_snapshot_ratio * present_before:
        stats["missing_marking_skipped"] = 1
        log.warning(
            "%s: taramada yalnız %d kayıt görüldü (önceki %d); kaynak yarım dönmüş olabilir, "
            "görünmeyen kayıt işaretlemesi yapılmadı",
            code, seen, present_before,
        )
        return
    result = session.execute(
        update(Company)
        .where(Company.country == code, Company.last_seen_at < since, Company.missing_since.is_(None))
        .values(missing_since=_now())
    )
    stats["marked_missing"] += result.rowcount


def _finish_run(session_factory, run_id: int, status: str, stats: Counter, error: str | None) -> None:
    with session_factory() as s:
        run = s.get(Run, run_id)
        run.status = status
        run.finished_at = _now()
        run.stats = dict(stats)
        run.error = error
        s.commit()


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

    # --- 1. kilit ---
    engine = session_factory.kw["bind"]
    lock_conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        if not lock_conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_key(code)}):
            msg = f"{code} için başka bir çalıştırma zaten devam ediyor"
            log.warning(msg)
            with session_factory() as s:
                s.add(Run(country=code, mode=mode, status="skipped", started_at=_now(),
                          finished_at=_now(), stats={}, error=msg))
                s.commit()
            return RunResult(country=code, mode=mode, status="skipped", stats={}, error=msg)
        try:
            return _run_locked(code, mode, settings, app_cfg, session_factory, ids, fetcher, http)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_key(code)})
    finally:
        lock_conn.close()


def _run_locked(code, mode, settings, app_cfg, session_factory, ids, fetcher, http) -> RunResult:
    # Temel sayaçlar sıfır olsa da istatistikte görünsün (arayüz / status için)
    stats: Counter = Counter({"fetched": 0, "inserted": 0, "updated": 0, "unchanged": 0})
    started = _now()
    with session_factory() as s:
        stale = s.execute(
            update(Run)
            .where(Run.country == code, Run.status == "running")
            .values(status="interrupted", finished_at=started,
                    error="Süreç beklenmedik şekilde sonlandı (yarım kalan çalıştırma)")
        ).rowcount
        if stale:
            log.warning("%s: yarım kalmış %d çalıştırma 'interrupted' yapıldı", code, stale)
        run = Run(country=code, mode=mode, status="running", started_at=started, stats={})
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
        cfg = app_cfg.for_country(code, settings.http_proxy_url, settings.country_proxy(code))
        own_http = http is None
        http = http or HttpClient(cfg, headers=fetcher.http_headers(settings))
        try:
            with session_factory() as s:
                checkpoints = _load_checkpoints(s, code)
            track_totals = mode != "refresh"
            prior = (checkpoints.pop(TOTALS_TASK, None) or {}) if track_totals else {}
            prior_fetched, prior_skipped = int(prior.get("fetched", 0)), int(prior.get("skipped", 0))
            ctx = FetchContext(country=code, http=http, settings=settings, config=cfg,
                               checkpoints=checkpoints, run_started_at=started)
            if mode == "full":
                items = fetcher.iter_full(ctx)
            elif mode == "incremental":
                items = fetcher.iter_incremental(ctx)
            else:
                items = fetcher.iter_by_ids(ctx, list(ids or []))

            buffer: list[CompanyRecord] = []
            snapshot_since: datetime | None = None
            final_marks: list[CheckpointMark] = []  # yalnız çalıştırma başarılı olursa kaydedilir

            def flush(mark: CheckpointMark | None = None) -> None:
                if not buffer and mark is None:
                    return
                with session_factory() as s:
                    stats.update(apply_batch(s, buffer, _now()))
                    if mark is not None:
                        _save_checkpoint(s, code, mark)
                        if track_totals and mark.state is not None:
                            totals = {"fetched": prior_fetched + stats["fetched"] + len(buffer),
                                      "skipped": prior_skipped + ctx.stats.get("skipped", 0)}
                            _save_checkpoint(s, code, CheckpointMark(TOTALS_TASK, totals))
                    s.commit()
                stats["fetched"] += len(buffer)
                buffer.clear()
                log.info("%s: %s", code, dict(stats))

            try:
                for item in items:
                    if isinstance(item, CheckpointMark) and item.final:
                        flush()
                        final_marks.append(item)
                    elif isinstance(item, CheckpointMark):
                        flush(item)
                    elif isinstance(item, SnapshotComplete):
                        flush()
                        snapshot_since = item.started_at
                    else:
                        buffer.append(item)
                        if len(buffer) >= cfg.batch_size:
                            flush()
                flush()
            finally:
                stats.update(ctx.stats)
                stats["http_requests"] = http.request_count
                if ctx.error_samples:
                    stats["error_samples"] = ctx.error_samples

            # --- 5. atlanan kayıt oranı ---
            skipped = prior_skipped + ctx.stats.get("skipped", 0)
            total = prior_fetched + stats["fetched"] + skipped
            if total >= MIN_RECORDS_FOR_SKIP_CHECK and skipped / total > cfg.max_skip_ratio:
                raise RuntimeError(
                    f"Atlanan kayıt oranı çok yüksek: {skipped}/{total} "
                    f"(eşik %{cfg.max_skip_ratio * 100:.0f}). Kaynağın biçimi değişmiş olabilir; "
                    f"run istatistiklerindeki error_samples'a bakın. Sorun giderildikten sonra taramayı "
                    f"baştan almak için bu ülkenin checkpoint'leri silinmeli "
                    f"(DELETE FROM checkpoints WHERE country = '{code}')."
                )

            # --- 4. kaynakta görünmeyen kayıtlar + başarıya bağlı checkpoint'ler (tek işlemde) ---
            if snapshot_since is not None or final_marks or track_totals:
                with session_factory() as s:
                    if snapshot_since is not None:
                        _mark_missing(s, code, snapshot_since, cfg, stats)
                    for mark in final_marks:
                        _save_checkpoint(s, code, mark)
                    if track_totals:
                        _save_checkpoint(s, code, CheckpointMark(TOTALS_TASK, None))
                    s.commit()
        finally:
            if own_http:
                http.close()
    except KeyboardInterrupt:
        # Ctrl+C ya da SIGTERM (docker stop): kayıtlar ve checkpoint korunur;
        # bir sonraki çalıştırma kaldığı yerden devam eder
        interrupted = True
        error = "Durduruldu (Ctrl+C ya da docker stop)"
    except Exception as e:  # noqa: BLE001 - hata run kaydına yazılır, çağıran karar verir
        error = f"{e!r}\n{traceback.format_exc()}"
        log.error("%s çalıştırması başarısız: %r", code, e)

    status = "interrupted" if interrupted else ("failed" if error else "success")
    _finish_run(session_factory, run_id, status, stats, error)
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
