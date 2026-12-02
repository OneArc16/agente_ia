import logging
from datetime import UTC, date, datetime

import pytest

from app.brevo_sms import ResultadoSms
from app.campana import ejecutar, inicio_de_anio
from app.candidatos import curso_de_vida, edad, seleccionar
from app.config import Settings
from app.mensajes import PLANTILLAS, mensaje
from app.registro import CAMPANA_VI, RegistroSms
from app.texto import MAX_SMS, es_gsm7
from tests.conftest import HOY

PYM = [1125, 1124, 1118]
DIEZ_AM = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)  # 10:00 Bogota
NUEVE_PM = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)  # 21:00 Bogota


class FakeSms:
    def __init__(self, resultados=None):
        self.enviados = []
        self._r = list(resultados or [])

    def enviar(self, telefono, texto):
        self.enviados.append((telefono, texto))
        return self._r.pop(0) if self._r else ResultadoSms(ok=True, message_id="m1")


def _settings(**kw) -> Settings:
    data = dict(dry_run=False, brevo_sms_api_key="k", brevo_sms_sender="IPS SISM")
    data.update(kw)
    return Settings(_env_file=None, **data)


def _ejecutar(engine, sms=None, registro=None, reloj=DIEZ_AM, limite=100, **kw):
    return ejecutar(
        _settings(**kw),
        engine,
        sms or FakeSms(),
        registro or RegistroSms(":memory:"),
        limite,
        reloj=lambda: reloj,
        pausa=0,
    )


# ---- life course -------------------------------------------------------------


@pytest.mark.parametrize(
    ("nacimiento", "curso"),
    [
        (date(2021, 12, 3), "primera_infancia"),
        (date(2020, 12, 2), "infancia"),
        (date(2015, 1, 1), "infancia"),
        (date(2009, 1, 1), "adolescencia"),
        (date(2008, 12, 2), "juventud"),
        (date(1997, 12, 3), "juventud"),
        (date(1997, 12, 2), "adultez"),
        (date(1966, 12, 3), "adultez"),
        (date(1966, 12, 2), "vejez"),
        (date(1926, 1, 1), "vejez"),
    ],
)
def test_life_course_boundaries(nacimiento, curso):
    assert curso_de_vida(nacimiento, HOY) == curso


def test_age_counts_birthday_not_reached():
    assert edad(date(2000, 12, 3), HOY) == 25 and edad(date(2000, 12, 2), HOY) == 26


# ---- selection ---------------------------------------------------------------


def test_selects_only_pym_active_with_mobile_and_without_recent_vi(engine):
    sel = seleccionar(engine, PYM, desde=date(2026, 1, 1), hoy=HOY)
    ids = sorted(c.id_usuario for c in sel.candidatos)
    # 1 ok (twice in contracts), 2 ok (VI purpose 44 does not count), 8 ok (VI was last year)
    assert ids == [1, 2, 8]
    assert sel.capitados == 6  # 1,2,3,4,7,8 (5 inactive, 6 asistencial only)
    assert (sel.con_valoracion, sel.sin_movil, sel.sin_fecha_nacimiento) == (1, 1, 1)
    ana = next(c for c in sel.candidatos if c.id_usuario == 1)
    assert (ana.primer_nombre, ana.curso, ana.telefono) == (
        "ANA",
        "primera_infancia",
        "573001111111",
    )


# ---- messages ----------------------------------------------------------------


@pytest.mark.parametrize("curso", list(PLANTILLAS))
def test_every_template_fits_one_gsm7_sms_even_with_long_names(curso):
    for nombre in ("ANA", "MARIA FERNANDA DE LOS ANGELES", ""):
        texto = mensaje(curso, nombre)
        assert len(texto) <= MAX_SMS and es_gsm7(texto), (curso, nombre, texto)
        assert "Valoracion Integral de su Salud" in texto and "CRA 19 #26B-53" in texto


def test_minors_message_addresses_guardian_and_elders_use_usted():
    assert mensaje("infancia", "ANA").startswith("Hola, IPS SISM invita a ANA a su")
    assert "le invita" in mensaje("vejez", "EVA") and "te invita" in mensaje("adultez", "LUIS")
    assert "su hijo o hija" in mensaje("infancia", "")


# ---- runner ------------------------------------------------------------------


def test_sends_to_candidates_and_records_them(engine):
    sms, reg = FakeSms(), RegistroSms(":memory:")
    r = _ejecutar(engine, sms, reg)
    assert (r.pendientes, r.enviados, r.fallidos) == (3, 3, 0)
    assert {t for t, _ in sms.enviados} == {"573001111111", "573002222222", "573008888888"}
    assert reg.bloqueados(CAMPANA_VI, DIEZ_AM, 90) == {1, 2, 8}


def test_does_not_resend_within_cooldown(engine):
    sms, reg = FakeSms(), RegistroSms(":memory:")
    _ejecutar(engine, sms, reg)
    r = _ejecutar(engine, sms, reg)
    assert (r.ya_contactados, r.pendientes, r.enviados) == (3, 0, 0)
    assert len(sms.enviados) == 3


def test_failed_sends_are_retried_next_run(engine):
    reg = RegistroSms(":memory:")
    fallo = ResultadoSms(ok=False, error="invalid_parameter")
    _ejecutar(engine, FakeSms([fallo, fallo, fallo]), reg)
    assert _ejecutar(engine, FakeSms(), reg).enviados == 3


def test_respects_limit(engine):
    sms = FakeSms()
    assert _ejecutar(engine, sms, limite=2).enviados == 2 and len(sms.enviados) == 2


def test_stops_on_account_errors(engine, caplog):
    sms = FakeSms([ResultadoSms(ok=False, error="not_enough_credits")])
    with caplog.at_level(logging.ERROR):
        r = _ejecutar(engine, sms)
    assert (r.enviados, r.fallidos, len(sms.enviados)) == (0, 1, 1)
    assert "ALERT" in caplog.text


def test_nothing_sent_outside_send_window(engine):
    sms = FakeSms()
    r = _ejecutar(engine, sms, reloj=NUEVE_PM)
    assert r.fuera_de_horario and sms.enviados == []


def test_dry_run_counts_but_sends_and_records_nothing(engine):
    sms, reg = FakeSms(), RegistroSms(":memory:")
    r = _ejecutar(engine, sms, reg, dry_run=True)
    assert (
        r.pendientes == 3
        and sms.enviados == []
        and reg.bloqueados(CAMPANA_VI, DIEZ_AM, 90) == set()
    )


def test_logs_have_no_full_phone_or_patient_name(engine, caplog):
    with caplog.at_level(logging.DEBUG):
        _ejecutar(engine, dry_run=True)
    assert "3001111111" not in caplog.text and "ANA" not in caplog.text


def test_valoracion_window_starts_on_january_first():
    assert inicio_de_anio(date(2026, 12, 2)) == date(2026, 1, 1)
    assert inicio_de_anio(date(2027, 1, 1)) == date(2027, 1, 1)
