import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

from app.agenda.base import Cita, EstadoCita
from app.agenda.stub import StubAgendaRepository, citas_de_ejemplo
from app.channels.whatsapp import ResultadoEnvio
from app.config import Settings
from app.db import Base, make_session_factory
from app.models import (
    Canal,
    CursorVentana,
    EstadoRecordatorio,
    RecordatorioEnviado,
    TipoRecordatorio,
)
from app.services.recordatorios import (
    CODIGO_REVISION,
    RecordatoriosConfigError,
    ServicioRecordatorios,
)

T0 = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
EN_24H = T0 + timedelta(hours=23, minutes=45)
EN_2H = T0 + timedelta(hours=1, minutes=45)


class FakeWhatsApp:
    def __init__(self, resultados: list[ResultadoEnvio] | None = None) -> None:
        self.enviados: list[tuple[str, list[str]]] = []
        self._resultados = list(resultados or [])
        self._n = 0

    def enviar_plantilla(self, to_e164: str, parametros: Sequence[str]) -> ResultadoEnvio:
        self.enviados.append((to_e164, list(parametros)))
        self._n += 1
        if self._resultados:
            return self._resultados.pop(0)
        return ResultadoEnvio(ok=True, message_id=f"wamid.{self._n}", http_status=200)


class Reloj:
    def __init__(self, ahora: datetime) -> None:
        self.ahora = ahora

    def __call__(self) -> datetime:
        return self.ahora


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="sqlite://",
        dry_run=False,
        telefono_hash_key="test-key",
        clinica_telefono_contacto="605 000 0000",
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


@pytest.fixture
def sessions():
    from sqlalchemy import create_engine

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def _cita(id_="c1", inicio=EN_24H, **kw) -> Cita:
    base = dict(
        id=id_,
        paciente_nombre="ana maría pérez",
        telefono="3001234567",
        inicio_utc=inicio,
        sede="Sede Centro",
        estado=EstadoCita.PROGRAMADA,
        creado_utc=T0 - timedelta(days=3),
    )
    base.update(kw)
    return Cita(**base)


def _servicio(sessions, citas, whatsapp=None, reloj=None, **settings_overrides):
    return ServicioRecordatorios(
        _settings(**settings_overrides),
        sessions,
        StubAgendaRepository(citas),
        whatsapp or FakeWhatsApp(),
        reloj=reloj or Reloj(T0),
    )


def _filas(sessions) -> list[RecordatorioEnviado]:
    with sessions() as s:
        return list(s.scalars(select(RecordatorioEnviado).order_by(RecordatorioEnviado.id)))


# ---- happy path ----------------------------------------------------------


def test_sends_24h_and_2h_reminders_with_template_params(sessions):
    wa = FakeWhatsApp()
    resumen = _servicio(sessions, [_cita("a", EN_24H), _cita("b", EN_2H)], wa).ejecutar()

    assert (resumen.evaluadas, resumen.enviadas, resumen.omitidas, resumen.fallidas) == (2, 2, 0, 0)
    filas = {(f.cita_id, f.tipo): f for f in _filas(sessions)}
    assert filas[("a", TipoRecordatorio.H24)].estado is EstadoRecordatorio.SENT
    assert filas[("b", TipoRecordatorio.H2)].provider_message_id.startswith("wamid.")
    assert all(f.canal is Canal.WHATSAPP for f in filas.values())

    to, params = wa.enviados[0]
    assert to == "+573001234567"
    # EN_24H = 2026-11-20 11:45 UTC = 06:45 Bogota
    assert params == ["Ana", "viernes 20 de noviembre", "6:45 a. m.", "Sede Centro", "605 000 0000"]


def test_stored_phone_is_keyed_hash_not_plain_number(sessions):
    _servicio(sessions, [_cita()]).ejecutar()
    (fila,) = _filas(sessions)
    assert "3001234567" not in fila.telefono_hash
    assert len(fila.telefono_hash) == 64


# ---- idempotency ---------------------------------------------------------


def test_running_twice_at_same_time_does_not_duplicate(sessions):
    wa = FakeWhatsApp()
    citas = [_cita("a", EN_24H)]
    _servicio(sessions, citas, wa).ejecutar()
    _servicio(sessions, citas, wa).ejecutar()
    assert len(wa.enviados) == 1
    assert len(_filas(sessions)) == 1


def test_already_claimed_reminder_is_skipped_even_if_cursor_is_lost(sessions):
    wa = FakeWhatsApp()
    citas = [_cita("a", EN_24H)]
    _servicio(sessions, citas, wa).ejecutar()
    with sessions() as s:  # simulate lost cursor: the window is re-read
        s.query(CursorVentana).delete()
        s.commit()
    resumen = _servicio(sessions, citas, wa).ejecutar()
    assert len(wa.enviados) == 1
    assert resumen.motivos_omision == {"ya_reclamado": 1}


def test_consecutive_runs_advance_cursor_and_cover_new_citas(sessions):
    wa = FakeWhatsApp()
    reloj = Reloj(T0)
    nueva = _cita("n", T0 + timedelta(hours=24, minutes=10))  # inside the next 24h window
    _servicio(sessions, [nueva], wa, reloj).ejecutar()
    assert wa.enviados == []
    reloj.ahora = T0 + timedelta(minutes=37)  # delayed run
    _servicio(sessions, [nueva], wa, reloj).ejecutar()
    assert len(wa.enviados) == 1
    with sessions() as s:
        cursor = s.get(CursorVentana, TipoRecordatorio.H24)
        assert cursor.hasta_utc.replace(tzinfo=UTC) == reloj.ahora + timedelta(hours=24)


def test_agenda_failure_does_not_advance_cursor(sessions):
    class AgendaRota:
        def citas_entre(self, desde, hasta):
            raise ConnectionError("agenda down")

    servicio = ServicioRecordatorios(
        _settings(), sessions, AgendaRota(), FakeWhatsApp(), reloj=Reloj(T0)
    )
    with pytest.raises(ConnectionError):
        servicio.ejecutar()
    with sessions() as s:
        assert s.scalars(select(CursorVentana)).all() == []


# ---- exclusions ----------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "motivo"),
    [
        ({"estado": EstadoCita.CANCELADA}, "estado_cancelada"),
        ({"estado": EstadoCita.ATENDIDA}, "estado_atendida"),
        ({"opt_in_whatsapp": False}, "sin_opt_in_whatsapp"),
    ],
)
def test_excluded_citas_are_not_sent_nor_recorded(sessions, overrides, motivo):
    wa = FakeWhatsApp()
    resumen = _servicio(sessions, [_cita(**overrides)], wa).ejecutar()
    assert wa.enviados == []
    assert _filas(sessions) == []
    assert resumen.motivos_omision == {motivo: 1}


def test_confirmed_citas_are_reminded(sessions):
    resumen = _servicio(sessions, [_cita(estado=EstadoCita.CONFIRMADA)]).ejecutar()
    assert resumen.enviadas == 1


def test_citas_created_with_short_notice_are_excluded(sessions):
    reciente = _cita(creado_utc=EN_24H - timedelta(hours=5))
    resumen = _servicio(sessions, [reciente], min_anticipacion_horas=6).ejecutar()
    assert resumen.motivos_omision == {"poca_anticipacion": 1}


def test_min_notice_zero_disables_the_rule(sessions):
    reciente = _cita(creado_utc=EN_24H - timedelta(minutes=5))
    assert _servicio(sessions, [reciente]).ejecutar().enviadas == 1


# ---- invalid phones ------------------------------------------------------


@pytest.mark.parametrize("telefono", ["12345", "6015551234", ""])
def test_invalid_phone_is_recorded_as_skipped(sessions, telefono):
    wa = FakeWhatsApp()
    resumen = _servicio(sessions, [_cita(telefono=telefono)], wa).ejecutar()
    assert wa.enviados == []
    (fila,) = _filas(sessions)
    assert fila.estado is EstadoRecordatorio.SKIPPED
    assert fila.error_codigo == "telefono_invalido"
    assert resumen.motivos_omision == {"telefono_invalido": 1}


# ---- provider failures ---------------------------------------------------


def test_failed_send_is_recorded_with_error_and_not_retried_next_run(sessions):
    fallo = ResultadoEnvio(ok=False, http_status=400, error_codigo="131026", error_detalle="x")
    wa = FakeWhatsApp([fallo])
    resumen = _servicio(sessions, [_cita()], wa).ejecutar()
    assert resumen.fallidas == 1
    (fila,) = _filas(sessions)
    assert (fila.estado, fila.error_codigo) == (EstadoRecordatorio.FAILED, "131026")
    _servicio(sessions, [_cita()], wa).ejecutar()
    assert len(wa.enviados) == 1


def test_crash_after_claim_leaves_pending_and_is_flagged_not_resent(sessions, caplog):
    class WhatsAppQueSeCae(FakeWhatsApp):
        def enviar_plantilla(self, to_e164, parametros):
            raise SystemExit("process killed")

    with pytest.raises(SystemExit):
        _servicio(sessions, [_cita()], WhatsAppQueSeCae()).ejecutar()
    (fila,) = _filas(sessions)
    assert fila.estado is EstadoRecordatorio.PENDING

    wa = FakeWhatsApp()
    reloj = Reloj(datetime.now(UTC) + timedelta(minutes=15))
    with sessions() as s:  # forget the window so the cita is evaluated again
        s.query(CursorVentana).delete()
        s.commit()
    with caplog.at_level(logging.ERROR):
        resumen = _servicio(
            sessions, [_cita(inicio=reloj.ahora + timedelta(hours=23, minutes=45))], wa, reloj
        ).ejecutar()
    assert wa.enviados == []
    assert resumen.pendientes_revision == 1
    (fila,) = _filas(sessions)
    assert (fila.estado, fila.error_codigo) == (EstadoRecordatorio.PENDING, CODIGO_REVISION)
    assert "ALERT" in caplog.text


# ---- dry run -------------------------------------------------------------


def test_dry_run_writes_nothing_and_logs_masked_phone(sessions, caplog):
    wa = FakeWhatsApp()
    with caplog.at_level(logging.INFO):
        resumen = _servicio(
            sessions, citas_de_ejemplo(T0), wa, dry_run=True, telefono_hash_key=None
        ).ejecutar()
    assert _filas(sessions) == []
    with sessions() as s:
        assert s.scalars(select(CursorVentana)).all() == []
    assert resumen.enviadas == 3  # demo-24h, demo-2h, demo-reciente (min notice rule off)
    assert "3001234567" not in caplog.text
    assert "Ana Prueba" not in caplog.text


# ---- configuration -------------------------------------------------------


def test_only_configured_types_are_processed(sessions):
    resumen = _servicio(
        sessions, [_cita("a", EN_24H), _cita("b", EN_2H)], recordatorio_tipos="2h"
    ).ejecutar()
    assert resumen.evaluadas == 1
    assert {f.tipo for f in _filas(sessions)} == {TipoRecordatorio.H2}


@pytest.mark.parametrize("campo", ["telefono_hash_key", "clinica_telefono_contacto"])
def test_missing_required_settings_fail_fast_outside_dry_run(sessions, campo):
    with pytest.raises(RecordatoriosConfigError):
        _servicio(sessions, [], **{campo: None})


def test_invalid_recordatorio_tipos_rejected():
    with pytest.raises(ValueError):
        _settings(recordatorio_tipos="24h,1h")
