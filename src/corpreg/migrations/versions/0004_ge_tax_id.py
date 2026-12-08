"""Gürcistan kayıtlarına vergi numarası (veri güncellemesi, şema değişmez)

Vergi numarası artık Gürcistan modülünde türetiliyor. Mevcut kayıtlar burada tek seferde doldurulur;
böylece bir sonraki çalıştırmada 1 milyonu aşkın kayıt "değişmiş" görünüp geçmişe yazılmaz.
Ayrıntı ve güvenlik kuralı: corpreg/backfills.py. Boş veritabanında hiçbir şey yapmaz.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

import logging

from alembic import op

from corpreg.backfills import backfill_ge_tax_id

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    stats = backfill_ge_tax_id(op.get_bind())
    if stats:
        logging.getLogger(__name__).warning("GE vergi numarası dolduruldu: %s", dict(stats))


def downgrade() -> None:
    # Vergi numarası kaynaktan türetildiği için geri almaya gerek yok; eski koda dönülürse kayıtlar
    # bir sonraki çalıştırmada normal yoldan güncellenir.
    pass
