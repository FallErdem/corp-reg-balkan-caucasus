from pathlib import Path

from corpreg.config import Settings, load_app_config


def test_country_overrides_defaults(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text(
        "defaults:\n  requests_per_minute: 60\n  batch_size: 100\n"
        "countries:\n  GR:\n    requests_per_minute: 8\n",
        encoding="utf-8",
    )
    cfg = load_app_config(p)
    gr = cfg.for_country("GR")
    rs = cfg.for_country("RS")
    assert gr.requests_per_minute == 8 and gr.batch_size == 100
    assert rs.requests_per_minute == 60


def test_proxy_fallback(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text("countries:\n  BG:\n    proxy: http://bg-proxy:1\n", encoding="utf-8")
    cfg = load_app_config(p)
    assert cfg.for_country("BG", "http://genel:2").proxy == "http://bg-proxy:1"
    assert cfg.for_country("GE", "http://genel:2").proxy == "http://genel:2"
    assert cfg.for_country("GE").proxy is None


def test_country_proxy_from_env_overrides_config_and_global(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text("HTTP_PROXY_URL=http://genel:2\nPROXY_URL_BG=http://bg-env:3\n", encoding="utf-8")
    settings = Settings(_env_file=env)
    assert settings.country_proxy("BG") == "http://bg-env:3" and settings.country_proxy("GE") is None

    p = tmp_path / "config.yaml"
    p.write_text("countries:\n  BG:\n    proxy: http://bg-yaml:1\n", encoding="utf-8")
    cfg = load_app_config(p)
    bg = cfg.for_country("BG", settings.http_proxy_url, settings.country_proxy("BG"))
    ge = cfg.for_country("GE", settings.http_proxy_url, settings.country_proxy("GE"))
    assert bg.proxy == "http://bg-env:3"  # .env'deki ülke proxy'si en öncelikli
    assert ge.proxy == "http://genel:2"


def test_missing_file_gives_defaults(tmp_path: Path):
    assert load_app_config(tmp_path / "yok.yaml").for_country("AM").requests_per_minute == 60


def test_repo_config_yaml_is_valid():
    root = Path(__file__).resolve().parent.parent
    cfg = load_app_config(root / "config.yaml")
    assert cfg.for_country("GR").requests_per_minute == 8
    assert cfg.for_country("RS").extra_ca_files == [str(root / "certs" / "sectigo_ssl2buy_emea_rsa_dv_ca.pem")]


def test_db_url_built_from_postgres_vars_with_special_chars():
    from corpreg.config import Settings
    from sqlalchemy import make_url

    s = Settings(_env_file=None, postgres_user="u", postgres_password="p@ss:w/rd", postgres_db="d",
                 postgres_host="db", postgres_port=5433)
    url = make_url(s.db_url)
    assert (url.username, url.password, url.host, url.port, url.database) == ("u", "p@ss:w/rd", "db", 5433, "d")


def test_explicit_database_url_wins():
    from corpreg.config import Settings

    assert Settings(_env_file=None, database_url="postgresql+psycopg://x@y/z").db_url == "postgresql+psycopg://x@y/z"
    assert "localhost" in Settings(_env_file=None, database_url="").db_url


def test_missing_config_logs_warning(tmp_path: Path, caplog):
    load_app_config(tmp_path / "yok.yaml")
    assert "bulunamadı" in caplog.text


def test_extra_ca_files_are_resolved_relative_to_config(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text("countries:\n  RS:\n    extra_ca_files: [certs/a.pem]\n", encoding="utf-8")
    cfg = load_app_config(p)
    assert cfg.for_country("RS").extra_ca_files == [str((tmp_path / "certs" / "a.pem").resolve())]
    assert cfg.for_country("GE").extra_ca_files == []
