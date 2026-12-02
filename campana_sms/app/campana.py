"""Valoración Integral SMS campaign runner.

    python -m app.campana                 # DRY_RUN (default): counts + masked sample, no SMS
    python -m app.campana --limite 50     # with DRY_RUN=false: send up to 50 SMS now

Rules: PyM capitated + ACTIVO, no valoración integral in the last VI_MESES months, not messaged
in the last REENVIO_DIAS days, only between HORA_INICIO and HORA_FIN (Bogota).
"""

import argparse
import logging
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.brevo_sms import ClienteSmsBrevo
from app.candidatos import Candidato, seleccionar
from app.config import Settings, get_settings
from app.db import make_engine_solo_lectura
from app.mensajes import mensaje
from app.registro import CAMPANA_VI, RegistroSms
from app.texto import enmascarar

logger = logging.getLogger(__name__)


@dataclass
class ResumenCampana:
    capitados: int = 0
    con_valoracion: int = 0
    sin_movil: int = 0
    sin_fecha_nacimiento: int = 0
    ya_contactados: int = 0
    pendientes: int = 0
    enviados: int = 0
    fallidos: int = 0
    por_curso: Counter = field(default_factory=Counter)
    fuera_de_horario: bool = False


def restar_meses(dia: date, meses: int) -> date:
    total = dia.year * 12 + (dia.month - 1) - meses
    anio, mes = divmod(total, 12)
    return date(anio, mes + 1, min(dia.day, 28))


def ejecutar(
    settings: Settings,
    engine,
    cliente: ClienteSmsBrevo,
    registro: RegistroSms,
    limite: int,
    reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    pausa: float = 0.2,
) -> ResumenCampana:
    ahora = reloj()
    local = ahora.astimezone(ZoneInfo(settings.timezone))
    hoy = local.date()
    r = ResumenCampana()

    seleccion = seleccionar(
        engine, settings.ids_contratos, restar_meses(hoy, settings.vi_meses), hoy
    )
    r.capitados = seleccion.capitados
    r.con_valoracion = seleccion.con_valoracion
    r.sin_movil = seleccion.sin_movil
    r.sin_fecha_nacimiento = seleccion.sin_fecha_nacimiento

    bloqueados = registro.bloqueados(CAMPANA_VI, ahora, settings.reenvio_dias)
    pendientes: list[Candidato] = [
        c for c in seleccion.candidatos if c.id_usuario not in bloqueados
    ]
    r.ya_contactados = len(seleccion.candidatos) - len(pendientes)
    r.pendientes = len(pendientes)
    r.por_curso = Counter(c.curso for c in pendientes)

    if pendientes:
        muestra = pendientes[0]
        logger.info(
            "sample [%s] to=%s: %s",
            muestra.curso,
            enmascarar(muestra.telefono),
            mensaje(muestra.curso, "NOMBRE"),
        )

    if not settings.dry_run and not (settings.hora_inicio <= local.hour < settings.hora_fin):
        r.fuera_de_horario = True
        logger.warning(
            "outside send window %02d:00-%02d:00 Bogota; nothing sent",
            settings.hora_inicio,
            settings.hora_fin,
        )
        return r

    for candidato in pendientes[:limite] if not settings.dry_run else ():
        resultado = cliente.enviar(
            candidato.telefono, mensaje(candidato.curso, candidato.primer_nombre)
        )
        registro.registrar(
            CAMPANA_VI,
            candidato.id_usuario,
            reloj(),
            resultado.ok,
            resultado.message_id,
            resultado.error,
        )
        if resultado.ok:
            r.enviados += 1
        else:
            r.fallidos += 1
            if resultado.error in ("unauthorized", "not_enough_credits", "permission_denied"):
                logger.error("ALERT stopping campaign: %s", resultado.error)
                break
        time.sleep(pausa)
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Valoracion Integral SMS campaign")
    parser.add_argument("--limite", type=int, help="max SMS to send in this run")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    if not settings.atenciones_database_url:
        print("error: ATENCIONES_DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = make_engine_solo_lectura(settings.atenciones_database_url.get_secret_value())
    resumen = ejecutar(
        settings,
        engine,
        ClienteSmsBrevo(settings),
        RegistroSms(settings.registro_path),
        args.limite or settings.limite_por_ejecucion,
    )
    logger.info(
        "campaign summary dry_run=%s capitados=%d con_valoracion=%d sin_movil=%d "
        "sin_fecha=%d ya_contactados=%d pendientes=%d enviados=%d fallidos=%d por_curso=%s",
        settings.dry_run,
        resumen.capitados,
        resumen.con_valoracion,
        resumen.sin_movil,
        resumen.sin_fecha_nacimiento,
        resumen.ya_contactados,
        resumen.pendientes,
        resumen.enviados,
        resumen.fallidos,
        dict(resumen.por_curso),
    )
    return 1 if resumen.fallidos and not resumen.enviados else 0


if __name__ == "__main__":
    sys.exit(main())
