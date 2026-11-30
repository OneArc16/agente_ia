"""Builds the daily report: email subject, HTML/text body with totals and the Excel attachment."""

import html
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.atenciones import (
    ESTADO_ASIGNADA,
    ESTADO_ATENDIDO,
    ESTADO_CUMPLIDA,
    ESTADO_SIN_ASIGNAR,
    SIN_ENTIDAD_LIBRES,
    Atencion,
    ConteoEstado,
    DatosDia,
)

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
# Per-state columns for the doctor and entity tables (label, agenda.Estado).
COLUMNAS_ESTADO = (
    ("Atendidos", ESTADO_ATENDIDO),
    ("Inasistentes", ESTADO_ASIGNADA),
    ("No se atendieron", ESTADO_CUMPLIDA),
    ("Cupos libres", ESTADO_SIN_ASIGNAR),
)
MATRICES = (("Por médico", "Médico", "medico"), ("Por entidad", "Entidad", "entidad"))
DESGLOSES = (("Por sede (atendidos)", "sede"), ("Por tipo de cita (atendidos)", "tipo_cita"))

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

Fila = tuple[str, dict[str, int]]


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
    """Attended counts per value, highest first, ties alphabetical."""
    conteo = Counter(getattr(a, campo) for a in atenciones)
    return sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))


def matriz(conteos: tuple[ConteoEstado, ...], campo: str) -> list[Fila]:
    """Counts per value and state. Sorted by attended desc, then name; free-slot row last."""
    filas: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(_estados(), 0))
    for c in conteos:
        filas[getattr(c, campo)][c.estado] += c.cantidad
    return sorted(
        filas.items(),
        key=lambda kv: (kv[0] == SIN_ENTIDAD_LIBRES, -kv[1][ESTADO_ATENDIDO], kv[0]),
    )


def totales(conteos: tuple[ConteoEstado, ...]) -> dict[str, int]:
    resultado = dict.fromkeys(_estados(), 0)
    for c in conteos:
        resultado[c.estado] += c.cantidad
    return resultado


def _estados() -> list[str]:
    return [estado for _, estado in COLUMNAS_ESTADO]


def construir_reporte(datos: DatosDia) -> Reporte:
    total = len(datos.atenciones)
    fecha_txt = fecha_larga(datos.fecha)
    resumen = totales(datos.conteos)
    resumen[ESTADO_ATENDIDO] = total  # the attended listing is the source of truth
    matrices = [(t, col, matriz(datos.conteos, campo)) for t, col, campo in MATRICES]
    simples = [(t, desglose(datos.atenciones, campo)) for t, campo in DESGLOSES]
    return Reporte(
        asunto=f"Atenciones realizadas – {fecha_txt} – {total}",
        cuerpo_html=_html(fecha_txt, resumen, matrices, simples),
        cuerpo_texto=_texto(fecha_txt, resumen, matrices, simples),
        adjunto_nombre=f"atenciones_{datos.fecha.isoformat()}.xlsx",
        adjunto_bytes=construir_excel(datos, resumen, matrices, simples),
        total=total,
    )


# ---- body -----------------------------------------------------------------

_TD = "border:1px solid #ddd;padding:4px 8px"
_TD_NUM = _TD + ";text-align:right"
_TH = "border:1px solid #ddd;padding:4px 8px;background:#1F4E78;color:#fff;text-align:left"


def _html(fecha_txt: str, resumen: dict[str, int], matrices, simples) -> str:
    e = html.escape
    partes = [
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222">',
        f"<p>Reporte de atenciones del <b>{e(fecha_txt)}</b>.</p>",
        f'<p style="font-size:20px;margin:8px 0"><b>Total atendidas: '
        f"{resumen[ESTADO_ATENDIDO]}</b></p>",
        "<p>"
        + " &nbsp;·&nbsp; ".join(
            f"{e(etiqueta)}: <b>{resumen[estado]}</b>" for etiqueta, estado in COLUMNAS_ESTADO[1:]
        )
        + "</p>",
    ]
    if not any(resumen.values()):
        partes.append("<p>No hay citas registradas en la agenda del día.</p>")
    for titulo, columna, filas in matrices:
        if not filas:
            continue
        partes.append(f'<h3 style="margin:18px 0 6px">{e(titulo)}</h3>')
        partes.append('<table style="border-collapse:collapse">')
        partes.append(
            f'<tr><th style="{_TH}">{e(columna)}</th>'
            + "".join(f'<th style="{_TH}">{e(et)}</th>' for et, _ in COLUMNAS_ESTADO)
            + "</tr>"
        )
        for valor, cuenta in filas:
            partes.append(
                f'<tr><td style="{_TD}">{e(valor)}</td>'
                + "".join(f'<td style="{_TD_NUM}">{cuenta[est]}</td>' for _, est in COLUMNAS_ESTADO)
                + "</tr>"
            )
        suma = _suma(filas)
        partes.append(
            f'<tr><td style="{_TD}"><b>Total</b></td>'
            + "".join(
                f'<td style="{_TD_NUM}"><b>{suma[est]}</b></td>' for _, est in COLUMNAS_ESTADO
            )
            + "</tr></table>"
        )
    for titulo, filas in simples:
        if not filas:
            continue
        partes.append(f'<h3 style="margin:18px 0 6px">{e(titulo)}</h3>')
        partes.append('<table style="border-collapse:collapse;min-width:320px">')
        for valor, n in filas:
            partes.append(
                f'<tr><td style="{_TD}">{e(valor)}</td><td style="{_TD_NUM}">{n}</td></tr>'
            )
        partes.append("</table>")
    partes.append(
        '<p style="color:#666;font-size:12px;margin-top:18px">Inasistentes: citas en estado '
        "Asignada. No se atendieron: citas activadas (Cumplida) sin cerrar como atendidas. "
        "Cupos libres: Sin asignar. El detalle de atendidos va en el Excel adjunto; contiene "
        "datos personales (Ley 1581 de 2012): no reenviar fuera de la institución.</p></div>"
    )
    return "".join(partes)


def _suma(filas: list[Fila]) -> dict[str, int]:
    return {est: sum(c[est] for _, c in filas) for _, est in COLUMNAS_ESTADO}


def _texto(fecha_txt: str, resumen: dict[str, int], matrices, simples) -> str:
    lineas = [
        f"Reporte de atenciones del {fecha_txt}.",
        f"Total atendidas: {resumen[ESTADO_ATENDIDO]}",
    ]
    lineas += [f"{et}: {resumen[est]}" for et, est in COLUMNAS_ESTADO[1:]]
    if not any(resumen.values()):
        lineas.append("No hay citas registradas en la agenda del día.")
    for titulo, _, filas in matrices:
        if filas:
            lineas += ["", titulo]
            lineas += [
                f"  {valor}: " + " | ".join(f"{et.lower()} {c[est]}" for et, est in COLUMNAS_ESTADO)
                for valor, c in filas
            ]
    for titulo, filas in simples:
        if filas:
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


def _estilo_encabezado(celda) -> None:
    celda.font, celda.fill = _ENCABEZADO, _RELLENO
    celda.alignment = Alignment(vertical="center")


def construir_excel(datos: DatosDia, resumen: dict[str, int], matrices, simples) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Atenciones"
    for col, (titulo, _, ancho) in enumerate(COLUMNAS_EXCEL, start=1):
        _estilo_encabezado(_escribir(hoja, 1, col, titulo))
        hoja.column_dimensions[get_column_letter(col)].width = ancho
    hoja.freeze_panes = "A2"
    for fila, atencion in enumerate(datos.atenciones, start=2):
        for col, (_, campo, _) in enumerate(COLUMNAS_EXCEL, start=1):
            _escribir(hoja, fila, col, getattr(atencion, campo))
    if datos.atenciones:
        hoja.auto_filter.ref = hoja.dimensions

    hr = libro.create_sheet("Resumen")
    hr.column_dimensions["A"].width = 40
    for letra in "BCDE":
        hr.column_dimensions[letra].width = 16
    fila = 1
    _escribir(hr, fila, 1, "Fecha").font = Font(bold=True)
    _escribir(hr, fila, 2, datos.fecha.isoformat())
    for etiqueta, estado in COLUMNAS_ESTADO:
        fila += 1
        _escribir(hr, fila, 1, etiqueta).font = Font(bold=True)
        _escribir(hr, fila, 2, resumen[estado])
    for titulo, columna, filas in matrices:
        fila += 2
        _escribir(hr, fila, 1, titulo).font = Font(bold=True)
        fila += 1
        for col, texto in enumerate([columna] + [et for et, _ in COLUMNAS_ESTADO], start=1):
            _estilo_encabezado(_escribir(hr, fila, col, texto))
        for valor, cuenta in filas + [("Total", _suma(filas))]:
            fila += 1
            _escribir(hr, fila, 1, valor)
            for col, (_, est) in enumerate(COLUMNAS_ESTADO, start=2):
                _escribir(hr, fila, col, cuenta[est])
    for titulo, filas in simples:
        fila += 2
        _escribir(hr, fila, 1, titulo).font = Font(bold=True)
        for valor, n in filas:
            fila += 1
            _escribir(hr, fila, 1, valor)
            _escribir(hr, fila, 2, n)

    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
