"""Excel attached to the daily vaccination report: one row per child emailed that day."""

import base64
import json
from datetime import UTC, date, datetime
from io import BytesIO

import httpx
import respx
from openpyxl import load_workbook
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.vacunacion.correo import BREVO_EMAIL_URL, ClienteCorreoBrevo, Correo, ResultadoCorreo
from app.vacunacion.job import RegistroVacunacion
from app.vacunacion.reporte import COLUMNAS_EXCEL, enviar_reporte_del_dia, filas_pacientes

A_LAS_7 = datetime(2026, 12, 2, 12, 5, tzinfo=UTC)  # 07:05 Bogota


class FakeCorreo:
    def __init__(self, rebotes=(), resultado=None):
        self.enviados = []
        self._rebotes = list(rebotes)
        self._resultado = resultado

    def rebotes(self, desde, hasta):
        return self._rebotes

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return self._resultado or ResultadoCorreo(ok=True, message_id="<m>")


def _engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE usuarios (IdUsuario INT PRIMARY KEY, `Tipo_identificación` TEXT, "
                "`Identificación_usuario` TEXT, Primer_nombre TEXT, Segundo_nombre TEXT, "
                "Primer_apellido TEXT, Segundo_apellido TEXT, Fecha_nacimient DATE, Sexo TEXT, "
                "`Teléfono` TEXT, Celular TEXT, email TEXT, `CorreoElectrónico` TEXT)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuarios VALUES "
                "(1,'RC','1100000001','TOMAS',NULL,'PEREZ','DIAZ','2026-10-02','M','',"
                "'3001112233','Mama@Gmail.com',NULL),"
                "(2,'RC','1100000002','=HYPERLINK(1)',NULL,'RUIZ',NULL,'2025-12-09','F',"
                "'3004445566',NULL,'malo',' papa@outlook.com ')"
            )
        )
    return eng


def _registro():
    reg = RegistroVacunacion(":memory:")
    reg.registrar(1, "2m", A_LAS_7, True, "<a>", None, "COOSALUD")
    reg.registrar(2, "12m", A_LAS_7, False, None, "invalid_parameter", "FOMAG")
    reg.registrar(9, "4m", datetime(2026, 12, 1, 12, 5, tzinfo=UTC), True, "<b>", None, "FOMAG")
    return reg


def _settings(tmp_path, **kw):
    ruta = tmp_path / "destinatarios.txt"
    ruta.write_text("a@sism.com.co\n", encoding="utf-8")
    data = dict(
        dry_run=False,
        brevo_email_api_key="k",
        email_remitente="v@sism.com.co",
        reporte_destinatarios_archivo=str(ruta),
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


def _excel(correo: Correo):
    ((nombre, contenido),) = correo.adjuntos
    return nombre, list(load_workbook(BytesIO(contenido)).active.iter_rows(values_only=True))


def test_rows_have_patient_data_and_the_vaccines_due():
    inicio = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    envios = _registro().detalle_entre(inicio, inicio.replace(day=3))
    tomas, segundo = filas_pacientes(_engine(), envios)
    assert tomas[:8] == (
        "RC",
        "1100000001",
        "TOMAS PEREZ DIAZ",
        date(2026, 10, 2),
        "M",
        "COOSALUD",
        "3001112233",  # Teléfono empty -> Celular
        "mama@gmail.com",
    )
    assert tomas[8] == "2 meses" and "Pentavalente (Primera dosis)" in tomas[9]
    assert tomas[10] == "Enviado"
    assert segundo[7] == "papa@outlook.com" and segundo[10] == "No enviado (invalid_parameter)"


def test_daily_report_attaches_the_excel(tmp_path):
    correo = FakeCorreo()
    s = _settings(tmp_path)
    assert enviar_reporte_del_dia(s, _registro(), correo, A_LAS_7, engine=_engine()) == "sent"
    nombre, filas = _excel(correo.enviados[0][1])
    assert nombre == "recordatorios_vacunacion_2026-12-02.xlsx"
    assert filas[0] == COLUMNAS_EXCEL
    assert COLUMNAS_EXCEL[:8] == (
        "Tipo de documento",
        "Número de documento",
        "Nombres y apellidos",
        "Fecha de nacimiento",
        "Sexo",
        "EPS",
        "Teléfono",
        "Correo",
    )
    assert "Vacunas a aplicar" in COLUMNAS_EXCEL
    assert len(filas) == 3  # header + 2 children of Dec 2 (Dec 1 send excluded)
    assert filas[2][2] == "=HYPERLINK(1) RUIZ"  # stored as text, not a formula
    # the email body still lists no patient data
    assert (
        "TOMAS" not in correo.enviados[0][1].html and "1100000001" not in correo.enviados[0][1].html
    )


def test_day_without_sends_has_no_attachment(tmp_path):
    correo = FakeCorreo()
    enviar_reporte_del_dia(
        _settings(tmp_path), RegistroVacunacion(":memory:"), correo, A_LAS_7, engine=_engine()
    )
    assert correo.enviados[0][1].adjuntos == ()


def test_database_error_still_sends_the_report_without_excel(tmp_path, caplog):
    correo = FakeCorreo()
    roto = create_engine("sqlite://")  # no usuarios table
    estado = enviar_reporte_del_dia(_settings(tmp_path), _registro(), correo, A_LAS_7, engine=roto)
    assert estado == "sent" and correo.enviados[0][1].adjuntos == ()
    assert "ALERT" in caplog.text


@respx.mock
def test_brevo_payload_carries_the_attachment_base64(tmp_path):
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    c = Correo("A", "<p>h</p>", "t", adjuntos=(("r.xlsx", b"PK\x03\x04"),))
    ClienteCorreoBrevo(_settings(tmp_path)).enviar(["a@sism.com.co"], c)
    cuerpo = json.loads(ruta.calls[0].request.content)
    assert cuerpo["attachment"] == [
        {"name": "r.xlsx", "content": base64.b64encode(b"PK\x03\x04").decode()}
    ]


@respx.mock
def test_brevo_payload_without_attachment_is_unchanged(tmp_path):
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    ClienteCorreoBrevo(_settings(tmp_path)).enviar("a@sism.com.co", Correo("A", "<p>h</p>", "t"))
    assert "attachment" not in json.loads(ruta.calls[0].request.content)


# ---- children without email and bounced emails ---------------------------------------------


def _registro_completo():
    reg = _registro()
    reg.registrar_sin_correo(3, "4m", "COOSALUD", A_LAS_7)
    return reg


def _engine_con_tres():
    eng = _engine()
    with eng.begin() as c:
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (3,'RC','1100000003','EVA',NULL,'DIAZ',NULL,"
                "'2026-08-02','F','3007778899',NULL,'sin-correo',NULL),"
                "(9,'RC','1100000009','LEO',NULL,'MORA',NULL,'2026-08-01','M','3001234567',"
                "NULL,'leo@gmial.com',NULL)"
            )
        )
    return eng


def test_excel_lists_children_without_email_and_bounced_emails(tmp_path):
    correo = FakeCorreo(rebotes=[("<b>", "hardBounces")])
    reg = _registro_completo()
    estado = enviar_reporte_del_dia(
        _settings(tmp_path), reg, correo, A_LAS_7, engine=_engine_con_tres()
    )
    assert estado == "sent"
    _, filas = _excel(correo.enviados[0][1])
    por_doc = {f[1]: f for f in filas[1:]}
    assert len(por_doc) == 4
    eva = por_doc["1100000003"]
    assert eva[6] == "3007778899" and not eva[7] and eva[8] == "4 meses"
    assert "Pentavalente (Segunda dosis)" in eva[9]
    assert eva[10] == "Sin correo registrado"
    leo = por_doc["1100000009"]  # emailed Dec 1 (message <b>), bounced
    assert leo[7] == "leo@gmial.com" and leo[10].startswith("Rebotó")
    cuerpo = correo.enviados[0][1]
    assert (
        "Niños sin correo: <b>1</b>" in cuerpo.html and "Correos rebotados: <b>1</b>" in cuerpo.html
    )


def test_bounces_are_listed_once(tmp_path):
    reg = _registro_completo()
    s = _settings(tmp_path)
    enviar_reporte_del_dia(
        s, reg, FakeCorreo([("<b>", "hardBounces")]), A_LAS_7, engine=_engine_con_tres()
    )
    otro = FakeCorreo([("<b>", "hardBounces")])
    manana = A_LAS_7.replace(day=3)
    enviar_reporte_del_dia(s, reg, otro, manana, engine=_engine_con_tres())
    assert otro.enviados[0][1].adjuntos == ()  # nothing new to list on Dec 3


def test_bounces_are_listed_again_if_the_report_failed(tmp_path):
    reg = _registro_completo()
    s = _settings(tmp_path)
    fallo = FakeCorreo([("<b>", "hardBounces")], ResultadoCorreo(ok=False, error="x"))
    assert enviar_reporte_del_dia(s, reg, fallo, A_LAS_7, engine=_engine_con_tres()) == "failed"
    otro = FakeCorreo([("<b>", "hardBounces")])
    enviar_reporte_del_dia(s, reg, otro, A_LAS_7.replace(day=3), engine=_engine_con_tres())
    _, filas = _excel(otro.enviados[0][1])
    assert [f[1] for f in filas[1:]] == ["1100000009"]


def test_unknown_bounces_and_unavailable_brevo_are_ignored(tmp_path):
    correo = FakeCorreo(rebotes=[("<otro>", "hardBounces")])  # e.g. a report email
    enviar_reporte_del_dia(
        _settings(tmp_path), _registro_completo(), correo, A_LAS_7, engine=_engine_con_tres()
    )
    _, filas = _excel(correo.enviados[0][1])
    assert len(filas) == 4  # header + 2 sends + 1 without email


@respx.mock
def test_brevo_bounces_query_each_bounce_type_by_tag(tmp_path):
    from app.vacunacion.correo import BREVO_EVENTS_URL

    def responder(request):
        tipo = request.url.params["event"]
        eventos = [{"messageId": "<a>", "event": "hardBounce"}] if tipo == "hardBounces" else []
        return httpx.Response(200, json={"events": eventos})

    ruta = respx.get(BREVO_EVENTS_URL).mock(side_effect=responder)
    c = ClienteCorreoBrevo(_settings(tmp_path))
    assert c.rebotes(date(2026, 11, 25), date(2026, 12, 2)) == [("<a>", "hardBounces")]
    assert {r.request.url.params["event"] for r in ruta.calls} == {
        "hardBounces",
        "softBounces",
        "blocked",
        "invalid",
    }
    assert all(r.request.url.params["tags"] == "vacunacion" for r in ruta.calls)


@respx.mock
def test_brevo_bounces_error_returns_none(tmp_path):
    from app.vacunacion.correo import BREVO_EVENTS_URL

    respx.get(BREVO_EVENTS_URL).mock(return_value=httpx.Response(500))
    assert (
        ClienteCorreoBrevo(_settings(tmp_path)).rebotes(date(2026, 11, 25), date(2026, 12, 2))
        is None
    )


def test_excel_and_body_show_the_sms_status(tmp_path):
    reg = _registro_completo()
    reg.registrar_sms(3, "4m", "sin_correo", A_LAS_7, True, "<s>", None)
    reg.registrar_sms(9, "4m", "rebote", A_LAS_7, False, None, "not_enough_credits")
    correo = FakeCorreo(rebotes=[("<b>", "hardBounces")])
    enviar_reporte_del_dia(_settings(tmp_path), reg, correo, A_LAS_7, engine=_engine_con_tres())
    _, filas = _excel(correo.enviados[0][1])
    por_doc = {f[1]: f for f in filas[1:]}
    assert por_doc["1100000003"][10] == "Sin correo registrado · SMS enviado"
    assert por_doc["1100000009"][10].endswith("· SMS no enviado (not_enough_credits)")
    html = correo.enviados[0][1].html
    # SMS logged without eps (older rows) take it from the no-email log
    assert "<b>SMS enviados: 1</b>" in html and "COOSALUD: <b>1</b>" in html
