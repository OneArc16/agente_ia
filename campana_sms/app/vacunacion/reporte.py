"""Daily statistics email of the vaccination reminders, pivoted by PyM EPS.

Rows: every vaccine/dose of the schedule (an email or SMS for a milestone counts once for each
vaccine it lists). Columns: each PyM EPS (app.eps.EPS_PYM) plus a total, each split into
emails and SMS (SMS go to children without email or whose email bounced). The email body has
only counts; the attached Excel lists each child emailed that day (document, names, birth date,
sex, EPS, phone, email, vaccines due) for the vaccination team. DNA Plus is read-only.
"""

import html
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import Engine, bindparam, text

from app.config import Settings
from app.eps import EPS_PYM
from app.vacunacion.correo import ClienteCorreoBrevo, Correo, _banner, fecha_larga
from app.vacunacion.esquema import ESQUEMA
from app.vacunacion.ninos import _como_fecha, correo_valido

logger = logging.getLogger(__name__)

_HITOS = {h.clave: h for h in ESQUEMA}
_SQL_PACIENTES = text(
    """
    SELECT IdUsuario, `Tipo_identificación` AS tipo, `Identificación_usuario` AS documento,
           Primer_nombre, Segundo_nombre, Primer_apellido, Segundo_apellido,
           Fecha_nacimient, Sexo, `Teléfono` AS telefono, Celular, email,
           `CorreoElectrónico` AS correo
    FROM usuarios WHERE IdUsuario IN :ids
    """
).bindparams(bindparam("ids", expanding=True))

COLUMNAS_EXCEL = (
    "Tipo de documento",
    "Número de documento",
    "Nombres y apellidos",
    "Fecha de nacimiento",
    "Sexo",
    "EPS",
    "Teléfono",
    "Correo",
    "Edad del esquema",
    "Vacunas a aplicar",
    "Estado del correo",
)
_ANCHOS = (10, 16, 34, 13, 6, 12, 14, 32, 12, 70, 26)

_TH = "padding:6px 8px;border:1px solid #d9e2ec;background:#1f4e78;color:#fff;text-align:left"
_TD = "padding:6px 8px;border:1px solid #d9e2ec"
_NUM = _TD + ";text-align:right"
_SUB = _TH + ";text-align:right;font-weight:normal;font-size:12px"


@dataclass(frozen=True)
class Estadisticas:
    dia: date
    correos: Counter  # (hito, eps) -> successful emails
    fallidos: int
    columnas: list[str]  # EPS columns, PyM EPS first
    sms: Counter = field(default_factory=Counter)  # (hito, eps) -> successful SMS

    def total(self, eps: str | None = None) -> int:
        return sum(n for (_, e), n in self.correos.items() if eps is None or e == eps)

    def total_sms(self, eps: str | None = None) -> int:
        return sum(n for (_, e), n in self.sms.items() if eps is None or e == eps)


def calcular(
    envios: list[tuple[str, str, bool]], dia: date, sms: list[tuple[str, str]] = ()
) -> Estadisticas:
    """envios: (hito, eps, ok) of the day's emails; sms: (hito, eps) of the day's SMS sent."""
    correos = Counter((hito, eps) for hito, eps, ok in envios if ok)
    por_sms = Counter(sms)
    extra = sorted({eps for _, eps in correos + por_sms} - set(EPS_PYM.values()))
    return Estadisticas(
        dia=dia,
        correos=correos,
        fallidos=sum(1 for _, _, ok in envios if not ok),
        columnas=list(EPS_PYM.values()) + extra,
        sms=por_sms,
    )


def construir(
    est: Estadisticas,
    cabecera_url: str | None = None,
    pie_url: str | None = None,
    sin_correo: int | None = None,
    rebotados: int | None = None,
) -> Correo:
    """sin_correo/rebotados: children listed in the Excel for a call (None: not computed)."""
    e = html.escape
    extra_html = "".join(
        f"<p>{etiqueta}: <b>{n}</b></p>"
        for etiqueta, n in (
            ("Niños sin correo", sin_correo),
            ("Correos rebotados", rebotados),
        )
        if n is not None
    )
    if extra_html:
        extra_html += (
            '<p style="color:#52606d;font-size:13px">Los niños sin correo y los correos '
            "rebotados van en el Excel adjunto con su teléfono, para contactarlos.</p>"
        )
    total, total_sms = est.total(), est.total_sms()
    asunto = (
        f"Vacunación PAI – correos enviados – {fecha_larga(est.dia)} de {est.dia.year} – {total}"
    )
    grupos = est.columnas + ["Total"]
    encabezado = "".join(
        f'<th style="{_TH};text-align:center" colspan="2">{e(c)}</th>' for c in grupos
    )
    subencabezado = f'<th style="{_SUB}">Correo</th><th style="{_SUB}">SMS</th>' * len(grupos)

    def par(correos: int, sms: int, negrita: bool = False) -> str:
        a, b = ("<b>", "</b>") if negrita else ("", "")
        return f'<td style="{_NUM}">{a}{correos}{b}</td><td style="{_NUM}">{a}{sms}{b}</td>'

    filas = []
    for hito in ESQUEMA:
        for vacuna in hito.vacunas:
            celdas = "".join(
                par(est.correos[(hito.clave, c)], est.sms[(hito.clave, c)]) for c in est.columnas
            )
            suma = par(
                sum(est.correos[(hito.clave, c)] for c in est.columnas),
                sum(est.sms[(hito.clave, c)] for c in est.columnas),
                negrita=True,
            )
            filas.append(
                f'<tr><td style="{_TD}">{e(hito.edad)}</td><td style="{_TD}">{e(vacuna.nombre)}</td>'
                f'<td style="{_TD}">{e(vacuna.dosis)}</td>{celdas}{suma}</tr>'
            )
    totales = "".join(par(est.total(c), est.total_sms(c), negrita=True) for c in est.columnas)
    totales += par(total, total_sms, negrita=True)
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933;max-width:760px">
{_banner(cabecera_url, "IPS SISM - Programa Ampliado de Inmunizaciones")}
<div style="padding:0 8px">
<p>Reporte de recordatorios de vacunación enviados el <b>{e(fecha_larga(est.dia))} de {est.dia.year}</b>
a las familias de niños capitados PyM.</p>
<p style="font-size:18px;margin:8px 0"><b>Correos enviados: {total}</b>
{"".join(f" &nbsp;·&nbsp; {e(c)}: <b>{est.total(c)}</b>" for c in est.columnas)}</p>
<p style="font-size:18px;margin:8px 0"><b>SMS enviados: {total_sms}</b>
{"".join(f" &nbsp;·&nbsp; {e(c)}: <b>{est.total_sms(c)}</b>" for c in est.columnas)}
<br><span style="color:#52606d;font-size:13px">(niños sin correo o con correo rebotado)</span></p>
<p>Correos que fallaron: <b>{est.fallidos}</b></p>
{extra_html}
<table style="border-collapse:collapse;margin:10px 0">
<tr><th style="{_TH}" rowspan="2">Edad</th><th style="{_TH}" rowspan="2">Vacuna</th><th style="{_TH}" rowspan="2">Dosis</th>{encabezado}</tr>
<tr>{subencabezado}</tr>
{"".join(filas)}
<tr><td style="{_TD}" colspan="3"><b>Mensajes enviados</b></td>{totales}</tr>
</table>
<p style="color:#52606d;font-size:12px">Cada correo o SMS corresponde a una edad del esquema e incluye todas
sus vacunas; por eso un mensaje suma en cada vacuna de su edad. La fila "Mensajes enviados" cuenta
correos y SMS. El SMS se envía a los niños sin correo o cuyo correo rebotó.</p>
</div>
{_banner(pie_url, "IPS SISM - Cra 19 #26B-53, Los Naranjos")}
</div>"""
    lineas = [f"Correos de vacunación enviados el {fecha_larga(est.dia)}: {total}"]
    lineas += [f"  {c}: {est.total(c)}" for c in est.columnas]
    lineas.append(f"SMS enviados: {total_sms}")
    lineas += [f"  {c}: {est.total_sms(c)}" for c in est.columnas]
    lineas.append(f"Fallidos: {est.fallidos}")
    if sin_correo is not None:
        lineas.append(f"Niños sin correo: {sin_correo}")
    if rebotados is not None:
        lineas.append(f"Correos rebotados: {rebotados}")
    for hito in ESQUEMA:
        n = {c: (est.correos[(hito.clave, c)], est.sms[(hito.clave, c)]) for c in est.columnas}
        if any(a or b for a, b in n.values()):
            detalle = ", ".join(f"{c} correo {a} / SMS {b}" for c, (a, b) in n.items())
            lineas.append(f"- {hito.edad}: {detalle}")
    return Correo(asunto, cuerpo, "\n".join(lineas))


def _texto(valor) -> str:
    return " ".join(str(valor or "").split())


def filas_pacientes(engine: Engine, envios: list[tuple[int, str, str, bool, str | None]]):
    """One row per send attempt: patient data from DNA Plus + vaccines of the milestone."""
    return _filas(
        engine,
        [
            (i, h, e, "Enviado" if ok else f"No enviado ({error or 'error'})")
            for i, h, e, ok, error in envios
        ],
    )


def _filas(engine: Engine, items: list[tuple[int, str, str, str]]):
    """(id_usuario, milestone, EPS, status) -> Excel rows with DNA Plus data and vaccines."""
    ids = sorted({i for i, *_ in items})
    if not ids:
        return []
    with engine.connect() as conn:
        pacientes = {
            int(f["IdUsuario"]): f for f in conn.execute(_SQL_PACIENTES, {"ids": ids}).mappings()
        }
    filas = []
    for id_usuario, clave, eps, estado in items:
        p = pacientes.get(id_usuario, {})
        hito = _HITOS.get(clave)
        nombres = " ".join(
            _texto(p.get(k))
            for k in ("Primer_nombre", "Segundo_nombre", "Primer_apellido", "Segundo_apellido")
            if _texto(p.get(k))
        )
        filas.append(
            (
                _texto(p.get("tipo")),
                _texto(p.get("documento")),
                nombres or f"(paciente {id_usuario} no encontrado)",
                _como_fecha(p.get("Fecha_nacimient")),
                _texto(p.get("Sexo")),
                eps,
                _texto(p.get("telefono")) or _texto(p.get("Celular")),
                correo_valido(p.get("email"), p.get("correo")) or "",
                hito.edad if hito else clave,
                "; ".join(f"{v.nombre} ({v.dosis})" for v in hito.vacunas) if hito else "",
                estado,
            )
        )
    return filas


def construir_excel(filas: list[tuple]) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Recordatorios"
    hoja.append(COLUMNAS_EXCEL)
    for celda in hoja[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1F4E78")
    for fila in filas:
        hoja.append(fila)
        for celda in hoja[hoja.max_row]:
            if isinstance(celda.value, str) and celda.value[:1] in ("=", "+", "-", "@"):
                celda.data_type = "s"  # never evaluated as a formula
            elif isinstance(celda.value, date):
                celda.number_format = "DD/MM/YYYY"
    for n, ancho in enumerate(_ANCHOS, 1):
        hoja.column_dimensions[get_column_letter(n)].width = ancho
    hoja.freeze_panes = "A2"
    hoja.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNAS_EXCEL))}{hoja.max_row}"
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


DIAS_REBOTES = 7  # bounces arrive after the report: look back this many days
_ESTADO_REBOTE = {
    "hardBounces": "Rebotó: el correo no existe",
    "softBounces": "Rebotó: temporal (buzón lleno o servidor)",
    "blocked": "Bloqueado por Brevo (rebote o queja anterior)",
    "invalid": "Correo inválido",
}


def _con_sms(registro, id_usuario: int, hito: str, estado: str) -> str:
    sms = registro.estado_sms(id_usuario, hito)
    return f"{estado} · {sms}" if sms else estado


@dataclass(frozen=True)
class _Detalle:
    adjuntos: tuple = ()
    sin_correo: int | None = None
    rebotados: int | None = None
    rebotes_ids: tuple[str, ...] = ()


def _detalle(engine: Engine | None, registro, cliente, inicio: datetime, dia: date) -> _Detalle:
    """Excel of the day: reminders sent, children without email, newly bounced reminders.

    Empty when there is nothing to list; DNA Plus or Brevo failures log an ALERT and never
    stop the statistics email.
    """
    if engine is None:
        return _Detalle()
    fin = inicio + timedelta(days=1)
    items = [
        (i, h, e, "Enviado" if ok else f"No enviado ({error or 'error'})")
        for i, h, e, ok, error in registro.detalle_entre(inicio, fin)
    ]
    sin_correo = registro.sin_correo_entre(inicio, fin)
    items += [
        (i, h, e, _con_sms(registro, i, h, "Sin correo registrado")) for i, h, e in sin_correo
    ]
    rebotes = cliente.rebotes(dia - timedelta(days=DIAS_REBOTES), dia)
    nuevos: dict[str, str] = {}
    if rebotes is None:
        logger.error("ALERT vaccination bounces for %s not read from Brevo", dia)
    else:
        tipos = dict(rebotes)
        ya = registro.rebotes_reportados(list(tipos))
        for message_id, (i, h, e, enviado) in registro.envios_por_mensaje(list(tipos)).items():
            if message_id in ya:
                continue
            nuevos[message_id] = tipos[message_id]
            fecha = datetime.fromisoformat(enviado).astimezone(inicio.tzinfo or UTC)
            estado = f"{_ESTADO_REBOTE[tipos[message_id]]} (correo del {fecha:%d/%m/%Y})"
            items.append((i, h, e, _con_sms(registro, i, h, estado)))
    try:
        filas = _filas(engine, items)
        adjuntos = (
            ((f"recordatorios_vacunacion_{dia.isoformat()}.xlsx", construir_excel(filas)),)
            if filas
            else ()
        )
    except Exception as exc:
        logger.error("ALERT vaccination Excel for %s not built: %s", dia, type(exc).__name__)
        adjuntos = ()
    return _Detalle(
        adjuntos,
        len(sin_correo),
        len(nuevos),
        tuple(nuevos) if adjuntos else (),
    )


def enviar_reporte_del_dia(
    settings: Settings,
    registro,
    cliente: ClienteCorreoBrevo,
    ahora: datetime,
    engine: Engine | None = None,
) -> str:
    """Send the stats of ``ahora``'s local day once. Returns sent|skipped|failed|dry_run."""
    zona = ZoneInfo(settings.timezone)
    dia = ahora.astimezone(zona).date()
    if registro.reporte_enviado(dia):
        logger.info("vaccination stats for %s already sent", dia)
        return "skipped"
    inicio = datetime.combine(dia, time.min, tzinfo=zona).astimezone(UTC)
    fin = inicio + timedelta(days=1)
    est = calcular(registro.envios_entre(inicio, fin), dia, registro.sms_entre(inicio, fin))
    if (
        settings.reporte_solo_con_envios
        and est.total() == 0
        and est.total_sms() == 0
        and est.fallidos == 0
    ):
        logger.info("vaccination stats for %s skipped: no emails", dia)
        return "skipped"
    try:
        destinatarios = settings.destinatarios_reporte
        if not destinatarios:
            raise ValueError("no recipients (destinatarios.txt missing or empty)")
        detalle = _detalle(engine, registro, cliente, inicio, dia)
        correo = construir(
            est,
            settings.vacunacion_img_cabecera_url,
            settings.vacunacion_img_pie_url,
            sin_correo=detalle.sin_correo,
            rebotados=detalle.rebotados,
        )
        if detalle.adjuntos:
            correo = replace(correo, adjuntos=detalle.adjuntos)
        resultado = cliente.enviar(destinatarios, correo)
    except Exception as exc:
        logger.error("ALERT vaccination stats for %s NOT sent: %s", dia, exc)
        return "failed"
    if resultado.dry_run:
        logger.info("DRY_RUN vaccination stats for %s not sent: total=%d", dia, est.total())
        return "dry_run"
    if not resultado.ok:
        logger.error("ALERT vaccination stats for %s NOT sent: %s", dia, resultado.error)
        return "failed"
    registro.marcar_reporte(dia, ahora)
    registro.marcar_rebotes(list(detalle.rebotes_ids), ahora)
    logger.info(
        "vaccination stats for %s sent to %d recipients: total=%d",
        dia,
        len(destinatarios),
        est.total(),
    )
    return "sent"
