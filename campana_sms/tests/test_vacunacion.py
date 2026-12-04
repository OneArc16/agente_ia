import json
import logging
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from pydantic import ValidationError
from sqlalchemy import text
from tenacity import wait_none

from app.brevo_sms import ResultadoSms
from app.config import Settings
from app.texto import es_gsm7
from app.vacunacion.correo import (
    BREVO_EMAIL_URL,
    ClienteCorreoBrevo,
    CorreoConfigError,
    ResultadoCorreo,
    construir_correo,
)
from app.vacunacion.esquema import ESQUEMA
from app.vacunacion.job import RegistroVacunacion, ejecutar, hitos_pendientes, sumar_meses
from app.vacunacion.ninos import Nino, correo_valido, seleccionar_ninos
from app.vacunacion.sms import mensaje_vacuna

HOY = date(2026, 12, 2)
A_LAS_7 = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # 07:00 Bogota
HITO = {h.clave: h for h in ESQUEMA}


@pytest.fixture
def engine_ninos(engine):
    with engine.begin() as c:
        c.execute(text("ALTER TABLE usuarios ADD COLUMN email TEXT"))
        c.execute(text("ALTER TABLE usuarios ADD COLUMN `CorreoElectrónico` TEXT"))
        c.execute(text("ALTER TABLE usuarios ADD COLUMN Primer_apellido TEXT"))
        for sql in (
            # turns 2 months on 2026-12-05 -> reminder window 11-28 .. 12-05 (due today)
            "INSERT INTO usuarios VALUES (20,'N20','tomas','2026-10-05','3000000020','ACTIVO','Mama@Gmail.com',NULL,'perez')",
            # turns 4 months on 2026-12-20 -> not due yet
            "INSERT INTO usuarios VALUES (21,'N21','LUCIA','2026-08-20','3000000021','ACTIVO','lucia@hotmail.com',NULL,'GOMEZ')",
            # turns 1 year on 2026-12-09 -> due today (7 days before); email only in CorreoElectrónico
            "INSERT INTO usuarios VALUES (22,'N22','PEDRO','2025-12-09','3000000022','ACTIVO','', 'papa@outlook.com','DE LA HOZ')",
            # turns 2 months on 2026-12-04 but no valid email
            "INSERT INTO usuarios VALUES (23,'N23','EVA','2026-10-04','3000000023','ACTIVO','sin-correo',NULL,'DIAZ')",
            # inactive child due today -> excluded
            "INSERT INTO usuarios VALUES (24,'N24','JUAN','2026-10-05','3000000024','INACTIVO','x@gmail.com',NULL,'RUIZ')",
            # child in asistencial contract only -> excluded
            "INSERT INTO usuarios VALUES (25,'N25','LEO','2026-10-05','3000000025','ACTIVO','y@gmail.com',NULL,'MORA')",
            "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES "
            "(1125,'RC','N20'),(1118,'RC','N20'),(1125,'RC','N21'),(1125,'RC','N22'),"
            "(1125,'RC','N23'),(1125,'RC','N24'),(1115,'RC','N25')",
        ):
            c.execute(text(sql))
        c.execute(text("ALTER TABLE usuarios ADD COLUMN Celular TEXT"))
    return engine


class FakeCorreo:
    def __init__(self, resultados=None):
        self.enviados = []
        self._r = list(resultados or [])
        self._dry = False

    def enviar(self, destino, correo):
        self.enviados.append((destino, correo))
        return self._r.pop(0) if self._r else ResultadoCorreo(ok=True, message_id="<m>")


def _settings(**kw) -> Settings:
    data = dict(dry_run=False, brevo_email_api_key="k", email_remitente="vacunas@sism.com.co")
    data.update(kw)
    return Settings(_env_file=None, **data)


# ---- schedule math -----------------------------------------------------------------


def test_schedule_matches_the_sheet_targets():
    assert [(h.clave, h.meses) for h in ESQUEMA] == [
        ("2m", 2),
        ("4m", 4),
        ("6m", 6),
        ("7m", 7),
        ("9m", 9),
        ("12m", 12),
        ("18m", 18),
        ("2a", 24),
        ("3a", 36),
        ("4a", 48),
        ("5a", 60),
        ("9a", 108),  # dengue (MinSalud 2026, not in the under-5 sheet)
        ("9a3m", 111),
        ("10a", 120),
    ]
    assert {v.nombre for v in HITO["2m"].vacunas} == {
        "Pentavalente",
        "Antipolio inactivada (VIP)",
        "Rotavirus",
        "Neumococo",
    }


@pytest.mark.parametrize(
    ("nacimiento", "meses", "esperado"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
        (date(2026, 10, 5), 2, date(2026, 12, 5)),
        (date(2021, 12, 9), 60, date(2026, 12, 9)),
    ],
)
def test_add_months(nacimiento, meses, esperado):
    assert sumar_meses(nacimiento, meses) == esperado


@pytest.mark.parametrize(
    ("nacimiento", "hoy", "esperado"),
    [
        (date(2026, 10, 9), date(2026, 12, 2), ["2m"]),  # exactly 7 days before
        (date(2026, 10, 10), date(2026, 12, 2), []),  # 8 days before: too early
        (date(2026, 10, 2), date(2026, 12, 2), ["2m"]),  # milestone day itself (catch-up)
        (date(2026, 10, 1), date(2026, 12, 2), []),  # milestone already passed
    ],
)
def test_reminder_window_is_7_days_before_until_the_milestone(nacimiento, hoy, esperado):
    nino = Nino(1, "Ana", nacimiento, "a@b.co")
    assert [h.clave for h, _ in hitos_pendientes(nino, hoy, 7)] == esperado


def test_email_validation_and_fallback():
    assert correo_valido("", "Papa@Outlook.com ") == "papa@outlook.com"
    assert correo_valido("sin-correo", None) is None


# ---- content -----------------------------------------------------------------------


def test_email_is_induced_demand_with_vaccines_benefits_and_address():
    c = construir_correo("Tomas", HITO["2m"], date(2026, 12, 5))
    assert c.asunto == "Tomas: sus vacunas de los 2 meses - IPS SISM"
    for texto in (
        "IPS SISM",
        "sábado 5 de diciembre",
        "2 meses",
        "Pentavalente",
        "Rotavirus",
        "gratuitas",
        "enfermedades graves",
        "futuro",
        "Cra 19 #26B-53",
        "carnet de vacunación",
    ):
        assert texto in c.html, texto
    assert "Rotavirus (Primera dosis)" in c.texto


def test_email_escapes_html_and_handles_missing_name():
    c = construir_correo("<b>x</b>", HITO["9m"], date(2026, 12, 5))
    assert "<b>x</b>" not in c.html and "&lt;b&gt;" in c.html
    assert "su niño o niña" in construir_correo("", HITO["9m"], date(2026, 12, 5)).asunto


# ---- selection and job -------------------------------------------------------------


def test_selects_only_pym_active_children_with_valid_email(engine_ninos):
    ninos = {n.id_usuario: n for n in seleccionar_ninos(engine_ninos, [1125, 1124, 1118], HOY)}
    assert set(ninos) == {1, 20, 21, 22, 23}  # 1 = base fixture child (born 2022, PyM, ACTIVO)
    assert ninos[20].correo == "mama@gmail.com" and ninos[20].nombre == "Tomas Perez"
    assert ninos[22].correo == "papa@outlook.com" and ninos[23].correo is None


def test_job_sends_due_reminders_once(engine_ninos):
    correo, registro = FakeCorreo(), RegistroVacunacion(":memory:")
    r = ejecutar(_settings(), engine_ninos, correo, registro, reloj=lambda: A_LAS_7)
    assert {(d, c.asunto) for d, c in correo.enviados} == {
        ("mama@gmail.com", "Tomas Perez: sus vacunas de los 2 meses - IPS SISM"),
        ("papa@outlook.com", "Pedro De La Hoz: sus vacunas de los 1 año - IPS SISM"),
    }
    assert (r.pendientes, r.sin_correo, r.enviados, r.fallidos) == (3, 1, 2, 0)
    r2 = ejecutar(_settings(), engine_ninos, correo, registro, reloj=lambda: A_LAS_7)
    assert (r2.ya_enviados, r2.enviados, len(correo.enviados)) == (2, 0, 2)


def test_failed_emails_are_retried_next_day(engine_ninos, caplog):
    registro = RegistroVacunacion(":memory:")
    fallo = ResultadoCorreo(ok=False, error="invalid_parameter")
    with caplog.at_level(logging.ERROR):
        r = ejecutar(
            _settings(), engine_ninos, FakeCorreo([fallo, fallo]), registro, reloj=lambda: A_LAS_7
        )
    assert r.fallidos == 2 and "ALERT" in caplog.text
    assert (
        ejecutar(_settings(), engine_ninos, FakeCorreo(), registro, reloj=lambda: A_LAS_7).enviados
        == 2
    )


def test_dry_run_sends_and_records_nothing(engine_ninos):
    registro = RegistroVacunacion(":memory:")
    cliente = ClienteCorreoBrevo(_settings(dry_run=True, brevo_email_api_key=None))
    r = ejecutar(_settings(dry_run=True), engine_ninos, cliente, registro, reloj=lambda: A_LAS_7)
    assert r.enviados == 0 and sum(r.por_hito.values()) == 2
    assert not registro.enviado(20, "2m")


def test_logs_have_no_email_or_child_name(engine_ninos, caplog):
    with caplog.at_level(logging.DEBUG):
        ejecutar(
            _settings(),
            engine_ninos,
            FakeCorreo(),
            RegistroVacunacion(":memory:"),
            reloj=lambda: A_LAS_7,
        )
    assert "mama@gmail.com" not in caplog.text and "Tomas" not in caplog.text


# ---- Brevo email client ------------------------------------------------------------


@respx.mock
def test_brevo_email_payload():
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    cliente = ClienteCorreoBrevo(_settings(), http_client=httpx.Client(), espera=wait_none())
    r = cliente.enviar("mama@gmail.com", construir_correo("Tomas", HITO["2m"], date(2026, 12, 5)))
    assert r.ok and r.message_id == "<x>"
    body = json.loads(ruta.calls.last.request.content)
    assert body["sender"] == {"name": "IPS SISM - Vacunación", "email": "vacunas@sism.com.co"}
    assert body["to"] == [{"email": "mama@gmail.com"}] and body["tags"] == ["vacunacion"]
    assert ruta.calls.last.request.headers["api-key"] == "k"


@respx.mock
def test_brevo_email_retries_transient_and_not_permanent():
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(201, json={})]
    )
    cliente = ClienteCorreoBrevo(_settings(), http_client=httpx.Client(), espera=wait_none())
    correo = construir_correo("A", HITO["9m"], date(2026, 12, 5))
    assert cliente.enviar("a@b.co", correo).ok and ruta.call_count == 2
    respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(400, json={"code": "invalid_parameter"})
    )
    r = cliente.enviar("a@b.co", correo)
    assert not r.ok and r.error == "invalid_parameter"


def test_missing_email_settings_fail_outside_dry_run():
    with pytest.raises(CorreoConfigError):
        ClienteCorreoBrevo(_settings(email_remitente=None))


def test_email_settings_accept_reporte_variable_names(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-email")
    monkeypatch.setenv("REPORTE_REMITENTE_EMAIL", "reportes@sism.com.co")
    s = Settings(_env_file=None)
    assert s.brevo_email_api_key.get_secret_value() == "xkeysib-email"
    assert s.email_remitente == "reportes@sism.com.co"


def test_email_includes_vaccination_hours():
    c = construir_correo("Tomas", HITO["2m"], date(2026, 12, 9))
    horario = "lunes a viernes de 8:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:00 p. m."
    assert f"Horario de vacunación:</b> {horario}" in c.html
    assert f"Horario de vacunación: {horario}." in c.texto


def test_email_banners_are_hosted_images_at_top_and_bottom():
    c = construir_correo(
        "Tomas",
        HITO["2m"],
        date(2026, 12, 9),
        "https://img.example.com/cab.png",
        "https://img.example.com/pie.png",
    )
    assert c.html.index('src="https://img.example.com/cab.png"') < c.html.index("Hola, familia")
    assert c.html.index('src="https://img.example.com/pie.png"') > c.html.index(
        "Horario de vacunación"
    )
    assert 'alt="IPS SISM - Programa Ampliado de Inmunizaciones' in c.html


def test_email_without_banner_urls_has_no_images():
    assert "<img" not in construir_correo("Tomas", HITO["2m"], date(2026, 12, 9)).html


@pytest.mark.parametrize(
    "url", ["http://inseguro.com/a.png", "data:image/png;base64,AAA", "img/a.png"]
)
def test_banner_urls_must_be_https(url):
    with pytest.raises(ValidationError):
        _settings(vacunacion_img_cabecera_url=url)


def test_job_passes_banner_urls_to_the_email(engine_ninos):
    correo = FakeCorreo()
    s = _settings(
        vacunacion_img_cabecera_url="https://img.example.com/cab.png",
        vacunacion_img_pie_url="https://img.example.com/pie.png",
    )
    ejecutar(s, engine_ninos, correo, RegistroVacunacion(":memory:"), reloj=lambda: A_LAS_7)
    assert all("https://img.example.com/cab.png" in c.html for _, c in correo.enviados)


# ---- "this email is not for me" (notificaciones) ------------------------------------------


def test_vaccination_email_footer_has_report_link_when_configured():
    c = construir_correo(
        "Tomas", HITO["2m"], date(2026, 12, 9), enlace_reporte="http://localhost:8090/r/x"
    )
    assert 'href="http://localhost:8090/r/x"' in c.html and "http://localhost:8090/r/x" in c.texto
    assert "No conoce a" not in construir_correo("Tomas", HITO["2m"], date(2026, 12, 9)).html


def test_job_skips_reported_child_and_signs_links(engine_ninos, tmp_path):
    from notificaciones.almacen import Almacen
    from notificaciones.tokens import hash_email, verificar

    secreto = "s" * 40
    db = str(tmp_path / "notificaciones.sqlite3")
    Almacen(db).registrar(
        22, "di", hash_email("papa@outlook.com")
    )  # reported from another campaign
    correo = FakeCorreo()
    s = _settings(
        notificaciones_url="http://localhost:8090",
        notificaciones_secreto=secreto,
        notificaciones_db_path=db,
    )
    r = ejecutar(s, engine_ninos, correo, RegistroVacunacion(":memory:"), reloj=lambda: A_LAS_7)
    ((destino, c),) = correo.enviados
    assert destino == "mama@gmail.com" and r.suprimidos == 1
    token = c.html.split('href="http://localhost:8090/r/')[1].split('"')[0]
    assert (verificar(token, secreto).id_usuario, verificar(token, secreto).origen) == (20, "vac")


def test_vaccination_email_greets_family_with_first_name_and_surname(engine_ninos):
    correo = FakeCorreo()
    ejecutar(
        _settings(), engine_ninos, correo, RegistroVacunacion(":memory:"), reloj=lambda: A_LAS_7
    )
    html = {d: c.html for d, c in correo.enviados}["mama@gmail.com"]
    assert "Hola, familia de <b>Tomas Perez</b>" in html


def test_vaccination_cancel_question_names_the_child():
    c = construir_correo(
        "Tomas Perez", HITO["2m"], date(2026, 12, 9), enlace_reporte="http://x/r/t"
    )
    assert "¿No conoce a Tomas Perez?" in c.html
    assert (
        "para cancelar el envío de los próximos recordatorios de vacunación a este correo" in c.html
    )
    assert "¿No conoce a Tomas Perez? Dé clic aquí" in c.texto
    assert (
        "¿Este correo no es para usted?"
        in construir_correo("", HITO["2m"], date(2026, 12, 9), enlace_reporte="http://x/r/t").html
    )


def test_job_logs_each_sent_email_in_the_shared_contact_log(engine_ninos, tmp_path):
    from datetime import timedelta

    from notificaciones.almacen import Almacen
    from notificaciones.tokens import hash_email

    db = str(tmp_path / "notificaciones.sqlite3")
    s = _settings(notificaciones_db_path=db)
    ejecutar(s, engine_ninos, FakeCorreo(), RegistroVacunacion(":memory:"), reloj=lambda: A_LAS_7)
    contactados = Almacen(db).contactados_desde(A_LAS_7 - timedelta(minutes=1))
    assert hash_email("mama@gmail.com") in contactados


def test_children_without_email_are_recorded_once_per_milestone(engine_ninos):
    from datetime import timedelta

    reg = RegistroVacunacion(":memory:")
    for dias in (0, 1):  # still inside the reminder window the next day
        ejecutar(
            _settings(),
            engine_ninos,
            FakeCorreo(),
            reg,
            reloj=lambda d=dias: A_LAS_7 + timedelta(days=d),
        )
    inicio = A_LAS_7.replace(hour=5)
    assert reg.sin_correo_entre(inicio, inicio + timedelta(days=1)) == [(23, "2m", "COOSALUD")]
    assert reg.sin_correo_entre(inicio + timedelta(days=1), inicio + timedelta(days=2)) == []


def test_dry_run_does_not_record_children_without_email(engine_ninos):
    from datetime import timedelta

    reg = RegistroVacunacion(":memory:")
    ejecutar(_settings(dry_run=True), engine_ninos, FakeCorreo(), reg, reloj=lambda: A_LAS_7)
    inicio = A_LAS_7.replace(hour=5)
    assert reg.sin_correo_entre(inicio, inicio + timedelta(days=1)) == []


# ---- dengue (tetravalent), 9 and 10 years ---------------------------------------------------


def test_schedule_includes_dengue_at_9_and_10_years():
    dengue = {h.clave: h for h in ESQUEMA if any("Dengue" in v.nombre for v in h.vacunas)}
    assert {k: (h.meses, h.edad) for k, h in dengue.items()} == {
        "9a": (108, "9 años"),
        "9a3m": (111, "9 años y 3 meses"),
        "10a": (120, "10 años"),
    }
    assert [v.dosis for v in dengue["9a"].vacunas] == ["Primera dosis"]
    assert [v.dosis for v in dengue["9a3m"].vacunas] == ["Segunda dosis"]
    assert "cuatro serotipos" in dengue["9a"].vacunas[0].protege_de
    assert dengue["9a"].vacunas[0].nombre == "Dengue (tetravalente)"


def test_nine_year_old_gets_the_dengue_reminder(engine_ninos):
    with engine_ninos.begin() as c:
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (26,'N26','SARA','2017-12-05','3000000026','ACTIVO',"
                "'sara.mama@gmail.com',NULL,'LOPEZ',NULL)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) "
                "VALUES (1125,'TI','N26')"
            )
        )
    correo = FakeCorreo()
    ejecutar(
        _settings(), engine_ninos, correo, RegistroVacunacion(":memory:"), reloj=lambda: A_LAS_7
    )
    c = dict(correo.enviados)["sara.mama@gmail.com"]
    assert "9 años" in c.asunto and "Dengue (tetravalente)" in c.html
    assert "esperar tres meses" in c.html and "esperar tres meses" in c.texto
    assert "criaderos" in c.html


def test_dengue_note_only_in_dengue_emails():
    c = construir_correo("Tomas", HITO["2m"], date(2026, 12, 9))
    assert "dengue" not in c.html.lower()


# ---- SMS for children without email or with a bounced email ---------------------------------


class FakeSms:
    def __init__(self, ok=True):
        self.enviados = []
        self._ok = ok

    def enviar(self, telefono, mensaje):
        self.enviados.append((telefono, mensaje))
        if self._ok:
            return ResultadoSms(ok=True, message_id="<s>")
        return ResultadoSms(ok=False, error="not_enough_credits")


class FakeCorreoRebotes(FakeCorreo):
    def __init__(self, rebotes=()):
        super().__init__()
        self._rebotes = list(rebotes)

    def rebotes(self, desde, hasta):
        return self._rebotes


def test_sms_vaccine_message_fits_one_sms_for_every_milestone():
    for hito in ESQUEMA:
        texto = mensaje_vacuna("Maria Fernanda De La Hoz Castañeda", hito, date(2026, 12, 9))
        assert len(texto) <= 160 and es_gsm7(texto), (hito.clave, texto)
        assert "IPS SISM" in texto and "09/12" in texto and "carnet" in texto


def test_child_without_email_gets_one_sms_per_milestone(engine_ninos):
    from datetime import timedelta

    reg, sms = RegistroVacunacion(":memory:"), FakeSms()
    for dias in (0, 1):
        ejecutar(
            _settings(),
            engine_ninos,
            FakeCorreoRebotes(),
            reg,
            reloj=lambda d=dias: A_LAS_7 + timedelta(days=d),
            sms=sms,
        )
    ((telefono, texto),) = sms.enviados
    assert telefono == "573000000023" and "2 meses" in texto
    assert "a EVA le tocan" in texto and "DIAZ" not in texto  # first name only
    assert reg.estado_sms(23, "2m") == "SMS enviado"


def test_failed_sms_is_retried_next_day(engine_ninos):
    from datetime import timedelta

    reg = RegistroVacunacion(":memory:")
    ejecutar(
        _settings(),
        engine_ninos,
        FakeCorreoRebotes(),
        reg,
        reloj=lambda: A_LAS_7,
        sms=FakeSms(ok=False),
    )
    assert reg.estado_sms(23, "2m") == "SMS no enviado (not_enough_credits)"
    otro = FakeSms()
    ejecutar(
        _settings(),
        engine_ninos,
        FakeCorreoRebotes(),
        reg,
        reloj=lambda: A_LAS_7 + timedelta(days=1),
        sms=otro,
    )
    assert len(otro.enviados) == 1 and reg.estado_sms(23, "2m") == "SMS enviado"


def test_bounced_email_gets_an_sms(engine_ninos):
    reg = RegistroVacunacion(":memory:")
    reg.registrar(20, "2m", A_LAS_7, True, "<rebotado>", None, "COOSALUD")  # sent earlier today
    sms = FakeSms()
    r = ejecutar(
        _settings(),
        engine_ninos,
        FakeCorreoRebotes([("<rebotado>", "hardBounces")]),
        reg,
        reloj=lambda: A_LAS_7,
        sms=sms,
    )
    telefonos = [t for t, _ in sms.enviados]
    assert "573000000020" in telefonos and "573000000023" in telefonos
    assert r.sms_enviados == 2 and reg.estado_sms(20, "2m") == "SMS enviado"


def test_without_sms_client_nothing_is_sent(engine_ninos):
    reg = RegistroVacunacion(":memory:")
    r = ejecutar(_settings(), engine_ninos, FakeCorreo(), reg, reloj=lambda: A_LAS_7)
    assert r.sms_enviados == 0 and reg.estado_sms(23, "2m") is None


def test_dry_run_sms_records_nothing(engine_ninos):
    from app.brevo_sms import ClienteSmsBrevo

    s = _settings(dry_run=True, brevo_sms_api_key="k", brevo_sms_sender="IPSSISM")
    reg = RegistroVacunacion(":memory:")
    ejecutar(
        s, engine_ninos, FakeCorreoRebotes(), reg, reloj=lambda: A_LAS_7, sms=ClienteSmsBrevo(s)
    )
    assert reg.estado_sms(23, "2m") is None
