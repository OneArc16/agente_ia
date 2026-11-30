"""Entrypoint.

    python -m app.jobs                         # scheduler: every day at REPORTE_HORA (Bogota)
    python -m app.jobs --once                  # build and send today's report now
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
from app.config import Settings, get_settings
from app.correo import ClienteGraph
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
        correo: ClienteGraph,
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


def secretos(settings: Settings) -> list[str]:
    valores = [settings.ms_client_secret.get_secret_value()] if settings.ms_client_secret else []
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
        ClienteGraph(settings),
        None if settings.dry_run else RegistroEnvios(settings.registro_path),
    )


def crear_scheduler(settings: Settings, ejecutor: Ejecutor) -> BlockingScheduler:
    zona = ZoneInfo(settings.timezone)
    scheduler = BlockingScheduler(timezone=zona)

    def tarea(fecha: date | None = None, restantes: int = REINTENTOS) -> None:
        fecha = fecha or ejecutor.hoy()
        resultado = ejecutor.ejecutar(fecha)
        if resultado.estado == "failed" and restantes > 0:
            cuando = datetime.now(zona) + ESPERA_REINTENTO
            logger.warning("retrying report %s at %s (%d left)", fecha, cuando, restantes)
            scheduler.add_job(tarea, "date", run_date=cuando, args=[fecha, restantes - 1])

    hora, minuto = settings.hora_minuto
    scheduler.add_job(
        tarea,
        CronTrigger(hour=hora, minute=minuto, timezone=zona),
        id="reporte_diario",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=2 * 3600,  # if the host was down at 17:30, still send within 2 h
    )
    return scheduler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily completed-attentions email report")
    parser.add_argument("--once", action="store_true", help="run now for today and exit")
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
        fecha = args.fecha or ejecutor.hoy()
        resultado = ejecutor.ejecutar(fecha, forzar=args.forzar, guardar_excel=args.guardar_excel)
        return 1 if resultado.estado == "failed" else 0

    logger.info(
        "scheduler starting: daily at %s %s dry_run=%s recipients=%d",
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
