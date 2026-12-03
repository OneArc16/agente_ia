"""Induced demand run.

    python -m app.job --once            # run now (DRY_RUN=true by default: counts only)
    python -m app.job --once --limite 20
    python -m app.job                   # scheduler: business days at HORA_ENVIO (Bogota)

Each run emails up to LIMITE_POR_EJECUCION patients (to stay within the Brevo plan) and never
emails the same patient again within REENVIO_DIAS days. Colombian holidays are skipped.
"""

import argparse
import logging
import signal
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import holidays
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from notificaciones.cliente import Notificaciones

from app.brevo import ClienteBrevo
from app.config import Settings, get_settings
from app.db import make_engine_solo_lectura
from app.mensajes import construir_correo
from app.pacientes import seleccionar
from app.registro import Registro

logger = logging.getLogger(__name__)
_ERRORES_DE_CUENTA = {"unauthorized", "permission_denied", "not_enough_credits"}


@dataclass
class Resumen:
    capitados: int = 0
    con_valoracion: int = 0
    sin_correo: int = 0
    ya_contactados: int = 0
    suprimidos: int = 0  # reported as wrong recipient
    pendientes: int = 0
    enviados: int = 0
    fallidos: int = 0
    por_curso: Counter = field(default_factory=Counter)
    por_eps: Counter = field(default_factory=Counter)


def notificaciones_de(settings: Settings) -> Notificaciones:
    secreto = (
        settings.notificaciones_secreto.get_secret_value()
        if settings.notificaciones_secreto
        else None
    )
    return Notificaciones(settings.notificaciones_url, secreto, settings.notificaciones_db_path)


def es_habil(dia) -> bool:
    return dia.weekday() < 5 and dia not in holidays.country_holidays("CO", years=dia.year)


def ejecutar(
    settings: Settings,
    engine,
    cliente: ClienteBrevo,
    registro: Registro,
    limite: int,
    reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    pausa: float = 0.2,
) -> Resumen:
    ahora = reloj()
    hoy = ahora.astimezone(ZoneInfo(settings.timezone)).date()
    sel = seleccionar(engine, settings.ids_contratos, hoy)
    bloqueados = registro.bloqueados(ahora, settings.reenvio_dias)
    notif = notificaciones_de(settings)
    no_bloqueados = [p for p in sel.pacientes if p.id_usuario not in bloqueados]
    pendientes = [p for p in no_bloqueados if not notif.suprimido(p.id_usuario, p.correo)]
    r = Resumen(
        capitados=sel.capitados,
        con_valoracion=sel.con_valoracion,
        sin_correo=sel.sin_correo,
        ya_contactados=len(sel.pacientes) - len(no_bloqueados),
        suprimidos=len(no_bloqueados) - len(pendientes),
        pendientes=len(pendientes),
    )
    for p in pendientes[:limite]:
        correo = construir_correo(
            p.curso,
            p.nombre,
            settings.whatsapp_numero,
            settings.whatsapp_texto,
            settings.banner("cabecera", p.curso),
            settings.banner("pie", p.curso),
            eps=p.eps,
            enlace_reporte=notif.enlace(p.id_usuario, p.correo, "di"),
        )
        resultado = cliente.enviar(p.correo, correo)
        r.por_curso[p.curso] += 1
        r.por_eps[p.eps] += 1
        if resultado.dry_run:
            continue
        registro.registrar(
            p.id_usuario,
            p.curso,
            p.eps,
            reloj(),
            resultado.ok,
            resultado.message_id,
            resultado.error,
        )
        if resultado.ok:
            r.enviados += 1
        else:
            r.fallidos += 1
            if resultado.error in _ERRORES_DE_CUENTA:
                logger.error("ALERT stopping run: %s", resultado.error)
                break
        time.sleep(pausa)
    logger.info(
        "induced demand run dry_run=%s capitados=%d con_valoracion=%d sin_correo=%d "
        "ya_contactados=%d suprimidos=%d pendientes=%d enviados=%d fallidos=%d "
        "por_curso=%s por_eps=%s",
        settings.dry_run,
        r.capitados,
        r.con_valoracion,
        r.sin_correo,
        r.ya_contactados,
        r.suprimidos,
        r.pendientes,
        r.enviados,
        r.fallidos,
        dict(r.por_curso),
        dict(r.por_eps),
    )
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Induced demand emails (PyM route)")
    parser.add_argument("--once", action="store_true", help="run now and exit")
    parser.add_argument("--limite", type=int, help="max emails in this run")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = get_settings()
    if not settings.atenciones_database_url:
        print("error: ATENCIONES_DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = make_engine_solo_lectura(settings.atenciones_database_url.get_secret_value())
    cliente = ClienteBrevo(settings)
    registro = Registro(settings.registro_path)
    limite = args.limite or settings.limite_por_ejecucion
    zona = ZoneInfo(settings.timezone)

    def tarea() -> None:
        if not es_habil(datetime.now(zona).date()):
            logger.info("holiday: no induced demand emails today")
            return
        try:
            ejecutar(settings, engine, cliente, registro, limite)
        except Exception:
            logger.exception("ALERT induced demand run failed")

    if args.once:
        ejecutar(settings, engine, cliente, registro, limite)
        return 0
    hora, minuto = (int(x) for x in settings.hora_envio.split(":"))
    scheduler = BlockingScheduler(timezone=zona)
    scheduler.add_job(
        tarea,
        CronTrigger(day_of_week="mon-fri", hour=hora, minute=minuto, timezone=zona),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3 * 3600,
    )
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    logger.info(
        "induced demand scheduler: business days at %s, %d per run", settings.hora_envio, limite
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
