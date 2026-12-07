"""Log ayarı: hem ekrana hem dosyaya.

Uzun taramalarda (günler sürebilen Ermenistan taraması gibi) ne olduğunu sonradan görebilmek için
loglar `logs/corpreg.log` dosyasına da yazılır. Dosya 10 MB'ı geçince yenisine geçilir, en fazla
5 eski dosya saklanır (logs/corpreg.log.1 ... .5), böylece disk dolmaz.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(log_dir: Path, verbose: bool = False) -> Path | None:
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(FORMAT))
    root.addHandler(console)

    log_file = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "corpreg.log"
        fh = RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        fh.setFormatter(logging.Formatter(FORMAT))
        root.addHandler(fh)
    except OSError as e:  # yazma izni yoksa program yine çalışsın, yalnız dosya logu olmasın
        logging.getLogger(__name__).warning("Log dosyası açılamadı (%s): %s", log_dir, e)
        log_file = None

    # Kütüphanelerin istek başına INFO loglarını bastır (kendi debug logumuz zaten var)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return log_file
