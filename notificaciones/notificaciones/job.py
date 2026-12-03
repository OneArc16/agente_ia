"""Daily SIAU list of wrong-recipient reports.

    python -m notificaciones.job --once     # send now if there are new reports
    python -m notificaciones.job            # scheduler: business days at HORA_REPORTE (Bogota)

Nothing is sent on days without new reports. Colombian holidays are skipped.
"""

import argparse
import logging
import signal
import sys
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import holidays
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from notificaciones.almacen import Almacen
from notificaciones.config import get_settings
from notificaciones.db import make_engine_solo_lectura
from notificaciones.reporte import enviar_lista

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily wrong-recipient list for SIAU")
    parser.add_argument("--once", action="store_true", help="run now and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = get_settings()
    if not s.atenciones_database_url:
        print("error: ATENCIONES_DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = make_engine_solo_lectura(s.atenciones_database_url.get_secret_value())
    almacen = Almacen(s.notificaciones_db_path)
    zona = ZoneInfo(s.timezone)

    def tarea() -> None:
        hoy = datetime.now(zona).date()
        if hoy in holidays.country_holidays("CO", years=hoy.year):
            return
        enviar_lista(s, engine, almacen, datetime.now(UTC))

    if args.once:
        return 1 if enviar_lista(s, engine, almacen, datetime.now(UTC)) == "failed" else 0
    hora, minuto = (int(x) for x in s.hora_reporte.split(":"))
    scheduler = BlockingScheduler(timezone=zona)
    scheduler.add_job(
        tarea,
        CronTrigger(day_of_week="mon-fri", hour=hora, minute=minuto, timezone=zona),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3 * 3600,
    )
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
