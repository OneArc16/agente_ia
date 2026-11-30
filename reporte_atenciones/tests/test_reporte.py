from datetime import date
from io import BytesIO

from openpyxl import load_workbook

from app.atenciones import Atencion, DatosDia
from app.reporte import construir_reporte, desglose, fecha_larga

DIA = date(2026, 11, 27)


def _a(**kw) -> Atencion:
    base = dict(
        hora="08:00",
        tipo_documento="CC",
        documento="0001000001",
        paciente="ANA PRUEBA",
        medico="DRA. GOMEZ",
        sede="SEDE CENTRO",
        entidad="NUEVA EPS",
        tipo_cita="CONTROL",
    )
    base.update(kw)
    return Atencion(**base)


ATENCIONES = [
    _a(),
    _a(hora="09:00", medico="DR. PEREZ", tipo_cita="CONSULTA"),
    _a(hora="10:00", entidad="SANITAS"),
]


def _libro(reporte):
    return load_workbook(BytesIO(reporte.adjunto_bytes))


def test_long_date_in_spanish():
    assert fecha_larga(DIA) == "viernes 27 de noviembre de 2026"


def test_breakdown_sorted_by_count_then_name():
    assert desglose(ATENCIONES, "medico") == [("DRA. GOMEZ", 2), ("DR. PEREZ", 1)]


def test_subject_and_bodies_contain_totals_and_breakdowns():
    r = construir_reporte(DatosDia(DIA, ATENCIONES, activadas_sin_cerrar=4))
    assert r.asunto == "Atenciones realizadas – viernes 27 de noviembre de 2026 – 3"
    assert r.total == 3
    for cuerpo in (r.cuerpo_html, r.cuerpo_texto):
        assert "Total atendidas: 3" in cuerpo.replace("<b>", "").replace("</b>", "")
        assert "Citas activadas sin cerrar como atendidas" in cuerpo
        for titulo in ("Por médico", "Por sede", "Por entidad", "Por tipo de cita"):
            assert titulo in cuerpo
        assert "DRA. GOMEZ" in cuerpo


def test_bodies_contain_no_patient_data():
    r = construir_reporte(DatosDia(DIA, ATENCIONES, activadas_sin_cerrar=0))
    for cuerpo in (r.cuerpo_html, r.cuerpo_texto, r.asunto):
        assert "ANA PRUEBA" not in cuerpo and "0001000001" not in cuerpo


def test_html_escapes_values():
    r = construir_reporte(DatosDia(DIA, [_a(medico="<script>x</script>")], 0))
    assert "<script>" not in r.cuerpo_html and "&lt;script&gt;" in r.cuerpo_html


def test_excel_has_one_row_per_attention_with_expected_columns():
    r = construir_reporte(DatosDia(DIA, ATENCIONES, activadas_sin_cerrar=4))
    assert r.adjunto_nombre == "atenciones_2026-11-27.xlsx"
    hoja = _libro(r)["Atenciones"]
    filas = list(hoja.iter_rows(values_only=True))
    assert filas[0] == (
        "Hora",
        "Tipo doc.",
        "Documento",
        "Paciente",
        "Médico",
        "Sede",
        "Entidad",
        "Tipo de cita",
    )
    assert len(filas) == 4
    assert filas[1][2] == "0001000001"  # document kept as text (leading zeros preserved)
    assert hoja.freeze_panes == "A2" and hoja.auto_filter.ref == "A1:H4"


def test_excel_summary_sheet():
    r = construir_reporte(DatosDia(DIA, ATENCIONES, activadas_sin_cerrar=4))
    filas = {f[0]: f[1] for f in _libro(r)["Resumen"].iter_rows(min_row=2, values_only=True)}
    assert filas["Total atendidas"] == 3
    assert filas["Activadas sin cerrar"] == 4
    assert filas["  SANITAS"] == 1


def test_values_starting_with_formula_chars_are_stored_as_text():
    r = construir_reporte(DatosDia(DIA, [_a(paciente='=HYPERLINK("http://x")')], 0))
    celda = _libro(r)["Atenciones"]["D2"]
    assert celda.data_type == "s" and celda.value.startswith("=HYPERLINK")


def test_empty_day_still_builds_a_report():
    r = construir_reporte(DatosDia(DIA, [], activadas_sin_cerrar=0))
    assert r.total == 0
    assert "No se registraron atenciones" in r.cuerpo_texto
    assert len(list(_libro(r)["Atenciones"].iter_rows())) == 1
