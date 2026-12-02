import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook

from app.atenciones import RepositorioAtenciones
from app.config import Settings
from app.correo import ResultadoCorreo
from app.jobs import Ejecutor, crear_scheduler, fechas_a_reportar, secretos
from app.registro import FAILED, PENDING, SENT, RegistroEnvios
from tests.conftest import DIA

# 2026-11-30 17:30 Bogota == 22:30 UTC
A_LAS_530 = datetime(2026, 11, 30, 22, 30, tzinfo=UTC)
ALERTA = timedelta(minutes=15)


class FakeCorreo:
    def __init__(self, resultados=None, excepcion=None):
        self.enviados = []
        self._resultados = list(resultados or [])
        self._excepcion = excepcion

    def enviar(self, reporte, destinatarios):
        if self._excepcion:
            raise self._excepcion
        self.enviados.append((reporte, list(destinatarios)))
        return (
            self._resultados.pop(0) if self._resultados else ResultadoCorreo(True, http_status=202)
        )


def _settings(**overrides) -> Settings:
    data = dict(
        atenciones_database_url="sqlite://",
        dry_run=False,
        reporte_destinatarios="a@clinica.com,b@clinica.com",
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _ejecutor(engine, correo=None, registro=None, reloj=A_LAS_530, **overrides):
    s = _settings(**overrides)
    return Ejecutor(
        s,
        RepositorioAtenciones(engine),
        correo or FakeCorreo(),
        registro if registro is not None else (None if s.dry_run else RegistroEnvios(":memory:")),
        reloj=lambda: reloj,
    )


# ---- date / schedule -------------------------------------------------------


def test_today_is_computed_in_bogota_time():
    # 2026-12-01 03:00 UTC is still 2026-11-30 22:00 in Bogota
    ejecutor = _ejecutor(None, reloj=datetime(2026, 12, 1, 3, 0, tzinfo=UTC))
    assert ejecutor.hoy() == date(2026, 11, 30)


BOG = ZoneInfo("America/Bogota")


def _disparos(scheduler, desde: datetime, n: int) -> list[datetime]:
    (job,) = scheduler.get_jobs()
    salida, previo, actual = [], None, desde
    for _ in range(n):
        proximo = job.trigger.get_next_fire_time(previo, actual)
        salida.append(proximo)
        previo, actual = proximo, proximo + timedelta(minutes=1)
    return salida


def test_scheduler_runs_monday_to_friday_at_8am_bogota(engine):
    scheduler = crear_scheduler(_settings(), _ejecutor(engine))
    (job,) = scheduler.get_jobs()
    assert job.max_instances == 1 and job.coalesce is True
    # from Saturday 2026-11-28: next fires are Mon..Fri 08:00, then the next Monday
    disparos = _disparos(scheduler, datetime(2026, 11, 28, 9, tzinfo=BOG), 6)
    assert [d.date() for d in disparos] == [
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2026, 12, 2),
        date(2026, 12, 3),
        date(2026, 12, 4),
        date(2026, 12, 7),
    ]
    assert all((d.hour, d.minute) == (8, 0) for d in disparos)
    assert disparos[0].utcoffset() == timedelta(hours=-5)


def test_custom_send_time_and_days(engine):
    s = _settings(reporte_hora="18:05", reporte_dias="mon-sat")
    (d,) = _disparos(crear_scheduler(s, _ejecutor(engine)), datetime(2026, 12, 5, 9, tzinfo=BOG), 1)
    assert (d.date(), d.hour, d.minute) == (date(2026, 12, 5), 18, 5)  # Saturday


# ---- which dates are reported ------------------------------------------------


@pytest.mark.parametrize(
    ("hoy", "esperado"),
    [
        (date(2026, 12, 1), [date(2026, 11, 30)]),  # Tuesday -> Monday
        (date(2026, 12, 4), [date(2026, 12, 3)]),  # Friday -> Thursday
    ],
)
def test_weekdays_report_the_previous_day(hoy, esperado):
    assert fechas_a_reportar(hoy, lambda d: True) == esperado


def test_monday_reports_friday_and_skips_empty_weekend():
    assert fechas_a_reportar(date(2026, 12, 7), lambda d: False) == [date(2026, 12, 4)]


def test_monday_adds_weekend_days_with_attentions():
    sabado = date(2026, 12, 5)
    assert fechas_a_reportar(date(2026, 12, 7), lambda d: d == sabado) == [
        date(2026, 12, 4),
        sabado,
    ]


def test_repository_detects_days_with_attentions(engine):
    repo = RepositorioAtenciones(engine)
    assert repo.hay_atenciones(DIA) is True
    assert repo.hay_atenciones(date(2026, 1, 1)) is False


def test_scheduled_run_sends_previous_day(engine):
    correo = FakeCorreo()
    martes_8am = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)  # Tue 08:00 Bogota -> report Mon 11-30
    ejecutor = _ejecutor(engine, correo, reloj=martes_8am)
    assert ejecutor.fechas_programadas() == [DIA]
    assert ejecutor.ejecutar(ejecutor.fechas_programadas()[0]).estado == "sent"
    assert correo.enviados[0][0].asunto.startswith("Atenciones realizadas – lunes 30 de noviembre")


# ---- sending ---------------------------------------------------------------


def test_sends_report_of_the_date_to_configured_recipients(engine):
    correo = FakeCorreo()
    resultado = _ejecutor(engine, correo).ejecutar(DIA)
    assert (resultado.estado, resultado.total) == ("sent", 3)
    ((reporte, destinatarios),) = correo.enviados
    assert destinatarios == ["a@clinica.com", "b@clinica.com"]
    assert reporte.asunto.endswith("– 3")


def test_same_date_is_never_sent_twice(engine):
    correo, registro = FakeCorreo(), RegistroEnvios(":memory:")
    _ejecutor(engine, correo, registro).ejecutar(DIA)
    resultado = _ejecutor(engine, correo, registro).ejecutar(DIA)
    assert resultado == resultado.__class__("skipped", motivo="ya_enviado")
    assert len(correo.enviados) == 1
    assert registro.estado(DIA) == SENT


def test_forced_resend(engine):
    correo, registro = FakeCorreo(), RegistroEnvios(":memory:")
    _ejecutor(engine, correo, registro).ejecutar(DIA)
    assert _ejecutor(engine, correo, registro).ejecutar(DIA, forzar=True).estado == "sent"
    assert len(correo.enviados) == 2


def test_failed_send_is_recorded_alerted_and_retryable(engine, caplog):
    registro = RegistroEnvios(":memory:")
    fallo = ResultadoCorreo(False, http_status=403, error="ErrorAccessDenied")
    with caplog.at_level(logging.ERROR):
        resultado = _ejecutor(engine, FakeCorreo([fallo]), registro).ejecutar(DIA)
    assert (resultado.estado, resultado.motivo) == ("failed", "ErrorAccessDenied")
    assert registro.estado(DIA) == FAILED
    assert "ALERT" in caplog.text
    assert _ejecutor(engine, FakeCorreo(), registro).ejecutar(DIA).estado == "sent"


def test_exceptions_are_recorded_as_failed(engine, caplog):
    registro = RegistroEnvios(":memory:")
    correo = FakeCorreo(excepcion=RuntimeError("unexpected"))
    with caplog.at_level(logging.ERROR):
        resultado = _ejecutor(engine, correo, registro).ejecutar(DIA)
    assert resultado.estado == "failed" and registro.estado(DIA) == FAILED
    assert "ALERT" in caplog.text


def test_database_errors_are_recorded_as_failed(caplog):
    from sqlalchemy import create_engine

    vacia = create_engine("sqlite://")  # no tables -> OperationalError
    registro = RegistroEnvios(":memory:")
    with caplog.at_level(logging.ERROR):
        resultado = _ejecutor(vacia, registro=registro).ejecutar(DIA)
    assert (resultado.estado, resultado.motivo) == ("failed", "OperationalError")


def test_stale_pending_is_alerted_and_not_resent(engine, caplog):
    correo, registro = FakeCorreo(), RegistroEnvios(":memory:")
    registro.reclamar(DIA, A_LAS_530, ALERTA)  # simulate a run that died mid-send
    tarde = A_LAS_530 + timedelta(minutes=30)
    with caplog.at_level(logging.ERROR):
        resultado = _ejecutor(engine, correo, registro, reloj=tarde).ejecutar(DIA)
    assert resultado.motivo == "pendiente_revision"
    assert correo.enviados == [] and registro.estado(DIA) == PENDING
    assert "ALERT" in caplog.text


def test_fresh_pending_means_run_in_progress(engine):
    registro = RegistroEnvios(":memory:")
    registro.reclamar(DIA, A_LAS_530, ALERTA)
    resultado = _ejecutor(engine, registro=registro).ejecutar(DIA)
    assert resultado.motivo == "en_curso"


# ---- dry run ---------------------------------------------------------------


def test_dry_run_builds_report_without_registry(engine, tmp_path):
    correo = FakeCorreo([ResultadoCorreo(True, dry_run=True)])
    resultado = _ejecutor(engine, correo, dry_run=True).ejecutar(DIA, guardar_excel=str(tmp_path))
    assert (resultado.estado, resultado.total) == ("dry_run", 3)
    libro = load_workbook(tmp_path / "atenciones_2026-11-30.xlsx")
    assert libro["Atenciones"].max_row == 4


def test_logs_have_no_patient_data(engine, caplog):
    with caplog.at_level(logging.DEBUG):
        _ejecutor(engine).ejecutar(DIA)
    assert "1000000001" not in caplog.text and "ANA" not in caplog.text


def test_secrets_include_db_password_and_client_secret():
    s = _settings(
        atenciones_database_url="mysql://user:pa%40ss@10.0.0.1:3306/db",
        brevo_api_key="xkeysib-123456",
    )
    valores = secretos(s)
    assert "pa@ss" in valores and "xkeysib-123456" in valores


@pytest.mark.parametrize("estado", [SENT, FAILED])
def test_registry_persists_on_disk(tmp_path, estado):
    ruta = str(tmp_path / "sub" / "registro.sqlite3")
    r1 = RegistroEnvios(ruta)
    r1.reclamar(DIA, A_LAS_530, ALERTA)
    r1.marcar(DIA, estado, total=3)
    assert RegistroEnvios(ruta).estado(DIA) == estado


def test_invalid_recipients_file_fails_the_run_and_sends_nothing(engine, tmp_path, caplog):
    ruta = tmp_path / "destinatarios.txt"
    ruta.write_text("a@clinica.com\nmal-correo\n", encoding="utf-8")
    correo, registro = FakeCorreo(), RegistroEnvios(":memory:")
    s = _settings(reporte_destinatarios_archivo=str(ruta))
    ejecutor = Ejecutor(s, RepositorioAtenciones(engine), correo, registro, reloj=lambda: A_LAS_530)
    with caplog.at_level(logging.ERROR):
        resultado = ejecutor.ejecutar(DIA)
    assert resultado.estado == "failed" and correo.enviados == []
    assert registro.estado(DIA) == FAILED and "ALERT" in caplog.text


# ---- Colombian holidays ------------------------------------------------------


def test_colombian_calendar_knows_holidays_and_emiliani_moves():
    from app.calendario import es_habil, nombre_festivo

    assert not es_habil(date(2026, 12, 8))  # Inmaculada Concepción (Tuesday)
    assert not es_habil(date(2026, 11, 16))  # Independencia de Cartagena moved to Monday
    assert not es_habil(date(2026, 7, 13))  # Virgen de Chiquinquirá (Ley 2578 de 2026) -> Monday
    assert not es_habil(date(2026, 12, 5))  # Saturday
    assert es_habil(date(2026, 12, 7)) and es_habil(date(2026, 11, 11))
    assert "Inmaculada" in nombre_festivo(date(2026, 12, 8))


@pytest.mark.parametrize(
    ("hoy", "esperado"),
    [
        (date(2026, 12, 9), [date(2026, 12, 7)]),  # Wed after Tue holiday -> Monday
        (date(2026, 11, 17), [date(2026, 11, 13)]),  # Tue after Monday holiday -> Friday
        (date(2026, 7, 14), [date(2026, 7, 10)]),  # after Chiquinquirá Monday -> Friday
        (date(2026, 12, 28), [date(2026, 12, 24)]),  # Monday after Christmas Friday -> Thursday
    ],
)
def test_report_covers_the_last_business_day(hoy, esperado):
    assert fechas_a_reportar(hoy, lambda d: False) == esperado


def test_holiday_with_attentions_is_reported_separately():
    festivo = date(2026, 12, 8)
    assert fechas_a_reportar(date(2026, 12, 9), lambda d: d == festivo) == [
        date(2026, 12, 7),
        festivo,
    ]


def test_scheduler_sends_nothing_on_a_holiday(engine):
    correo = FakeCorreo()
    festivo_8am = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)  # Tue 2026-12-08 08:00 Bogota
    scheduler = crear_scheduler(_settings(), _ejecutor(engine, correo, reloj=festivo_8am))
    (job,) = scheduler.get_jobs()
    job.func()
    assert correo.enviados == []
