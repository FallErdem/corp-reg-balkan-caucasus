import httpx
import pytest

from corpreg.config import SourceConfig
from corpreg.http import HttpClient, RetryableHTTPError, parse_retry_after


class FakeTime:
    """Gerçekten beklemeden zamanı simüle eder."""

    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s

    def clock(self) -> float:
        return self.now


def client(handler, **cfg) -> tuple[HttpClient, FakeTime]:
    t = FakeTime()
    c = HttpClient(
        SourceConfig(**({"requests_per_minute": 6000, "backoff_base_seconds": 1} | cfg)),
        transport=httpx.MockTransport(handler),
        sleep=t.sleep,
        clock=t.clock,
    )
    return c, t


def test_retry_after_is_respected():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"ok": True})

    c, t = client(handler)
    assert c.get_json("https://x/") == {"ok": True}
    assert 7 in t.sleeps
    assert c.request_count == 2


def test_5xx_gives_up_after_max_retries():
    c, t = client(lambda req: httpx.Response(503), max_retries=2)
    with pytest.raises(RetryableHTTPError):
        c.get("https://x/")
    assert c.request_count == 3  # ilk deneme + 2 yeniden deneme


def test_404_is_not_retried():
    c, _ = client(lambda req: httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        c.get("https://x/")
    assert c.request_count == 1


def test_transport_error_is_retried():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectTimeout("zaman aşımı")
        return httpx.Response(200, text="ok")

    c, _ = client(handler)
    assert c.get("https://x/").text == "ok"
    assert c.request_count == 3


def test_rate_limit_spaces_requests():
    c, t = client(lambda req: httpx.Response(200), requests_per_minute=30)  # 2 sn aralık
    for _ in range(3):
        c.get("https://x/")
    assert t.sleeps == [2.0, 2.0]


def test_ratelimit_remaining_zero_pauses_next_request():
    responses = iter(
        [
            httpx.Response(200, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "30"}),
            httpx.Response(200),
        ]
    )
    c, t = client(lambda req: next(responses))
    c.get("https://x/")
    c.get("https://x/")
    assert t.sleeps and t.sleeps[-1] >= 29.9


def test_backoff_is_capped():
    c, t = client(lambda req: httpx.Response(500), max_retries=4, backoff_base_seconds=10,
                  backoff_max_seconds=15)
    with pytest.raises(RetryableHTTPError):
        c.get("https://x/")
    assert max(t.sleeps) <= 15


def test_parse_retry_after_http_date():
    from datetime import datetime, timezone

    now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Thu, 01 Jan 2026 00:01:00 GMT", now) == 60
    assert parse_retry_after("12") == 12
    assert parse_retry_after("anlamsız") is None


def test_retry_after_longer_than_backoff_cap_is_honored():
    responses = iter([httpx.Response(429, headers={"Retry-After": "900"}), httpx.Response(200)])
    c, t = client(lambda req: next(responses), backoff_max_seconds=60)
    c.get("https://x/")
    assert 900 in t.sleeps


def test_get_prefix_reads_only_the_beginning_and_retries():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=b'{"DatumPreseka": "2026-11-30", "Podaci": {' + b"x" * 100000)

    c, _ = client(handler)
    data = c.get_prefix("https://x/", 64)
    assert len(data) == 64 and data.startswith(b'{"DatumPreseka": "2026-11-30"')
    assert c.request_count == 2


def test_download_writes_file_and_retries(tmp_path):
    responses = [httpx.Response(503), httpx.Response(200, content=b"a,b\n1,2\n")]
    http, _ = client(lambda request: responses.pop(0), max_retries=2)
    dest = tmp_path / "sub" / "out.csv"
    assert http.download("https://example.test/export", dest) == 8
    assert dest.read_bytes() == b"a,b\n1,2\n"
    assert http.request_count == 2
    assert list(dest.parent.iterdir()) == [dest]  # .part dosyası kalmadı


def test_failed_download_leaves_no_file(tmp_path):
    http, _ = client(lambda request: httpx.Response(404))
    dest = tmp_path / "out.csv"
    with pytest.raises(httpx.HTTPStatusError):
        http.download("https://example.test/export", dest)
    assert list(tmp_path.iterdir()) == []


def test_requests_go_through_configured_proxy():
    """Ülke proxy'si gerçekten kullanılıyor mu: yerel bir sahte proxy isteği yakalamalı."""
    import http.server
    import threading

    seen = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)  # proxy'ye gelen istekte tam adres bulunur
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = SourceConfig(requests_per_minute=0, max_retries=1, proxy=f"http://127.0.0.1:{server.server_port}")
        with HttpClient(cfg) as client:
            assert client.get("http://kaynak.example/veri").text == "ok"
    finally:
        server.shutdown()
    assert seen == ["http://kaynak.example/veri"]
