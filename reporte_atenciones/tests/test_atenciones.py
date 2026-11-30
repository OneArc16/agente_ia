from datetime import date

from app.atenciones import SIN_DATO, RepositorioAtenciones
from tests.conftest import DIA


def test_only_attended_rows_of_the_date_are_returned_sorted_by_hour(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(DIA)
    assert [a.hora for a in datos.atenciones] == ["07:20", "08:00", "09:40"]


def test_rows_are_joined_to_patient_doctor_site_and_entity(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(DIA)
    luis = datos.atenciones[0]
    assert (luis.tipo_documento, luis.documento) == ("TI", "1000000002")
    assert luis.paciente == "LUIS MARIO PRUEBA"  # null/blank name parts dropped, spaces collapsed
    assert (luis.medico, luis.sede, luis.entidad, luis.tipo_cita) == (
        "DR. PEREZ",
        "SEDE NORTE",
        "SANITAS",
        "CONSULTA ODONTOLOGICA",
    )


def test_missing_lookups_show_placeholder_instead_of_dropping_the_row(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(DIA)
    eva = datos.atenciones[2]
    assert eva.paciente == "EVA PRUEBA"
    assert (eva.medico, eva.entidad) == (SIN_DATO, SIN_DATO)


def test_activated_not_closed_are_counted_separately(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(DIA)
    assert datos.activadas_sin_cerrar == 2
    assert len(datos.atenciones) == 3


def test_day_without_attentions_returns_empty(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(date(2026, 1, 1))
    assert datos.atenciones == [] and datos.activadas_sin_cerrar == 0


def test_appointment_type_shows_cups_name_without_duplicating_rows(engine):
    datos = RepositorioAtenciones(engine).datos_del_dia(DIA)
    tipos = [a.tipo_cita for a in datos.atenciones]
    # 890201 appears twice in tipoconsultas but the attention is listed once
    assert tipos == ["CONSULTA ODONTOLOGICA", "CONSULTA MEDICINA GENERAL", "999999"]
