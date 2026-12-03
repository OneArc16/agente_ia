"""Weekly results email of the induced-demand campaign (Mondays, previous 7 days).

Figures only, no patient data: emails sent, patients included, by step, opened/clicked/bounced
(Brevo aggregated report of the campaign tag), valoraciones done within 30 days after an
email (DNA Plus, read-only), opt-outs and wrong-recipient reports (notificaciones store).
"""

import html
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, bindparam, text

from app.config import Settings
from app.mensajes import Correo

logger = logging.getLogger(__name__)

DIAS_ATRIBUCION = 30  # a valoración counts for the campaign if done within N days of an email
ORIGEN = "di"

_SQL_VALORACIONES = text(
    """
    SELECT f.IdUsuario, k.`Fecha_atención` AS fecha
    FROM consultas k
    JOIN factura f ON f.No_interno = k.No_interno
    WHERE k.Codigo_Tipo_consulta = '890201' AND k.Finalidad_consulta = '11'
      AND k.`Fecha_atención` >= :desde AND f.IdUsuario IN :ids
    """
).bindparams(bindparam("ids", expanding=True))


@dataclass
class Metricas:
    desde: date
    hasta: date  # inclusive
    correos: int = 0
    pacientes: int = 0
    fallidos: int = 0
    por_paso: Counter = field(default_factory=Counter)  # emails by step
    entregados: int | None = None
    abiertos: int | None = None  # unique opens (Brevo)
    clics: int | None = None  # unique clicks on the AdrianaBOT button
    rebotes: int | None = None  # hard + soft bounces + blocked
    valoraciones_semana: int = 0
    valoraciones_anio: int = 0
    bajas: int = 0
    avisos: int = 0


def semana_anterior(hoy: date) -> tuple[date, date]:
    """The 7 days before ``hoy`` (Monday -> previous Monday..Sunday)."""
    return hoy - timedelta(days=7), hoy - timedelta(days=1)


def _fecha(valor) -> date | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _valoraciones(engine: Engine, envios_por_paciente: dict[int, list[date]], anio: int):
    """Date of the first valoración within DIAS_ATRIBUCION days after an email, per patient."""
    if not envios_por_paciente:
        return {}
    with engine.connect() as conn:
        filas = conn.execute(
            _SQL_VALORACIONES, {"desde": date(anio, 1, 1), "ids": list(envios_por_paciente)}
        ).all()
    atribuidas: dict[int, date] = {}
    for id_usuario, valor in filas:
        dia = _fecha(valor)
        if dia is None:
            continue
        envios = envios_por_paciente.get(int(id_usuario), [])
        if any(e <= dia <= e + timedelta(days=DIAS_ATRIBUCION) for e in envios):
            previo = atribuidas.get(int(id_usuario))
            atribuidas[int(id_usuario)] = min(dia, previo) if previo else dia
    return atribuidas


def metricas(registro, engine: Engine, notif, cliente, hoy: date, zona: str = "America/Bogota"):
    desde, hasta = semana_anterior(hoy)
    tz = ZoneInfo(zona)
    inicio = datetime.combine(desde, time.min, tzinfo=tz)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=tz)
    m = Metricas(desde, hasta)

    mensajes: dict[str, int] = {}
    pacientes: set[int] = set()
    for id_usuario, _, message_id, paso, ok in registro.envios_entre(inicio, fin):
        if not ok:
            m.fallidos += 1
            continue
        pacientes.add(id_usuario)
        clave = message_id or f"sin-id-{id_usuario}-{paso}"
        mensajes[clave] = min(paso, mensajes.get(clave, paso))
    m.correos, m.pacientes = len(mensajes), len(pacientes)
    m.por_paso = Counter(mensajes.values())

    stats = cliente.estadisticas(desde, hasta)
    if stats is not None:
        m.entregados = int(stats.get("delivered") or 0)
        m.abiertos = int(stats.get("uniqueOpens") or 0)
        m.clics = int(stats.get("uniqueClicks") or 0)
        m.rebotes = sum(int(stats.get(k) or 0) for k in ("hardBounces", "softBounces", "blocked"))

    anio = hasta.year
    envios: dict[int, list[date]] = {}
    for id_usuario, h in registro.historial(anio).items():
        envios[id_usuario] = [t.astimezone(tz).date() for _, t in h.mensajes] or [
            h.ultimo.astimezone(tz).date()
        ]
    atribuidas = _valoraciones(engine, envios, anio)
    m.valoraciones_anio = len(atribuidas)
    m.valoraciones_semana = sum(desde <= d <= hasta for d in atribuidas.values())

    m.bajas = notif.bajas_desde(ORIGEN, inicio.astimezone(UTC))
    m.avisos = notif.reportes_desde(ORIGEN, inicio.astimezone(UTC))
    return m


def _dato(valor: int | None) -> str:
    return "sin dato" if valor is None else f"{valor:,}".replace(",", ".")


def construir_reporte(m: Metricas) -> Correo:
    asunto = f"Demanda inducida – resultados del {m.desde:%d/%m} al {m.hasta:%d/%m/%Y}"
    filas = [
        ("Correos enviados", _dato(m.correos)),
        ("Pacientes incluidos (correos familiares agrupan varios)", _dato(m.pacientes)),
        ("Invitaciones (paso 1)", _dato(m.por_paso.get(1, 0))),
        ("Recordatorios (paso 2)", _dato(m.por_paso.get(2, 0))),
        ("Últimos avisos (paso 3)", _dato(m.por_paso.get(3, 0))),
        ("Entregados (Brevo)", _dato(m.entregados)),
        ("Abiertos (únicos)", _dato(m.abiertos)),
        ("Clics en AdrianaBOT (únicos)", _dato(m.clics)),
        ("Rebotados o bloqueados", _dato(m.rebotes)),
        ("Fallidos al enviar", _dato(m.fallidos)),
        (
            f"Valoraciones realizadas ≤{DIAS_ATRIBUCION} días tras el correo (semana)",
            _dato(m.valoraciones_semana),
        ),
        (
            f"Valoraciones realizadas ≤{DIAS_ATRIBUCION} días tras el correo (año)",
            _dato(m.valoraciones_anio),
        ),
        ("Bajas voluntarias (“No deseo recibir más invitaciones”)", _dato(m.bajas)),
        ("Avisos de correo equivocado (“¿No conoce a…?”)", _dato(m.avisos)),
    ]
    e = html.escape
    cuerpo_filas = "".join(
        f'<tr><td style="padding:6px 10px;border-bottom:1px solid #e4e7eb">{e(k)}</td>'
        f'<td style="padding:6px 10px;border-bottom:1px solid #e4e7eb;text-align:right">'
        f"<b>{e(v)}</b></td></tr>"
        for k, v in filas
    )
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933;max-width:640px">
<h2 style="color:#295273;margin:0 0 6px">Demanda inducida – Valoración Integral</h2>
<p>Resultados del <b>{m.desde:%d/%m/%Y}</b> al <b>{m.hasta:%d/%m/%Y}</b>.</p>
<table role="presentation" cellspacing="0" cellpadding="0" style="border-collapse:collapse;width:100%">{cuerpo_filas}</table>
<p style="color:#52606d;font-size:12px">Abiertos y clics vienen de Brevo (etiqueta demanda-inducida); algunos
lectores de correo abren los mensajes automáticamente. Las valoraciones se cuentan en DNA Plus
(consulta 890201, finalidad 11) cuando ocurren dentro de {DIAS_ATRIBUCION} días después de un correo.</p>
</div>"""
    texto = "\n".join([asunto, ""] + [f"- {k}: {v}" for k, v in filas])
    return Correo(asunto, cuerpo, texto)


def enviar_reporte(settings: Settings, engine, registro, notif, cliente, ahora: datetime) -> str:
    """Send the weekly results. Returns sent|failed|dry_run."""
    hoy = ahora.astimezone(ZoneInfo(settings.timezone)).date()
    try:
        destinatarios = settings.destinatarios_reporte
        if not destinatarios:
            raise ValueError("no recipients (destinatarios.txt missing or empty)")
        m = metricas(registro, engine, notif, cliente, hoy, settings.timezone)
        resultado = cliente.enviar(destinatarios, construir_reporte(m))
    except Exception as exc:
        logger.error("ALERT induced demand weekly report NOT sent: %s", exc)
        return "failed"
    if resultado.dry_run:
        logger.info("DRY_RUN induced demand weekly report not sent: correos=%d", m.correos)
        return "dry_run"
    if not resultado.ok:
        logger.error("ALERT induced demand weekly report NOT sent: %s", resultado.error)
        return "failed"
    logger.info(
        "induced demand weekly report sent to %d recipients: correos=%d valoraciones=%d",
        len(destinatarios),
        m.correos,
        m.valoraciones_semana,
    )
    return "sent"
