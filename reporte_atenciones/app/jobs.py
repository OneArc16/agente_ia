"""Entrypoint.

    python -m app.jobs                         # scheduler: REPORTE_DIAS at REPORTE_HORA (Bogota)
    python -m app.jobs --once                  # run the scheduled logic now (previous day)
    python -m app.jobs --fecha 2026-11-27      # a specific date (implies --once)
    python -m app.jobs --once --forzar         # resend even if already sent
    python -m app.jobs --once --guardar-excel salidas/   # also save the Excel locally

DRY_RUN=true (default) builds the report without sending the email.
"""

import argparse
import logging
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.engine import make_url

from app.atenciones import RepositorioAtenciones
from app.calendario import es_habil, nombre_festivo
from app.config import Settings, get_settings
from app.correo import ClienteBrevo
from app.db import make_engine_solo_lectura, normalizar_url
from app.logging_utils import configurar_logging
from app.registro import FAILED, SENT, RegistroEnvios
from app.reporte import construir_reporte

logger = logging.getLogger(__name__)

REINTENTOS = 3
ESPERA_REINTENTO = timedelta(minutes=15)


@dataclass(frozen=True)
class Resultado:
    estado: str  # sent | dry_run | skipped | failed
    total: int | None = None
    motivo: str | None = None


class Ejecutor:
    def __init__(
        self,
        settings: Settings,
        repositorio: RepositorioAtenciones,
        correo: ClienteBrevo,
        registro: RegistroEnvios | None,
        reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._s = settings
        self._repo = repositorio
        self._correo = correo
        self._registro = registro
        self._reloj = reloj

    def hoy(self) -> date:
        return self._reloj().astimezone(ZoneInfo(self._s.timezone)).date()

    def fechas_programadas(self) -> list[date]:
        return fechas_a_reportar(self.hoy(), self._repo.hay_atenciones)

    def ejecutar(
        self, fecha: date, forzar: bool = False, guardar_excel: str | None = None
    ) -> Resultado:
        if not self._s.dry_run:
            reclamo = self._registro.reclamar(
                fecha,
                self._reloj(),
                timedelta(minutes=self._s.pending_alerta_minutos),
                forzar=forzar,
            )
            if not reclamo.ok:
                if reclamo.motivo == "pendiente_revision":
                    logger.error(
                        "ALERT report %s stuck in 'pending' (a run may have died mid-send); "
                        "not resent automatically. Check the mailbox and use --forzar if needed",
                        fecha,
                    )
                else:
                    logger.info("report %s skipped: %s", fecha, reclamo.motivo)
                return Resultado("skipped", motivo=reclamo.motivo)

        total = None
        try:
            datos = self._repo.datos_del_dia(fecha)
            reporte = construir_reporte(datos)
            total = reporte.total
            if guardar_excel:
                destino = Path(guardar_excel) / reporte.adjunto_nombre
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(reporte.adjunto_bytes)
                logger.info("excel saved to %s", destino)
            resultado = self._correo.enviar(reporte, self._s.destinatarios)
        except Exception as exc:
            logger.exception("report %s failed", fecha)
            return self._fallo(fecha, total, type(exc).__name__)

        logger.info(
            "report %s built: atendidas=%d activadas_sin_cerrar=%d dry_run=%s",
            fecha,
            reporte.total,
            datos.activadas_sin_cerrar,
            resultado.dry_run,
        )
        if resultado.dry_run:
            return Resultado("dry_run", total=total)
        if not resultado.ok:
            return self._fallo(fecha, total, resultado.error)
        self._registro.marcar(fecha, SENT, total=total)
        return Resultado("sent", total=total)

    def _fallo(self, fecha: date, total: int | None, error: str | None) -> Resultado:
        if self._registro is not None and not self._s.dry_run:
            self._registro.marcar(fecha, FAILED, total=total, error=error)
        logger.error("ALERT daily report %s was NOT sent: %s", fecha, error)
        return Resultado("failed", total=total, motivo=error)


def fechas_a_reportar(
    hoy: date,
    hay_atenciones: Callable[[date], bool],
    es_dia_habil: Callable[[date], bool] = es_habil,
) -> list[date]:
    """Dates covered by the report sent on ``hoy``.

    User rules: the previous business day (Monday -> Friday; after a holiday -> the last
    business day before it). Non-business days in between (weekends, holidays) are added
    only if they had attended appointments, each in its own email.
    """
    dia = hoy - timedelta(days=1)
    extras: list[date] = []
    while not es_dia_habil(dia):
        if hay_atenciones(dia):
            extras.append(dia)
        dia -= timedelta(days=1)
    return [dia] + sorted(extras)


def secretos(settings: Settings) -> list[str]:
    valores = [settings.brevo_api_key.get_secret_value()] if settings.brevo_api_key else []
    url = settings.atenciones_database_url.get_secret_value()
    try:
        password = make_url(normalizar_url(url)).password
    except Exception:
        password = None
    return valores + [url] + ([password] if password else [])


def construir_ejecutor(settings: Settings) -> Ejecutor:
    engine = make_engine_solo_lectura(settings.atenciones_database_url.get_secret_value())
    return Ejecutor(
        settings,
        RepositorioAtenciones(engine),
        ClienteBrevo(settings),
        None if settings.dry_run else RegistroEnvios(settings.registro_path),
    )


def crear_scheduler(settings: Settings, ejecutor: Ejecutor) -> BlockingScheduler:
    zona = ZoneInfo(settings.timezone)
    scheduler = BlockingScheduler(timezone=zona)

    def tarea(fecha: date | None = None, restantes: int = REINTENTOS) -> None:
        hoy = ejecutor.hoy()
        if fecha is None and not es_habil(hoy):
            logger.info("no report today %s: holiday %s", hoy, nombre_festivo(hoy))
            return
        for dia in [fecha] if fecha else ejecutor.fechas_programadas():
            resultado = ejecutor.ejecutar(dia)
            if resultado.estado == "failed" and restantes > 0:
                cuando = datetime.now(zona) + ESPERA_REINTENTO
                logger.warning("retrying report %s at %s (%d left)", dia, cuando, restantes)
                scheduler.add_job(tarea, "date", run_date=cuando, args=[dia, restantes - 1])

    hora, minuto = settings.hora_minuto
    scheduler.add_job(
        tarea,
        CronTrigger(day_of_week=settings.reporte_dias, hour=hora, minute=minuto, timezone=zona),
        id="reporte_diario",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=2 * 3600,  # if the host was down at send time, still send within 2 h
    )
    return scheduler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily completed-attentions email report")
    parser.add_argument("--once", action="store_true", help="run the scheduled report now and exit")
    parser.add_argument("--fecha", type=date.fromisoformat, help="report date YYYY-MM-DD")
    parser.add_argument("--forzar", action="store_true", help="send even if already sent")
    parser.add_argument("--guardar-excel", metavar="DIR", help="also save the Excel in DIR")
    args = parser.parse_args(argv)

    settings = get_settings()
    configurar_logging(settings.log_level, secretos(settings))
    try:
        ejecutor = construir_ejecutor(settings)
    except Exception as exc:
        logger.error("startup failed: %s", exc)
        return 2

    if args.once or args.fecha:
        fechas = [args.fecha] if args.fecha else ejecutor.fechas_programadas()
        resultados = [
            ejecutor.ejecutar(f, forzar=args.forzar, guardar_excel=args.guardar_excel)
            for f in fechas
        ]
        return 1 if any(r.estado == "failed" for r in resultados) else 0

    logger.info(
        "scheduler starting: %s at %s %s dry_run=%s recipients=%d",
        settings.reporte_dias,
        settings.reporte_hora,
        settings.timezone,
        settings.dry_run,
        len(settings.destinatarios),
    )
    scheduler = crear_scheduler(settings, ejecutor)
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    logger.info("scheduler stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
