"""Colombian business days (weekends and national holidays, Ley Emiliani moves included).

Uses the ``holidays`` package (CO calendar, includes Ley 2578 de 2026: Virgen de Chiquinquirá).
Keep the package updated when Congress adds or moves holidays.
"""

from datetime import date
from functools import lru_cache

import holidays


@lru_cache(maxsize=16)
def _festivos(anio: int) -> holidays.HolidayBase:
    return holidays.country_holidays("CO", years=anio)


def es_festivo(dia: date) -> bool:
    return dia in _festivos(dia.year)


def nombre_festivo(dia: date) -> str | None:
    return _festivos(dia.year).get(dia)


def es_habil(dia: date) -> bool:
    return dia.weekday() < 5 and not es_festivo(dia)
