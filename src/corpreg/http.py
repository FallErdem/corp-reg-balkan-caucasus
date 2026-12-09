"""Kaynaklara HTTP istekleri: hız limiti, yeniden deneme ve bekleme (backoff).

- Hız limiti: config.yaml'daki `requests_per_minute` değerine göre iki istek arasında en az
  60/rpm saniye beklenir.
- Yeniden deneme: 429 (çok fazla istek), 500/502/503/504 ve bağlantı/zaman aşımı hatalarında
  istek `max_retries` kez yeniden denenir. Her denemede bekleme iki katına çıkar (üst sınır
  `backoff_max_seconds`), çakışmayı önlemek için küçük bir rastgele pay eklenir.
- Sunucu `Retry-After` başlığı gönderirse onun söylediği süre kadar beklenir.
- `X-RateLimit-Remaining: 0` gelirse, `X-RateLimit-Reset` süresi dolana kadar bir sonraki istek bekletilir.
- Diğer 4xx hataları (ör. 404) yeniden denenmez, hemen hata olarak döner.
- TLS sertifikası doğrulanamazsa yeniden denenmez (geçici bir hata değildir); açıklayıcı bir
  CertificateVerificationError verilir.

Eksik sertifika zinciri: bazı sunucular (ör. Sırbistan APR) ara sertifikayı göndermez. Tarayıcılar
bunu kendileri tamamlar, Python tamamlamaz. Böyle bir kaynak için config.yaml'da `extra_ca_files`
ile eksik ara sertifika verilir; bu dosyalar standart güvenilir kök listesine (certifi) EKLENİR.
Doğrulama kapatılmaz: zincir yine güvenilir bir köke kadar kontrol edilir.
"""

from __future__ import annotations

import logging
import random
import ssl
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable

import certifi
import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from corpreg.config import SourceConfig

log = logging.getLogger(__name__)

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class RetryableHTTPError(Exception):
    def __init__(self, response: httpx.Response, retry_after: float | None):
        super().__init__(f"HTTP {response.status_code} {response.request.url}")
        self.response = response
        self.retry_after = retry_after


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After başlığı saniye ("120") ya da HTTP tarihi olabilir."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (when - now).total_seconds())


class CertificateVerificationError(Exception):
    pass


def _is_cert_error(exc: BaseException | None) -> bool:
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, RetryableHTTPError):
        return True
    return isinstance(exc, httpx.TransportError) and not _is_cert_error(exc)


def build_ssl_context(extra_ca_files: list[str]) -> ssl.SSLContext:
    """Standart güvenilir kökler (certifi) + verilen ek sertifikalar."""
    ctx = ssl.create_default_context(cafile=certifi.where())
    for path in extra_ca_files:
        try:
            ctx.load_verify_locations(cafile=path)
        except (FileNotFoundError, ssl.SSLError) as e:
            raise CertificateVerificationError(f"Ek sertifika dosyası yüklenemedi: {path} ({e})") from e
    return ctx


class HttpClient:
    def __init__(
        self,
        cfg: SourceConfig,
        headers: dict[str, str] | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.cfg = cfg
        self._sleep = sleep
        self._clock = clock
        self._min_interval = 60.0 / cfg.requests_per_minute if cfg.requests_per_minute > 0 else 0
        self._next_allowed = 0.0
        self._client = httpx.Client(
            headers={"User-Agent": cfg.user_agent, **(headers or {})},
            timeout=httpx.Timeout(cfg.timeout_seconds, connect=cfg.connect_timeout_seconds or cfg.timeout_seconds),
            proxy=cfg.proxy or None,
            verify=build_ssl_context(cfg.extra_ca_files) if cfg.extra_ca_files else True,
            transport=transport,
            follow_redirects=True,
        )
        self.request_count = 0

    # --- yardımcılar ---
    def _wait_for_slot(self) -> None:
        now = self._clock()
        if now < self._next_allowed:
            self._sleep(self._next_allowed - now)
        self._next_allowed = max(now, self._next_allowed) + self._min_interval

    def _note_rate_headers(self, resp: httpx.Response) -> None:
        remaining = resp.headers.get("X-RateLimit-Remaining")
        reset = resp.headers.get("X-RateLimit-Reset")
        if remaining == "0" and reset and reset.replace(".", "", 1).isdigit():
            seconds = float(reset)
            if seconds > 1e9:  # bazı sunucular Unix zaman damgası gönderir
                seconds = max(0.0, seconds - time.time())
            self._next_allowed = max(self._next_allowed, self._clock() + seconds)
            log.info("Hız limiti doldu, %.0f sn bekleniyor", seconds)

    def _backoff(self, state: RetryCallState) -> float:
        exc = state.outcome.exception() if state.outcome else None
        if state.attempt_number > self.cfg.max_retries:
            return 0  # son denemeydi: yeniden denenmeyecek (tenacity beklemeyi durmadan önce sorar)
        if isinstance(exc, RetryableHTTPError) and exc.retry_after is not None:
            # Sunucunun söylediği süreye uyulur (backoff üst sınırıyla kısılmaz; yoksa erken
            # denenip yine reddediliriz). Yalnız aşırı değerlere karşı ayrı bir üst sınır var.
            wait = min(exc.retry_after, self.cfg.retry_after_max_seconds)
        else:
            wait = self.cfg.backoff_base_seconds * (2 ** (state.attempt_number - 1))
            wait += random.uniform(0, self.cfg.backoff_base_seconds)
            wait = min(wait, self.cfg.backoff_max_seconds)
        log.warning("Deneme %d başarısız (%s), %.1f sn sonra tekrar", state.attempt_number, exc, wait)
        return wait

    def _send_once(self, method: str, url: str, **kwargs) -> httpx.Response:
        self._wait_for_slot()
        self.request_count += 1
        log.debug("%s %s", method, url)
        resp = self._client.request(method, url, **kwargs)
        self._note_rate_headers(resp)
        if resp.status_code in RETRYABLE_STATUSES:
            raise RetryableHTTPError(resp, parse_retry_after(resp.headers.get("Retry-After")))
        resp.raise_for_status()
        return resp

    def _retrying(self) -> Retrying:
        return Retrying(
            retry=retry_if_exception(_is_retryable),
            stop=stop_after_attempt(self.cfg.max_retries + 1),
            wait=self._backoff,
            sleep=self._sleep,
            reraise=True,
        )

    def _prefix_once(self, url: str, max_bytes: int, **kwargs) -> bytes:
        self._wait_for_slot()
        self.request_count += 1
        log.debug("GET (ilk %d bayt) %s", max_bytes, url)
        with self._client.stream("GET", url, **kwargs) as resp:
            self._note_rate_headers(resp)
            if resp.status_code in RETRYABLE_STATUSES:
                raise RetryableHTTPError(resp, parse_retry_after(resp.headers.get("Retry-After")))
            resp.raise_for_status()
            buf = b""
            for chunk in resp.iter_bytes():
                buf += chunk
                if len(buf) >= max_bytes:
                    break
        return buf[:max_bytes]

    def _download_once(self, url: str, dest: Path, **kwargs) -> int:
        self._wait_for_slot()
        self.request_count += 1
        log.debug("GET (dosyaya) %s -> %s", url, dest)
        part = dest.with_name(dest.name + ".part")
        written = 0
        try:
            with self._client.stream("GET", url, **kwargs) as resp:
                self._note_rate_headers(resp)
                if resp.status_code in RETRYABLE_STATUSES:
                    raise RetryableHTTPError(resp, parse_retry_after(resp.headers.get("Retry-After")))
                resp.raise_for_status()
                with part.open("wb") as f:
                    for chunk in resp.iter_bytes(1 << 20):
                        f.write(chunk)
                        written += len(chunk)
            part.replace(dest)  # yalnız tamamı indirilince asıl adını alır
        finally:
            part.unlink(missing_ok=True)
        return written

    def _call(self, fn, url: str, *args, **kwargs):
        try:
            return self._retrying()(fn, *args, **kwargs)
        except httpx.TransportError as e:
            if _is_cert_error(e):
                raise CertificateVerificationError(
                    f"{url}: TLS sertifikası doğrulanamadı ({e}). Sunucu sertifika zincirini eksik "
                    f"gönderiyor olabilir; eksik ara sertifika config.yaml'da bu ülke için "
                    f"`extra_ca_files` ile verilebilir (bkz. README)."
                ) from e
            raise

    # --- dış arayüz ---
    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        return self._call(self._send_once, url, method, url, **kwargs)

    def download(self, url: str, dest: Path, **kwargs) -> int:
        """Büyük bir yanıtı belleğe almadan dosyaya indirir; indirilen bayt sayısını döndürür.

        Önce `<dest>.part` dosyasına yazılır, tamamı inince `dest` adını alır; yarıda kalan indirme
        `dest` olarak görünmez. Geçici hatalarda indirme baştan yeniden denenir."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        return self._call(self._download_once, url, url, dest, **kwargs)

    def get_prefix(self, url: str, max_bytes: int = 4096, **kwargs) -> bytes:
        """Yanıtın yalnız ilk `max_bytes` baytını indirir (ör. büyük bir dosyanın başındaki tarihe
        bakıp dosya değişmemişse tamamını indirmemek için)."""
        return self._call(self._prefix_once, url, url, max_bytes, **kwargs)

    def get(self, url: str, **kwargs) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def get_json(self, url: str, **kwargs):
        return self.get(url, **kwargs).json()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
