from datetime import UTC, datetime, timedelta

import pytest

from app.agenda.base import ESTADOS_RECORDABLES, AgendaRepository, Cita, EstadoCita
from app.agenda.stub import StubAgendaRepository, citas_de_ejemplo

T0 = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


def _cita(id_: str, inicio: datetime) -> Cita:
    return Cita(id_, "Nombre", "3001234567", inicio, "Sede", EstadoCita.PROGRAMADA)


def test_stub_satisfies_protocol():
    repo: AgendaRepository = StubAgendaRepository()
    assert repo.citas_entre(T0, T0 + timedelta(hours=1)) == []


def test_interval_is_half_open_and_sorted():
    repo = StubAgendaRepository(
        [
            _cita("fin", T0 + timedelta(minutes=30)),
            _cita("medio", T0 + timedelta(minutes=10)),
            _cita("inicio", T0),
            _cita("antes", T0 - timedelta(seconds=1)),
        ]
    )
    ids = [c.id for c in repo.citas_entre(T0, T0 + timedelta(minutes=30))]
    assert ids == ["inicio", "medio"]


def test_contiguous_windows_never_return_the_same_cita_twice():
    repo = StubAgendaRepository([_cita("borde", T0 + timedelta(minutes=30))])
    first = repo.citas_entre(T0, T0 + timedelta(minutes=30))
    second = repo.citas_entre(T0 + timedelta(minutes=30), T0 + timedelta(minutes=60))
    assert [c.id for c in first + second] == ["borde"]


def test_bounds_in_other_timezone_are_compared_correctly():
    from zoneinfo import ZoneInfo

    bogota = ZoneInfo("America/Bogota")
    repo = StubAgendaRepository([_cita("c", T0)])  # 12:00 UTC == 07:00 Bogota
    desde = datetime(2026, 11, 19, 7, 0, tzinfo=bogota)
    assert [c.id for c in repo.citas_entre(desde, desde + timedelta(minutes=1))] == ["c"]


def test_naive_datetimes_are_rejected():
    repo = StubAgendaRepository()
    with pytest.raises(ValueError):
        repo.citas_entre(datetime(2026, 11, 19), datetime(2026, 11, 20))
    with pytest.raises(ValueError):
        StubAgendaRepository([_cita("naive", datetime(2026, 11, 19))])


def test_sample_data_covers_job_cases():
    citas = citas_de_ejemplo(T0)
    assert all(c.inicio_utc.tzinfo is not None for c in citas)
    assert any(c.estado not in ESTADOS_RECORDABLES for c in citas)
    assert any(not c.opt_in_whatsapp for c in citas)
    assert len({c.id for c in citas}) == len(citas)
