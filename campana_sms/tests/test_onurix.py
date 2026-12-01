import logging
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.config import Settings
from app.onurix import BASE_URL, ClienteOnurix, OnurixConfigError
from app.texto import a_gsm7, enmascarar, es_gsm7, movil_onurix

KEY = "onurix-secret-key-should-never-leak"
SEND = f"{BASE_URL}/sms/send"
OK = {
    "id": "abc123",
    "status": 1,
    "data": {"id": "d1", "state": "Enviado", "credits": 1, "sms": "x", "phone": "573001234567"},
}


def _settings(**overrides) -> Settings:
    data = dict(dry_run=False, onurix_client="1234", onurix_key=KEY)
    data.update(overrides)
    return Settings(_env_file=None, **data)


def _cliente(**overrides) -> ClienteOnurix:
    return ClienteOnurix(_settings(**overrides), http_client=httpx.Client())


@respx.mock
def test_send_posts_form_data_and_returns_root_id():
    ruta = respx.post(SEND).mock(return_value=httpx.Response(200, json=OK))
    r = _cliente().enviar("573001234567", "Hola")
    assert r.ok and r.id == "abc123" and r.state == "Enviado" and r.credits == 1
    form = parse_qs(ruta.calls.last.request.content.decode())
    assert form == {
        "client": ["1234"],
        "key": [KEY],
        "phone": ["573001234567"],
        "sms": ["Hola"],
        "is-transactional": ["1"],
    }
    assert ruta.calls.last.request.headers["content-type"] == "application/x-www-form-urlencoded"


@respx.mock
def test_dry_run_never_calls_onurix():
    ruta = respx.post(SEND)
    r = ClienteOnurix(_settings(dry_run=True, onurix_key=None)).enviar("573001234567", "Hola")
    assert r.ok and r.dry_run and not ruta.called


@respx.mock
@pytest.mark.parametrize("codigo", [1004, 1007, 1008, 1015])
def test_400_errors_are_not_retried_and_return_code(codigo):
    ruta = respx.post(SEND).mock(
        return_value=httpx.Response(400, json={"error": codigo, "msg": "x"})
    )
    r = _cliente().enviar("573001234567", "Hola")
    assert not r.ok and r.error == str(codigo) and r.http_status == 400
    assert ruta.call_count == 1


@respx.mock
def test_520_is_retried_once():
    ruta = respx.post(SEND).mock(
        side_effect=[
            httpx.Response(520, json={"error": "5000", "msg": "x"}),
            httpx.Response(200, json=OK),
        ]
    )
    assert _cliente().enviar("573001234567", "Hola").ok
    assert ruta.call_count == 2


@respx.mock
def test_520_twice_fails_after_two_attempts():
    ruta = respx.post(SEND).mock(return_value=httpx.Response(520, json={"error": "5000"}))
    r = _cliente().enviar("573001234567", "Hola")
    assert not r.ok and r.error == "5000" and ruta.call_count == 2


@respx.mock
def test_balance_and_state_are_get_with_credentials():
    saldo = respx.get(f"{BASE_URL}/balance").mock(
        return_value=httpx.Response(200, json={"status": 0})
    )
    estado = respx.get(f"{BASE_URL}/messages-state").mock(
        return_value=httpx.Response(200, json={"state": "Entregado"})
    )
    cliente = _cliente()
    assert cliente.saldo() == {"status": 0}
    assert cliente.estado("abc123") == {"state": "Entregado"}
    assert parse_qs(saldo.calls.last.request.url.query.decode()) == {
        "client": ["1234"],
        "key": [KEY],
    }
    assert parse_qs(estado.calls.last.request.url.query.decode())["id"] == ["abc123"]


@respx.mock
def test_logs_never_contain_key_or_full_phone(caplog):
    respx.post(SEND).mock(return_value=httpx.Response(400, json={"error": 1004, "msg": "ip"}))
    with caplog.at_level(logging.DEBUG):
        _cliente().enviar("573001234567", "Hola")
    assert KEY not in caplog.text and "3001234567" not in caplog.text
    assert "Seguridad API" in caplog.text


@pytest.mark.parametrize("campo", ["onurix_client", "onurix_key"])
def test_missing_credentials_fail_outside_dry_run(campo):
    with pytest.raises(OnurixConfigError):
        ClienteOnurix(_settings(**{campo: None}))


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
def test_colombian_mobile_to_onurix_format(entrada, esperado):
    assert movil_onurix(entrada) == esperado


def test_gsm7_strips_unsupported_accents():
    texto = a_gsm7("Valoración  Integral\nde su Salud, Peñón")
    assert texto == "Valoracion Integral de su Salud, Peñon" and es_gsm7(texto)


def test_mask():
    assert enmascarar("573001234567") == "******4567"


@respx.mock
def test_state_unwraps_list_response_from_live_api():
    respx.get(f"{BASE_URL}/messages-state").mock(
        return_value=httpx.Response(200, json=[{"state": "Enviado", "id": "x", "credits": "1"}])
    )
    assert _cliente().estado("x") == {"state": "Enviado", "id": "x", "credits": "1"}
