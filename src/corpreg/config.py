"""Ayarların okunması.

İki kaynak var:
- .env (ve ortam değişkenleri): gizli bilgiler (veritabanı adresi, API anahtarları, proxy)
- config.yaml: gizli olmayan çalışma ayarları (hız limiti, yeniden deneme, batch boyutu)
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Veritabanı bağlantısı POSTGRES_* değerlerinden kurulur (docker compose da aynılarını kullanır).
    postgres_user: str = "corpreg"
    postgres_password: str = ""
    postgres_db: str = "corpreg"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    # İsteğe bağlı: tam bağlantı adresi verilirse POSTGRES_* yerine bu kullanılır.
    database_url: str | None = None

    config_path: Path = Path("config.yaml")
    log_dir: Path = Path("logs")
    data_dir: Path = Path("data")  # indirilen referans dosyaları (ör. faaliyet sınıflandırmaları)
    gemi_api_key: str | None = None
    # Tüm istekler için proxy. Ülkeye özel proxy (ör. PROXY_URL_BG) varsa o ülkede onun yerine kullanılır.
    http_proxy_url: str | None = None
    proxy_url_gr: str | None = None
    proxy_url_rs: str | None = None
    proxy_url_bg: str | None = None
    proxy_url_ge: str | None = None
    proxy_url_am: str | None = None

    def country_proxy(self, code: str) -> str | None:
        """.env'deki ülkeye özel proxy (PROXY_URL_<ÜLKE>), yoksa None."""
        return getattr(self, f"proxy_url_{code.lower()}", None)

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        # URL.create şifredeki özel karakterleri (@, :, / ...) doğru kodlar
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password or None,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)


class SourceConfig(BaseModel):
    """Bir ülkenin (kaynağın) çalışma ayarları."""

    requests_per_minute: float = 60
    max_retries: int = 5
    backoff_base_seconds: float = 2
    backoff_max_seconds: float = 300
    retry_after_max_seconds: float = 3600
    timeout_seconds: float = 60
    # Bağlantı kurma için ayrı (daha kısa) zaman aşımı; boşsa timeout_seconds. Çalışmayan proxy'lerde uzun beklememek için.
    connect_timeout_seconds: float | None = None
    batch_size: int = 500
    user_agent: str = "corpreg/0.1"
    proxy: str | None = None
    # Atlanan (bozuk) kayıtların oranı bunu aşarsa çalıştırma "failed" sayılır
    max_skip_ratio: float = 0.05
    # Tam taramada görülen kayıt sayısı, önceki aktif kayıt sayısının bu oranından azsa
    # "görünmeyen" işaretlemesi YAPILMAZ (kaynak yarım/boş dönmüş olabilir)
    min_snapshot_ratio: float = 0.5
    # Sunucu sertifika zincirini eksik gönderiyorsa eklenecek ara sertifika dosyaları (PEM).
    # Göreli yollar config.yaml'ın bulunduğu klasöre göre çözülür.
    extra_ca_files: list[str] = []
    # Ülke modülüne özel seçenekler (ör. Ermenistan: include_individuals, deep). Anlamları modülün açıklamasında.
    options: dict[str, Any] = {}


class AppConfig(BaseModel):
    defaults: SourceConfig = SourceConfig()
    countries: dict[str, dict] = {}
    base_dir: Path | None = None  # config.yaml'ın klasörü (göreli dosya yolları için)

    def for_country(
        self, code: str, fallback_proxy: str | None = None, override_proxy: str | None = None
    ) -> SourceConfig:
        """Varsayılanları ülkeye özel değerlerle birleştirip döndürür.

        Proxy önceliği: override_proxy (.env'de PROXY_URL_<ÜLKE>) > config.yaml'daki ülke proxy'si >
        fallback_proxy (.env'de HTTP_PROXY_URL). Şifre içeren proxy adresleri repoya girmesin diye
        .env'de tutulmalıdır.
        """
        merged = self.defaults.model_dump() | self.countries.get(code, {})
        cfg = SourceConfig(**merged)
        if override_proxy:
            cfg.proxy = override_proxy
        elif cfg.proxy is None and fallback_proxy:
            cfg.proxy = fallback_proxy
        if self.base_dir is not None:
            cfg.extra_ca_files = [str((self.base_dir / p).resolve()) for p in cfg.extra_ca_files]
        return cfg


def load_app_config(path: Path) -> AppConfig:
    if not path.exists():
        log.warning(
            "%s bulunamadı: varsayılan ayarlar kullanılıyor, ülkeye özel hız limitleri UYGULANMAYACAK. "
            "Komutu proje klasöründen çalıştırın ya da CONFIG_PATH ile dosyanın yolunu verin.",
            path.resolve(),
        )
        return AppConfig()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return AppConfig(**data, base_dir=path.resolve().parent)


@lru_cache
def get_settings() -> Settings:
    return Settings()
