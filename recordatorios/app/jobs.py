"""Job entrypoint.

    python -m app.jobs          # APScheduler: runs now and every JOB_INTERVAL_MINUTES
    python -m app.jobs --once   # single run, for system cron

A PostgreSQL advisory lock guarantees only one run at a time, even if cron and
the scheduler overlap or several instances are started.
"""

import argparse
import logging
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import Engine, text

from app.agenda.base import AgendaRepository
from app.agenda.stub import StubAgendaRepository, citas_de_ejemplo
from app.channels.sms import BrevoSmsClient
from app.channels.whatsapp import WhatsAppClient
from app.config import Settings, get_settings
from app.db import make_engine, make_session_factory
from app.logging_utils import configurar_logging
from app.services.recordatorios import Resumen, ServicioRecordatorios

logger = logging.getLogger(__name__)

LOCK_ID = 7_301_224_001  # arbitrary, unique to this job


class JobConfigError(RuntimeError):
    pass


def crear_agenda(settings: Settings) -> AgendaRepository:
    if settings.agenda_backend == "stub":
        if not settings.dry_run:
            # The stub contains fictitious phone numbers that may belong to real people.
            raise JobConfigError("AGENDA_BACKEND=stub is only allowed with DRY_RUN=true")
        return StubAgendaRepository(citas_de_ejemplo())
    raise JobConfigError(f"unknown AGENDA_BACKEND: {settings.agenda_backend!r}")


def secretos(settings: Settings) -> list[str]:
    valores = (
        settings.meta_access_token,
        settings.meta_app_secret,
        settings.meta_webhook_verify_token,
        settings.brevo_api_key,
        settings.telefono_hash_key,
    )
    return [v.get_secret_value() for v in valores if v is not None]


@contextmanager
def lock_exclusivo(engine: Engine) -> Iterator[bool]:
    """Yield True if this process got the job lock (always True on non-PostgreSQL)."""
    if engine.dialect.name != "postgresql":
        yield True
        return
    with engine.connect() as conn:
        obtenido = conn.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}).scalar()
        try:
            yield bool(obtenido)
        finally:
            if obtenido:
                conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
                conn.commit()


def construir_ejecucion(settings: Settings, engine: Engine) -> Callable[[], Resumen | None]:
    """Build the per-run callable. Configuration errors surface here, at startup."""
    servicio = ServicioRecordatorios(
        settings,
        make_session_factory(engine),
        crear_agenda(settings),
        WhatsAppClient(settings),
        sms=BrevoSmsClient(settings) if settings.sms_enabled else None,
    )

    def ejecutar() -> Resumen | None:
        with lock_exclusivo(engine) as obtenido:
            if not obtenido:
                logger.warning("another run holds the job lock; skipping this run")
                return None
            try:
                return servicio.ejecutar()
            except Exception:
                logger.exception("run failed; the window cursor was not advanced")
                return None

    return ejecutar


def crear_scheduler(settings: Settings, ejecutar: Callable[[], object]) -> BlockingScheduler:
    scheduler = BlockingScheduler(timezone=UTC)
    scheduler.add_job(
        ejecutar,
        IntervalTrigger(minutes=settings.job_interval_minutes),
        id="recordatorios",
        next_run_time=datetime.now(UTC),
        max_instances=1,  # never overlap within this process
        coalesce=True,  # missed runs collapse into one; the cursor covers the gap
        misfire_grace_time=settings.job_interval_minutes * 60,
    )
    return scheduler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Appointment reminder job")
    parser.add_argument("--once", action="store_true", help="run a single time (for cron)")
    args = parser.parse_args(argv)

    settings = get_settings()
    configurar_logging(settings.log_level, secretos(settings))
    try:
        engine = make_engine(settings.database_url)
        ejecutar = construir_ejecucion(settings, engine)
    except Exception as exc:
        logger.error("startup failed: %s", exc)
        return 2

    logger.info(
        "job starting mode=%s dry_run=%s sms_enabled=%s tipos=%s interval_min=%d",
        "once" if args.once else "scheduler",
        settings.dry_run,
        settings.sms_enabled,
        settings.recordatorio_tipos,
        settings.job_interval_minutes,
    )
    if args.once:
        return 0 if ejecutar() is not None else 1

    scheduler = crear_scheduler(settings, ejecutar)
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    logger.info("job stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
