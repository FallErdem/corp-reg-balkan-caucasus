"""Web arayüzü (FastAPI + Jinja2): genel bakış, şirket ve kişi arama, şirket sayfası, son değişiklikler,
taramalar, doğrulama özeti ve JSON API.

Yalnız veritabanından okur; kaynaklara istek atmaz, veritabanına yazmaz. Çalıştırma: `corpreg ui`.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

import markdown
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from corpreg import COUNTRY_CODES
from corpreg.countries import LOAD_ERRORS, load_all
from corpreg.export import COMPANY_FIELDS, company_document
from corpreg.status import collect_status
from corpreg.validate import COUNTRY_NAMES
from corpreg.web import queries
from corpreg.web.icons import icon
from corpreg.web.labels import latin, legal_form_meaning
from corpreg.web.queries import SearchFilters

HERE = Path(__file__).resolve().parent
DEFAULT_REPORT = Path("samples/validation_summary.md")

FIELD_LABELS = {
    "record_id": "Kayıt kimliği", "country": "Ülke", "registration_number": "Kayıt numarası",
    "tax_id": "Vergi numarası", "legal_name": "Ad", "legal_name_latin": "Latin harfli ad",
    "legal_form": "Hukuki tür", "status": "Durum", "status_detail": "Kaynaktaki durum",
    "incorporation_date": "Kuruluş tarihi", "activity_code": "Faaliyet kodu", "activity_scheme": "Sınıflandırma",
    "activity_description": "Faaliyet", "address_full": "Adres", "city": "Şehir", "source_name": "Kaynak",
    "source_url": "Kaynaktaki sayfa", "first_seen_at": "İlk görülme", "last_seen_at": "Son görülme",
    "last_changed_at": "Son değişiklik", "missing_since": "Kaynakta görünmüyor (şu tarihten beri)",
    "officers": "Yöneticiler / ortaklar", "announcements": "İlanlar", "financials": "Finansallar",
    "raw": "Ham kayıt",
}
COUNTRY_FLAGS = {"GR": "🇬🇷", "RS": "🇷🇸", "BG": "🇧🇬", "GE": "🇬🇪", "AM": "🇦🇲"}
RUN_LABELS = {"success": "başarılı", "failed": "hata", "interrupted": "yarıda kaldı", "running": "sürüyor",
              "skipped": "atlandı"}
MODE_LABELS = {"full": "tam tarama", "incremental": "artımlı", "refresh": "tazeleme"}
CITY_OPTIONS = 1000  # şehir listesinde en çok kayıtlı ilk N şehir (2026-12-08: GE 75, RS 192, AM birkaç şehir)


def _num(n) -> str:
    if n is None:
        return ""
    if isinstance(n, bool):
        return str(n)
    if isinstance(n, int):
        return f"{n:,}".replace(",", ".")
    if isinstance(n, float):
        return f"{n:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return str(n)


def _when(value) -> str:
    """Tarih-saat yerel saatle, tarih olduğu gibi; boşsa '–'."""
    if value is None or value == "":
        return "–"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        return value.astimezone().strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    return str(value)


def _duration(run) -> str:
    if not run.finished_at:
        return "–"
    seconds = int((run.finished_at - run.started_at).total_seconds())
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} sa {minutes} dk" if hours else (f"{minutes} dk {secs} sn" if minutes else f"{secs} sn")


def _pretty_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _year(value: str) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() and 1000 <= int(value) <= 2100 else None


def _modules() -> dict[str, str]:
    registry = load_all()
    return {c: "hazır" if c in registry else ("HATA" if c in LOAD_ERRORS else "henüz yok") for c in COUNTRY_CODES}


def _summary(c) -> dict:
    return {"record_id": c.record_id, "country": c.country, "registration_number": c.registration_number,
            "tax_id": c.tax_id, "legal_name": c.legal_name, "legal_name_latin": c.legal_name_latin,
            "legal_form": c.legal_form, "status": c.status,
            "incorporation_date": c.incorporation_date.isoformat() if c.incorporation_date else None,
            "city": c.city}


def _country(value: str) -> str:
    return value if value in COUNTRY_CODES else ""


def _filters(q="", country="", status="", legal_form="", city="", year_from="", year_to="", sort="") -> SearchFilters:
    """URL parametrelerinden arama filtreleri; geçersiz değerler yok sayılır (boş yıl kutusu hata vermez)."""
    return SearchFilters(q=q, country=_country(country), status=status if status in queries.STATUS_LABELS else "",
                         legal_form=legal_form, city=city, year_from=_year(year_from), year_to=_year(year_to),
                         sort=sort if sort in queries.SORTS else "")


def create_app(session_factory: Callable[[], Session], report_path: Path = DEFAULT_REPORT) -> FastAPI:
    app = FastAPI(title="Ticaret Sicili Toplayıcısı", docs_url="/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json",
                  description="Yunanistan, Sırbistan, Bulgaristan, Gürcistan ve Ermenistan ticaret sicili "
                              "verileri. Yalnız okuma.")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(num=_num, when=_when, pretty_json=_pretty_json, duration=_duration)
    templates.env.globals.update(
        COUNTRY_CODES=COUNTRY_CODES, COUNTRY_NAMES=COUNTRY_NAMES, COUNTRY_FLAGS=COUNTRY_FLAGS,
        STATUS_LABELS=queries.STATUS_LABELS, FIELD_LABELS=FIELD_LABELS, RUN_LABELS=RUN_LABELS,
        MODE_LABELS=MODE_LABELS, SORTS={k: v[0] for k, v in queries.SORTS.items()},
        icon=icon, latin=latin, meaning=legal_form_meaning,
    )

    def page(request: Request, name: str, active: str = "", status_code: int = 200, **context) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"active": active, **context}, status_code=status_code)

    # --- sayfalar ---
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def overview(request: Request):
        with session_factory() as s:
            rows = collect_status(s, _modules())
            stats = queries.overview_stats(s)
        totals = {"companies": sum(r["total"] for r in rows), "officers": sum(stats["officers"].values()),
                  "history": sum(stats["history"].values()), "countries": sum(1 for r in rows if r["total"])}
        years = {c: queries.year_bars(stats["years"].get(c, [])) for c in COUNTRY_CODES}
        return page(request, "overview.html", "overview", rows=rows, stats=stats, totals=totals, years=years,
                    has_report=report_path.exists())

    @app.get("/arama", response_class=HTMLResponse, include_in_schema=False)
    def search_page(request: Request, q: str = "", country: str = "", status: str = "", legal_form: str = "",
                    city: str = "", year_from: str = "", year_to: str = "", sort: str = "", sayfa: int = 1):
        f = _filters(q, country, status, legal_form, city, year_from, year_to, sort)
        with session_factory() as s:
            result = queries.search_companies(s, f, page=sayfa)
            forms = queries.legal_forms(s, f.country)
            cities = queries.city_options(s, f.country)[:CITY_OPTIONS]
        return page(request, "search.html", "search", result=result, f=f, forms=forms, cities=cities,
                    page_size=queries.PAGE_SIZE, download_cap=queries.DOWNLOAD_CAP)

    @app.get("/arama/indir", include_in_schema=False)
    def search_download(q: str = "", country: str = "", status: str = "", legal_form: str = "", city: str = "",
                        year_from: str = "", year_to: str = "", sort: str = "", format: str = "csv"):
        f = _filters(q, country, status, legal_form, city, year_from, year_to, sort)
        with session_factory() as s:
            rows = queries.search_for_download(s, f)
            if format == "json":
                body = json.dumps([_summary(c) for c in rows], ensure_ascii=False, indent=1)
                return Response(body, media_type="application/json; charset=utf-8",
                                headers={"Content-Disposition": 'attachment; filename="arama.json"'})
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=COMPANY_FIELDS)
            writer.writeheader()
            for c in rows:
                writer.writerow({k: getattr(c, k) for k in COMPANY_FIELDS})
        # BOM: Excel'de Gürcü/Ermeni harfleri bozulmadan açılsın diye
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="arama.csv"'})

    @app.get("/kisiler", response_class=HTMLResponse, include_in_schema=False)
    def people_page(request: Request, q: str = "", country: str = ""):
        with session_factory() as s:
            people, message = queries.search_people(s, q, _country(country))
            return page(request, "people.html", "people", people=people, message=message, q=q,
                        country=_country(country))

    @app.get("/sirket/{record_id}", response_class=HTMLResponse, include_in_schema=False)
    def company_page(request: Request, record_id: str):
        with session_factory() as s:
            company = queries.get_company(s, record_id)
            if company is None:
                return page(request, "not_found.html", status_code=404, record_id=record_id)
            history = queries.company_history(s, company)
            related = queries.related_companies(s, company)
            return page(request, "company.html", c=company, history=history, related=related,
                        officers=sorted(company.officers, key=lambda o: o.id),
                        announcements=sorted(company.announcements, key=lambda a: a.id))

    @app.get("/degisiklikler", response_class=HTMLResponse, include_in_schema=False)
    def changes_page(request: Request, country: str = "", alan: str = ""):
        with session_factory() as s:
            changes = queries.recent_changes(s, _country(country), alan)
            fields = queries.change_fields(s)
            return page(request, "changes.html", "changes", changes=changes, fields=fields,
                        country=_country(country), field_name=alan)

    @app.get("/taramalar", response_class=HTMLResponse, include_in_schema=False)
    def runs_page(request: Request, country: str = ""):
        with session_factory() as s:
            runs = queries.list_runs(s, _country(country))
        return page(request, "runs.html", "runs", runs=runs, country=_country(country))

    @app.get("/dogrulama", response_class=HTMLResponse, include_in_schema=False)
    def validation_page(request: Request):
        html = None
        if report_path.exists():
            html = markdown.markdown(report_path.read_text(encoding="utf-8"), extensions=["tables"])
        return page(request, "report.html", "report", html=html, path=report_path)

    # --- JSON API ---
    @app.get("/api/status", summary="Ülke başına kayıt sayıları, durumlar ve son çalıştırmalar")
    def api_status():
        with session_factory() as s:
            rows = collect_status(s, _modules())
            stats = queries.overview_stats(s)
        return [{**r, "statuses": dict(stats["statuses"].get(r["country"], []))} for r in rows]

    @app.get("/api/stats", summary="Kuruluş yılları, en sık hukuki türler ve şehirler, kişi ve geçmiş sayıları")
    def api_stats():
        with session_factory() as s:
            stats = queries.overview_stats(s)
        return {key: {c: (dict(v) if isinstance(v, list) else v) for c, v in values.items()}
                for key, values in stats.items()}

    @app.get("/api/companies", summary="Şirket arama (ad, kayıt numarası ya da vergi numarası; filtreler)")
    def api_search(q: str = "", country: str = "", status: str = "", legal_form: str = "", city: str = "",
                   year_from: str = "", year_to: str = "", sort: str = "", page: int = 1):
        f = _filters(q, country, status, legal_form, city, year_from, year_to, sort)
        with session_factory() as s:
            result = queries.search_companies(s, f, page=page)
            items = [_summary(c) for c in result.rows]
        return {"total": result.total, "total_is_capped": result.capped, "page": result.page,
                "page_size": queries.PAGE_SIZE, "message": result.message, "items": items}

    @app.get("/api/companies/{record_id}", summary="Bir şirketin tüm kaydı (ilişkili kayıtlar ve geçmiş dahil)")
    def api_company(record_id: str):
        with session_factory() as s:
            company = queries.get_company(s, record_id)
            if company is None:
                raise HTTPException(404, "Kayıt bulunamadı")
            history = [{"valid_from": h["valid_from"], "valid_to": h["valid_to"], "changes": h["changes"],
                        "other_changed": h["other"], "snapshot": h["snapshot"]}
                       for h in queries.company_history(s, company)]
            return company_document(company, history)

    @app.get("/api/people", summary="Yönetici / ortak adına göre arama")
    def api_people(q: str = "", country: str = ""):
        with session_factory() as s:
            people, message = queries.search_people(s, q, _country(country))
            items = [{"name": p["name"], "name_latin": p["name_latin"], "country": p["country"],
                      "is_legal_entity": p["is_legal_entity"],
                      "companies": [{**_summary(x["company"]), "role": x["role"],
                                     "share_percent": float(x["share"]) if x["share"] is not None else None}
                                    for x in p["companies"]]} for p in people]
        return {"message": message, "items": items}

    @app.get("/api/changes", summary="En son değişen şirketler")
    def api_changes(country: str = "", field: str = "", limit: int = 100):
        with session_factory() as s:
            changes = queries.recent_changes(s, _country(country), field, min(max(limit, 1), 1000))
            return [{"changed_at": x["history"].valid_to, "changed_fields": x["history"].changed_fields,
                     "company": _summary(x["company"])} for x in changes]

    @app.get("/api/runs", summary="Çalıştırmalar (taramalar) ve istatistikleri")
    def api_runs(country: str = ""):
        with session_factory() as s:
            runs = queries.list_runs(s, _country(country))
        return [{"id": r.id, "country": r.country, "mode": r.mode, "status": r.status, "started_at": r.started_at,
                 "finished_at": r.finished_at, "stats": r.stats, "error": r.error} for r in runs]

    return app
