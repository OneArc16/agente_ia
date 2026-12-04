"""SMS for induced demand: patients without email or whose invitation email bounced."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import text

from app.brevo import ResultadoCorreo
from app.config import Settings
from app.job import ejecutar
from app.registro import Registro
from app.sms import (
    PLANTILLAS_SMS,
    SMS_URL,
    ClienteSms,
    ResultadoSms,
    es_gsm7,
    mensaje_sms,
    mensaje_sms_familia,
    movil_co,
)

T0 = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)  # 09:00 Bogota
NUM = "573112720245"


class FakeCliente:
    def __init__(self, rebotes=()):
        self.enviados = []
        self._rebotes = list(rebotes)
        self._n = 0

    def enviar(self, destino, correo):
        self._n += 1
        self.enviados.append((destino, correo))
        return ResultadoCorreo(ok=True, message_id=f"<m{self._n}>")

    def eventos(self, *a):
        return None

    def rebotes(self, desde, hasta):
        return self._rebotes


class FakeSms:
    def __init__(self, ok=True):
        self.enviados = []
        self._ok = ok

    def enviar(self, telefono, mensaje):
        self.enviados.append((telefono, mensaje))
        if self._ok:
            return ResultadoSms(ok=True, message_id="<s>")
        return ResultadoSms(ok=False, error="not_enough_credits")


def _settings(**kw) -> Settings:
    data = dict(
        dry_run=False, brevo_email_api_key="k", email_remitente="pym@sism.com.co", factor_cupos=0
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


def _correr(engine, sms, cliente=None, registro=None, cuando=T0, **kw):
    reg = registro if registro is not None else Registro(":memory:")
    r = ejecutar(
        _settings(**kw),
        engine,
        cliente or FakeCliente(),
        reg,
        100,
        reloj=lambda: cuando,
        pausa=0,
        sms=sms,
    )
    return r, reg


# ---- messages --------------------------------------------------------------------------------


@pytest.mark.parametrize("curso", list(PLANTILLAS_SMS))
def test_every_life_course_sms_fits_one_sms(curso):
    for nombre in ("Ana Perez", "Maria Fernanda De La Hoz Castañeda", ""):
        texto = mensaje_sms(curso, nombre, NUM)
        assert len(texto) <= 160 and es_gsm7(texto), texto
        assert texto.startswith("IPS SISM") and f"wa.me/{NUM}" in texto
        assert "{" not in texto


def test_family_sms_fits_and_names_nobody():
    texto = mensaje_sms_familia(3, NUM)
    assert len(texto) <= 160 and es_gsm7(texto) and "3 personas de su familia" in texto


def test_colombian_mobile_normalization():
    assert movil_co("300 222 2222") == "573002222222"
    assert movil_co("+57 3002222222") == "573002222222"
    assert movil_co("6015551234") is None and movil_co(None) is None


# ---- run -------------------------------------------------------------------------------------


def test_patient_without_email_gets_one_sms_per_year(engine):
    sms = FakeSms()
    r, reg = _correr(engine, sms)
    ((telefono, texto),) = sms.enviados
    assert telefono == "573004444444"  # no email, mobile in Teléfono
    assert texto.startswith("IPS SISM: RAUL, regalate") and "RUIZ" not in texto  # first name only
    assert r.sms_enviados == 1
    otro = FakeSms()
    _correr(engine, otro, registro=reg, cuando=T0 + timedelta(days=40))
    assert otro.enviados == []  # already got this year's SMS


def test_bounced_email_gets_an_sms_with_the_mobile_from_celular(engine):
    reg = Registro(":memory:")
    reg.registrar(2, "adultez", "COOSALUD", T0 - timedelta(days=2), True, "<rebote>", None)
    sms = FakeSms()
    _correr(engine, sms, cliente=FakeCliente(rebotes=[("<rebote>", "hardBounces")]), registro=reg)
    telefonos = [t for t, _ in sms.enviados]
    assert telefonos[0] == "573002222222"  # bounces go first; Teléfono is a landline -> Celular
    assert sms.enviados[0][1].startswith("IPS SISM: LUIS, ") and "GOMEZ" not in sms.enviados[0][1]


def test_patients_sharing_a_mobile_get_one_family_sms(engine):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (9,'D9','PEDRO','RUIZ','2015-05-05','ACTIVO','',NULL,'3004444444',NULL)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES (1125,'TI','D9')"
            )
        )
    sms = FakeSms()
    _, reg = _correr(engine, sms)
    ((telefono, texto),) = sms.enviados
    assert telefono == "573004444444" and "2 personas de su familia" in texto
    inicio = T0 - timedelta(hours=1)
    assert sorted(i for i, *_ in reg.sms_entre(inicio, inicio + timedelta(days=1))) == [4, 9]


def test_sms_limit_per_run(engine):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (9,'D9','PEDRO','RUIZ','2015-05-05','ACTIVO','',NULL,'3009999999',NULL)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES (1125,'TI','D9')"
            )
        )
    sms = FakeSms()
    _correr(engine, sms, limite_sms_por_ejecucion=1)
    assert len(sms.enviados) == 1


def test_failed_sms_is_retried_next_run(engine):
    r, reg = _correr(engine, FakeSms(ok=False))
    assert r.sms_fallidos == 1
    otro = FakeSms()
    _correr(engine, otro, registro=reg, cuando=T0 + timedelta(days=1))
    assert len(otro.enviados) == 1


def test_birthday_rule_applies_to_sms(engine):
    marzo = datetime(2026, 3, 10, 14, 0, tzinfo=UTC)  # RAUL was born in July
    sms = FakeSms()
    _correr(engine, sms, cuando=marzo)
    assert sms.enviados == []


def test_without_sms_client_nothing_changes(engine):
    r, reg = _correr(engine, None)
    assert r.sms_enviados == 0
    assert reg.sms_entre(T0 - timedelta(days=1), T0 + timedelta(days=1)) == []


def test_dry_run_sms_records_nothing(engine):
    s = _settings(dry_run=True, brevo_sms_api_key="k", brevo_sms_sender="IPSSISM")
    _, reg = _correr(engine, ClienteSms(s), dry_run=True)
    assert reg.sms_entre(T0 - timedelta(days=1), T0 + timedelta(days=1)) == []


# ---- Brevo -----------------------------------------------------------------------------------


@respx.mock
def test_brevo_sms_payload():
    import json

    ruta = respx.post(SMS_URL).mock(return_value=httpx.Response(201, json={"messageId": 123}))
    s = _settings(brevo_sms_api_key="sk", brevo_sms_sender="IPSSISM")
    r = ClienteSms(s).enviar("573004444444", "hola")
    cuerpo = json.loads(ruta.calls[0].request.content)
    assert r.ok and r.message_id == "123"
    assert cuerpo == {
        "sender": "IPSSISM",
        "recipient": "573004444444",
        "content": "hola",
        "type": "transactional",
        "tag": "demanda-inducida",
    }
    assert ruta.calls[0].request.headers["api-key"] == "sk"


@respx.mock
def test_brevo_bounces_by_tag():
    from app.brevo import BREVO_EVENTS_URL, ClienteBrevo

    def responder(request):
        eventos = [{"messageId": "<a>"}] if request.url.params["event"] == "hardBounces" else []
        return httpx.Response(200, json={"events": eventos})

    ruta = respx.get(BREVO_EVENTS_URL).mock(side_effect=responder)
    from datetime import date

    assert ClienteBrevo(_settings()).rebotes(date(2026, 11, 26), date(2026, 12, 3)) == [
        ("<a>", "hardBounces")
    ]
    assert all(c.request.url.params["tags"] == "demanda-inducida" for c in ruta.calls)


def test_sms_queue_uses_the_fair_stable_order_not_the_patient_id(engine):
    from app.job import orden_estable

    # patient 9 has a higher id than RAUL (4) but goes first in the year's mixed order
    assert orden_estable(9, 2026) < orden_estable(4, 2026)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (9,'D9','PEDRO','RUIZ','2015-07-05','ACTIVO','',NULL,'3009999999',NULL)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES (1125,'TI','D9')"
            )
        )
    sms = FakeSms()
    _correr(engine, sms, limite_sms_por_ejecucion=1)
    assert [t for t, _ in sms.enviados] == ["573009999999"]
