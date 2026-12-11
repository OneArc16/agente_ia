"""Daily statistics email of the induced-demand emails (valoración integral), sent right after
the day's run: rows = life course, columns = insurer (PyM EPS) split into email and SMS,
cell = patients invited (SMS go to patients without email or whose email bounced).

A family email lists several patients, so it counts once in each patient's life course; the
"Correos enviados" row counts emails. The body has only counts; the attached Excel lists each
patient of the day (document, names, birth date, sex, life course, EPS, phone, email, status)
for the PyM team. DNA Plus is read-only.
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

from app.brevo import ClienteBrevo
from app.config import Settings
from app.eps import EPS_PYM
from app.mensajes import Correo, _banner
from app.pacientes import _fecha, correo_valido

logger = logging.getLogger(__name__)

CURSOS_ETIQUETA = {
    "primera_infancia": "Primera infancia (0 a 5 años)",
    "infancia": "Infancia (6 a 11 años)",
    "adolescencia": "Adolescencia (12 a 17 años)",
    "juventud": "Juventud (18 a 28 años)",
    "adultez": "Adultez (29 a 59 años)",
    "vejez": "Vejez (60 años y más)",
}
_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
    "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip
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
    "Curso de vida",
    "EPS",
    "Teléfono",
    "Correo",
    "Estado del correo",
)
_ANCHOS = (10, 16, 34, 13, 6, 28, 12, 14, 32, 36)
_TH = "padding:6px 8px;border:1px solid #d9e2ec;background:#1f4e78;color:#fff;text-align:left"
_TD = "padding:6px 8px;border:1px solid #d9e2ec"
_NUM = _TD + ";text-align:right"
_SUB = _TH + ";text-align:right;font-weight:normal;font-size:12px"


def fecha_larga(dia: date) -> str:
    return f"{_DIAS[dia.weekday()]} {dia.day} de {_MESES[dia.month - 1]} de {dia.year}"


@dataclass(frozen=True)
class Estadisticas:
    dia: date
    pacientes: Counter  # (curso, eps) -> patients invited in a successful email
    correos: int  # successful emails (a family email counts once)
    correos_eps: Counter  # eps -> successful emails
    fallidos: int  # failed emails
    columnas: list[str]  # insurer columns, PyM EPS first
    sms: Counter = field(default_factory=Counter)  # (curso, eps) -> patients sent an SMS

    def total(self, eps: str | None = None, curso: str | None = None) -> int:
        return _suma(self.pacientes, eps, curso)

    def total_sms(self, eps: str | None = None, curso: str | None = None) -> int:
        return _suma(self.sms, eps, curso)


def _suma(contador: Counter, eps: str | None, curso: str | None) -> int:
    return sum(
        n
        for (c, e), n in contador.items()
        if (eps is None or e == eps) and (curso is None or c == curso)
    )


def calcular(
    filas: list[tuple[str, str, str | None, int, bool]],
    dia: date,
    sms: list[tuple[str, str]] = (),
) -> Estadisticas:
    """filas: (curso, eps, message_id, paso, ok) of the day's attempts (one per patient);
    sms: (curso, eps) of each SMS sent that day."""
    pacientes: Counter = Counter()
    correos: dict[str, str] = {}  # message -> eps of its first patient
    fallidos: set[str] = set()
    for n, (curso, eps, message_id, _paso, ok) in enumerate(filas):
        clave = message_id or f"sin-id-{n}"
        if not ok:
            fallidos.add(clave)
            continue
        pacientes[(curso, eps)] += 1
        correos.setdefault(clave, eps)
    por_sms = Counter(sms)
    extra = sorted({e for _, e in pacientes + por_sms} - set(EPS_PYM.values()))
    return Estadisticas(
        dia=dia,
        pacientes=pacientes,
        correos=len(correos),
        correos_eps=Counter(correos.values()),
        fallidos=len(fallidos),
        columnas=list(EPS_PYM.values()) + extra,
        sms=por_sms,
    )


def construir(
    est: Estadisticas,
    cabecera_url: str | None = None,
    pie_url: str | None = None,
) -> Correo:
    e = html.escape
    asunto = (
        "Demanda inducida Valoración Integral – correos enviados – "
        f"{fecha_larga(est.dia)} – {est.correos}"
    )
    total_sms = est.total_sms()
    grupos = est.columnas + ["Total"]
    encabezado = "".join(
        f'<th style="{_TH};text-align:center" colspan="2">{e(c)}</th>' for c in grupos
    )
    subencabezado = f'<th style="{_SUB}">Correo</th><th style="{_SUB}">SMS</th>' * len(grupos)

    def par(correo: int, sms: int, negrita: bool = False) -> str:
        a, b = ("<b>", "</b>") if negrita else ("", "")
        return f'<td style="{_NUM}">{a}{correo}{b}</td><td style="{_NUM}">{a}{sms}{b}</td>'

    filas = []
    for curso, etiqueta in CURSOS_ETIQUETA.items():
        celdas = "".join(par(est.pacientes[(curso, c)], est.sms[(curso, c)]) for c in est.columnas)
        total = par(est.total(curso=curso), est.total_sms(curso=curso), negrita=True)
        filas.append(f'<tr><td style="{_TD}">{e(etiqueta)}</td>{celdas}{total}</tr>')
    pacientes = "".join(par(est.total(c), est.total_sms(c), negrita=True) for c in est.columnas)
    pacientes += par(est.total(), total_sms, negrita=True)
    mensajes = "".join(
        par(est.correos_eps[c], est.total_sms(c), negrita=True) for c in est.columnas
    )
    mensajes += par(est.correos, total_sms, negrita=True)
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933;max-width:760px">
{_banner(cabecera_url, "IPS SISM - Su salud en buenas manos")}
<div style="padding:0 8px">
<p>Reporte de correos de inducción a la demanda a la <b>consulta de Valoración Integral</b> enviados el
<b>{e(fecha_larga(est.dia))}</b> a los pacientes capitados PyM.</p>
<p style="font-size:18px;margin:8px 0"><b>Correos enviados: {est.correos}</b>
{"".join(f" &nbsp;·&nbsp; {e(c)}: <b>{est.correos_eps[c]}</b>" for c in est.columnas)}</p>
<p style="font-size:18px;margin:8px 0"><b>SMS enviados: {total_sms}</b>
{"".join(f" &nbsp;·&nbsp; {e(c)}: <b>{est.total_sms(c)}</b>" for c in est.columnas)}
<br><span style="color:#52606d;font-size:13px">(pacientes sin correo o con correo rebotado)</span></p>
<p>Correos que fallaron: <b>{est.fallidos}</b></p>
<table style="border-collapse:collapse;margin:10px 0">
<tr><th style="{_TH}" rowspan="2">Curso de vida</th>{encabezado}</tr>
<tr>{subencabezado}</tr>
{"".join(filas)}
<tr><td style="{_TD}"><b>Pacientes invitados</b></td>{pacientes}</tr>
<tr><td style="{_TD}"><b>Mensajes enviados</b></td>{mensajes}</tr>
</table>
<p style="color:#52606d;font-size:12px">Cada celda cuenta pacientes invitados por correo o por SMS (el SMS
va a los pacientes sin correo o cuyo correo rebotó). Los pacientes que comparten correo reciben un
solo correo familiar, que suma en el curso de vida de cada integrante; la fila "Mensajes enviados"
cuenta correos y SMS.</p>
</div>
{_banner(pie_url, "IPS SISM - Cra 19 #26B-53, Los Naranjos")}
</div>"""
    lineas = [
        f"Correos de demanda inducida (Valoración Integral) enviados el {fecha_larga(est.dia)}: "
        f"{est.correos}"
    ]
    lineas += [f"  {c}: {est.correos_eps[c]}" for c in est.columnas]
    lineas.append(f"SMS enviados: {total_sms}")
    lineas += [f"  {c}: {est.total_sms(c)}" for c in est.columnas]
    lineas.append(f"Fallidos: {est.fallidos}")
    lineas.append("Pacientes invitados por curso de vida:")
    for curso, etiqueta in CURSOS_ETIQUETA.items():
        detalle = ", ".join(
            f"{c} correo {est.pacientes[(curso, c)]} / SMS {est.sms[(curso, c)]}"
            for c in est.columnas
        )
        lineas.append(f"- {etiqueta}: {detalle}")
    return Correo(asunto, cuerpo, "\n".join(lineas))


def _texto(valor) -> str:
    return " ".join(str(valor or "").split())


def _estado_correo(ok: bool, error: str | None, por_correo: Counter, message_id) -> str:
    if not ok:
        return f"No enviado ({error or 'error'})"
    if por_correo[message_id] > 1:
        return f"Enviado (correo familiar, {por_correo[message_id]} pacientes)"
    return "Enviado"


_MOTIVO_SMS = {"sin_correo": "sin correo", "rebote": "correo rebotado"}


def filas_excel(engine: Engine, intentos: list[tuple], sms: list[tuple] = ()) -> list[tuple]:
    """intentos: (id_usuario, curso, eps, message_id, ok, error) of emails;
    sms: (id_usuario, curso, eps, motivo, ok, error) of SMS -> one Excel row each."""
    por_correo = Counter(m for _, _, _, m, ok, _ in intentos if ok and m)
    items = [(i, c, e, _estado_correo(ok, err, por_correo, m)) for i, c, e, m, ok, err in intentos]
    items += [
        (
            i,
            c,
            e,
            f"SMS enviado ({_MOTIVO_SMS.get(m, m)})"
            if ok
            else f"SMS no enviado ({err or 'error'})",
        )
        for i, c, e, m, ok, err in sms
    ]
    if not items:
        return []
    ids = sorted({i for i, *_ in items})
    with engine.connect() as conn:
        pacientes = {
            int(f["IdUsuario"]): f for f in conn.execute(_SQL_PACIENTES, {"ids": ids}).mappings()
        }
    filas = []
    for id_usuario, curso, eps, estado in items:
        p = pacientes.get(id_usuario, {})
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
                _fecha(p.get("Fecha_nacimient")),
                _texto(p.get("Sexo")),
                CURSOS_ETIQUETA.get(curso, curso),
                eps,
                _texto(p.get("telefono")) or _texto(p.get("Celular")),
                correo_valido(p.get("email"), p.get("correo")) or "",
                estado,
            )
        )
    return filas


def construir_excel(filas: list[tuple]) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Demanda inducida"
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


def _adjunto(engine: Engine | None, registro, inicio: datetime, dia: date) -> tuple:
    """Excel of the day's patients; () when nothing to list or DNA Plus fails (ALERT)."""
    if engine is None:
        return ()
    try:
        fin = inicio + timedelta(days=1)
        filas = filas_excel(
            engine, registro.pacientes_entre(inicio, fin), registro.sms_entre(inicio, fin)
        )
        if not filas:
            return ()
        return ((f"demanda_inducida_{dia.isoformat()}.xlsx", construir_excel(filas)),)
    except Exception as exc:
        logger.error("ALERT induced demand Excel for %s not built: %s", dia, type(exc).__name__)
        return ()


def enviar_estadistica_del_dia(
    settings: Settings,
    registro,
    cliente: ClienteBrevo,
    ahora: datetime,
    engine: Engine | None = None,
) -> str:
    """Send the stats of ``ahora``'s local day once. Returns sent|skipped|failed|dry_run."""
    zona = ZoneInfo(settings.timezone)
    dia = ahora.astimezone(zona).date()
    if registro.estadistica_enviada(dia):
        logger.info("induced demand stats for %s already sent", dia)
        return "skipped"
    inicio = datetime.combine(dia, time.min, tzinfo=zona).astimezone(UTC)
    fin = inicio + timedelta(days=1)
    sms = [(c, e) for _, c, e, _, ok, _ in registro.sms_entre(inicio, fin) if ok]
    est = calcular(registro.detalle_entre(inicio, fin), dia, sms)
    try:
        destinatarios = settings.destinatarios_reporte
        if not destinatarios:
            raise ValueError("no recipients (destinatarios.txt missing or empty)")
        correo = construir(est, settings.img_cabecera_url, settings.img_pie_url)
        adjuntos = _adjunto(engine, registro, inicio, dia)
        if adjuntos:
            correo = replace(correo, adjuntos=adjuntos)
        resultado = cliente.enviar(destinatarios, correo)
    except Exception as exc:
        logger.error("ALERT induced demand stats for %s NOT sent: %s", dia, exc)
        return "failed"
    if resultado.dry_run:
        logger.info("DRY_RUN induced demand stats for %s not sent: correos=%d", dia, est.correos)
        return "dry_run"
    if not resultado.ok:
        logger.error("ALERT induced demand stats for %s NOT sent: %s", dia, resultado.error)
        return "failed"
    registro.marcar_estadistica(dia, ahora)
    logger.info(
        "induced demand stats for %s sent to %d recipients: correos=%d",
        dia,
        len(destinatarios),
        est.correos,
    )
    return "sent"
