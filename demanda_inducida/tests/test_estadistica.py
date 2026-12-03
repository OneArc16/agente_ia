"""Daily statistics email: induced-demand emails by life course (rows) and insurer (columns)."""

import logging
from datetime import UTC, date, datetime

from app.brevo import ResultadoCorreo
from app.config import Settings
from app.estadistica import calcular, construir, enviar_estadistica_del_dia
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
    assert est.fallidos == 1 and dict(est.por_paso) == {1: 2, 2: 1}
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
    assert c.html.count("<tr>") == 1 + 6 + 2  # header + life courses + patients + emails
    fila = c.html[c.html.index(">Adultez (29 a 59 años)<") :]
    assert [fila.split(">")[i].split("<")[0] for i in (3, 5, 8)] == ["2", "0", "2"]
    assert "Adultez (29 a 59 años): COOSALUD 2, FOMAG 0" in c.texto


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
