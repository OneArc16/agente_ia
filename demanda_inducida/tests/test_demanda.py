import json
import logging
from datetime import UTC, date, datetime
from urllib.parse import unquote

import httpx
import pytest
import respx
from tenacity import wait_none

from app.brevo import BREVO_EMAIL_URL, ClienteBrevo, CorreoConfigError, ResultadoCorreo
from app.config import Settings
from app.job import ejecutar, es_habil
from app.mensajes import ASUNTO_SIN_NOMBRE, PLANTILLAS, construir_correo, enlace_whatsapp
from app.pacientes import curso_de_vida, seleccionar
from app.registro import Registro
from tests.conftest import HOY

NUM = "573112720245"
TXT = "Hola, quiero agendar mi Valoración Integral de Salud"
A_LAS_9 = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)


class FakeCliente:
    def __init__(self, resultados=None):
        self.enviados = []
        self._r = list(resultados or [])

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return self._r.pop(0) if self._r else ResultadoCorreo(ok=True, message_id="<m>")


def _settings(**kw) -> Settings:
    data = dict(dry_run=False, brevo_email_api_key="k", email_remitente="pym@sism.com.co")
    data.update(kw)
    return Settings(_env_file=None, **data)


def _correr(engine, cliente=None, registro=None, limite=100, **kw):
    return ejecutar(
        _settings(**kw),
        engine,
        cliente or FakeCliente(),
        registro or Registro(":memory:"),
        limite,
        reloj=lambda: A_LAS_9,
        pausa=0,
    )


# ---- selection ---------------------------------------------------------------------


def test_selects_pym_active_with_email_and_without_vi_this_year(engine):
    sel = seleccionar(engine, [1125, 1124, 1118], HOY)
    por_id = {p.id_usuario: p for p in sel.pacientes}
    assert set(por_id) == {1, 2, 7}  # 2: purpose 44 does not count; 7: VI was last year
    assert (por_id[1].curso, por_id[1].correo, por_id[1].eps) == (
        "primera_infancia",
        "fam@gmail.com",
        "COOSALUD",
    )
    assert (por_id[7].correo, por_id[7].eps, por_id[7].nombre) == (
        "juan@hotmail.com",
        "FOMAG",
        "Juan De La Hoz",
    )
    assert (sel.capitados, sel.con_valoracion, sel.sin_correo) == (5, 1, 1)


@pytest.mark.parametrize(
    ("nacimiento", "curso"),
    [
        (date(2021, 12, 4), "primera_infancia"),
        (date(2015, 1, 1), "infancia"),
        (date(2009, 1, 1), "adolescencia"),
        (date(2000, 1, 1), "juventud"),
        (date(1980, 1, 1), "adultez"),
        (date(1966, 12, 3), "vejez"),
    ],
)
def test_life_course(nacimiento, curso):
    assert curso_de_vida(nacimiento, HOY) == curso


# ---- email -------------------------------------------------------------------------


def test_whatsapp_link_has_number_and_prefilled_text():
    enlace = enlace_whatsapp(NUM, TXT)
    assert enlace.startswith("https://wa.me/573112720245?text=")
    assert unquote(enlace.split("text=")[1]) == TXT


@pytest.mark.parametrize("curso", list(PLANTILLAS))
def test_every_life_course_email_has_button_link_and_address(curso):
    c = construir_correo(curso, "Ana", NUM, TXT)
    assert "Dar click aquí" in c.html and 'href="https://wa.me/573112720245?text=' in c.html
    assert "+57 311 272 0245" in c.html and "Cra 19 #26B-53" in c.html
    assert "Ana" in c.asunto and "wa.me/573112720245" in c.texto
    assert "gratis" not in c.html.lower()


def test_tone_by_life_course():
    assert (
        construir_correo("primera_infancia", "Ana", NUM, TXT).asunto
        == "Ana merece crecer sano: agenda su Valoración Integral"
    )
    assert "Hola, familia de Ana:" in construir_correo("infancia", "Ana", NUM, TXT).html
    assert "Hola, Ana y familia:" in construir_correo("adolescencia", "Ana", NUM, TXT).html
    assert "regálate" in construir_correo("juventud", "Ana", NUM, TXT).asunto
    assert "Agende su cita" in construir_correo("adultez", "Ana", NUM, TXT).html
    assert "pídale ayuda a un familiar" in construir_correo("vejez", "Ana", NUM, TXT).html


def test_missing_name_uses_neutral_subject_and_greeting():
    c = construir_correo("infancia", "", NUM, TXT)
    assert c.asunto == ASUNTO_SIN_NOMBRE and "Hola, familia:" in c.html
    assert "Hola:" in construir_correo("adultez", "", NUM, TXT).html


def test_banners_and_escaping():
    c = construir_correo(
        "adultez", "<b>", NUM, TXT, "https://i.example/c.png", "https://i.example/p.png"
    )
    assert (
        c.html.index("https://i.example/c.png")
        < c.html.index("Hola")
        < c.html.index("https://i.example/p.png")
    )
    assert "<b>," not in c.html and "&lt;b&gt;" in c.html


# ---- runs --------------------------------------------------------------------------


def test_run_sends_personalized_emails_and_records_them(engine):
    cliente, reg = FakeCliente(), Registro(":memory:")
    r = _correr(engine, cliente, reg)
    assert (r.pendientes, r.enviados, r.fallidos) == (3, 3, 0)
    asuntos = {d: c.asunto for d, c in cliente.enviados}
    assert asuntos["fam@gmail.com"] == "Ana Perez merece crecer sano: agenda su Valoración Integral"
    assert asuntos["luis@gmail.com"] == "Luis Gomez, prevenir es la mejor forma de cuidarse"
    assert dict(r.por_eps) == {"COOSALUD": 2, "FOMAG": 1}
    assert reg.bloqueados(A_LAS_9, 90) == {1, 2, 7}


def test_no_resend_within_90_days(engine):
    cliente, reg = FakeCliente(), Registro(":memory:")
    _correr(engine, cliente, reg)
    r = _correr(engine, cliente, reg)
    assert (r.ya_contactados, r.enviados, len(cliente.enviados)) == (3, 0, 3)


def test_limit_per_run_and_next_run_continues(engine):
    reg = Registro(":memory:")
    assert _correr(engine, FakeCliente(), reg, limite=2).enviados == 2
    assert _correr(engine, FakeCliente(), reg, limite=2).enviados == 1


def test_failed_email_is_retried_next_run(engine):
    reg = Registro(":memory:")
    fallo = ResultadoCorreo(ok=False, error="invalid_parameter")
    _correr(engine, FakeCliente([fallo, fallo, fallo]), reg)
    assert _correr(engine, FakeCliente(), reg).enviados == 3


def test_stops_on_account_errors(engine, caplog):
    cliente = FakeCliente([ResultadoCorreo(ok=False, error="unauthorized")])
    with caplog.at_level(logging.ERROR):
        r = _correr(engine, cliente)
    assert len(cliente.enviados) == 1 and r.fallidos == 1 and "ALERT" in caplog.text


def test_dry_run_records_nothing(engine):
    reg = Registro(":memory:")
    cliente = ClienteBrevo(_settings(dry_run=True, brevo_email_api_key=None))
    r = _correr(engine, cliente, reg, dry_run=True)
    assert (
        r.enviados == 0 and sum(r.por_curso.values()) == 3 and reg.bloqueados(A_LAS_9, 90) == set()
    )


def test_logs_have_no_emails_or_names(engine, caplog):
    with caplog.at_level(logging.DEBUG):
        _correr(engine)
    assert "gmail" not in caplog.text and "Luis" not in caplog.text


def test_business_days_skip_colombian_holidays():
    assert (
        es_habil(date(2026, 12, 3))
        and not es_habil(date(2026, 12, 8))
        and not es_habil(date(2026, 12, 5))
    )


# ---- Brevo client --------------------------------------------------------------------


@respx.mock
def test_brevo_payload_has_tag_and_both_bodies():
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    cliente = ClienteBrevo(_settings(), http_client=httpx.Client(), espera=wait_none())
    r = cliente.enviar("a@b.co", construir_correo("adultez", "Ana", NUM, TXT))
    body = json.loads(ruta.calls.last.request.content)
    assert r.ok and body["tags"] == ["demanda-inducida"] and body["to"] == [{"email": "a@b.co"}]
    assert body["htmlContent"] and body["textContent"]


def test_missing_settings_fail_outside_dry_run():
    with pytest.raises(CorreoConfigError):
        ClienteBrevo(_settings(email_remitente=None))


# ---- AdrianaBOT, opening hours and insurer (L4) --------------------------------------

HORARIO = (
    "lunes a jueves de 7:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:30 p. m.; "
    "viernes de 7:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:00 p. m."
)


@pytest.mark.parametrize("curso", list(PLANTILLAS))
def test_cta_mentions_adrianabot_24_7_and_hours(curso):
    c = construir_correo(curso, "Ana", NUM, TXT, eps="COOSALUD")
    assert "AdrianaBOT, nuestro asistente virtual disponible 24/7" in c.html
    assert f"Horario de atención en nuestra sede:</b> {HORARIO}" in c.html
    assert "AdrianaBOT, 24/7" in c.texto and HORARIO in c.texto


@pytest.mark.parametrize(
    ("curso", "esperado"),
    [
        (
            "infancia",
            "Les escribimos porque IPS SISM es la IPS de atención primaria en salud de Ana, asignada por su asegurador, Coosalud EPS.",
        ),
        (
            "juventud",
            "Te escribimos porque IPS SISM es tu IPS de atención primaria en salud, asignada por tu asegurador, Coosalud EPS.",
        ),
        (
            "vejez",
            "Le escribimos porque IPS SISM es su IPS de atención primaria en salud, asignada por su asegurador, Coosalud EPS.",
        ),
    ],
)
def test_trust_line_names_insurer_and_primary_care_ips(curso, esperado):
    c = construir_correo(curso, "Ana", NUM, TXT, eps="COOSALUD")
    assert esperado in c.html and esperado in c.texto
    assert c.html.index(esperado) < c.html.index("Dar click aquí")


def test_trust_line_for_fomag_uses_full_name():
    c = construir_correo("adultez", "Ana", NUM, TXT, eps="FOMAG")
    assert "FOMAG (Fondo Nacional de Prestaciones Sociales del Magisterio)" in c.html


def test_no_trust_line_when_insurer_unknown():
    assert (
        "Le escribimos porque"
        not in construir_correo("adultez", "Ana", NUM, TXT, eps="SIN EPS").html
    )


def test_run_passes_the_patient_insurer(engine):
    cliente = FakeCliente()
    _correr(engine, cliente)
    por_destino = {d: c.html for d, c in cliente.enviados}
    assert "Coosalud EPS" in por_destino["luis@gmail.com"]
    assert "FOMAG (Fondo Nacional" in por_destino["juan@hotmail.com"]


# ---- "this email is not for me" (notificaciones) ------------------------------------------

SECRETO = "s" * 40


def test_email_footer_has_report_link_only_when_configured():
    c = construir_correo("adultez", "Ana", NUM, TXT, enlace_reporte="http://localhost:8090/r/abc")
    assert (
        'href="http://localhost:8090/r/abc"' in c.html
        and "¿No conoce a Ana?" in c.html
        and "Dé clic aquí</a> para cancelar el envío de las próximas invitaciones" in c.html
    )
    assert "http://localhost:8090/r/abc" in c.texto
    assert "No conoce a" not in construir_correo("adultez", "Ana", NUM, TXT).html


def test_run_adds_signed_link_and_skips_reported_patients(engine, tmp_path):
    from notificaciones.almacen import Almacen
    from notificaciones.tokens import hash_email, verificar

    db = str(tmp_path / "notificaciones.sqlite3")
    Almacen(db).registrar(2, "di", hash_email("luis@gmail.com"))  # Luis reported this email
    cliente = FakeCliente()
    r = _correr(
        engine,
        cliente,
        notificaciones_url="http://localhost:8090",
        notificaciones_secreto=SECRETO,
        notificaciones_db_path=db,
    )
    destinos = {d: c for d, c in cliente.enviados}
    assert "luis@gmail.com" not in destinos and r.suprimidos == 1
    enlace = destinos["fam@gmail.com"].html.split('href="http://localhost:8090/r/')[1].split('"')[0]
    payload = verificar(enlace, SECRETO)
    assert (payload.id_usuario, payload.origen) == (1, "di")


def test_run_without_notificaciones_config_sends_without_link(engine):
    cliente = FakeCliente()
    _correr(engine, cliente)
    assert all("No conoce a" not in c.html for _, c in cliente.enviados)


@pytest.mark.parametrize(
    ("nombre", "apellido", "esperado"),
    [
        ("MARIA JOSE", "PEREZ", "Maria Perez"),
        ("ana", "  de la  hoz ", "Ana De La Hoz"),
        ("LUIS", None, "Luis"),
        (None, "GOMEZ", "Gomez"),
        (None, None, ""),
    ],
)
def test_short_name_is_first_name_plus_first_surname(nombre, apellido, esperado):
    from app.pacientes import nombre_corto

    assert nombre_corto(nombre, apellido) == esperado


def test_email_greets_with_first_name_and_surname(engine):
    cliente = FakeCliente()
    _correr(engine, cliente)
    html = {d: c.html for d, c in cliente.enviados}["luis@gmail.com"]
    assert "Hola, Luis Gomez:" in html


# ---- banners per life course -----------------------------------------------------------


def test_banner_per_life_course_with_generic_fallback():
    s = _settings(
        img_cabecera_url="https://img.example/gen_cab.png",
        img_pie_url="https://img.example/gen_pie.png",
        img_cabecera_url_vejez="https://img.example/cab_vejez.png",
        img_pie_url_vejez="https://img.example/pie_vejez.png",
    )
    assert s.banner("cabecera", "vejez") == "https://img.example/cab_vejez.png"
    assert s.banner("pie", "vejez") == "https://img.example/pie_vejez.png"
    assert s.banner("cabecera", "infancia") == "https://img.example/gen_cab.png"
    assert _settings().banner("pie", "adultez") is None


def test_run_uses_each_patient_life_course_banners(engine):
    cliente = FakeCliente()
    _correr(
        engine,
        cliente,
        img_cabecera_url_primera_infancia="https://img.example/cab_pi.png",
        img_pie_url_primera_infancia="https://img.example/pie_pi.png",
        img_cabecera_url_adultez="https://img.example/cab_ad.png",
    )
    html = {d: c.html for d, c in cliente.enviados}
    assert "cab_pi.png" in html["fam@gmail.com"] and "pie_pi.png" in html["fam@gmail.com"]
    assert "cab_ad.png" in html["luis@gmail.com"] and "cab_pi.png" not in html["luis@gmail.com"]


def test_banner_urls_must_be_https():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _settings(img_cabecera_url_juventud="http://inseguro.com/x.png")


def test_wrong_recipient_question_names_the_patient_or_falls_back():
    c = construir_correo("adultez", "Carlos Mora", NUM, TXT, enlace_reporte="http://x/r/t")
    assert (
        "¿No conoce a Carlos Mora?" in c.html
        and "¿No conoce a Carlos Mora? Dé clic aquí" in c.texto
    )
    sin = construir_correo("adultez", "", NUM, TXT, enlace_reporte="http://x/r/t")
    assert "¿Este correo no es para usted?" in sin.html
