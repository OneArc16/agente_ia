"""Daily statistics email: induced-demand emails by life course (rows) and insurer (columns)."""

import logging
from datetime import UTC, date, datetime
from io import BytesIO

import httpx
import respx
from openpyxl import load_workbook
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.brevo import ResultadoCorreo
from app.config import Settings
from app.estadistica import COLUMNAS_EXCEL, calcular, construir, enviar_estadistica_del_dia
from app.registro import Registro

DIA = date(2026, 12, 3)
A_LAS_9 = datetime(2026, 12, 3, 14, 5, tzinfo=UTC)  # 09:05 Bogota


class FakeCliente:
    def __init__(self, resultado=None):
        self.enviados = []
        self._r = resultado or ResultadoCorreo(ok=True, message_id="<r>")

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return self._r


def _registro():
    reg = Registro(":memory:")
    # family email <f>: two COOSALUD patients of different life courses
    reg.registrar(1, "primera_infancia", "COOSALUD", A_LAS_9, True, "<f>", None, paso=1)
    reg.registrar(8, "adultez", "COOSALUD", A_LAS_9, True, "<f>", None, paso=1)
    reg.registrar(2, "adultez", "COOSALUD", A_LAS_9, True, "<a>", None, paso=2)
    reg.registrar(7, "juventud", "FOMAG", A_LAS_9, True, "<b>", None, paso=1)
    reg.registrar(3, "vejez", "FOMAG", A_LAS_9, False, None, "invalid_parameter", paso=1)
    reg.registrar(4, "vejez", "FOMAG", datetime(2026, 12, 2, 14, tzinfo=UTC), True, "<c>", None)
    return reg


def _est():
    reg = _registro()
    inicio = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    return calcular(reg.detalle_entre(inicio, inicio.replace(day=4)), DIA)


def test_counts_by_life_course_and_insurer():
    est = _est()
    assert est.pacientes[("adultez", "COOSALUD")] == 2
    assert est.pacientes[("primera_infancia", "COOSALUD")] == 1
    assert est.pacientes[("juventud", "FOMAG")] == 1
    assert est.pacientes[("vejez", "FOMAG")] == 0  # failed send is not counted
    assert est.correos == 3 and est.correos_eps == {"COOSALUD": 2, "FOMAG": 1}
    assert est.fallidos == 1
    assert est.columnas == ["COOSALUD", "FOMAG"]


def test_email_has_a_row_per_life_course_and_a_column_per_insurer():
    c = construir(_est())
    assert c.asunto == (
        "Demanda inducida Valoración Integral – correos enviados – "
        "jueves 3 de diciembre de 2026 – 3"
    )
    for texto in (
        "Primera infancia (0 a 5 años)",
        "Infancia (6 a 11 años)",
        "Adolescencia (12 a 17 años)",
        "Juventud (18 a 28 años)",
        "Adultez (29 a 59 años)",
        "Vejez (60 años y más)",
        "COOSALUD",
        "FOMAG",
        "Total",
        "Correos que fallaron: <b>1</b>",
    ):
        assert texto in c.html, texto
    assert c.html.count("<tr>") == 2 + 6 + 2  # 2 header rows + life courses + patients + emails
    # COOSALUD correo/SMS, FOMAG correo/SMS, Total correo/SMS
    assert _celdas(c.html, ">Adultez (29 a 59 años)<") == ["2", "0", "0", "0", "2", "0"]
    assert "Adultez (29 a 59 años): COOSALUD correo 2 / SMS 0, FOMAG correo 0 / SMS 0" in c.texto
    for quitado in ("Invitaciones", "Recordatorios", "Últimos avisos"):
        assert quitado not in c.html and quitado not in c.texto


def _celdas(html: str, desde: str) -> list[str]:
    fila = html[html.index(desde) :].split("</tr>")[0]
    return [t.split("<")[0] for t in fila.split(">") if t.split("<")[0].strip().isdigit()]


def test_each_insurer_is_split_into_emails_and_sms():
    reg = _registro()
    inicio = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    sms = [("vejez", "FOMAG"), ("vejez", "FOMAG"), ("adultez", "COOSALUD")]
    est = calcular(reg.detalle_entre(inicio, inicio.replace(day=4)), DIA, sms)
    assert (est.total_sms(), est.total_sms("COOSALUD"), est.total_sms("FOMAG")) == (3, 1, 2)
    c = construir(est)
    assert "<b>SMS enviados: 3</b>" in c.html and "FOMAG: <b>2</b>" in c.html
    assert c.html.count(">Correo</th>") == c.html.count(">SMS</th>") == 3
    assert _celdas(c.html, ">Adultez (29 a 59 años)<") == ["2", "1", "0", "0", "2", "1"]
    assert _celdas(c.html, ">Vejez (60 años y más)<") == ["0", "0", "0", "2", "0", "2"]
    assert _celdas(c.html, ">Pacientes invitados<") == ["3", "1", "1", "2", "4", "3"]
    assert _celdas(c.html, ">Mensajes enviados<") == ["2", "1", "1", "2", "3", "3"]
    assert "SMS enviados: 3\n  COOSALUD: 1\n  FOMAG: 2" in c.texto


def test_email_has_no_patient_data():
    c = construir(_est())
    assert "<f>" not in c.html and "@" not in c.html


def _settings(tmp_path, contenido="a@sism.com.co\nb@sism.com.co\n", **kw):
    ruta = tmp_path / "destinatarios.txt"
    if contenido is not None:
        ruta.write_text(contenido, encoding="utf-8")
    data = dict(
        dry_run=False,
        brevo_email_api_key="k",
        email_remitente="pym@sism.com.co",
        reporte_destinatarios_archivo=str(ruta),
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


def test_daily_statistics_are_sent_once(tmp_path):
    reg, cliente = _registro(), FakeCliente()
    s = _settings(tmp_path)
    assert enviar_estadistica_del_dia(s, reg, cliente, A_LAS_9) == "sent"
    ((destinos, c),) = cliente.enviados
    assert destinos == ["a@sism.com.co", "b@sism.com.co"] and c.asunto.endswith("– 3")
    assert enviar_estadistica_del_dia(s, reg, cliente, A_LAS_9) == "skipped"
    assert len(cliente.enviados) == 1


def test_failed_statistics_are_retried(tmp_path):
    reg = _registro()
    s = _settings(tmp_path)
    fallo = FakeCliente(ResultadoCorreo(ok=False, error="x"))
    assert enviar_estadistica_del_dia(s, reg, fallo, A_LAS_9) == "failed"
    assert enviar_estadistica_del_dia(s, reg, FakeCliente(), A_LAS_9) == "sent"


def test_missing_recipients_fail_with_alert(tmp_path, caplog):
    with caplog.at_level(logging.ERROR):
        estado = enviar_estadistica_del_dia(
            _settings(tmp_path, contenido=None), _registro(), FakeCliente(), A_LAS_9
        )
    assert estado == "failed" and "ALERT" in caplog.text


def test_dry_run_sends_and_marks_nothing(tmp_path):
    from app.brevo import ClienteBrevo

    reg = _registro()
    s = _settings(tmp_path, dry_run=True)
    assert enviar_estadistica_del_dia(s, reg, ClienteBrevo(s), A_LAS_9) == "dry_run"
    assert not reg.estadistica_enviada(DIA)


# ---- Excel with patient data -----------------------------------------------------------------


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
                "(1,'RC','1100000001','ANA',NULL,'PEREZ',NULL,'2023-03-01','F','','3001112233',"
                "'Fam@Gmail.com',NULL),"
                "(8,'CC','1000000008','LUIS','  MARIO','PEREZ','DIAZ','1980-05-05','M',"
                "'3004445566',NULL,'fam@gmail.com',NULL),"
                "(2,'CC','1000000002','=CMD()',NULL,'GOMEZ',NULL,'1990-01-15','M','3007778899',"
                "NULL,'malo','luis@gmail.com'),"
                "(3,'CC','1000000003','EVA',NULL,'DIAZ',NULL,'1950-03-03','F','3001234567',"
                "NULL,'eva@gmail.com',NULL)"
            )
        )
    return eng


def _excel(correo):
    ((nombre, contenido),) = correo.adjuntos
    return nombre, list(load_workbook(BytesIO(contenido)).active.iter_rows(values_only=True))


def test_statistics_attach_an_excel_with_one_row_per_patient(tmp_path):
    cliente = FakeCliente()
    estado = enviar_estadistica_del_dia(
        _settings(tmp_path), _registro(), cliente, A_LAS_9, engine=_engine()
    )
    assert estado == "sent"
    nombre, filas = _excel(cliente.enviados[0][1])
    assert nombre == "demanda_inducida_2026-12-03.xlsx"
    assert (
        filas[0]
        == COLUMNAS_EXCEL
        == (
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
    )
    por_doc = {f[1]: f for f in filas[1:]}
    assert len(filas) == 6  # header + 5 attempts of Dec 3 (Dec 2 excluded)
    ana = por_doc["1100000001"]
    assert ana[2] == "ANA PEREZ" and ana[3] == datetime(2023, 3, 1)
    assert ana[5] == "Primera infancia (0 a 5 años)" and ana[6] == "COOSALUD"
    assert ana[7] == "3001112233" and ana[8] == "fam@gmail.com"  # Teléfono empty -> Celular
    assert ana[9] == "Enviado (correo familiar, 2 pacientes)"
    assert por_doc["1000000008"][2] == "LUIS MARIO PEREZ DIAZ"
    assert (
        por_doc["1000000002"][2] == "=CMD() GOMEZ" and por_doc["1000000002"][8] == "luis@gmail.com"
    )
    assert por_doc["1000000002"][9] == "Enviado"
    assert por_doc["1000000003"][9] == "No enviado (invalid_parameter)"
    cuerpo = cliente.enviados[0][1].html
    assert "1100000001" not in cuerpo and "ANA" not in cuerpo  # body: counts only


def test_statistics_without_attempts_have_no_excel(tmp_path):
    cliente = FakeCliente()
    enviar_estadistica_del_dia(
        _settings(tmp_path), Registro(":memory:"), cliente, A_LAS_9, engine=_engine()
    )
    assert cliente.enviados[0][1].adjuntos == ()


def test_database_error_sends_statistics_without_excel(tmp_path, caplog):
    cliente = FakeCliente()
    estado = enviar_estadistica_del_dia(
        _settings(tmp_path), _registro(), cliente, A_LAS_9, engine=create_engine("sqlite://")
    )
    assert estado == "sent" and cliente.enviados[0][1].adjuntos == ()
    assert "ALERT" in caplog.text


@respx.mock
def test_brevo_payload_carries_the_attachment():
    import base64
    import json

    from app.brevo import BREVO_EMAIL_URL, ClienteBrevo
    from app.mensajes import Correo

    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    s = Settings(_env_file=None, dry_run=False, brevo_email_api_key="k", email_remitente="p@s.co")
    ClienteBrevo(s).enviar(["a@s.co"], Correo("A", "<p>h</p>", "t", adjuntos=(("r.xlsx", b"PK"),)))
    cuerpo = json.loads(ruta.calls[0].request.content)
    assert cuerpo["attachment"] == [{"name": "r.xlsx", "content": base64.b64encode(b"PK").decode()}]
    ClienteBrevo(s).enviar("a@s.co", Correo("A", "<p>h</p>", "t"))
    assert "attachment" not in json.loads(ruta.calls[1].request.content)


def test_statistics_show_sms_in_body_and_excel(tmp_path):
    reg = _registro()
    reg.registrar_sms(3, "vejez", "FOMAG", "sin_correo", A_LAS_9, True, "<s>", None)
    reg.registrar_sms(1, "primera_infancia", "COOSALUD", "rebote", A_LAS_9, False, None, "x")
    cliente = FakeCliente()
    enviar_estadistica_del_dia(_settings(tmp_path), reg, cliente, A_LAS_9, engine=_engine())
    correo = cliente.enviados[0][1]
    assert "<b>SMS enviados: 1</b>" in correo.html  # the failed SMS is not counted
    assert _celdas(correo.html, ">Vejez (60 años y más)<") == ["0", "0", "0", "1", "0", "1"]
    _, filas = _excel(correo)
    estados = [f[9] for f in filas[1:]]
    assert "SMS enviado (sin correo)" in estados
    assert "SMS no enviado (x)" in estados
    assert len(filas) == 1 + 5 + 2
