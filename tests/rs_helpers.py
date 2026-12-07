"""Sırbistan testleri için ortak yardımcılar: gerçek veriden alınmış örnekler ve sahte HTTP sunucusu."""

from __future__ import annotations

import copy
import io
import json
from collections import Counter
from pathlib import Path

import httpx
import openpyxl

from corpreg.config import SourceConfig
from corpreg.countries.rs import COMPANIES_URL, FINANCIALS_URL
from corpreg.http import HttpClient
from corpreg.reference.rs_activities import TABELA_VEZA_URL

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rs"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def tabela_veza_xlsx() -> bytes:
    """Gerçek tablodan alınmış satırlarla, resmi dosyayla aynı yapıda (2 sayfa) bir xlsx üretir."""
    rows = load_fixture("tabela_veza_rows.json")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet in ("KD2010 - KD2025", "KD2025 - KD2010"):
        ws = wb.create_sheet(sheet)
        for r in rows[sheet]:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class FakeApr:
    """APR ve istatistik kurumu uç noktalarını taklit eder; içerik testte değiştirilebilir."""

    def __init__(self):
        self.companies = load_fixture("companies.json")
        self.financial = load_fixture("financial.json")
        self.xlsx: bytes | None = tabela_veza_xlsx()
        self.status: dict[str, int] = {}  # url -> zorla döndürülecek hata kodu
        self.calls: Counter = Counter()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls[url] += 1
        if url in self.status:
            return httpx.Response(self.status[url])
        if url == COMPANIES_URL:
            return httpx.Response(200, content=json.dumps(self.companies, ensure_ascii=False).encode())
        if url == FINANCIALS_URL:
            return httpx.Response(200, content=json.dumps(self.financial, ensure_ascii=False).encode())
        if url == TABELA_VEZA_URL and self.xlsx is not None:
            return httpx.Response(200, content=self.xlsx)
        return httpx.Response(404)

    def client(self, **cfg) -> HttpClient:
        conf = SourceConfig(**({"requests_per_minute": 0, "max_retries": 1, "backoff_base_seconds": 0} | cfg))
        return HttpClient(conf, transport=httpx.MockTransport(self.handler), sleep=lambda s: None)

    def snapshot(self) -> tuple[dict, dict]:
        return copy.deepcopy(self.companies), copy.deepcopy(self.financial)
