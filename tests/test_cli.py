"""Komut satırı: ülke seçimi ve temiz durdurma (veritabanı gerektirmez)."""

import os
import signal

import pytest
from typer.testing import CliRunner

import corpreg.cli as cli

runner = CliRunner()


@pytest.fixture
def fake_run_many(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "run_many", lambda codes, *a, **k: calls.append(list(codes)) or [])
    monkeypatch.setattr(cli, "_session_factory", lambda: None)
    monkeypatch.setattr(cli, "_stop_cleanly_on_sigterm", lambda: None)
    monkeypatch.setattr(cli, "load_all", lambda: {"RS": object, "GE": object})
    monkeypatch.setattr(cli, "LOAD_ERRORS", {"BG": "ImportError('x')"})
    return calls


def test_all_skips_countries_without_module(fake_run_many):
    r = runner.invoke(cli.app, ["run", "--country", "ALL"])
    assert r.exit_code == 0, r.output
    assert fake_run_many == [["RS", "BG", "GE"]]  # bozuk BG çalıştırılır ki hatası görünsün
    assert "[GR] atlandı" in r.output and "[AM] atlandı" in r.output


def test_single_country_without_module_is_an_error(fake_run_many):
    r = runner.invoke(cli.app, ["run", "--country", "AM"])
    assert r.exit_code == 1 and fake_run_many == []
    assert "modülü henüz yok" in r.output


def test_sigterm_behaves_like_ctrl_c():
    old = signal.getsignal(signal.SIGTERM)
    try:
        cli._stop_cleanly_on_sigterm()
        with pytest.raises(KeyboardInterrupt):
            os.kill(os.getpid(), signal.SIGTERM)  # işleyici bir sonraki adımda KeyboardInterrupt fırlatır
    finally:
        signal.signal(signal.SIGTERM, old)
