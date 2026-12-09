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


@pytest.fixture
def fake_refresh(monkeypatch):
    calls = []

    def run_country(code, mode, settings, app_cfg, sf, ids=None):
        calls.append((code, mode, ids))
        return type("R", (), {"country": code, "mode": mode, "status": "success", "stats": {}, "error": None})()

    monkeypatch.setattr(cli, "run_country", run_country)
    monkeypatch.setattr(cli, "_session_factory", lambda: None)
    monkeypatch.setattr(cli, "_stop_cleanly_on_sigterm", lambda: None)
    monkeypatch.setattr(cli, "load_all", lambda: {"GE": object})
    monkeypatch.setattr(cli, "LOAD_ERRORS", {})
    return calls


def test_run_refresh_ids_option(fake_refresh, tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_bytes("﻿404387125\n\n 216297950 \n".encode())  # BOM'lu, boş satırlı dosya
    r = runner.invoke(cli.app, ["run", "--country", "GE", "--refresh-ids", str(ids)])
    assert r.exit_code == 0, r.output
    assert fake_refresh == [("GE", "refresh", ["404387125", "216297950"])]


def test_run_refresh_ids_needs_single_country(fake_refresh, tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text("1\n")
    r = runner.invoke(cli.app, ["run", "--country", "ALL", "--refresh-ids", str(ids)])
    assert r.exit_code == 2 and fake_refresh == []
