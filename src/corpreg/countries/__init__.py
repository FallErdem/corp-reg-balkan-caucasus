"""Ülke modüllerinin kaydı.

Her ülke modülü `@register` ile buraya eklenir. Modüller sonraki aşamalarda yazılacak.
"""

from __future__ import annotations

import importlib
import logging

from corpreg.countries.base import CountryFetcher

log = logging.getLogger(__name__)

REGISTRY: dict[str, type[CountryFetcher]] = {}
# Yüklenirken hata veren modüller: bir ülkenin modülü bozuksa diğerleri yine çalışabilsin diye
# hata burada tutulur, program durdurulmaz.
LOAD_ERRORS: dict[str, str] = {}

# Ülke modüllerinin dosya adları (ör. corpreg/countries/rs.py). Henüz yazılmamış olanlar atlanır.
_MODULES = ("gr", "rs", "bg", "ge", "am")


def register(cls: type[CountryFetcher]) -> type[CountryFetcher]:
    REGISTRY[cls.code] = cls
    return cls


def load_all() -> dict[str, type[CountryFetcher]]:
    for name in _MODULES:
        module = f"corpreg.countries.{name}"
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as e:
            if e.name != module:  # modül var ama içindeki bir import eksik
                LOAD_ERRORS[name.upper()] = repr(e)
                log.error("%s modülü yüklenemedi: %r", name.upper(), e)
        except Exception as e:  # noqa: BLE001 - bozuk modül diğer ülkeleri durdurmasın
            LOAD_ERRORS[name.upper()] = repr(e)
            log.error("%s modülü yüklenemedi: %r", name.upper(), e)
    return REGISTRY
