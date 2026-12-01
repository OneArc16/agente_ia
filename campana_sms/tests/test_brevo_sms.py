import json
import logging

import httpx
import pytest
import respx
from pydantic import ValidationError
from tenacity import wait_none

from app.brevo_sms import SMS_URL, ClienteSmsBrevo, SmsConfigError
from app.config import Settings
from app.texto import a_gsm7, enmascarar, es_gsm7, movil_co

KEY = "xkeysib-sms-test-key-should-never-leak"


def _settings(**overrides) -> Settings:
    data = dict(dry_run=False, brevo_sms_api_key=KEY, brevo_sms_sender="IPSSISM")
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _cliente(**overrides) -> ClienteSmsBrevo:
    return ClienteSmsBrevo(_settings(**overrides), http_client=httpx.Client(), espera=wait_none())


@respx.mock
def test_sends_transactional_sms_and_returns_message_id_and_credits():
    ruta = respx.post(SMS_URL).mock(
        return_value=httpx.Response(
            201, json={"messageId": 1511882900176220, "usedCredits": 1, "remainingCredits": 499}
        )
    )
    r = _cliente().enviar("573001234567", "Hola")
    assert r.ok and r.http_status == 201
    assert (r.message_id, r.credits_used, r.credits_left) == ("1511882900176220", 1, 499)
    request = ruta.calls.last.request
    assert request.headers["api-key"] == KEY
    assert json.loads(request.content) == {
        "sender": "IPSSISM",
        "recipient": "573001234567",
        "content": "Hola",
        "type": "transactional",
    }


@respx.mock
def test_dry_run_never_calls_brevo():
    ruta = respx.post(SMS_URL)
    r = ClienteSmsBrevo(_settings(dry_run=True, brevo_sms_api_key=None)).enviar("573001234567", "x")
    assert r.ok and r.dry_run and not ruta.called


@respx.mock
@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_errors_are_retried(status):
    ruta = respx.post(SMS_URL).mock(
        side_effect=[httpx.Response(status), httpx.Response(201, json={"messageId": 1})]
    )
    assert _cliente().enviar("573001234567", "Hola").ok
    assert ruta.call_count == 2


@respx.mock
@pytest.mark.parametrize("code", ["not_enough_credits", "invalid_parameter", "unauthorized"])
def test_permanent_errors_are_not_retried_and_report_code_only(code):
    ruta = respx.post(SMS_URL).mock(
        return_value=httpx.Response(400, json={"code": code, "message": "bad 573001234567"})
    )
    r = _cliente().enviar("573001234567", "Hola")
    assert not r.ok and r.error == code and "3001234567" not in r.error
    assert ruta.call_count == 1


@respx.mock
def test_network_errors_exhaust_retries():
    ruta = respx.post(SMS_URL).mock(side_effect=httpx.ConnectError("down"))
    r = _cliente().enviar("573001234567", "Hola")
    assert not r.ok and "network" in r.error and ruta.call_count == 3


@respx.mock
def test_logs_never_contain_key_or_full_phone(caplog):
    respx.post(SMS_URL).mock(return_value=httpx.Response(400, json={"code": "x"}))
    with caplog.at_level(logging.DEBUG):
        _cliente().enviar("573001234567", "Hola")
    assert KEY not in caplog.text and "3001234567" not in caplog.text


@pytest.mark.parametrize("campo", ["brevo_sms_api_key", "brevo_sms_sender"])
def test_missing_settings_fail_outside_dry_run(campo):
    with pytest.raises(SmsConfigError):
        ClienteSmsBrevo(_settings(**{campo: None}))


@pytest.mark.parametrize("sender", ["IPSSISMCLINICA", "IPS-SISM", " IPS", "IPS  SISM"])
def test_invalid_sender_is_rejected(sender):
    with pytest.raises(ValidationError):
        _settings(brevo_sms_sender=sender)


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("3001234567", "573001234567"),
        ("+57 300 123 4567", "573001234567"),
        ("573001234567", "573001234567"),
        ("6015551234", None),
        ("12345", None),
        (None, None),
    ],
)
def test_colombian_mobile_format(entrada, esperado):
    assert movil_co(entrada) == esperado


def test_gsm7_strips_unsupported_accents():
    texto = a_gsm7("Valoración  Integral\nde su Salud, Peñón")
    assert texto == "Valoracion Integral de su Salud, Peñon" and es_gsm7(texto)


def test_mask():
    assert enmascarar("573001234567") == "******4567"


def test_sender_approved_with_space_is_accepted():
    assert _settings(brevo_sms_sender="IPS SISM").brevo_sms_sender == "IPS SISM"
