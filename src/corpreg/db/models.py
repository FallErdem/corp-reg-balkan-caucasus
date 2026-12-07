"""Veritabanı tabloları.

companies        : her şirket bir satır; şartname alanları ayrı sütunlarda, kaynağın ham kaydı `raw` sütununda
company_history  : bir şirketin kaydı değiştiğinde ESKİ halinin kopyası
officers         : yöneticiler / ortaklar / temsilciler (bir şirkete çok kişi)
announcements    : ilanlar / duyurular / değişiklik kayıtları (bir şirkete çok kayıt)
checkpoints      : uzun taramalarda "nerede kaldım" bilgisi
runs             : her çalıştırmanın özeti (ne zaman, kaç kayıt eklendi/güncellendi, hata)
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("country", "registration_number"),)

    # Tekil kimlik: "<ülke>:<kayıt_no>"  ör. "RS:07461429"
    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    country: Mapped[str] = mapped_column(String(2), index=True)
    registration_number: Mapped[str] = mapped_column(String(64))

    tax_id: Mapped[str | None] = mapped_column(String(64), index=True)
    legal_name: Mapped[str | None] = mapped_column(Text)
    legal_name_latin: Mapped[str | None] = mapped_column(Text)
    legal_form: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(32), index=True)  # normalize edilmiş durum
    status_detail: Mapped[str | None] = mapped_column(Text)  # kaynağın kendi durum metni
    incorporation_date: Mapped[date | None] = mapped_column(Date)
    activity_code: Mapped[str | None] = mapped_column(String(32))
    activity_description: Mapped[str | None] = mapped_column(Text)
    address_full: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)

    source_name: Mapped[str] = mapped_column(String(128))
    source_url: Mapped[str | None] = mapped_column(Text)

    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Kaynağın tam listesinde artık görünmüyorsa: ilk kez bulunmadığı tam taramanın bitiş zamanı
    # (yeniden görünürse boşalır).
    # Durum (status) bu yüzden DEĞİŞTİRİLMEZ: kaynaktan düşmenin sebebi bilinmez (silinme, geçici hata...).
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    officers: Mapped[list[Officer]] = relationship(
        back_populates="company", cascade="all, delete-orphan", passive_deletes=True
    )
    announcements: Mapped[list[Announcement]] = relationship(
        back_populates="company", cascade="all, delete-orphan", passive_deletes=True
    )


class CompanyHistory(Base):
    __tablename__ = "company_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(
        ForeignKey("companies.record_id", ondelete="CASCADE"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64))  # eski halin özeti
    snapshot: Mapped[dict] = mapped_column(JSONB)  # eski halin tamamı (alanlar + raw + kişiler + ilanlar)
    changed_fields: Mapped[list] = mapped_column(JSONB, default=list)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Officer(Base):
    __tablename__ = "officers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(
        ForeignKey("companies.record_id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    name_latin: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str | None] = mapped_column(Text)
    is_legal_entity: Mapped[bool | None] = mapped_column(Boolean)
    person_key: Mapped[str | None] = mapped_column(String(128))  # kaynağın kişi kimliği
    share_percent: Mapped[float | None] = mapped_column(Numeric)  # ölçek sınırı yok: kaynaktaki değer aynen
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)

    company: Mapped[Company] = relationship(back_populates="officers")


class Announcement(Base):
    __tablename__ = "announcements"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(
        ForeignKey("companies.record_id", ondelete="CASCADE"), index=True
    )
    announcement_date: Mapped[date | None] = mapped_column(Date, index=True)
    type: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(String(128))
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)

    company: Mapped[Company] = relationship(back_populates="announcements")


class Checkpoint(Base):
    __tablename__ = "checkpoints"

    country: Mapped[str] = mapped_column(String(2), primary_key=True)
    task: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_country_started", "country", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    country: Mapped[str] = mapped_column(String(2))
    mode: Mapped[str] = mapped_column(String(16))  # full | incremental | refresh
    status: Mapped[str] = mapped_column(String(16))  # running | success | failed | interrupted | skipped
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
