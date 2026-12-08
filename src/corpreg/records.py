"""Ülke modüllerinin üreteceği ortak kayıt biçimi.

Her ülke modülü kaynağından okuduğu veriyi bu modellere dönüştürür. Veritabanına yazma,
değişiklik tespiti ve geçmiş tutma ülkeden bağımsız olarak bu modeller üzerinden yapılır.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

# Normalize edilmiş şirket durumları. Kaynağın kendi metni `status_detail` alanında saklanır.
STATUSES = ("active", "inactive", "liquidation", "bankruptcy", "dissolved", "unknown")

# Veritabanı sütunlarının sınırları (db/models.py). Sınırı aşan bir değer veritabanında hata verir ve
# 500 kayıtlık grubun tamamı yazılamaz; çalıştırma her denemede aynı yerde durur. Burada kontrol
# edilince yalnız o kayıt bozuk sayılıp atlanır (ctx.safe_record).
# registration_number: record_id "<ülke>:<kayıt_no>" en fazla 64 karakter -> kayıt no en fazla 61.
MAX_REG_NUMBER = 61
INT32_MAX = 2_147_483_647


def remove_nul(value: Any) -> Any:
    """PostgreSQL metin alanları NUL (\\x00) karakterini kabul etmez; kaynaktan gelirse kayıt
    yazılamaz ve tüm grup başarısız olur. Bu yüzden her seviyede temizlenir."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {remove_nul(k): remove_nul(v) for k, v in value.items()}
    if isinstance(value, list):
        return [remove_nul(v) for v in value]
    return value


class _Record(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _clean(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = remove_nul(data)
        # Düz metin alanlarında baştaki/sondaki boşluklar atılır, boş metin "değer yok" sayılır.
        # (`raw` olduğu gibi kalır: kaynağın verdiği ham hal korunmalı.)
        for k, v in data.items():
            if k != "raw" and isinstance(v, str):
                v = v.strip()
                data[k] = v or None
        return data


class OfficerRecord(_Record):
    name: str
    name_latin: str | None = None
    role: str | None = None
    is_legal_entity: bool | None = None
    person_key: str | None = Field(None, max_length=128)
    share_percent: float | None = None
    start_date: date | None = None
    end_date: date | None = None
    raw: dict = Field(default_factory=dict)


class AnnouncementRecord(_Record):
    announcement_date: date | None = None
    type: str | None = None
    title: str | None = None
    url: str | None = None
    external_id: str | None = Field(None, max_length=128)
    raw: dict = Field(default_factory=dict)


class FinancialRecord(_Record):
    """Bir yılın temel finansal göstergeleri. Tutarlar kaynaktaki birimiyle saklanır:
    gerçek tutar = değer x unit_multiplier (ör. Sırbistan: bin dinar -> unit_multiplier=1000)."""

    year: int = Field(ge=-INT32_MAX, le=INT32_MAX)
    currency: str | None = Field(None, max_length=3)
    unit_multiplier: int = Field(1, ge=-INT32_MAX, le=INT32_MAX)
    total_assets: float | None = None
    equity: float | None = None
    loss: float | None = None  # bilançodaki birikmiş zarar kalemi (kaynakta varsa)
    revenue: float | None = None
    net_profit: float | None = None
    net_loss: float | None = None
    employees: int | None = Field(None, ge=-INT32_MAX, le=INT32_MAX)
    raw: dict = Field(default_factory=dict)


class CompanyRecord(_Record):
    country: str
    registration_number: str = Field(max_length=MAX_REG_NUMBER)
    tax_id: str | None = Field(None, max_length=64)
    legal_name: str | None = None
    legal_name_latin: str | None = None
    legal_form: str | None = None
    status: str | None = None
    status_detail: str | None = None
    incorporation_date: date | None = None
    activity_code: str | None = Field(None, max_length=32)
    activity_scheme: str | None = Field(None, max_length=16)  # kodun ait olduğu sınıflandırma (ör. KD2010, KD2025)
    activity_description: str | None = None
    address_full: str | None = None
    city: str | None = None
    source_name: str = Field(max_length=128)
    source_url: str | None = None
    raw: dict = Field(default_factory=dict)
    officers: list[OfficerRecord] = Field(default_factory=list)
    announcements: list[AnnouncementRecord] = Field(default_factory=list)
    financials: list[FinancialRecord] = Field(default_factory=list)

    @field_validator("registration_number")
    @classmethod
    def _strip_reg(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("registration_number boş olamaz")
        return v

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str | None) -> str | None:
        if v is not None and v not in STATUSES:
            raise ValueError(f"geçersiz status: {v!r} (izin verilenler: {STATUSES})")
        return v

    @property
    def record_id(self) -> str:
        return f"{self.country}:{self.registration_number}"
