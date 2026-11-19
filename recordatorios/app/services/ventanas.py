"""Reminder time windows.

Windows are stored and compared in UTC; dates and times shown to patients are
rendered in the clinic's local timezone (America/Bogota by default).

Contiguity: each window starts where the previous processed window ended
(``cursor``), so a delayed or skipped run never leaves gaps. Windows are
half-open, ``[desde, hasta)``, so consecutive windows never overlap.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.agenda.base import require_aware
from app.models import TipoRecordatorio

ANTICIPACION: dict[TipoRecordatorio, timedelta] = {
    TipoRecordatorio.H24: timedelta(hours=24),
    TipoRecordatorio.H2: timedelta(hours=2),
}


@dataclass(frozen=True)
class Ventana:
    tipo: TipoRecordatorio
    desde_utc: datetime
    hasta_utc: datetime


def calcular_ventana(
    tipo: TipoRecordatorio,
    ahora_utc: datetime,
    intervalo: timedelta,
    cursor_utc: datetime | None = None,
) -> Ventana | None:
    """Window of appointment start times to remind in this run.

    - ``hasta`` = now + lead time for the reminder type.
    - ``desde`` = the previous window's ``hasta`` (cursor) or, on the first run,
      ``hasta - intervalo`` (e.g. [now+23h30, now+24h) for 24h with 30 min).
    - ``desde`` is never earlier than now: appointments that already started
      are never reminded, even after a long outage.

    Returns None when there is nothing to process (empty window).
    """
    if intervalo <= timedelta(0):
        raise ValueError("intervalo must be positive")
    require_aware(ahora_utc, *([cursor_utc] if cursor_utc else []))

    hasta = ahora_utc + ANTICIPACION[tipo]
    desde = cursor_utc if cursor_utc is not None else hasta - intervalo
    desde = max(desde, ahora_utc)
    if desde >= hasta:
        return None
    return Ventana(tipo=tipo, desde_utc=desde, hasta_utc=hasta)


_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def fecha_hora_local(inicio_utc: datetime, zona: str) -> tuple[str, str]:
    """Return (date, time) in Spanish for the given timezone, locale-independent.

    Example: ("jueves 20 de noviembre", "3:30 p. m.")
    """
    require_aware(inicio_utc)
    local = inicio_utc.astimezone(ZoneInfo(zona))
    fecha = f"{_DIAS[local.weekday()]} {local.day} de {_MESES[local.month - 1]}"
    hora12 = local.hour % 12 or 12
    sufijo = "a. m." if local.hour < 12 else "p. m."
    return fecha, f"{hora12}:{local.minute:02d} {sufijo}"
