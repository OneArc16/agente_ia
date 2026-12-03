"""Weekly results email of the induced-demand campaign (S8)."""

from datetime import UTC, date, datetime

import httpx
import respx
from notificaciones.almacen import Almacen
from notificaciones.cliente import Notificaciones
from notificaciones.tokens import hash_email
from sqlalchemy import text

from app.brevo import BREVO_AGGREGATED_URL, ClienteBrevo, ResultadoCorreo
from app.config import Settings
from app.registro import Registro
from app.reporte import construir_reporte, enviar_reporte, metricas, semana_anterior

LUNES = date(2026, 11, 30)
AHORA = datetime(2026, 11, 30, 13, 0, tzinfo=UTC)  # Monday 08:00 Bogota
BREVO = {
    "requests": 2,
    "delivered": 2,
    "uniqueOpens": 1,
    "uniqueClicks": 1,
    "hardBounces": 0,
    "softBounces": 1,
    "blocked": 0,
}


class FakeCliente:
    def __init__(self, stats=BREVO):
        self.enviados = []
        self._stats = stats

    def estadisticas(self, desde, hasta):
        return self._stats

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return ResultadoCorreo(ok=True, message_id="<r>")


def _registro():
    reg = Registro(":memory:")
    familia = datetime(2026, 11, 25, 14, 0, tzinfo=UTC)
    for id_usuario in (1, 8):  # one family email, two patients
        reg.registrar(id_usuario, "infancia", "COOSALUD", familia, True, "<a>", None, paso=1)
    reg.registrar(
        2, "adultez", "COOSALUD", datetime(2026, 11, 26, 14, tzinfo=UTC), True, "<b>", None, 2
    )
    reg.registrar(
        7, "juventud", "FOMAG", datetime(2026, 10, 1, 14, tzinfo=UTC), True, "<c>", None, 1
    )
    reg.registrar(3, "vejez", "COOSALUD", familia, False, None, "invalid_parameter", 1)
    return reg


def _notif(tmp_path):
    db = str(tmp_path / "n.sqlite3")
    a = Almacen(db)
    a.registrar_baja(hash_email("x@y.co"), "di", datetime(2026, 11, 27, tzinfo=UTC))
    a.registrar(9, "di", hash_email("z@y.co"), datetime(2026, 11, 28, tzinfo=UTC))
    a.registrar(9, "vac", hash_email("w@y.co"), datetime(2026, 11, 28, tzinfo=UTC))
    return Notificaciones(None, None, db)


def _vi(engine, no_interno, id_usuario, fecha):
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO consultas VALUES ({no_interno},'890201','11','{fecha}')"))
        c.execute(text(f"INSERT INTO factura VALUES ({no_interno},{id_usuario})"))


def test_report_week_is_the_seven_days_before_today():
    assert semana_anterior(LUNES) == (date(2026, 11, 23), date(2026, 11, 29))
    assert semana_anterior(date(2026, 12, 2)) == (date(2026, 11, 25), date(2026, 12, 1))


def test_weekly_metrics(engine, tmp_path):
    _vi(engine, 200, 2, "2026-11-28")  # valoración 2 days after the reminder
    _vi(engine, 201, 7, "2026-11-24")  # 54 days after its email: not attributed
    m = metricas(_registro(), engine, _notif(tmp_path), FakeCliente(), LUNES)
    assert (m.desde, m.hasta) == (date(2026, 11, 23), date(2026, 11, 29))
    assert (m.correos, m.pacientes, m.fallidos) == (2, 3, 1)
    assert dict(m.por_paso) == {1: 1, 2: 1}
    assert (m.abiertos, m.clics, m.rebotes) == (1, 1, 1)
    assert (m.valoraciones_semana, m.valoraciones_anio) == (1, 1)
    assert (m.bajas, m.avisos) == (1, 1)  # vaccination reports are not counted


def test_metrics_without_brevo_stats_show_unknown(engine, tmp_path):
    m = metricas(_registro(), engine, _notif(tmp_path), FakeCliente(stats=None), LUNES)
    assert m.abiertos is None
    assert "sin dato" in construir_reporte(m).texto


def test_report_email_has_figures_and_no_patient_data(engine, tmp_path):
    m = metricas(_registro(), engine, _notif(tmp_path), FakeCliente(), LUNES)
    c = construir_reporte(m)
    assert c.asunto == "Demanda inducida – resultados del 23/11 al 29/11/2026"
    for texto in ("Correos enviados", "Pacientes incluidos", "Abiertos", "Clics", "Valoraciones"):
        assert texto in c.html and texto in c.texto
    assert "@" not in c.html.replace("sism.com.co", "")


def _settings(tmp_path, destinatarios="a@sism.com.co\n# comment\nb@sism.com.co\n", **kw):
    archivo = tmp_path / "destinatarios.txt"
    if destinatarios is not None:
        archivo.write_text(destinatarios)
    data = dict(
        dry_run=False,
        brevo_email_api_key="k",
        email_remitente="pym@sism.com.co",
        reporte_destinatarios_archivo=str(archivo),
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


def test_report_is_sent_to_the_recipients_file(engine, tmp_path):
    cliente = FakeCliente()
    estado = enviar_reporte(
        _settings(tmp_path), engine, _registro(), _notif(tmp_path), cliente, AHORA
    )
    assert estado == "sent"
    ((destino, _),) = cliente.enviados
    assert destino == ["a@sism.com.co", "b@sism.com.co"]


def test_report_without_recipients_fails_without_sending(engine, tmp_path):
    cliente = FakeCliente()
    s = _settings(tmp_path, destinatarios=None)
    assert enviar_reporte(s, engine, _registro(), _notif(tmp_path), cliente, AHORA) == "failed"
    assert cliente.enviados == []


@respx.mock
def test_brevo_aggregated_report_by_tag():
    ruta = respx.get(BREVO_AGGREGATED_URL).mock(
        return_value=httpx.Response(200, json={"uniqueOpens": 4})
    )
    s = Settings(_env_file=None, dry_run=False, brevo_email_api_key="k", email_remitente="p@s.co")
    assert ClienteBrevo(s).estadisticas(date(2026, 11, 23), date(2026, 11, 29)) == {
        "uniqueOpens": 4
    }
    q = ruta.calls[0].request.url.params
    assert (q["tag"], q["startDate"], q["endDate"]) == (
        "demanda-inducida",
        "2026-11-23",
        "2026-11-29",
    )


@respx.mock
def test_brevo_send_accepts_a_list_of_recipients():
    from app.brevo import BREVO_EMAIL_URL
    from app.mensajes import Correo

    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    s = Settings(_env_file=None, dry_run=False, brevo_email_api_key="k", email_remitente="p@s.co")
    ClienteBrevo(s).enviar(["a@s.co", "b@s.co"], Correo("A", "<p>h</p>", "t"))
    import json

    assert json.loads(ruta.calls[0].request.content)["to"] == [
        {"email": "a@s.co"},
        {"email": "b@s.co"},
    ]
