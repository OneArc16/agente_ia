"""Daily list of wrong-recipient reports for SIAU (Excel attached, Brevo).

For each pending report it looks up the patient in DNA Plus (read-only) and tells whether the
reported email is still on file ("Pendiente de corregir") or was already changed.
"""

import base64
import html
import logging
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import httpx
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import Engine, bindparam, text

from notificaciones.almacen import Almacen, Reporte
from notificaciones.config import Settings
from notificaciones.tokens import ORIGENES, hash_email

logger = logging.getLogger(__name__)

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"

_SQL_PACIENTES = text(
    """
    SELECT IdUsuario, `Tipo_identificación` AS tipo, `Identificación_usuario` AS documento,
           Primer_nombre, Segundo_nombre, Primer_apellido, Segundo_apellido,
           email, `CorreoElectrónico` AS correo
    FROM usuarios WHERE IdUsuario IN :ids
    """
).bindparams(bindparam("ids", expanding=True))

COLUMNAS = (
    ("Fecha del aviso", 20),
    ("Origen", 18),
    ("Tipo doc.", 9),
    ("Documento", 15),
    ("Paciente", 36),
    ("Correo reportado", 34),
    ("Campo en DNA Plus", 18),
    ("Estado", 26),
)


@dataclass(frozen=True)
class Fila:
    fecha: str
    origen: str
    tipo: str
    documento: str
    paciente: str
    correo: str
    campo: str
    estado: str


def construir_filas(engine: Engine, reportes: list[Reporte], zona: str) -> list[Fila]:
    ids = sorted({r.id_usuario for r in reportes})
    with engine.connect() as conn:
        pacientes = {
            f["IdUsuario"]: f for f in conn.execute(_SQL_PACIENTES, {"ids": ids}).mappings()
        }
    filas = []
    for r in reportes:
        p = pacientes.get(r.id_usuario)
        fecha = (
            datetime.fromisoformat(r.creado_en)
            .astimezone(ZoneInfo(zona))
            .strftime("%Y-%m-%d %H:%M")
        )
        if p is None:
            filas.append(
                Fila(
                    fecha,
                    ORIGENES[r.origen],
                    "",
                    "",
                    f"(id {r.id_usuario} no encontrado)",
                    "",
                    "",
                    "Revisar",
                )
            )
            continue
        nombre = " ".join(
            x
            for x in (
                p["Primer_nombre"],
                p["Segundo_nombre"],
                p["Primer_apellido"],
                p["Segundo_apellido"],
            )
            if x and str(x).strip()
        )
        campo, correo = "", ""
        for etiqueta, valor in (("email", p["email"]), ("CorreoElectrónico", p["correo"])):
            if valor and hash_email(valor) == r.email_hash:
                campo, correo = etiqueta, valor.strip().lower()
                break
        estado = "Pendiente de corregir" if correo else "Ya corregido en DNA Plus"
        filas.append(
            Fila(
                fecha,
                ORIGENES[r.origen],
                p["tipo"] or "",
                p["documento"] or "",
                nombre,
                correo,
                campo,
                estado,
            )
        )
    return filas


def construir_excel(filas: list[Fila]) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Correos equivocados"
    for col, (titulo, ancho) in enumerate(COLUMNAS, start=1):
        celda = hoja.cell(row=1, column=col, value=titulo)
        celda.font, celda.fill = (
            Font(bold=True, color="FFFFFF"),
            PatternFill("solid", fgColor="1F4E78"),
        )
        hoja.column_dimensions[get_column_letter(col)].width = ancho
    for fila_n, f in enumerate(filas, start=2):
        for col, valor in enumerate(
            (f.fecha, f.origen, f.tipo, f.documento, f.paciente, f.correo, f.campo, f.estado),
            start=1,
        ):
            celda = hoja.cell(row=fila_n, column=col, value=valor)
            if isinstance(valor, str) and valor[:1] in ("=", "+", "-", "@"):
                celda.data_type = "s"  # never an Excel formula
    hoja.freeze_panes = "A2"
    if filas:
        hoja.auto_filter.ref = hoja.dimensions
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def cuerpo_html(filas: list[Fila], dia: str) -> str:
    pendientes = sum(1 for f in filas if f.estado == "Pendiente de corregir")
    return f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933">
<p>Hola, equipo SIAU:</p>
<p>Al {html.escape(dia)} hay <b>{len(filas)}</b> aviso(s) nuevo(s) de pacientes que indicaron que un correo de
IPS SISM <b>no les corresponde</b>. <b>{pendientes}</b> siguen con ese correo en DNA Plus.</p>
<p>En el Excel adjunto está el tipo y número de documento, el paciente, el correo reportado y el campo donde
está guardado. Por favor <b>corrijan o borren ese correo en la ficha del paciente</b>.</p>
<p style="color:#52606d;font-size:12px">Esos correos ya no reciben mensajes automáticos de IPS SISM para ese
paciente. El Excel contiene datos personales (Ley 1581 de 2012): no reenviar fuera de la institución.</p></div>"""


def enviar_lista(
    settings: Settings,
    engine: Engine,
    almacen: Almacen,
    ahora: datetime,
    http: httpx.Client | None = None,
) -> str:
    """sent | empty | dry_run | failed. Marks reports as notified only after a successful send."""
    reportes = almacen.pendientes()
    if not reportes:
        logger.info("no new wrong-recipient reports")
        return "empty"
    dia = ahora.astimezone(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
    try:
        destinatarios = settings.destinatarios
        if not destinatarios:
            raise ValueError("no recipients (destinatarios.txt missing or empty)")
        filas = construir_filas(engine, reportes, settings.timezone)
        adjunto = construir_excel(filas)
    except Exception as exc:
        logger.error("ALERT wrong-recipient list NOT sent: %s", exc)
        return "failed"
    if settings.dry_run:
        logger.info("DRY_RUN wrong-recipient list not sent: reports=%d", len(reportes))
        return "dry_run"
    if not (settings.brevo_email_api_key and settings.email_remitente):
        logger.error("ALERT wrong-recipient list NOT sent: Brevo settings missing")
        return "failed"
    cuerpo = {
        "sender": {"name": settings.email_remitente_nombre, "email": settings.email_remitente},
        "to": [{"email": d} for d in destinatarios],
        "subject": f"Correos equivocados reportados por pacientes – {dia} – {len(filas)}",
        "htmlContent": cuerpo_html(filas, dia),
        "attachment": [
            {
                "name": f"correos_equivocados_{dia}.xlsx",
                "content": base64.b64encode(adjunto).decode("ascii"),
            }
        ],
        "tags": ["notificaciones"],
    }
    cliente = http or httpx.Client(timeout=30.0)
    try:
        r = cliente.post(
            BREVO_EMAIL_URL,
            json=cuerpo,
            headers={
                "api-key": settings.brevo_email_api_key.get_secret_value(),
                "accept": "application/json",
            },
        )
    except httpx.TransportError as exc:
        logger.error("ALERT wrong-recipient list NOT sent: network %s", type(exc).__name__)
        return "failed"
    if not r.is_success:
        try:
            codigo = r.json().get("code")
        except (ValueError, AttributeError):
            codigo = None
        logger.error("ALERT wrong-recipient list NOT sent: %s", codigo or f"http_{r.status_code}")
        return "failed"
    almacen.marcar_notificados([x.id for x in reportes], ahora)
    logger.info(
        "wrong-recipient list sent: reports=%d recipients=%d", len(reportes), len(destinatarios)
    )
    return "sent"
