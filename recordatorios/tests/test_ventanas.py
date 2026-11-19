from datetime import UTC, datetime, timedelta

import pytest

from app.agenda.base import Cita, EstadoCita
from app.agenda.stub import StubAgendaRepository
from app.models import TipoRecordatorio
from app.services.ventanas import calcular_ventana, fecha_hora_local

H24, H2 = TipoRecordatorio.H24, TipoRecordatorio.H2
INTERVALO = timedelta(minutes=30)
T0 = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


def test_first_run_24h_window_matches_spec():
    v = calcular_ventana(H24, T0, INTERVALO)
    assert v.desde_utc == T0 + timedelta(hours=23, minutes=30)
    assert v.hasta_utc == T0 + timedelta(hours=24)


def test_first_run_2h_window_matches_spec():
    v = calcular_ventana(H2, T0, INTERVALO)
    assert v.desde_utc == T0 + timedelta(hours=1, minutes=30)
    assert v.hasta_utc == T0 + timedelta(hours=2)


@pytest.mark.parametrize("tipo", [H24, H2])
def test_on_time_runs_are_contiguous(tipo):
    v1 = calcular_ventana(tipo, T0, INTERVALO)
    v2 = calcular_ventana(tipo, T0 + INTERVALO, INTERVALO, cursor_utc=v1.hasta_utc)
    assert v2.desde_utc == v1.hasta_utc
    assert v2.hasta_utc - v2.desde_utc == INTERVALO


@pytest.mark.parametrize("tipo", [H24, H2])
def test_delayed_run_leaves_no_gap(tipo):
    v1 = calcular_ventana(tipo, T0, INTERVALO)
    retrasada = T0 + INTERVALO + timedelta(minutes=7)
    v2 = calcular_ventana(tipo, retrasada, INTERVALO, cursor_utc=v1.hasta_utc)
    assert v2.desde_utc == v1.hasta_utc
    assert v2.hasta_utc == retrasada + (v1.hasta_utc - T0)


@pytest.mark.parametrize("tipo", [H24, H2])
def test_skipped_run_is_covered_by_next_run(tipo):
    v1 = calcular_ventana(tipo, T0, INTERVALO)
    v3 = calcular_ventana(tipo, T0 + 2 * INTERVALO, INTERVALO, cursor_utc=v1.hasta_utc)
    assert v3.desde_utc == v1.hasta_utc
    assert v3.hasta_utc - v3.desde_utc == 2 * INTERVALO


def test_citas_on_every_boundary_are_reminded_exactly_once_across_irregular_runs():
    runs = [T0, T0 + timedelta(minutes=37), T0 + timedelta(minutes=95), T0 + timedelta(hours=2)]
    inicio = T0 + timedelta(hours=23, minutes=30)
    citas = [
        Cita(f"c{i}", "N", "3001234567", inicio + timedelta(minutes=m), "S", EstadoCita.PROGRAMADA)
        for i, m in enumerate(range(0, 150, 1))
    ]
    repo = StubAgendaRepository(citas)
    vistas: list[str] = []
    cursor = None
    for ahora in runs:
        v = calcular_ventana(H24, ahora, INTERVALO, cursor_utc=cursor)
        vistas += [c.id for c in repo.citas_entre(v.desde_utc, v.hasta_utc)]
        cursor = v.hasta_utc
    assert len(vistas) == len(set(vistas))
    hasta_final = runs[-1] + timedelta(hours=24)
    assert set(vistas) == {c.id for c in citas if c.inicio_utc < hasta_final}


def test_window_never_starts_in_the_past_after_long_outage():
    v1 = calcular_ventana(H2, T0, INTERVALO)
    mucho_despues = T0 + timedelta(hours=10)
    v2 = calcular_ventana(H2, mucho_despues, INTERVALO, cursor_utc=v1.hasta_utc)
    assert v2.desde_utc == mucho_despues
    assert v2.hasta_utc == mucho_despues + timedelta(hours=2)


def test_rerun_at_same_instant_returns_empty_window():
    v1 = calcular_ventana(H24, T0, INTERVALO)
    assert calcular_ventana(H24, T0, INTERVALO, cursor_utc=v1.hasta_utc) is None


def test_cursor_ahead_of_now_returns_empty_window():
    adelantado = T0 + timedelta(hours=30)
    assert calcular_ventana(H24, T0, INTERVALO, cursor_utc=adelantado) is None


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError):
        calcular_ventana(H24, T0, timedelta(0))
    with pytest.raises(ValueError):
        calcular_ventana(H24, datetime(2026, 11, 19, 12, 0), INTERVALO)


def test_local_date_changes_day_in_bogota():
    # 2026-11-20 03:30 UTC == 2026-11-19 22:30 in Bogota (UTC-5)
    fecha, hora = fecha_hora_local(datetime(2026, 11, 20, 3, 30, tzinfo=UTC), "America/Bogota")
    assert (fecha, hora) == ("jueves 19 de noviembre", "10:30 p. m.")


@pytest.mark.parametrize(
    ("utc_hour", "esperado"),
    [(5, "12:00 a. m."), (16, "11:00 a. m."), (17, "12:00 p. m."), (18, "1:00 p. m.")],
)
def test_local_time_12h_format(utc_hour, esperado):
    _, hora = fecha_hora_local(datetime(2026, 11, 19, utc_hour, 0, tzinfo=UTC), "America/Bogota")
    assert hora == esperado
