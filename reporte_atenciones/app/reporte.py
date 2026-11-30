"""Builds the daily report: email subject, HTML/text body with totals and the Excel attachment."""

import html
from collections import Counter
from dataclasses import dataclass
from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.atenciones import Atencion, DatosDia

_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)

COLUMNAS_EXCEL = (
    ("Hora", "hora", 8),
    ("Tipo doc.", "tipo_documento", 9),
    ("Documento", "documento", 15),
    ("Paciente", "paciente", 38),
    ("Médico", "medico", 32),
    ("Sede", "sede", 24),
    ("Entidad", "entidad", 30),
    ("Tipo de cita", "tipo_cita", 26),
)
DESGLOSES = (
    ("Por médico", "medico"),
    ("Por sede", "sede"),
    ("Por entidad", "entidad"),
    ("Por tipo de cita", "tipo_cita"),
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class Reporte:
    asunto: str
    cuerpo_html: str
    cuerpo_texto: str
    adjunto_nombre: str
    adjunto_bytes: bytes
    total: int


def fecha_larga(fecha: date) -> str:
    return f"{_DIAS[fecha.weekday()]} {fecha.day} de {_MESES[fecha.month - 1]} de {fecha.year}"


def desglose(atenciones: list[Atencion], campo: str) -> list[tuple[str, int]]:
    """Counts per value, highest first, ties alphabetical."""
    conteo = Counter(getattr(a, campo) for a in atenciones)
    return sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))


def construir_reporte(datos: DatosDia) -> Reporte:
    total = len(datos.atenciones)
    fecha_txt = fecha_larga(datos.fecha)
    asunto = f"Atenciones realizadas – {fecha_txt} – {total}"
    tablas = [(titulo, desglose(datos.atenciones, campo)) for titulo, campo in DESGLOSES]
    return Reporte(
        asunto=asunto,
        cuerpo_html=_html(fecha_txt, total, datos.activadas_sin_cerrar, tablas),
        cuerpo_texto=_texto(fecha_txt, total, datos.activadas_sin_cerrar, tablas),
        adjunto_nombre=f"atenciones_{datos.fecha.isoformat()}.xlsx",
        adjunto_bytes=construir_excel(datos, tablas),
        total=total,
    )


# ---- body -----------------------------------------------------------------


def _html(fecha_txt: str, total: int, activadas: int, tablas) -> str:
    e = html.escape
    partes = [
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222">',
        f"<p>Reporte de atenciones realizadas el <b>{e(fecha_txt)}</b>.</p>",
        f'<p style="font-size:20px;margin:8px 0"><b>Total atendidas: {total}</b></p>',
        f"<p>Citas activadas sin cerrar como atendidas: <b>{activadas}</b></p>",
    ]
    if total == 0:
        partes.append("<p>No se registraron atenciones en el día.</p>")
    for titulo, filas in tablas if total else ():
        partes.append(f'<h3 style="margin:18px 0 6px">{e(titulo)}</h3>')
        partes.append('<table style="border-collapse:collapse;min-width:320px">')
        for valor, n in filas:
            partes.append(
                '<tr><td style="border:1px solid #ddd;padding:4px 8px">'
                f"{e(valor)}</td>"
                f'<td style="border:1px solid #ddd;padding:4px 8px;text-align:right">{n}</td></tr>'
            )
        partes.append("</table>")
    partes.append(
        '<p style="color:#666;font-size:12px;margin-top:18px">El detalle va en el Excel adjunto. '
        "Contiene datos personales (Ley 1581 de 2012): no reenviar fuera de la institución.</p>"
        "</div>"
    )
    return "".join(partes)


def _texto(fecha_txt: str, total: int, activadas: int, tablas) -> str:
    lineas = [
        f"Reporte de atenciones realizadas el {fecha_txt}.",
        f"Total atendidas: {total}",
        f"Citas activadas sin cerrar como atendidas: {activadas}",
    ]
    if total == 0:
        lineas.append("No se registraron atenciones en el día.")
    for titulo, filas in tablas if total else ():
        lineas += ["", titulo] + [f"  {valor}: {n}" for valor, n in filas]
    lineas += ["", "El detalle va en el Excel adjunto. Contiene datos personales: no reenviar."]
    return "\n".join(lineas)


# ---- Excel ----------------------------------------------------------------

_ENCABEZADO = Font(bold=True, color="FFFFFF")
_RELLENO = PatternFill("solid", fgColor="1F4E78")


def _escribir(hoja, fila: int, columna: int, valor):
    celda = hoja.cell(row=fila, column=columna, value=valor)
    if isinstance(valor, str) and valor[:1] in ("=", "+", "-", "@"):
        celda.data_type = "s"  # never let data be interpreted as an Excel formula
    return celda


def _encabezado(hoja, titulos: list[tuple[str, int]]) -> None:
    for col, (titulo, ancho) in enumerate(titulos, start=1):
        celda = _escribir(hoja, 1, col, titulo)
        celda.font, celda.fill = _ENCABEZADO, _RELLENO
        celda.alignment = Alignment(vertical="center")
        hoja.column_dimensions[get_column_letter(col)].width = ancho
    hoja.freeze_panes = "A2"


def construir_excel(datos: DatosDia, tablas) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Atenciones"
    _encabezado(hoja, [(t, ancho) for t, _, ancho in COLUMNAS_EXCEL])
    for fila, atencion in enumerate(datos.atenciones, start=2):
        for col, (_, campo, _) in enumerate(COLUMNAS_EXCEL, start=1):
            _escribir(hoja, fila, col, getattr(atencion, campo))
    if datos.atenciones:
        hoja.auto_filter.ref = hoja.dimensions

    resumen = libro.create_sheet("Resumen")
    _encabezado(resumen, [("Concepto", 40), ("Cantidad", 12)])
    filas = [
        ("Fecha", datos.fecha.isoformat()),
        ("Total atendidas", len(datos.atenciones)),
        ("Activadas sin cerrar", datos.activadas_sin_cerrar),
    ]
    for titulo, conteos in tablas:
        filas.append(("", None))
        filas.append((titulo, None))
        filas += [(f"  {valor}", n) for valor, n in conteos]
    for i, (concepto, cantidad) in enumerate(filas, start=2):
        celda = _escribir(resumen, i, 1, concepto)
        if cantidad is None and concepto:
            celda.font = Font(bold=True)
        _escribir(resumen, i, 2, cantidad)

    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
