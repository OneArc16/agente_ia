"""In-memory AgendaRepository with fake data, for development and tests."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.agenda.base import Cita, EstadoCita, require_aware


class StubAgendaRepository:
    def __init__(self, citas: Iterable[Cita] = ()) -> None:
        self._citas = list(citas)
        require_aware(*(c.inicio_utc for c in self._citas))

    def citas_entre(self, desde_utc: datetime, hasta_utc: datetime) -> list[Cita]:
        require_aware(desde_utc, hasta_utc)
        return sorted(
            (c for c in self._citas if desde_utc <= c.inicio_utc < hasta_utc),
            key=lambda c: c.inicio_utc,
        )


def citas_de_ejemplo(ahora_utc: datetime | None = None) -> list[Cita]:
    """Fake appointments relative to now, covering the cases the job must handle.

    Names and phone numbers are fictitious.
    """
    ahora = ahora_utc or datetime.now(UTC)
    creado = ahora - timedelta(days=3)
    return [
        Cita(
            "demo-24h",
            "Ana Prueba",
            "3001234567",
            ahora + timedelta(hours=23, minutes=45),
            "Sede Centro",
            EstadoCita.PROGRAMADA,
            creado_utc=creado,
        ),
        Cita(
            "demo-2h",
            "Luis Prueba",
            "+57 300 765 4321",
            ahora + timedelta(hours=1, minutes=45),
            "Sede Norte",
            EstadoCita.CONFIRMADA,
            creado_utc=creado,
        ),
        Cita(
            "demo-cancelada",
            "Eva Prueba",
            "3009998888",
            ahora + timedelta(hours=23, minutes=40),
            "Sede Centro",
            EstadoCita.CANCELADA,
            creado_utc=creado,
        ),
        Cita(
            "demo-sin-optin",
            "Raul Prueba",
            "3005556666",
            ahora + timedelta(hours=1, minutes=40),
            "Sede Norte",
            EstadoCita.PROGRAMADA,
            opt_in_whatsapp=False,
            opt_in_sms=False,
            creado_utc=creado,
        ),
        Cita(
            "demo-tel-invalido",
            "Sofia Prueba",
            "12345",
            ahora + timedelta(hours=23, minutes=50),
            "Sede Centro",
            EstadoCita.PROGRAMADA,
            creado_utc=creado,
        ),
        Cita(
            "demo-reciente",
            "Mario Prueba",
            "3004443333",
            ahora + timedelta(hours=1, minutes=50),
            "Sede Norte",
            EstadoCita.PROGRAMADA,
            creado_utc=ahora - timedelta(minutes=30),
        ),
    ]
