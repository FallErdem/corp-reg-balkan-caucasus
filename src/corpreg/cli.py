"""Komut satırı arayüzü: `corpreg --help`"""

from __future__ import annotations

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


@app.command()
def run(
    country: CountryChoice = typer.Option(..., "--country", "-c", help="Ülke kodu ya da ALL"),
    mode: Mode = typer.Option(Mode.incremental, "--mode", "-m", help="full: tam tarama, incremental: yalnız yeni/değişen"),
) -> None:
    """Bir ülkenin (ya da tümünün) verisini çeker ve veritabanına yazar."""
    settings = get_settings()
    app_cfg = load_app_config(settings.config_path)
    codes = list(COUNTRY_CODES) if country.value == "ALL" else [country.value]
    results = run_many(codes, mode.value, settings, app_cfg, _session_factory())
    raise typer.Exit(_print_results(results))


@app.command("refresh-ids")
def refresh_ids(
    country: SingleCountry = typer.Option(..., "--country", "-c"),
    file: Path = typer.Option(..., "--file", "-f", exists=True, readable=True, help="Her satırda bir kayıt numarası"),
) -> None:
    """Dosyadaki kayıt numaralarını kaynaktan anında tazeler."""
    ids = [line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    settings = get_settings()
    app_cfg = load_app_config(settings.config_path)
    result = run_country(country.value, "refresh", settings, app_cfg, _session_factory(), ids=ids)
    raise typer.Exit(_print_results([result]))


if __name__ == "__main__":
    app()
