"""Komut satırı arayüzü: `corpreg --help`"""

from __future__ import annotations

import signal
from enum import Enum
from pathlib import Path

import typer

from corpreg import COUNTRY_CODES
from corpreg.config import get_settings, load_app_config
from corpreg.countries import LOAD_ERRORS, load_all
from corpreg.db.session import make_engine, make_session_factory, upgrade_schema
from corpreg.logging_setup import setup_logging
from corpreg.runner import run_country, run_many
from corpreg.status import collect_status, format_status
from corpreg import export as exporting
from corpreg import validate as validation

app = typer.Typer(help="Balkanlar ve Kafkasya ticaret sicili toplayıcısı", no_args_is_help=True)

CountryChoice = Enum("CountryChoice", {c: c for c in (*COUNTRY_CODES, "ALL")}, type=str)
SingleCountry = Enum("SingleCountry", {c: c for c in COUNTRY_CODES}, type=str)


class Mode(str, Enum):
    full = "full"
    incremental = "incremental"


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Ayrıntılı log")) -> None:
    setup_logging(get_settings().log_dir, verbose)


def _session_factory():
    return make_session_factory(make_engine(get_settings().db_url))


def _stop_cleanly_on_sigterm() -> None:
    """`docker stop` / `kill` (SIGTERM) gelince Ctrl+C gibi davranır.

    Böylece çalıştırma "interrupted" olarak kapatılır, yazılan kayıtlar ve checkpoint korunur.
    (Docker'da program 1 numaralı süreçtir; işleyici yoksa sinyali yok sayar ve Docker 10 sn
    sonra programı zorla öldürür.)
    """
    signal.signal(signal.SIGTERM, signal.default_int_handler)


def _select_countries(requested: str) -> tuple[list[str], list[str]]:
    """Çalıştırılacak ve modülü henüz olmadığı için atlanacak ülkeleri ayırır.

    Modülü yüklenirken hata veren ülke atlanmaz: çalıştırılır ki hata "failed" olarak görünsün.
    """
    registry = load_all()
    codes = list(COUNTRY_CODES) if requested == "ALL" else [requested]
    runnable = [c for c in codes if c in registry or c in LOAD_ERRORS]
    missing = [c for c in codes if c not in runnable]
    return runnable, missing


def _print_results(results) -> int:
    failed = 0
    for r in results:
        typer.echo(f"[{r.country}] {r.mode}: {r.status}  {r.stats}")
        if r.error:
            failed += 1
            typer.echo(f"    hata: {r.error.splitlines()[0]}", err=True)
    return 1 if failed else 0


@app.command("init-db")
def init_db() -> None:
    """Veritabanı tablolarını oluşturur / günceller."""
    upgrade_schema(get_settings().db_url)
    typer.echo("Veritabanı şeması güncel.")


@app.command()
def countries() -> None:
    """Desteklenen ülkeleri ve modül durumlarını listeler."""
    registry = load_all()
    for code in COUNTRY_CODES:
        if code in registry:
            typer.echo(f"{code}  hazır      {registry[code].source_name}")
        elif code in LOAD_ERRORS:
            typer.echo(f"{code}  HATA       {LOAD_ERRORS[code]}")
        else:
            typer.echo(f"{code}  henüz yok")


@app.command()
def status() -> None:
    """Ülke başına kayıt sayıları, son çalıştırma ve devam eden taramaları gösterir."""
    registry = load_all()
    modules = {
        c: "hazır" if c in registry else ("HATA" if c in LOAD_ERRORS else "henüz yok")
        for c in COUNTRY_CODES
    }
    with _session_factory()() as s:
        typer.echo(format_status(collect_status(s, modules)))


def _read_ids(file: Path) -> list[str]:
    # utf-8-sig: Windows'ta kaydedilen dosyaların başındaki BOM ilk numaraya yapışmasın
    return [line.strip() for line in file.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _refresh(country: str, file: Path) -> None:
    """Dosyadaki kayıt numaralarını kaynaktan anında tazeler (run --refresh-ids ve refresh-ids ortak yolu)."""
    if country == "ALL":
        typer.echo("--refresh-ids için tek bir ülke seçin (ör. --country GE)", err=True)
        raise typer.Exit(2)
    ids = _read_ids(file)
    codes, _ = _select_countries(country)
    if not codes:
        typer.echo(f"[{country}] bu ülkenin modülü henüz yok", err=True)
        raise typer.Exit(1)
    settings = get_settings()
    app_cfg = load_app_config(settings.config_path)
    _stop_cleanly_on_sigterm()
    result = run_country(country, "refresh", settings, app_cfg, _session_factory(), ids=ids)
    raise typer.Exit(_print_results([result]))


@app.command()
def run(
    country: CountryChoice = typer.Option(..., "--country", "-c", help="Ülke kodu ya da ALL"),
    mode: Mode = typer.Option(Mode.incremental, "--mode", "-m", help="full: tam tarama, incremental: yalnız yeni/değişen"),
    refresh_ids_file: Path | None = typer.Option(
        None, "--refresh-ids", exists=True, readable=True, dir_okay=False,
        help="Dosyadaki kayıt numaralarını anında tazeler (her satırda bir numara); --mode yok sayılır"),
) -> None:
    """Bir ülkenin (ya da tümünün) verisini çeker ve veritabanına yazar."""
    if refresh_ids_file is not None:
        _refresh(country.value, refresh_ids_file)
    codes, missing = _select_countries(country.value)
    for code in missing:
        typer.echo(f"[{code}] atlandı: bu ülkenin modülü henüz yok", err=country.value != "ALL")
    if not codes:
        # Tek ülke istendi ve modülü yok: bu bir hatadır. ALL'da ise yalnız atlanır.
        raise typer.Exit(1 if country.value != "ALL" else 0)
    settings = get_settings()
    app_cfg = load_app_config(settings.config_path)
    _stop_cleanly_on_sigterm()
    results = run_many(codes, mode.value, settings, app_cfg, _session_factory())
    raise typer.Exit(_print_results(results))


@app.command()
def validate(
    country: CountryChoice = typer.Option(CountryChoice.ALL, "--country", "-c", help="Ülke kodu ya da ALL"),
    out: Path = typer.Option(Path("samples/validation_summary.md"), "--out", "-o", help="Raporun yazılacağı dosya"),
) -> None:
    """Toplanan verinin kalite kontrolü: boş/bozuk alanlar, kodlama, mükerrer, tarih/sayı biçimleri.

    Kaynaklara istek atmaz, veritabanına yazmaz. HATA varsa 1 koduyla çıkar.
    """
    codes = list(COUNTRY_CODES) if country.value == "ALL" else [country.value]
    with _session_factory()() as s:
        reports = validation.validate(s, codes)
    empty = [c for c in codes if c not in {r.country for r in reports}]
    typer.echo(validation.format_summary(reports, empty))
    validation.write_report(out, validation.format_markdown(reports, empty))
    typer.echo(f"Ayrıntılı rapor: {out}")
    raise typer.Exit(1 if validation.has_errors(reports) else 0)


@app.command()
def export(
    country: CountryChoice = typer.Option(CountryChoice.ALL, "--country", "-c", help="Ülke kodu ya da ALL"),
    limit: int = typer.Option(100, "--limit", "-n", min=0, help="Ülke başına kayıt sayısı; 0: tümü"),
    out_dir: Path = typer.Option(Path("samples"), "--out-dir", "-o", help="Dosyaların yazılacağı klasör"),
    gzip_output: bool = typer.Option(False, "--gzip", "-z", help="Dosyaları gzip ile sıkıştırır (.jsonl.gz, .csv.gz)"),
) -> None:
    """Kayıtları JSONL (ilişkili kayıtlar iç içe) ve CSV (şirket alanları) olarak dışa aktarır.

    Kaynaklara istek atmaz, veritabanına yazmaz. Varsayılan: her ülkeden sabit karışık 100 kayıtlık örnek.
    Tam aktarım için: --limit 0 --gzip
    """
    codes = list(COUNTRY_CODES) if country.value == "ALL" else [country.value]
    with _session_factory()() as s:
        for code in codes:
            result = exporting.export_country(s, code, out_dir, limit, compress=gzip_output)
            if result is None:
                typer.echo(f"[{code}] veri yok")
                continue
            typer.echo(f"[{code}] {result.companies} kayıt ({result.with_history} kayıtta değişiklik geçmişi) → "
                       f"{result.jsonl_path}, {result.csv_path}")


@app.command()
def ui(
    host: str = typer.Option("127.0.0.1", "--host", help="Dinlenecek adres (Docker'da 0.0.0.0)"),
    port: int = typer.Option(8000, "--port", "-p", help="Port"),
) -> None:
    """Web arayüzünü başlatır: genel bakış, arama, şirket sayfası, doğrulama özeti, JSON API.

    Yalnız veritabanından okur. Tarayıcıda http://localhost:8000 adresini açın.
    """
    import uvicorn

    from corpreg.web.app import create_app

    typer.echo(f"Arayüz: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}  (durdurmak: Ctrl+C)")
    uvicorn.run(create_app(_session_factory()), host=host, port=port, log_level="warning")


@app.command("refresh-ids")
def refresh_ids(
    country: SingleCountry = typer.Option(..., "--country", "-c"),
    file: Path = typer.Option(..., "--file", "-f", exists=True, readable=True, help="Her satırda bir kayıt numarası"),
) -> None:
    """Dosyadaki kayıt numaralarını kaynaktan anında tazeler (corpreg run -c XX --refresh-ids ile aynı)."""
    _refresh(country.value, file)


if __name__ == "__main__":
    app()
