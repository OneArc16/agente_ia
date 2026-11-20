import logging

import httpx
import pytest
import respx
from tenacity import wait_none

from app.channels.sms import (
    BREVO_SMS_URL,
    MAX_CARACTERES_SMS,
    BrevoSmsClient,
    SmsConfigError,
    a_gsm7,
    texto_recordatorio,
)
from app.config import Settings

API_KEY = "xkeysib-test-key-should-never-leak"
TO = "+573001234567"


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="sqlite://",
        dry_run=False,
        sms_enabled=True,
        brevo_api_key=API_KEY,
        brevo_sms_sender="Clinica",
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _client(**overrides) -> BrevoSmsClient:
    return BrevoSmsClient(_settings(**overrides), http_client=httpx.Client(), espera=wait_none())


@respx.mock
def test_success_returns_message_id_and_sends_brevo_payload():
    route = respx.post(BREVO_SMS_URL).mock(
        return_value=httpx.Response(201, json={"messageId": 1511882900176220})
    )
    resultado = _client().enviar_sms(TO, "hola")
    assert resultado.ok and resultado.message_id == "1511882900176220"
    assert resultado.http_status == 201
    request = route.calls.last.request
    assert request.headers["api-key"] == API_KEY
    body = httpx.Response(200, content=request.content).json()
    assert body == {
        "sender": "Clinica",
        "recipient": "573001234567",
        "content": "hola",
        "type": "transactional",
    }


@respx.mock
def test_dry_run_never_calls_brevo():
    route = respx.post(BREVO_SMS_URL)
    resultado = BrevoSmsClient(_settings(dry_run=True)).enviar_sms(TO, "hola")
    assert resultado.ok and resultado.dry_run
    assert not route.called


@respx.mock
@pytest.mark.parametrize("primera", [httpx.Response(500), httpx.Response(429)], ids=["5xx", "429"])
def test_transient_errors_are_retried(primera):
    route = respx.post(BREVO_SMS_URL).mock(
        side_effect=[primera, httpx.Response(201, json={"messageId": 1})]
    )
    assert _client().enviar_sms(TO, "hola").ok
    assert route.call_count == 2


@respx.mock
def test_network_errors_are_retried_then_fail():
    route = respx.post(BREVO_SMS_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    resultado = _client().enviar_sms(TO, "hola")
    assert not resultado.ok and resultado.error_codigo == "network"
    assert route.call_count == 3


@respx.mock
def test_bad_request_is_not_retried_and_strips_phone():
    route = respx.post(BREVO_SMS_URL).mock(
        return_value=httpx.Response(
            400, json={"code": "invalid_parameter", "message": "bad recipient 573001234567"}
        )
    )
    resultado = _client().enviar_sms(TO, "hola")
    assert not resultado.ok and resultado.error_codigo == "invalid_parameter"
    assert "3001234567" not in (resultado.error_detalle or "")
    assert route.call_count == 1


@respx.mock
def test_logs_never_contain_api_key_or_full_phone(caplog):
    respx.post(BREVO_SMS_URL).mock(return_value=httpx.Response(400, json={"code": "x"}))
    with caplog.at_level(logging.DEBUG):
        _client().enviar_sms(TO, "hola")
    assert API_KEY not in caplog.text
    assert "3001234567" not in caplog.text


@pytest.mark.parametrize("campo", ["brevo_api_key", "brevo_sms_sender"])
def test_missing_brevo_settings_fail_at_construction(campo):
    with pytest.raises(SmsConfigError) as exc:
        BrevoSmsClient(_settings(**{campo: None}))
    assert API_KEY not in str(exc.value)


def test_gsm7_keeps_supported_accents_and_strips_others():
    assert a_gsm7("miércoles sábado Ñuñoa ¿Sí?") == "miércoles sabado Ñuñoa ¿Si?"


def test_reminder_text_matches_spec_and_fits_one_sms():
    texto = texto_recordatorio("sábado 21 de noviembre", "3:30 p. m.", "Sede Centro", "6050000000")
    assert texto == (
        "Recordatorio: cita el sabado 21 de noviembre 3:30 p. m. en Sede Centro. Info: 6050000000."
    )
    assert all(ch in a_gsm7(ch) for ch in texto)


def test_long_sede_is_truncated_to_160_chars():
    texto = texto_recordatorio("miércoles 30 de septiembre", "12:00 p. m.", "S" * 300, "6050000000")
    assert len(texto) <= MAX_CARACTERES_SMS
    assert texto.endswith("Info: 6050000000.")
