import logging
import os
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.jobs import (
    JobConfigError,
    construir_ejecucion,
    crear_agenda,
    crear_scheduler,
    lock_exclusivo,
    secretos,
)
from app.logging_utils import REDACTADO, FiltroDatosSensibles, enmascarar_texto

# ---- masking -------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("to=+573001234567 ok", "to=+57******4567 ok"),
        ("to=573001234567", "to=+57******4567"),
        ("tel 300 123 4567.", "tel ******4567."),
        ("tel 300-123-4567", "tel ******4567"),
        ("sin datos: cita=c1 tipo=24h 2026-11-20", "sin datos: cita=c1 tipo=24h 2026-11-20"),
    ],
)
def test_phone_numbers_are_masked(texto, esperado):
    assert enmascarar_texto(texto) == esperado


def test_secrets_are_redacted():
    assert enmascarar_texto("token=EAAGabc123", ["EAAGabc123"]) == f"token={REDACTADO}"


def _registro(msg, args=(), exc_info=None) -> logging.LogRecord:
    return logging.LogRecord("t", logging.ERROR, __file__, 1, msg, args, exc_info)


def test_filter_masks_formatted_args_and_tracebacks():
    filtro = FiltroDatosSensibles(["super-secret-token"])
    try:
        raise ValueError("bad number 3001234567 with super-secret-token")
    except ValueError:
        import sys

        registro = _registro("sending to %s", ("+573001234567",), sys.exc_info())
    filtro.filter(registro)
    salida = logging.Formatter().format(registro)
    assert "3001234567" not in salida
    assert "super-secret-token" not in salida
    assert "+57******4567" in salida and REDACTADO in salida


def test_filter_ignores_too_short_secrets():
    filtro = FiltroDatosSensibles(["ab"])
    registro = _registro("about tabs")
    filtro.filter(registro)
    assert registro.getMessage() == "about tabs"


# ---- job wiring ----------------------------------------------------------


def _settings(**overrides) -> Settings:
    data = dict(database_url="sqlite://", dry_run=True)
    data.update(overrides)
    return Settings(_env_file=None, **data)


def test_stub_agenda_is_refused_outside_dry_run():
    with pytest.raises(JobConfigError):
        crear_agenda(_settings(dry_run=False))


def test_collects_only_configured_secrets():
    s = _settings(meta_access_token="tok-123456", brevo_api_key="key-123456")
    assert sorted(secretos(s)) == ["key-123456", "tok-123456"]


@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    return eng


def test_dry_run_job_runs_end_to_end_with_stub(engine):
    resumen = construir_ejecucion(_settings(), engine)()
    assert resumen is not None and resumen.evaluadas == 6
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM recordatorios_enviados")).scalar() == 0


def test_run_errors_are_logged_and_do_not_crash_scheduler(engine, monkeypatch, caplog):
    from app.services.recordatorios import ServicioRecordatorios

    def boom(self):
        raise ConnectionError("agenda down")

    monkeypatch.setattr(ServicioRecordatorios, "ejecutar", boom)
    ejecutar = construir_ejecucion(_settings(), engine)
    with caplog.at_level(logging.ERROR):
        assert ejecutar() is None
    assert "run failed" in caplog.text


def test_startup_fails_when_sms_enabled_without_brevo(engine):
    from app.channels.sms import SmsConfigError

    with pytest.raises(SmsConfigError):
        construir_ejecucion(_settings(sms_enabled=True), engine)


def test_scheduler_runs_every_interval_without_overlap():
    scheduler = crear_scheduler(_settings(job_interval_minutes=30), lambda: None)
    (job,) = scheduler.get_jobs()
    assert job.trigger.interval == timedelta(minutes=30)
    assert job.max_instances == 1 and job.coalesce is True
    assert job.next_run_time is not None  # first run happens immediately


def test_lock_is_noop_on_sqlite(engine):
    with lock_exclusivo(engine) as obtenido:
        assert obtenido is True


PG_URL = os.environ.get(
    "TEST_POSTGRES_URL",
    "postgresql+psycopg://recordatorios:recordatorios_dev@localhost:5433/recordatorios",
)


@pytest.fixture
def pg_engine():
    eng = create_engine(PG_URL)
    try:
        with eng.connect():
            pass
    except Exception:
        pytest.skip("PostgreSQL not reachable")
    yield eng
    eng.dispose()


def test_postgres_lock_allows_only_one_run_at_a_time(pg_engine):
    with lock_exclusivo(pg_engine) as primero:
        assert primero is True
        with lock_exclusivo(pg_engine) as segundo:
            assert segundo is False
    with lock_exclusivo(pg_engine) as de_nuevo:
        assert de_nuevo is True
