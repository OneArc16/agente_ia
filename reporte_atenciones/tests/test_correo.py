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
from app.correo import (
    LOGIN_URL,
    MAX_ADJUNTO_BYTES,
    ClienteGraph,
    CorreoConfigError,
    CorreoError,
    construir_mensaje,
)
from app.reporte import Reporte, construir_reporte

SECRET = "graph-client-secret-should-never-leak"
TOKEN_URL = LOGIN_URL.format(tenant="tenant-1")
SEND_URL = "https://graph.microsoft.com/v1.0/users/reportes@clinica.com/sendMail"
DEST = ["a@clinica.com", "b@clinica.com"]


def _settings(**overrides) -> Settings:
    data = dict(
        atenciones_database_url="sqlite://",
        dry_run=False,
        ms_tenant_id="tenant-1",
        ms_client_id="client-1",
        ms_client_secret=SECRET,
        ms_remitente="reportes@clinica.com",
        reporte_destinatarios=",".join(DEST),
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _reporte() -> Reporte:
    return construir_reporte(DatosDia(date(2026, 11, 27), [], activadas_sin_cerrar=0))


def _cliente(**overrides) -> ClienteGraph:
    return ClienteGraph(_settings(**overrides), http_client=httpx.Client(), espera=wait_none())


def _token_ok():
    return respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "tok-abc", "expires_in": 3599})
    )


@respx.mock
def test_sends_html_message_with_excel_attachment_via_graph():
    token = _token_ok()
    envio = respx.post(SEND_URL).mock(return_value=httpx.Response(202))
    reporte = _reporte()

    resultado = _cliente().enviar(reporte, DEST)

    assert resultado.ok and resultado.http_status == 202
    form = dict(x.split("=", 1) for x in token.calls.last.request.content.decode().split("&"))
    assert form["grant_type"] == "client_credentials"
    assert form["scope"] == "https%3A%2F%2Fgraph.microsoft.com%2F.default"
    request = envio.calls.last.request
    assert request.headers["Authorization"] == "Bearer tok-abc"
    msg = json.loads(request.content)["message"]
    assert msg["subject"] == reporte.asunto
    assert msg["body"]["contentType"] == "HTML"
    assert [r["emailAddress"]["address"] for r in msg["toRecipients"]] == DEST
    (adjunto,) = msg["attachments"]
    assert adjunto["name"] == "atenciones_2026-11-27.xlsx"
    assert base64.b64decode(adjunto["contentBytes"]) == reporte.adjunto_bytes


@respx.mock
def test_token_is_reused_between_sends():
    token = _token_ok()
    respx.post(SEND_URL).mock(return_value=httpx.Response(202))
    cliente = _cliente()
    cliente.enviar(_reporte(), DEST)
    cliente.enviar(_reporte(), DEST)
    assert token.call_count == 1


@respx.mock
def test_dry_run_never_calls_microsoft():
    token, envio = respx.post(TOKEN_URL), respx.post(SEND_URL)
    resultado = ClienteGraph(_settings(dry_run=True, ms_client_secret=None)).enviar(
        _reporte(), DEST
    )
    assert resultado.ok and resultado.dry_run
    assert not token.called and not envio.called


@respx.mock
@pytest.mark.parametrize("status", [429, 503])
def test_transient_errors_are_retried(status):
    _token_ok()
    envio = respx.post(SEND_URL).mock(side_effect=[httpx.Response(status), httpx.Response(202)])
    assert _cliente().enviar(_reporte(), DEST).ok
    assert envio.call_count == 2


@respx.mock
def test_expired_token_is_refreshed_once():
    token = _token_ok()
    envio = respx.post(SEND_URL).mock(side_effect=[httpx.Response(401), httpx.Response(202)])
    assert _cliente().enviar(_reporte(), DEST).ok
    assert token.call_count == 2 and envio.call_count == 2


@respx.mock
def test_permission_error_is_not_retried_and_reports_code_only():
    _token_ok()
    envio = respx.post(SEND_URL).mock(
        return_value=httpx.Response(
            403,
            json={"error": {"code": "ErrorAccessDenied", "message": "Access denied a@clinica.com"}},
        )
    )
    resultado = _cliente().enviar(_reporte(), DEST)
    assert not resultado.ok and resultado.error == "ErrorAccessDenied"
    assert "a@clinica.com" not in resultado.error
    assert envio.call_count == 1


@respx.mock
def test_bad_credentials_raise_permanent_error():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(CorreoError, match="invalid_client"):
        _cliente().enviar(_reporte(), DEST)


@respx.mock
def test_network_errors_exhaust_retries_and_fail():
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("down"))
    resultado = _cliente().enviar(_reporte(), DEST)
    assert not resultado.ok and "network" in resultado.error


@respx.mock
def test_secret_and_token_never_logged(caplog):
    _token_ok()
    respx.post(SEND_URL).mock(return_value=httpx.Response(500))
    with caplog.at_level(logging.DEBUG):
        _cliente().enviar(_reporte(), DEST)
    assert SECRET not in caplog.text and "tok-abc" not in caplog.text


@pytest.mark.parametrize(
    "campo",
    ["ms_tenant_id", "ms_client_id", "ms_client_secret", "ms_remitente", "reporte_destinatarios"],
)
def test_missing_settings_fail_at_startup_outside_dry_run(campo):
    valor = "" if campo == "reporte_destinatarios" else None
    with pytest.raises(CorreoConfigError):
        ClienteGraph(_settings(**{campo: valor}))


def test_attachment_over_3mb_is_rejected():
    grande = Reporte("s", "<p></p>", "", "a.xlsx", b"x" * (MAX_ADJUNTO_BYTES + 1), 0)
    with pytest.raises(CorreoError):
        construir_mensaje(grande, DEST)
