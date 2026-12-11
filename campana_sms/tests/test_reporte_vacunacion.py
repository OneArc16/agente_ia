import logging
import sqlite3
from datetime import UTC, date, datetime

import pytest

from app.config import DestinatariosError, Settings, leer_destinatarios
from app.vacunacion.correo import ResultadoCorreo
from app.vacunacion.esquema import ESQUEMA
from app.vacunacion.job import RegistroVacunacion
from app.vacunacion.reporte import calcular, construir, enviar_reporte_del_dia

DIA = date(2026, 12, 2)
A_LAS_7 = datetime(2026, 12, 2, 12, 5, tzinfo=UTC)  # 07:05 Bogota
ENVIOS = [
    ("2m", "COOSALUD", True),
    ("2m", "COOSALUD", True),
    ("2m", "FOMAG", True),
    ("12m", "FOMAG", True),
    ("5a", "COOSALUD", False),
]


class FakeCorreo:
    def __init__(self, resultado=None):
        self.enviados = []
        self._r = resultado or ResultadoCorreo(ok=True, message_id="<m>")

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return self._r


def _settings(tmp_path, contenido="a@sism.com.co\nb@sism.com.co\n", **kw):
    ruta = tmp_path / "destinatarios.txt"
    if contenido is not None:
        ruta.write_text(contenido, encoding="utf-8")
    data = dict(
        dry_run=False,
        brevo_email_api_key="k",
        email_remitente="v@sism.com.co",
        reporte_destinatarios_archivo=str(ruta),
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


def _registro_con_envios() -> RegistroVacunacion:
    reg = RegistroVacunacion(":memory:")
    for i, (hito, eps, ok) in enumerate(ENVIOS):
        reg.registrar(i, hito, A_LAS_7, ok, None, None, eps)
    reg.registrar(
        99, "4m", datetime(2026, 12, 1, 23, 0, tzinfo=UTC), True, None, None, "FOMAG"
    )  # 18:00 Dec 1
    return reg


# ---- statistics --------------------------------------------------------------------


def test_pivot_counts_successful_emails_by_milestone_and_eps():
    est = calcular(ENVIOS, DIA)
    assert est.columnas == ["COOSALUD", "FOMAG"]
    assert est.correos[("2m", "COOSALUD")] == 2 and est.correos[("2m", "FOMAG")] == 1
    assert (est.total(), est.total("COOSALUD"), est.total("FOMAG"), est.fallidos) == (4, 2, 2, 1)


def test_report_email_has_every_vaccine_row_and_eps_columns():
    c = construir(calcular(ENVIOS, DIA))
    assert c.asunto == "Vacunación PAI – correos enviados – miércoles 2 de diciembre de 2026 – 4"
    for texto in (
        "COOSALUD",
        "FOMAG",
        "Total",
        "Pentavalente",
        "Rotavirus",
        "Fiebre amarilla",
        "Hepatitis A",
        "DPT",
        "Dengue (tetravalente)",
        "Correos que fallaron: <b>1</b>",
    ):
        assert texto in c.html, texto
    filas_vacuna = sum(len(h.vacunas) for h in ESQUEMA)
    assert filas_vacuna == 29  # 26 under-5 doses + 3 dengue milestones
    assert c.html.count("<tr>") == 2 + filas_vacuna + 1  # 2 header rows + vaccine rows + totals
    # COOSALUD correo/SMS, FOMAG correo/SMS, Total correo/SMS
    assert _celdas(c.html, ">Rotavirus<") == ["2", "0", "1", "0", "3", "0"]


def _celdas(html: str, desde: str) -> list[str]:
    fila = html[html.index(desde) :].split("</tr>")[0]
    return [t.split("<")[0] for t in fila.split(">") if t.split("<")[0].strip().isdigit()]


def test_report_splits_each_eps_into_emails_and_sms():
    sms = [("2m", "COOSALUD"), ("2m", "FOMAG"), ("2m", "FOMAG"), ("4m", "FOMAG")]
    est = calcular(ENVIOS, DIA, sms)
    assert (est.total_sms(), est.total_sms("COOSALUD"), est.total_sms("FOMAG")) == (4, 1, 3)
    c = construir(est)
    assert "<b>SMS enviados: 4</b>" in c.html and "FOMAG: <b>3</b>" in c.html
    assert c.html.count(">Correo</th>") == c.html.count(">SMS</th>") == 3
    assert _celdas(c.html, ">Rotavirus<") == ["2", "1", "1", "2", "3", "3"]
    assert _celdas(c.html, ">Mensajes enviados<") == ["2", "1", "2", "3", "4", "4"]
    assert "- 2 meses: COOSALUD correo 2 / SMS 1, FOMAG correo 1 / SMS 2" in c.texto
    assert "SMS enviados: 4\n  COOSALUD: 1\n  FOMAG: 3" in c.texto


def test_sms_log_returns_milestone_and_eps():
    reg = RegistroVacunacion(":memory:")
    reg.registrar_sms(1, "2m", "sin_correo", A_LAS_7, True, "<s>", None, "FOMAG")
    reg.registrar_sms(2, "2m", "rebote", A_LAS_7, True, "<s>", None)  # old row: no eps
    reg.registrar(2, "2m", A_LAS_7, True, "<m>", None, "COOSALUD")
    reg.registrar_sms(3, "2m", "sin_correo", A_LAS_7, False, None, "x", "FOMAG")  # failed
    reg.registrar_sms(4, "4m", "sin_correo", A_LAS_7, True, "<s>", None)  # no eps anywhere
    inicio = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    assert sorted(reg.sms_entre(inicio, inicio.replace(day=3))) == [
        ("2m", "COOSALUD"),
        ("2m", "FOMAG"),
        ("4m", "SIN EPS"),
    ]


def test_old_sms_log_without_eps_is_migrated(tmp_path):
    ruta = tmp_path / "viejo.sqlite3"
    con = sqlite3.connect(ruta)
    con.execute(
        "CREATE TABLE sms_vacuna (id_usuario INTEGER NOT NULL, hito TEXT NOT NULL, "
        "motivo TEXT NOT NULL, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL, message_id TEXT, "
        "error TEXT, PRIMARY KEY (id_usuario, hito))"
    )
    con.commit()
    con.close()
    reg = RegistroVacunacion(str(ruta))
    reg.registrar_sms(1, "2m", "sin_correo", A_LAS_7, True, "<s>", None, "FOMAG")
    inicio = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    assert reg.sms_entre(inicio, inicio.replace(day=3)) == [("2m", "FOMAG")]


def test_unknown_eps_gets_its_own_column():
    assert calcular([("2m", "OTRA", True)], DIA).columnas == ["COOSALUD", "FOMAG", "OTRA"]


def test_empty_day_report_shows_zeros():
    c = construir(calcular([], DIA))
    assert c.asunto.endswith("– 0") and "Correos enviados: 0" in c.html


# ---- send log ----------------------------------------------------------------------


def test_send_log_filters_by_bogota_day():
    reg = _registro_con_envios()
    inicio = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)  # 00:00 Bogota
    assert sorted(reg.envios_entre(inicio, inicio.replace(day=3))) == sorted(ENVIOS)


def test_old_send_log_without_eps_is_migrated(tmp_path):
    ruta = tmp_path / "viejo.sqlite3"
    con = sqlite3.connect(ruta)
    con.execute(
        "CREATE TABLE recordatorios_vacuna (id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, "
        "hito TEXT NOT NULL, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL, message_id TEXT, error TEXT)"
    )
    con.execute(
        "INSERT INTO recordatorios_vacuna (id_usuario, hito, enviado_en, ok) VALUES (1,'2m','2026-12-02T12:00:00+00:00',1)"
    )
    con.commit()
    con.close()
    reg = RegistroVacunacion(str(ruta))
    assert reg.enviado(1, "2m")
    inicio = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    assert reg.envios_entre(inicio, inicio.replace(day=3)) == [("2m", "SIN EPS", True)]


# ---- daily send --------------------------------------------------------------------


def test_daily_report_is_sent_once_to_recipients_file(tmp_path):
    reg, correo = _registro_con_envios(), FakeCorreo()
    s = _settings(tmp_path)
    assert enviar_reporte_del_dia(s, reg, correo, A_LAS_7) == "sent"
    ((destinos, c),) = correo.enviados
    assert destinos == ["a@sism.com.co", "b@sism.com.co"] and c.asunto.endswith("– 4")
    assert enviar_reporte_del_dia(s, reg, correo, A_LAS_7) == "skipped"
    assert len(correo.enviados) == 1


def test_missing_recipients_file_fails_with_alert(tmp_path, caplog):
    with caplog.at_level(logging.ERROR):
        r = enviar_reporte_del_dia(
            _settings(tmp_path, contenido=None), _registro_con_envios(), FakeCorreo(), A_LAS_7
        )
    assert r == "failed" and "ALERT" in caplog.text


def test_invalid_recipients_file_sends_nothing(tmp_path):
    correo = FakeCorreo()
    s = _settings(tmp_path, contenido="a@sism.com.co\nmal\n")
    assert enviar_reporte_del_dia(s, _registro_con_envios(), correo, A_LAS_7) == "failed"
    assert correo.enviados == []


def test_failed_send_is_retried_next_run(tmp_path):
    reg = _registro_con_envios()
    s = _settings(tmp_path)
    fallo = FakeCorreo(ResultadoCorreo(ok=False, error="invalid_parameter"))
    assert enviar_reporte_del_dia(s, reg, fallo, A_LAS_7) == "failed"
    assert enviar_reporte_del_dia(s, reg, FakeCorreo(), A_LAS_7) == "sent"


def test_optional_skip_keeps_a_day_with_only_sms(tmp_path):
    reg = RegistroVacunacion(":memory:")
    reg.registrar_sms(1, "2m", "sin_correo", A_LAS_7, True, "<s>", None, "FOMAG")
    s = _settings(tmp_path, reporte_solo_con_envios=True)
    assert enviar_reporte_del_dia(s, reg, FakeCorreo(), A_LAS_7) == "sent"


def test_optional_skip_when_no_emails(tmp_path):
    s = _settings(tmp_path, reporte_solo_con_envios=True)
    assert (
        enviar_reporte_del_dia(s, RegistroVacunacion(":memory:"), FakeCorreo(), A_LAS_7)
        == "skipped"
    )


def test_report_has_no_patient_data(tmp_path):
    reg, correo = _registro_con_envios(), FakeCorreo()
    enviar_reporte_del_dia(_settings(tmp_path), reg, correo, A_LAS_7)
    html = correo.enviados[0][1].html
    assert "@gmail" not in html and "Tomas" not in html


def test_recipients_reader_ignores_comments_and_duplicates(tmp_path):
    ruta = tmp_path / "d.txt"
    ruta.write_text(
        "# Gerencia\nA@SISM.com.co\n\na@sism.com.co  # dup\nb@sism.com.co\n", encoding="utf-8"
    )
    assert leer_destinatarios(ruta) == ["a@sism.com.co", "b@sism.com.co"]
    ruta.write_text("a@sism.com.co\nmal\n", encoding="utf-8")
    with pytest.raises(DestinatariosError, match="line 2"):
        leer_destinatarios(ruta)
