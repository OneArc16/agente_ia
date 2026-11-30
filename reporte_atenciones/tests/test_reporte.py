from datetime import date
from io import BytesIO

from openpyxl import load_workbook

from app.atenciones import SIN_ENTIDAD_LIBRES, Atencion, ConteoEstado, DatosDia
from app.reporte import construir_reporte, desglose, fecha_larga, matriz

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
        tipo_cita="CONSULTA MEDICINA GENERAL",
    )
    base.update(kw)
    return Atencion(**base)


ATENCIONES = [
    _a(),
    _a(hora="09:00", medico="DR. PEREZ", tipo_cita="CONSULTA ODONTOLOGICA"),
    _a(hora="10:00", entidad="SANITAS"),
]
CONTEOS = (
    ConteoEstado("Atendido", "DRA. GOMEZ", "NUEVA EPS", 1),
    ConteoEstado("Atendido", "DRA. GOMEZ", "SANITAS", 1),
    ConteoEstado("Atendido", "DR. PEREZ", "NUEVA EPS", 1),
    ConteoEstado("Asignada", "DRA. GOMEZ", "NUEVA EPS", 2),
    ConteoEstado("Cumplida", "DR. PEREZ", "SANITAS", 1),
    ConteoEstado("Sin asignar", "DR. PEREZ", SIN_ENTIDAD_LIBRES, 4),
    ConteoEstado("Sin asignar", "DRA. GOMEZ", SIN_ENTIDAD_LIBRES, 3),
)
DATOS = DatosDia(DIA, ATENCIONES, CONTEOS)


def _libro(reporte):
    return load_workbook(BytesIO(reporte.adjunto_bytes))


def _columnas(fila: dict) -> tuple:
    return (fila["Atendido"], fila["Asignada"], fila["Cumplida"], fila["Sin asignar"])


def test_long_date_in_spanish():
    assert fecha_larga(DIA) == "viernes 27 de noviembre de 2026"


def test_simple_breakdown_sorted_by_count_then_name():
    assert desglose(ATENCIONES, "tipo_cita") == [
        ("CONSULTA MEDICINA GENERAL", 2),
        ("CONSULTA ODONTOLOGICA", 1),
    ]


def test_doctor_matrix_has_four_states_per_doctor():
    filas = dict(matriz(CONTEOS, "medico"))
    # attended, no-shows (Asignada), not attended (Cumplida), free slots (Sin asignar)
    assert _columnas(filas["DRA. GOMEZ"]) == (2, 2, 0, 3)
    assert _columnas(filas["DR. PEREZ"]) == (1, 0, 1, 4)
    assert [nombre for nombre, _ in matriz(CONTEOS, "medico")] == ["DRA. GOMEZ", "DR. PEREZ"]


def test_entity_matrix_puts_free_slots_in_their_own_last_row():
    filas = matriz(CONTEOS, "entidad")
    assert [nombre for nombre, _ in filas] == ["NUEVA EPS", "SANITAS", SIN_ENTIDAD_LIBRES]
    d = dict(filas)
    assert _columnas(d["NUEVA EPS"]) == (2, 2, 0, 0)
    assert _columnas(d["SANITAS"]) == (1, 0, 1, 0)
    assert _columnas(d[SIN_ENTIDAD_LIBRES]) == (0, 0, 0, 7)


def test_html_body_has_doctor_and_entity_tables_with_state_columns():
    r = construir_reporte(DATOS)
    assert r.asunto == "Atenciones realizadas – viernes 27 de noviembre de 2026 – 3"
    html = r.cuerpo_html
    for texto in (
        "Por médico",
        "Por entidad",
        "Atendidos",
        "Inasistentes",
        "No se atendieron",
        "Cupos libres",
        "Por sede (atendidos)",
        "Por tipo de cita (atendidos)",
    ):
        assert texto in html
    assert "Inasistentes: <b>2</b>" in html and "Cupos libres: <b>7</b>" in html
    assert "No se atendieron: <b>1</b>" in html
    # doctor row: name then 2 | 2 | 0 | 3
    fila = html[html.index(">DRA. GOMEZ<") :]
    numeros = [fila.split(">")[i].split("<")[0] for i in (3, 5, 7, 9)]
    assert numeros == ["2", "2", "0", "3"]


def test_text_body_lists_states_per_doctor():
    texto = construir_reporte(DATOS).cuerpo_texto
    assert (
        "  DRA. GOMEZ: atendidos 2 | inasistentes 2 | no se atendieron 0 | cupos libres 3" in texto
    )
    assert f"  {SIN_ENTIDAD_LIBRES}: atendidos 0 | inasistentes 0" in texto


def test_bodies_contain_no_patient_data():
    r = construir_reporte(DATOS)
    for cuerpo in (r.cuerpo_html, r.cuerpo_texto, r.asunto):
        assert "ANA PRUEBA" not in cuerpo and "0001000001" not in cuerpo


def test_html_escapes_values():
    datos = DatosDia(
        DIA,
        [_a(medico="<script>x</script>")],
        (ConteoEstado("Atendido", "<script>x</script>", "E", 1),),
    )
    r = construir_reporte(datos)
    assert "<script>" not in r.cuerpo_html and "&lt;script&gt;" in r.cuerpo_html


def test_excel_has_one_row_per_attention_with_expected_columns():
    r = construir_reporte(DATOS)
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
    assert filas[1][2] == "0001000001"
    assert hoja.freeze_panes == "A2" and hoja.auto_filter.ref == "A1:H4"


def test_excel_summary_sheet_has_state_matrices():
    filas = list(_libro(construir_reporte(DATOS))["Resumen"].iter_rows(values_only=True))
    assert ("Inasistentes", 2, None, None, None) in filas
    assert ("Médico", "Atendidos", "Inasistentes", "No se atendieron", "Cupos libres") in filas
    assert ("DRA. GOMEZ", 2, 2, 0, 3) in filas
    assert (SIN_ENTIDAD_LIBRES, 0, 0, 0, 7) in filas
    assert ("Total", 3, 2, 1, 7) in filas


def test_values_starting_with_formula_chars_are_stored_as_text():
    r = construir_reporte(DatosDia(DIA, [_a(paciente='=HYPERLINK("http://x")')]))
    celda = _libro(r)["Atenciones"]["D2"]
    assert celda.data_type == "s" and celda.value.startswith("=HYPERLINK")


def test_empty_agenda_still_builds_a_report():
    r = construir_reporte(DatosDia(DIA, []))
    assert r.total == 0
    assert "No hay citas registradas" in r.cuerpo_texto
    assert len(list(_libro(r)["Atenciones"].iter_rows())) == 1


def test_day_with_only_no_shows_shows_tables_without_attended():
    datos = DatosDia(DIA, [], (ConteoEstado("Asignada", "DR. PEREZ", "SANITAS", 2),))
    r = construir_reporte(datos)
    assert "Por médico" in r.cuerpo_html and "No hay citas" not in r.cuerpo_html
