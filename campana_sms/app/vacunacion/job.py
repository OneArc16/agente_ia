"""Daily vaccination reminder by email.

    python -m app.vacunacion.job --once     # run now (DRY_RUN=true by default: no email)
    python -m app.vacunacion.job            # scheduler: every day at VACUNACION_HORA (Bogota)

After each run, a statistics email (emails sent per vaccine, pivoted by PyM EPS) goes to the
recipients in destinatarios.txt (once per day).

A reminder for a milestone is due from (milestone date - DIAS_ANTICIPACION) until the milestone
date itself, so a missed day is caught up on the next run. Each (child, milestone) is emailed at
most once (successful sends are recorded in the local send log).
"""

import argparse
import logging
import signal
import sqlite3
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from notificaciones.cliente import Notificaciones

from app.brevo_sms import ClienteSmsBrevo, validar_config_sms
from app.config import Settings, get_settings
from app.db import make_engine_solo_lectura
from app.vacunacion.correo import ClienteCorreoBrevo, construir_correo
from app.vacunacion.esquema import ESQUEMA, Hito
from app.vacunacion.ninos import Nino, seleccionar_ninos
from app.vacunacion.reporte import enviar_reporte_del_dia
from app.vacunacion.sms import mensaje_vacuna

logger = logging.getLogger(__name__)


def sumar_meses(dia: date, meses: int) -> date:
    """Same day N months later; end-of-month births fall on the last day of the target month."""
    total = dia.year * 12 + dia.month - 1 + meses
    anio, mes = divmod(total, 12)
    for d in (dia.day, 30, 29, 28):
        try:
            return date(anio, mes + 1, d)
        except ValueError:
            continue
    raise ValueError(dia)


def hitos_pendientes(nino: Nino, hoy: date, anticipacion: int) -> list[tuple[Hito, date]]:
    """Milestones whose reminder window [date - anticipacion, date] contains today."""
    salida = []
    for hito in ESQUEMA:
        fecha = sumar_meses(nino.nacimiento, hito.meses)
        if fecha - timedelta(days=anticipacion) <= hoy <= fecha:
            salida.append((hito, fecha))
    return salida


class RegistroVacunacion:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # APScheduler runs jobs in a worker thread, not the thread that opened the connection
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS recordatorios_vacuna (
                   id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, hito TEXT NOT NULL,
                   enviado_en TEXT NOT NULL, ok INTEGER NOT NULL, message_id TEXT, error TEXT)"""
        )
        columnas = {f[1] for f in self._conn.execute("PRAGMA table_info(recordatorios_vacuna)")}
        if "eps" not in columnas:  # added after the first version: older rows have no EPS
            self._conn.execute("ALTER TABLE recordatorios_vacuna ADD COLUMN eps TEXT")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS reportes_vacuna (dia TEXT PRIMARY KEY, enviado_en TEXT)"
        )
        # Children due for a milestone without a valid email (listed once in the daily Excel)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS sin_correo (
                   id_usuario INTEGER NOT NULL, hito TEXT NOT NULL, eps TEXT,
                   registrado_en TEXT NOT NULL, PRIMARY KEY (id_usuario, hito))"""
        )
        # SMS sent instead of (no email) or after (bounced) the reminder email
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS sms_vacuna (
                   id_usuario INTEGER NOT NULL, hito TEXT NOT NULL, motivo TEXT NOT NULL,
                   enviado_en TEXT NOT NULL, ok INTEGER NOT NULL, message_id TEXT, error TEXT,
                   PRIMARY KEY (id_usuario, hito))"""
        )
        columnas = {f[1] for f in self._conn.execute("PRAGMA table_info(sms_vacuna)")}
        if "eps" not in columnas:  # added later: older rows get it from the email/no-email log
            self._conn.execute("ALTER TABLE sms_vacuna ADD COLUMN eps TEXT")
        # Bounced reminders already listed in a daily Excel
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS rebotes_reportados "
            "(message_id TEXT PRIMARY KEY, reportado_en TEXT NOT NULL)"
        )

    def envios_entre(self, desde: datetime, hasta: datetime) -> list[tuple[str, str, bool]]:
        """(hito, eps, ok) of every send attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT hito, COALESCE(eps, 'SIN EPS'), ok FROM recordatorios_vacuna "
            "WHERE enviado_en >= ? AND enviado_en < ?",
            (desde.isoformat(), hasta.isoformat()),
        )
        return [(h, e, bool(ok)) for h, e, ok in filas]

    def detalle_entre(
        self, desde: datetime, hasta: datetime
    ) -> list[tuple[int, str, str, bool, str | None]]:
        """(id_usuario, hito, eps, ok, error) of every send attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT id_usuario, hito, COALESCE(eps, 'SIN EPS'), ok, error "
            "FROM recordatorios_vacuna WHERE enviado_en >= ? AND enviado_en < ? ORDER BY id",
            (desde.isoformat(), hasta.isoformat()),
        )
        return [(i, h, e, bool(ok), err) for i, h, e, ok, err in filas]

    def registrar_sin_correo(self, id_usuario: int, hito: str, eps: str, cuando: datetime) -> bool:
        cursor = self._conn.execute(
            "INSERT OR IGNORE INTO sin_correo (id_usuario, hito, eps, registrado_en) "
            "VALUES (?, ?, ?, ?)",
            (id_usuario, hito, eps, cuando.astimezone(UTC).isoformat()),
        )
        return cursor.rowcount == 1

    def sin_correo_entre(self, desde: datetime, hasta: datetime) -> list[tuple[int, str, str]]:
        filas = self._conn.execute(
            "SELECT id_usuario, hito, COALESCE(eps, 'SIN EPS') FROM sin_correo "
            "WHERE registrado_en >= ? AND registrado_en < ? ORDER BY registrado_en, id_usuario",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(i, h, e) for i, h, e in filas]

    def envios_por_mensaje(self, message_ids: list[str]) -> dict[str, tuple[int, str, str, str]]:
        """message_id -> (id_usuario, hito, eps, sent at) of successful reminders."""
        salida = {}
        for message_id in message_ids:
            fila = self._conn.execute(
                "SELECT id_usuario, hito, COALESCE(eps, 'SIN EPS'), enviado_en "
                "FROM recordatorios_vacuna WHERE message_id = ? AND ok = 1",
                (message_id,),
            ).fetchone()
            if fila:
                salida[message_id] = fila
        return salida

    def rebotes_reportados(self, message_ids: list[str]) -> set[str]:
        return {
            m
            for m in message_ids
            if self._conn.execute(
                "SELECT 1 FROM rebotes_reportados WHERE message_id = ?", (m,)
            ).fetchone()
        }

    def marcar_rebotes(self, message_ids: list[str], cuando: datetime) -> None:
        self._conn.executemany(
            "INSERT OR IGNORE INTO rebotes_reportados (message_id, reportado_en) VALUES (?, ?)",
            [(m, cuando.astimezone(UTC).isoformat()) for m in message_ids],
        )

    def registrar_sms(
        self,
        id_usuario: int,
        hito: str,
        motivo: str,
        cuando: datetime,
        ok: bool,
        message_id: str | None,
        error: str | None,
        eps: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO sms_vacuna "
            "(id_usuario, hito, motivo, enviado_en, ok, message_id, error, eps) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                id_usuario,
                hito,
                motivo,
                cuando.astimezone(UTC).isoformat(),
                int(ok),
                message_id,
                error,
                eps,
            ),
        )

    def estado_sms(self, id_usuario: int, hito: str) -> str | None:
        """'SMS enviado', 'SMS no enviado (error)' or None when no SMS was attempted."""
        fila = self._conn.execute(
            "SELECT ok, error FROM sms_vacuna WHERE id_usuario = ? AND hito = ?",
            (id_usuario, hito),
        ).fetchone()
        if fila is None:
            return None
        return "SMS enviado" if fila[0] else f"SMS no enviado ({fila[1] or 'error'})"

    def sms_entre(self, desde: datetime, hasta: datetime) -> list[tuple[str, str]]:
        """(hito, eps) of every successful SMS in [desde, hasta).

        SMS logged before the eps column existed take it from the no-email or email log."""
        filas = self._conn.execute(
            """SELECT s.hito, COALESCE(
                   s.eps,
                   (SELECT c.eps FROM sin_correo c
                    WHERE c.id_usuario = s.id_usuario AND c.hito = s.hito),
                   (SELECT r.eps FROM recordatorios_vacuna r
                    WHERE r.id_usuario = s.id_usuario AND r.hito = s.hito AND r.eps IS NOT NULL
                    ORDER BY r.ok DESC, r.id DESC LIMIT 1),
                   'SIN EPS')
               FROM sms_vacuna s WHERE s.ok = 1 AND s.enviado_en >= ? AND s.enviado_en < ?""",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(h, e) for h, e in filas]

    def reporte_enviado(self, dia: date) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM reportes_vacuna WHERE dia = ?", (dia.isoformat(),)
            ).fetchone()
            is not None
        )

    def marcar_reporte(self, dia: date, cuando: datetime) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO reportes_vacuna (dia, enviado_en) VALUES (?, ?)",
            (dia.isoformat(), cuando.isoformat()),
        )

    def enviado(self, id_usuario: int, hito: str) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM recordatorios_vacuna WHERE id_usuario = ? AND hito = ? AND ok = 1",
                (id_usuario, hito),
            ).fetchone()
            is not None
        )

    def registrar(
        self,
        id_usuario: int,
        hito: str,
        cuando: datetime,
        ok: bool,
        message_id: str | None,
        error: str | None,
        eps: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO recordatorios_vacuna "
            "(id_usuario, hito, enviado_en, ok, message_id, error, eps) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (id_usuario, hito, cuando.astimezone(UTC).isoformat(), int(ok), message_id, error, eps),
        )


@dataclass
class Resumen:
    ninos: int = 0
    con_correo: int = 0
    pendientes: int = 0
    sin_correo: int = 0
    ya_enviados: int = 0
    suprimidos: int = 0  # reported as wrong recipient
    enviados: int = 0
    fallidos: int = 0
    sms_enviados: int = 0  # children without email or with a bounced email
    sms_fallidos: int = 0
    sin_movil: int = 0  # needed an SMS but have no Colombian mobile
    por_hito: Counter = field(default_factory=Counter)


def _sms(sms, registro, nino: Nino, hito: Hito, fecha: date, motivo: str, reloj, r) -> None:
    """One SMS per child and milestone (failures are retried on the next run)."""
    if sms is None or registro.estado_sms(nino.id_usuario, hito.clave) == "SMS enviado":
        return
    if not nino.telefono:
        r.sin_movil += 1
        return
    resultado = sms.enviar(nino.telefono, mensaje_vacuna(nino.primer_nombre, hito, fecha))
    if resultado.dry_run:
        return
    registro.registrar_sms(
        nino.id_usuario,
        hito.clave,
        motivo,
        reloj(),
        resultado.ok,
        resultado.message_id,
        resultado.error,
        nino.eps,
    )
    if resultado.ok:
        r.sms_enviados += 1
    else:
        r.sms_fallidos += 1
        logger.error(
            "ALERT vaccination SMS failed child=%s hito=%s error=%s",
            nino.id_usuario,
            hito.clave,
            resultado.error,
        )


def _sms_rebotes(sms, cliente, registro, ninos: list[Nino], hoy: date, reloj, r) -> None:
    """SMS to children whose reminder email bounced in the last 7 days."""
    rebotes = cliente.rebotes(hoy - timedelta(days=7), hoy)
    if rebotes is None:
        logger.error("ALERT vaccination bounces not read from Brevo: no SMS for them today")
        return
    por_id = {n.id_usuario: n for n in ninos}
    hitos = {h.clave: h for h in ESQUEMA}
    for id_usuario, clave, _, _ in registro.envios_por_mensaje([m for m, _ in rebotes]).values():
        nino, hito = por_id.get(id_usuario), hitos.get(clave)
        if nino and hito:
            fecha = sumar_meses(nino.nacimiento, hito.meses)
            _sms(sms, registro, nino, hito, fecha, "rebote", reloj, r)


def ejecutar(
    settings: Settings,
    engine,
    cliente: ClienteCorreoBrevo,
    registro: RegistroVacunacion,
    reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    sms=None,
) -> Resumen:
    """sms: ClienteSmsBrevo when SMS_VACUNACION is on (children without/bounced email)."""
    ahora = reloj()
    hoy = ahora.astimezone(ZoneInfo(settings.timezone)).date()
    r = Resumen()
    ninos = seleccionar_ninos(engine, settings.ids_contratos, hoy)
    r.ninos = len(ninos)
    r.con_correo = sum(1 for n in ninos if n.correo)
    secreto = (
        settings.notificaciones_secreto.get_secret_value()
        if settings.notificaciones_secreto
        else None
    )
    notif = Notificaciones(settings.notificaciones_url, secreto, settings.notificaciones_db_path)
    for nino in ninos:
        for hito, fecha in hitos_pendientes(nino, hoy, settings.dias_anticipacion):
            r.pendientes += 1
            if not nino.correo:
                r.sin_correo += 1
                if not settings.dry_run:  # listed once in the daily Excel for a phone call
                    registro.registrar_sin_correo(nino.id_usuario, hito.clave, nino.eps, reloj())
                _sms(sms, registro, nino, hito, fecha, "sin_correo", reloj, r)
                continue
            if registro.enviado(nino.id_usuario, hito.clave):
                r.ya_enviados += 1
                continue
            if notif.suprimido(nino.id_usuario, nino.correo):
                r.suprimidos += 1
                continue
            r.por_hito[hito.clave] += 1
            correo = construir_correo(
                nino.nombre,
                hito,
                fecha,
                settings.vacunacion_img_cabecera_url,
                settings.vacunacion_img_pie_url,
                enlace_reporte=notif.enlace(nino.id_usuario, nino.correo, "vac"),
            )
            resultado = cliente.enviar(nino.correo, correo)
            if resultado.dry_run:
                continue
            cuando = reloj()
            registro.registrar(
                nino.id_usuario,
                hito.clave,
                cuando,
                resultado.ok,
                resultado.message_id,
                resultado.error,
                nino.eps,
            )
            if resultado.ok:
                r.enviados += 1
                # shared contact log: induced demand waits a week after a vaccination email
                notif.registrar_contacto(nino.correo, "vac", cuando)
            else:
                r.fallidos += 1
                logger.error(
                    "ALERT vaccination email failed child=%s hito=%s error=%s",
                    nino.id_usuario,
                    hito.clave,
                    resultado.error,
                )
    if sms is not None:
        _sms_rebotes(sms, cliente, registro, ninos, hoy, reloj, r)
    logger.info(
        "vaccination run dry_run=%s ninos=%d con_correo=%d pendientes=%d sin_correo=%d "
        "ya_enviados=%d suprimidos=%d enviados=%d fallidos=%d sms_enviados=%d sms_fallidos=%d "
        "sin_movil=%d por_hito=%s",
        settings.dry_run,
        r.ninos,
        r.con_correo,
        r.pendientes,
        r.sin_correo,
        r.ya_enviados,
        r.suprimidos,
        r.enviados,
        r.fallidos,
        r.sms_enviados,
        r.sms_fallidos,
        r.sin_movil,
        dict(r.por_hito),
    )
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily vaccination reminder emails")
    parser.add_argument("--once", action="store_true", help="run now and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = get_settings()
    if not settings.atenciones_database_url:
        print("error: ATENCIONES_DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = make_engine_solo_lectura(settings.atenciones_database_url.get_secret_value())
    cliente = ClienteCorreoBrevo(settings)
    registro = RegistroVacunacion(settings.registro_path)
    sms = None
    if settings.sms_vacunacion:  # SMS to children without email or with a bounced email
        validar_config_sms(settings)
        sms = ClienteSmsBrevo(settings)

    def tarea() -> None:
        try:
            ejecutar(settings, engine, cliente, registro, sms=sms)
        except Exception:
            logger.exception("ALERT vaccination run failed")
        # Right after the day's reminders: statistics email to destinatarios.txt
        enviar_reporte_del_dia(settings, registro, cliente, datetime.now(UTC), engine=engine)

    if args.once:
        tarea()
        return 0
    zona = ZoneInfo(settings.timezone)
    hora, minuto = (int(x) for x in settings.vacunacion_hora.split(":"))
    scheduler = BlockingScheduler(timezone=zona)
    scheduler.add_job(
        tarea,
        CronTrigger(hour=hora, minute=minuto, timezone=zona),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=6 * 3600,
    )
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=True))
    logger.info(
        "vaccination scheduler: daily at %s %s", settings.vacunacion_hora, settings.timezone
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
