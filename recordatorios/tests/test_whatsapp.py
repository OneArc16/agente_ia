import logging

import httpx
import pytest
import respx
from tenacity import wait_none

from app.channels.whatsapp import WhatsAppClient, WhatsAppConfigError
from app.config import Settings

TOKEN = "EAAG-test-token-should-never-leak"
URL = "https://graph.facebook.com/v23.0/123456/messages"
TO = "+573001234567"
PARAMS = ["Ana", "jueves 19 de noviembre", "3:30 p. m.", "Sede Centro", "6050000000"]


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="sqlite://",
        dry_run=False,
        meta_access_token=TOKEN,
        meta_phone_number_id="123456",
        graph_api_version="v23.0",
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _client(**overrides) -> WhatsAppClient:
    return WhatsAppClient(_settings(**overrides), http_client=httpx.Client(), espera=wait_none())


def _meta_error(code: int, status: int = 400) -> httpx.Response:
    return httpx.Response(
        status,
        json={"error": {"message": "err", "code": code, "error_data": {"details": "detail"}}},
    )


@respx.mock
def test_success_returns_wamid_and_sends_spec_payload():
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.ABC"}]})
    )
    resultado = _client().enviar_plantilla(TO, PARAMS)

    assert resultado.ok and resultado.message_id == "wamid.ABC" and resultado.http_status == 200
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    body = httpx.Response(200, content=request.content).json()
    assert body["to"] == "573001234567"
    assert body["type"] == "template"
    assert body["template"]["name"] == "recordatorio_cita"
    assert body["template"]["language"] == {"code": "es"}
    texts = [p["text"] for p in body["template"]["components"][0]["parameters"]]
    assert texts == PARAMS


@respx.mock
def test_dry_run_never_calls_meta():
    route = respx.post(URL)
    settings = _settings(dry_run=True, meta_access_token=None, graph_api_version=None)
    resultado = WhatsAppClient(settings).enviar_plantilla(TO, PARAMS)
    assert resultado.ok and resultado.dry_run and resultado.message_id is None
    assert not route.called


@respx.mock
@pytest.mark.parametrize(
    "primera",
    [httpx.Response(500), httpx.Response(429), _meta_error(130429)],
    ids=["5xx", "http-429", "meta-130429"],
)
def test_transient_errors_are_retried(primera):
    route = respx.post(URL).mock(
        side_effect=[primera, httpx.Response(200, json={"messages": [{"id": "wamid.OK"}]})]
    )
    resultado = _client().enviar_plantilla(TO, PARAMS)
    assert resultado.ok and resultado.message_id == "wamid.OK"
    assert route.call_count == 2


@respx.mock
def test_network_errors_are_retried_up_to_max_then_fail():
    route = respx.post(URL).mock(side_effect=httpx.ConnectError("boom"))
    resultado = _client().enviar_plantilla(TO, PARAMS)
    assert not resultado.ok and resultado.error_codigo == "network"
    assert route.call_count == 3


@respx.mock
def test_permanent_error_is_not_retried():
    route = respx.post(URL).mock(return_value=_meta_error(131026))
    resultado = _client().enviar_plantilla(TO, PARAMS)
    assert not resultado.ok
    assert resultado.error_codigo == "131026" and resultado.http_status == 400
    assert route.call_count == 1


@respx.mock
def test_error_detail_strips_phone_numbers():
    respx.post(URL).mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 100, "message": "Invalid recipient 573001234567"}}
        )
    )
    resultado = _client().enviar_plantilla(TO, PARAMS)
    assert "3001234567" not in (resultado.error_detalle or "")


@respx.mock
def test_logs_never_contain_token_or_full_phone(caplog):
    respx.post(URL).mock(return_value=_meta_error(131026))
    with caplog.at_level(logging.DEBUG):
        _client().enviar_plantilla(TO, PARAMS)
        WhatsAppClient(_settings(dry_run=True)).enviar_plantilla(TO, PARAMS)
    assert TOKEN not in caplog.text
    assert "3001234567" not in caplog.text
    assert "+57******4567" in caplog.text


def test_params_are_sanitized_for_template_rules():
    payload = _client().construir_payload(TO, ["Ana\n  María\tPérez"])
    assert payload["template"]["components"][0]["parameters"][0]["text"] == "Ana María Pérez"


@pytest.mark.parametrize(
    "overrides",
    [{"meta_access_token": None}, {"graph_api_version": None}, {"graph_api_version": "23"}],
)
def test_missing_or_invalid_config_fails_fast_outside_dry_run(overrides):
    with pytest.raises(WhatsAppConfigError) as exc:
        WhatsAppClient(_settings(**overrides))
    assert TOKEN not in str(exc.value)
