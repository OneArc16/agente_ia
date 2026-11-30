import base64
import json
import logging
from datetime import date

import httpx
import pytest
import respx
from tenacity import wait_none

from app.atenciones import DatosDia
from app.config import Settings
from app.correo import BREVO_EMAIL_URL, ClienteBrevo, CorreoConfigError
from app.reporte import Reporte, construir_reporte

API_KEY = "xkeysib-test-key-should-never-leak"
DEST = ["a@clinica.com", "b@clinica.com"]


def _settings(**overrides) -> Settings:
    data = dict(
        atenciones_database_url="sqlite://",
        dry_run=False,
        brevo_api_key=API_KEY,
        reporte_remitente_email="reportes@clinica.com",
        reporte_destinatarios=",".join(DEST),
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _reporte() -> Reporte:
    return construir_reporte(DatosDia(date(2026, 11, 27), [], activadas_sin_cerrar=0))


def _cliente(**overrides) -> ClienteBrevo:
    return ClienteBrevo(_settings(**overrides), http_client=httpx.Client(), espera=wait_none())


@respx.mock
def test_sends_html_email_with_excel_attachment():
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<abc@relay.brevo>"})
    )
    reporte = _reporte()

    resultado = _cliente().enviar(reporte, DEST)

    assert resultado.ok and resultado.http_status == 201
    assert resultado.message_id == "<abc@relay.brevo>"
    request = ruta.calls.last.request
    assert request.headers["api-key"] == API_KEY
    body = json.loads(request.content)
    assert body["sender"] == {"name": "Reporte de atenciones", "email": "reportes@clinica.com"}
    assert body["to"] == [{"email": d} for d in DEST]
    assert body["subject"] == reporte.asunto
    assert body["htmlContent"] == reporte.cuerpo_html
    (adjunto,) = body["attachment"]
    assert adjunto["name"] == "atenciones_2026-11-27.xlsx"
    assert base64.b64decode(adjunto["content"]) == reporte.adjunto_bytes


@respx.mock
def test_custom_sender_name():
    ruta = respx.post(BREVO_EMAIL_URL).mock(return_value=httpx.Response(201, json={}))
    _cliente(reporte_remitente_nombre="Clínica").enviar(_reporte(), DEST)
    assert json.loads(ruta.calls.last.request.content)["sender"]["name"] == "Clínica"


@respx.mock
def test_dry_run_never_calls_brevo():
    ruta = respx.post(BREVO_EMAIL_URL)
    resultado = ClienteBrevo(_settings(dry_run=True, brevo_api_key=None)).enviar(_reporte(), DEST)
    assert resultado.ok and resultado.dry_run
    assert not ruta.called


@respx.mock
@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_errors_are_retried(status):
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        side_effect=[httpx.Response(status), httpx.Response(201, json={})]
    )
    assert _cliente().enviar(_reporte(), DEST).ok
    assert ruta.call_count == 2


@respx.mock
def test_network_errors_exhaust_retries_and_fail():
    ruta = respx.post(BREVO_EMAIL_URL).mock(side_effect=httpx.ConnectError("down"))
    resultado = _cliente().enviar(_reporte(), DEST)
    assert not resultado.ok and "network" in resultado.error
    assert ruta.call_count == 4


@respx.mock
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "DMARC policy requires domain authentication"),
        (400, "not_enough_credits"),
        (401, "unauthorized"),
    ],
)
def test_permanent_errors_are_not_retried_and_report_code_only(status, code):
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(
            status, json={"code": code, "message": "sender reportes@clinica.com rejected"}
        )
    )
    resultado = _cliente().enviar(_reporte(), DEST)
    assert not resultado.ok and resultado.error == code and resultado.http_status == status
    assert ruta.call_count == 1


@respx.mock
def test_api_key_never_logged(caplog):
    respx.post(BREVO_EMAIL_URL).mock(return_value=httpx.Response(500))
    with caplog.at_level(logging.DEBUG):
        _cliente().enviar(_reporte(), DEST)
    assert API_KEY not in caplog.text


@pytest.mark.parametrize(
    "campo", ["brevo_api_key", "reporte_remitente_email", "reporte_destinatarios"]
)
def test_missing_settings_fail_at_startup_outside_dry_run(campo):
    valor = "" if campo == "reporte_destinatarios" else None
    with pytest.raises(CorreoConfigError) as exc:
        ClienteBrevo(_settings(**{campo: valor}))
    assert API_KEY not in str(exc.value)
