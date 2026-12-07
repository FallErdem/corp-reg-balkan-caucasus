"""Kaynaklara HTTP istekleri: hız limiti, yeniden deneme ve bekleme (backoff).

- Hız limiti: config.yaml'daki `requests_per_minute` değerine göre iki istek arasında en az
  60/rpm saniye beklenir.
- Yeniden deneme: 429 (çok fazla istek), 500/502/503/504 ve bağlantı/zaman aşımı hatalarında
  istek `max_retries` kez yeniden denenir. Her denemede bekleme iki katına çıkar (üst sınır
  `backoff_max_seconds`), çakışmayı önlemek için küçük bir rastgele pay eklenir.
- Sunucu `Retry-After` başlığı gönderirse onun söylediği süre kadar beklenir.
- `X-RateLimit-Remaining: 0` gelirse, `X-RateLimit-Reset` süresi dolana kadar bir sonraki istek bekletilir.
- Diğer 4xx hataları (ör. 404) yeniden denenmez, hemen hata olarak döner.
"""

from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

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


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, (RetryableHTTPError, httpx.TransportError))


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
            timeout=cfg.timeout_seconds,
            proxy=cfg.proxy or None,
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

    # --- dış arayüz ---
    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        retrying = Retrying(
            retry=retry_if_exception(_is_retryable),
            stop=stop_after_attempt(self.cfg.max_retries + 1),
            wait=self._backoff,
            sleep=self._sleep,
            reraise=True,
        )
        return retrying(self._send_once, method, url, **kwargs)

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
