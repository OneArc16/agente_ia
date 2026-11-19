"""Appointment source abstraction. The real data source is not defined yet."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class EstadoCita:
    PROGRAMADA = "programada"
    CONFIRMADA = "confirmada"
    CANCELADA = "cancelada"
    ATENDIDA = "atendida"


ESTADOS_RECORDABLES = frozenset({EstadoCita.PROGRAMADA, EstadoCita.CONFIRMADA})


@dataclass(frozen=True)
class Cita:
    id: str
    paciente_nombre: str
    telefono: str  # normalized to E.164 before use
    inicio_utc: datetime
    sede: str
    estado: str  # programada, confirmada, cancelada, etc.
    opt_in_whatsapp: bool = True
    opt_in_sms: bool = True
    creado_utc: datetime | None = None  # needed for the minimum-notice exclusion rule


class AgendaRepository(Protocol):
    def citas_entre(self, desde_utc: datetime, hasta_utc: datetime) -> list[Cita]:
        """Return appointments with desde_utc <= inicio_utc < hasta_utc (half-open interval).

        Both bounds must be timezone-aware.
        """
        ...


def require_aware(*values: datetime) -> None:
    for value in values:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("datetimes must be timezone-aware (UTC)")
