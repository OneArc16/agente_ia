"""Induced demand run.

    python -m app.job --once            # run now (DRY_RUN=true by default: counts only)
    python -m app.job --once --limite 20
    python -m app.job --reporte         # weekly results email now (previous 7 days)
    (each run, --once included, ends with the day's statistics email: life course x insurer)
    python -m app.job                   # scheduler: business days at HORA_ENVIO (Bogota),
                                        # weekly results on Mondays at HORA_REPORTE

Anti-fatigue rules (see odd/tasks/demanda-anti-fatiga.md):
- one email per address: patients sharing an email get a single family email;
- at most MAX_PASOS emails per patient per calendar year, DIAS_ENTRE_PASOS apart (invitation,
  reminder, last notice); the last notice only goes if an earlier email was opened;
- stop on valoración integral, scheduled 890201 appointment, wrong-recipient report, opt-out;
- first invitation in the birthday month (birthdays already past this year catch up);
- no email to an address that got any IPS SISM email in the last DIAS_TOPE_SEMANAL days;
- daily volume = min(LIMITE_POR_EJECUCION, FACTOR_CUPOS x free 890201 slots per business day).
Colombian holidays are skipped.
"""

import argparse
import hashlib
import logging
import signal
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import holidays
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from notificaciones.cliente import Notificaciones
from notificaciones.tokens import hash_email

from app.brevo import ClienteBrevo
from app.config import Settings, get_settings
from app.db import make_engine_solo_lectura
from app.estadistica import enviar_estadistica_del_dia
from app.mensajes import construir_correo, construir_correo_familia
from app.pacientes import Paciente, cupos_libres, seleccionar
from app.registro import Historial, Registro
from app.reporte import enviar_reporte
from app.sms import ClienteSms, mensaje_sms, mensaje_sms_familia

logger = logging.getLogger(__name__)
_ERRORES_DE_CUENTA = {"unauthorized", "permission_denied", "not_enough_credits"}


_EVENTOS_DE_APERTURA = {"opened", "clicks", "unique_opened", "uniqueOpened"}
ORIGEN = "di"


@dataclass
class Resumen:
    capitados: int = 0
    con_valoracion: int = 0
    con_cita: int = 0  # scheduled general medicine appointment
    sin_correo: int = 0
    completos: int = 0  # already got MAX_PASOS emails this year
    en_espera: int = 0  # last email less than DIAS_ENTRE_PASOS days ago
    sin_apertura: int = 0  # last notice skipped: no earlier email opened (call/SMS instead)
    suprimidos: int = 0  # addresses reported as wrong recipient
    bajas: int = 0  # addresses that opted out
    tope_semanal: int = 0  # addresses emailed by any campaign in the last days
    sms_enviados: int = 0  # SMS (a family SMS counts once)
    sms_fallidos: int = 0
    sin_movil: int = 0  # due for an SMS (no email / bounced) but without a Colombian mobile
    direcciones: int = 0  # addresses with someone due today
    cupos_libres: int | None = None
    limite: int = 0
    enviados: int = 0  # emails (addresses)
    pacientes_incluidos: int = 0
    fallidos: int = 0
    por_curso: Counter = field(default_factory=Counter)
    por_eps: Counter = field(default_factory=Counter)
    por_paso: Counter = field(default_factory=Counter)


@dataclass(frozen=True)
class _Candidato:
    paciente: Paciente
    paso: int
    prioridad: int | None  # 0 follow-up, 1 birthday month, 2 catch-up; None = not due today
    historial: Historial | None


def notificaciones_de(settings: Settings) -> Notificaciones:
    secreto = (
        settings.notificaciones_secreto.get_secret_value()
        if settings.notificaciones_secreto
        else None
    )
    return Notificaciones(settings.notificaciones_url, secreto, settings.notificaciones_db_path)


def es_habil(dia) -> bool:
    return dia.weekday() < 5 and dia not in holidays.country_holidays("CO", years=dia.year)


def limite_por_cupos(cupos: int, dias_habiles: int, factor: float) -> int:
    """Emails per day so that invitations stay proportional to the free agenda."""
    if dias_habiles <= 0:
        return 0
    return int(factor * cupos / dias_habiles)


def _prioridad(paso: int, nacimiento: date | None, hoy: date) -> int | None:
    if paso > 1:
        return 0
    mes = nacimiento.month if nacimiento else 1
    if mes == hoy.month:
        return 1
    return 2 if mes < hoy.month else None


def orden_estable(id_usuario: int, anio: int) -> int:
    """Pseudo-random queue position within a priority, stable for the whole year.

    Ordering by IdUsuario always left the most recently registered patients (most of FOMAG)
    at the end of the queue; a hash mixes insurers and old/new patients fairly, while the
    order stays the same from one day to the next.
    """
    return int.from_bytes(hashlib.sha256(f"{anio}:{id_usuario}".encode()).digest()[:8], "big")


def _candidatos(sel, historial, hoy, settings, r: Resumen) -> list[_Candidato]:
    salida = []
    for p in sel.pacientes:
        h = historial.get(p.id_usuario)
        pasos = h.pasos if h else 0
        if pasos >= settings.max_pasos:
            r.completos += 1
            continue
        if h and (hoy - h.ultimo.date()).days < settings.dias_entre_pasos:
            r.en_espera += 1
            continue
        paso = pasos + 1
        salida.append(_Candidato(p, paso, _prioridad(paso, p.nacimiento, hoy), h))
    return salida


def _abrio_alguno(cliente, h: Historial | None, hoy: date) -> bool:
    for message_id, enviado in h.mensajes if h else ():
        desde = enviado.date()
        eventos = cliente.eventos(message_id, desde, min(hoy, desde + timedelta(days=89)))
        if eventos and eventos & _EVENTOS_DE_APERTURA:
            return True
    return False


def _enviar_sms(settings, sel, cliente, registro, sms, hoy: date, reloj, pausa, r) -> None:
    """At most one SMS per patient per year: bounced invitation emails first, then patients
    without email (birthday month first); one SMS per mobile; LIMITE_SMS_POR_EJECUCION SMS."""
    ya = registro.con_sms(hoy.year)
    candidatos: list[tuple[int, Paciente, str]] = []  # (priority, patient, reason)
    rebotes = cliente.rebotes(hoy - timedelta(days=7), hoy)
    if rebotes is None:
        logger.error("ALERT induced demand bounces not read from Brevo: no SMS for them today")
    else:
        rebotados = registro.pacientes_por_mensaje([m for m, _ in rebotes])
        candidatos += [(0, p, "rebote") for p in sel.pacientes if p.id_usuario in rebotados]
    for p in sel.sin_correo_lista:
        prioridad = _prioridad(1, p.nacimiento, hoy)
        if prioridad is not None:
            candidatos.append((prioridad, p, "sin_correo"))
    por_movil: dict[str, list[tuple[int, Paciente, str]]] = {}
    for c in candidatos:
        if c[1].id_usuario in ya:
            continue
        if not c[1].telefono:
            r.sin_movil += 1
            continue
        grupo = por_movil.setdefault(c[1].telefono, [])
        if all(p.id_usuario != c[1].id_usuario for _, p, _ in grupo):
            grupo.append(c)
    grupos = sorted(
        por_movil.items(),
        key=lambda g: (
            min(c[0] for c in g[1]),
            orden_estable(min(c[1].id_usuario for c in g[1]), hoy.year),  # fair, like emails
        ),
    )
    for telefono, grupo in grupos[: settings.limite_sms_por_ejecucion]:
        if len(grupo) == 1:
            p = grupo[0][1]
            primer_nombre = p.nombre.removesuffix(p.apellido).strip()  # SMS: first name only
            texto = mensaje_sms(p.curso, primer_nombre, settings.whatsapp_numero)
        else:
            texto = mensaje_sms_familia(len(grupo), settings.whatsapp_numero)
        resultado = sms.enviar(telefono, texto)
        if resultado.dry_run:
            continue
        cuando = reloj()
        for _, p, motivo in grupo:
            registro.registrar_sms(
                p.id_usuario,
                p.curso,
                p.eps,
                motivo,
                cuando,
                resultado.ok,
                resultado.message_id,
                resultado.error,
            )
        if resultado.ok:
            r.sms_enviados += 1
        else:
            r.sms_fallidos += 1
            logger.error("ALERT induced demand SMS failed error=%s", resultado.error)
            if resultado.error in _ERRORES_DE_CUENTA:
                break
        time.sleep(pausa)


def ejecutar(
    settings: Settings,
    engine,
    cliente: ClienteBrevo,
    registro: Registro,
    limite: int,
    reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    pausa: float = 0.2,
    sms=None,
) -> Resumen:
    """sms: ClienteSms when SMS_DEMANDA is on (patients without email or with a bounced one)."""
    ahora = reloj()
    hoy = ahora.astimezone(ZoneInfo(settings.timezone)).date()
    sel = seleccionar(engine, settings.ids_contratos, hoy)
    notif = notificaciones_de(settings)
    r = Resumen(
        capitados=sel.capitados,
        con_valoracion=sel.con_valoracion,
        con_cita=sel.con_cita,
        sin_correo=sel.sin_correo,
    )
    if settings.factor_cupos > 0:
        r.cupos_libres = cupos_libres(engine, hoy, settings.dias_cupos)
        habiles = sum(es_habil(hoy + timedelta(days=d)) for d in range(settings.dias_cupos))
        limite = min(limite, limite_por_cupos(r.cupos_libres, habiles, settings.factor_cupos))
    r.limite = limite

    por_correo: dict[str, list[_Candidato]] = {}
    for c in _candidatos(sel, registro.historial(hoy.year), hoy, settings, r):
        por_correo.setdefault(c.paciente.correo, []).append(c)
    contactados = (
        notif.contactados_desde(ahora - timedelta(days=settings.dias_tope_semanal))
        if settings.dias_tope_semanal
        else set()
    )
    familias = []
    for correo, grupo in por_correo.items():
        prioridades = [c.prioridad for c in grupo if c.prioridad is not None]
        if not prioridades:
            continue  # nobody due today at this address
        if notif.correo_reportado(correo):
            r.suprimidos += 1
        elif notif.dado_de_baja(correo, ORIGEN):
            r.bajas += 1
        elif hash_email(correo) in contactados:
            r.tope_semanal += 1
        else:
            id_familia = min(c.paciente.id_usuario for c in grupo)
            familias.append((min(prioridades), orden_estable(id_familia, hoy.year), grupo))
    familias.sort(key=lambda f: f[:2])
    r.direcciones = len(familias)

    intentos = 0
    for _, _, grupo in familias:
        if intentos >= limite:
            break
        miembros = []
        for c in grupo:
            if c.paso >= 3 and not _abrio_alguno(cliente, c.historial, hoy):
                r.sin_apertura += 1
                continue
            miembros.append(c)
        if not miembros:
            continue
        primero = miembros[0].paciente
        paso = min(c.paso for c in miembros)
        enlaces = dict(
            enlace_reporte=notif.enlace(primero.id_usuario, primero.correo, ORIGEN),
            enlace_baja=notif.enlace_baja(primero.id_usuario, primero.correo, ORIGEN),
            paso=paso,
        )
        if len(miembros) == 1:
            correo = construir_correo(
                primero.curso,
                primero.nombre,
                settings.whatsapp_numero,
                settings.whatsapp_texto,
                settings.banner("cabecera", primero.curso),
                settings.banner("pie", primero.curso),
                eps=primero.eps,
                **enlaces,
            )
        else:
            correo = construir_correo_familia(
                [c.paciente for c in miembros],
                settings.whatsapp_numero,
                settings.whatsapp_texto,
                settings.img_cabecera_url,
                settings.img_pie_url,
                **enlaces,
            )
        resultado = cliente.enviar(primero.correo, correo)
        intentos += 1
        r.por_paso[paso] += 1
        for c in miembros:
            r.por_curso[c.paciente.curso] += 1
            r.por_eps[c.paciente.eps] += 1
        r.pacientes_incluidos += len(miembros)
        if resultado.dry_run:
            continue  # nothing is sent or recorded
        cuando = reloj()
        for c in miembros:
            registro.registrar(
                c.paciente.id_usuario,
                c.paciente.curso,
                c.paciente.eps,
                cuando,
                resultado.ok,
                resultado.message_id,
                resultado.error,
                paso=c.paso,
            )
        if resultado.ok:
            r.enviados += 1
            notif.registrar_contacto(primero.correo, ORIGEN, cuando)
        else:
            r.fallidos += 1
            if resultado.error in _ERRORES_DE_CUENTA:
                logger.error("ALERT stopping run: %s", resultado.error)
                break
        time.sleep(pausa)
    if sms is not None:
        _enviar_sms(settings, sel, cliente, registro, sms, hoy, reloj, pausa, r)
    logger.info(
        "induced demand run dry_run=%s capitados=%d con_valoracion=%d con_cita=%d "
        "sin_correo=%d completos=%d en_espera=%d sin_apertura=%d suprimidos=%d bajas=%d "
        "tope_semanal=%d direcciones=%d cupos_libres=%s limite=%d enviados=%d "
        "pacientes_incluidos=%d fallidos=%d sms_enviados=%d sms_fallidos=%d sin_movil=%d "
        "por_paso=%s por_curso=%s por_eps=%s",
        settings.dry_run,
        r.capitados,
        r.con_valoracion,
        r.con_cita,
        r.sin_correo,
        r.completos,
        r.en_espera,
        r.sin_apertura,
        r.suprimidos,
        r.bajas,
        r.tope_semanal,
        r.direcciones,
        r.cupos_libres,
        r.limite,
        r.enviados,
        r.pacientes_incluidos,
        r.fallidos,
        r.sms_enviados,
        r.sms_fallidos,
        r.sin_movil,
        dict(r.por_paso),
        dict(r.por_curso),
        dict(r.por_eps),
    )
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Induced demand emails (PyM route)")
    parser.add_argument("--once", action="store_true", help="run now and exit")
    parser.add_argument("--limite", type=int, help="max emails in this run")
    parser.add_argument("--reporte", action="store_true", help="send the weekly results now")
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
    sms = ClienteSms(settings) if settings.sms_demanda else None
    limite = args.limite or settings.limite_por_ejecucion
    zona = ZoneInfo(settings.timezone)

    def tarea() -> None:
        if not es_habil(datetime.now(zona).date()):
            logger.info("holiday: no induced demand emails today")
            return
        try:
            ejecutar(settings, engine, cliente, registro, limite, sms=sms)
        except Exception:
            logger.exception("ALERT induced demand run failed")
        # Right after the day's emails: statistics by life course and insurer
        enviar_estadistica_del_dia(settings, registro, cliente, datetime.now(UTC), engine=engine)

    def reporte() -> None:
        notif = notificaciones_de(settings)
        enviar_reporte(settings, engine, registro, notif, cliente, datetime.now(UTC))

    if args.reporte:
        notif = notificaciones_de(settings)
        estado = enviar_reporte(settings, engine, registro, notif, cliente, datetime.now(UTC))
        return 1 if estado == "failed" else 0
    if args.once:
        ejecutar(settings, engine, cliente, registro, limite, sms=sms)
        enviar_estadistica_del_dia(settings, registro, cliente, datetime.now(UTC), engine=engine)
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
    hora_r, minuto_r = (int(x) for x in settings.hora_reporte.split(":"))
    scheduler.add_job(
        reporte,
        CronTrigger(day_of_week="mon", hour=hora_r, minute=minuto_r, timezone=zona),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=6 * 3600,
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
