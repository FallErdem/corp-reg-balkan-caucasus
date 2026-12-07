"""Eksik sertifika zinciri senaryosu (Sırbistan APR'nin durumu), gerçek bir TLS bağlantısıyla.

Test sırasında openssl ile kök -> ara -> sunucu sertifika zinciri üretilir. Yerel sunucu, APR gibi
yalnız kendi (yaprak) sertifikasını gönderir, ara sertifikayı göndermez.
"""

import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from corpreg.config import SourceConfig
from corpreg.http import CertificateVerificationError, HttpClient

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl bulunamadı")


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")

    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True)

    (d / "int.ext").write_text("basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n")
    (d / "leaf.ext").write_text(
        "subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
        "keyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n"
    )
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "root.key", "-out", "root.pem",
            "-days", "2", "-subj", "/CN=Test Root", "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "int.key", "-out", "int.csr", "-subj", "/CN=Test Intermediate")
    openssl("x509", "-req", "-in", "int.csr", "-CA", "root.pem", "-CAkey", "root.key", "-CAcreateserial",
            "-out", "int.pem", "-days", "2", "-extfile", "int.ext")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=localhost")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "int.pem", "-CAkey", "int.key", "-CAcreateserial",
            "-out", "leaf.pem", "-days", "2", "-extfile", "leaf.ext")
    return d


@pytest.fixture
def server_without_intermediate(pki):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pki / "leaf.pem", pki / "leaf.key")  # yalnız yaprak sertifika, zincir eksik

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"DatumPreseka": "2026-11-30", "Podaci": {}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class QuietServer(HTTPServer):
        def handle_error(self, request, client_address):
            pass  # başarısız TLS el sıkışmaları beklenen durum

    srv = QuietServer(("127.0.0.1", 0), Handler)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


def _client(extra):
    cfg = SourceConfig(requests_per_minute=0, max_retries=3, backoff_base_seconds=0, timeout_seconds=5,
                       extra_ca_files=[str(p) for p in extra])
    return HttpClient(cfg, sleep=lambda s: None)


def test_incomplete_chain_fails_fast_with_clear_message(pki, server_without_intermediate):
    with _client([pki / "root.pem"]) as http:  # kök güvenilir ama ara sertifika yok
        with pytest.raises(CertificateVerificationError, match="extra_ca_files"):
            http.get_json(server_without_intermediate)
        assert http.request_count == 1  # geçici hata olmadığı için yeniden denenmedi


def test_adding_the_intermediate_fixes_verification(pki, server_without_intermediate):
    with _client([pki / "root.pem", pki / "int.pem"]) as http:
        assert http.get_json(server_without_intermediate)["DatumPreseka"] == "2026-11-30"
        assert http.get_prefix(server_without_intermediate, 16) == b'{"DatumPreseka":'


def test_missing_extra_ca_file_gives_clear_error(tmp_path):
    with pytest.raises(CertificateVerificationError, match="yüklenemedi"):
        _client([tmp_path / "yok.pem"])
