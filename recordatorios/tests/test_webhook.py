import hashlib
import hmac
import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base, make_session_factory
from app.models import Canal, EstadoRecordatorio, RecordatorioEnviado, TipoRecordatorio
from app.webhook import WebhookConfigError, create_app, firma_valida

APP_SECRET = "app-secret-for-tests"
VERIFY = "verify-token-for-tests"


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="sqlite://",
        meta_app_secret=APP_SECRET,
        meta_webhook_verify_token=VERIFY,
    )
    data.update(overrides)
    return Settings(_env_file=None, **data)


@pytest.fixture
def sessions():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


@pytest.fixture
def client(sessions):
    return TestClient(create_app(_settings(), sessions))


def _fila(sessions, estado=EstadoRecordatorio.SENT, wamid="wamid.1", canal=Canal.WHATSAPP):
    with sessions() as s:
        s.add(
            RecordatorioEnviado(
                cita_id="c1",
                tipo=TipoRecordatorio.H24,
                canal=canal,
                estado=estado,
                provider_message_id=wamid,
                telefono_hash="h",
            )
        )
        s.commit()


def _estado(sessions, wamid="wamid.1") -> RecordatorioEnviado:
    with sessions() as s:
        return s.scalars(
            select(RecordatorioEnviado).where(RecordatorioEnviado.provider_message_id == wamid)
        ).one()


def _payload(*statuses: dict) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA",
                "changes": [
                    {
                        "field": "messages",
                        "value": {"messaging_product": "whatsapp", "statuses": list(statuses)},
                    }
                ],
            }
        ],
    }


def _status(status: str, wamid="wamid.1", **extra) -> dict:
    return {"id": wamid, "status": status, "recipient_id": "573001234567", **extra}


def _post(client, payload, secret=APP_SECRET, firma=None):
    cuerpo = json.dumps(payload).encode()
    if firma is None:
        firma = "sha256=" + hmac.new(secret.encode(), cuerpo, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json"}
    if firma:
        headers["X-Hub-Signature-256"] = firma
    return client.post("/webhook", content=cuerpo, headers=headers)


# ---- verification --------------------------------------------------------


def test_verification_returns_challenge_with_valid_token(client):
    r = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "1158201444"},
    )
    assert r.status_code == 200 and r.text == "1158201444"


@pytest.mark.parametrize(
    "params",
    [
        {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"},
        {"hub.mode": "unsubscribe", "hub.verify_token": VERIFY, "hub.challenge": "1"},
        {},
    ],
    ids=["bad-token", "bad-mode", "missing"],
)
def test_verification_rejects_invalid_requests(client, params):
    assert client.get("/webhook", params=params).status_code == 403


# ---- signature -----------------------------------------------------------


def test_signature_helper():
    cuerpo = b'{"a":1}'
    buena = "sha256=" + hmac.new(b"s3cret", cuerpo, hashlib.sha256).hexdigest()
    assert firma_valida(cuerpo, buena, "s3cret")
    assert not firma_valida(cuerpo, buena, "other")
    assert not firma_valida(cuerpo, None, "s3cret")
    assert not firma_valida(cuerpo, buena.removeprefix("sha256="), "s3cret")


@pytest.mark.parametrize("firma", ["", "sha256=deadbeef"], ids=["missing", "wrong"])
def test_post_with_invalid_signature_is_rejected_and_ignored(client, sessions, firma):
    _fila(sessions)
    r = _post(client, _payload(_status("delivered")), firma=firma)
    assert r.status_code == 403
    assert _estado(sessions).estado is EstadoRecordatorio.SENT


def test_post_signed_with_other_secret_is_rejected(client):
    assert _post(client, _payload(), secret="not-the-secret").status_code == 403


def test_invalid_json_with_valid_signature_returns_400(client):
    cuerpo = b"not json"
    firma = "sha256=" + hmac.new(APP_SECRET.encode(), cuerpo, hashlib.sha256).hexdigest()
    r = client.post("/webhook", content=cuerpo, headers={"X-Hub-Signature-256": firma})
    assert r.status_code == 400


# ---- statuses ------------------------------------------------------------


@pytest.mark.parametrize(
    ("evento", "esperado"),
    [("delivered", EstadoRecordatorio.DELIVERED), ("read", EstadoRecordatorio.READ)],
)
def test_status_events_update_row(client, sessions, evento, esperado):
    _fila(sessions)
    assert _post(client, _payload(_status(evento))).status_code == 200
    assert _estado(sessions).estado is esperado


def test_out_of_order_and_duplicate_events_never_downgrade(client, sessions):
    _fila(sessions)
    _post(client, _payload(_status("read")))
    _post(client, _payload(_status("delivered"), _status("sent"), _status("read")))
    assert _estado(sessions).estado is EstadoRecordatorio.READ


def test_failed_event_records_error_and_alerts_without_full_phone(client, sessions, caplog):
    _fila(sessions)
    errores = [
        {
            "code": 131026,
            "title": "Message undeliverable",
            "error_data": {"details": "Message Undeliverable."},
        }
    ]
    with caplog.at_level(logging.INFO):
        _post(client, _payload(_status("failed", errors=errores)))
    fila = _estado(sessions)
    assert fila.estado is EstadoRecordatorio.FAILED
    assert (fila.error_codigo, fila.error_detalle) == ("131026", "Message Undeliverable.")
    assert "ALERT" in caplog.text and "whatsapp_failed_webhook" in caplog.text
    assert "3001234567" not in caplog.text


def test_duplicate_failed_event_alerts_once(client, sessions, caplog):
    _fila(sessions)
    with caplog.at_level(logging.ERROR):
        _post(client, _payload(_status("failed")))
        _post(client, _payload(_status("failed")))
    assert caplog.text.count("ALERT") == 1


def test_unknown_message_ids_are_ignored(client, sessions):
    _fila(sessions)
    assert _post(client, _payload(_status("delivered", wamid="wamid.bot"))).status_code == 200
    assert _estado(sessions).estado is EstadoRecordatorio.SENT


def test_sms_rows_are_not_touched_by_whatsapp_statuses(client, sessions):
    _fila(sessions, canal=Canal.SMS, wamid="12345")
    _post(client, _payload(_status("delivered", wamid="12345")))
    assert _estado(sessions, "12345").estado is EstadoRecordatorio.SENT


def test_incoming_messages_without_statuses_are_accepted(client):
    payload = _payload()
    payload["entry"][0]["changes"][0]["value"] = {"messages": [{"from": "573001234567"}]}
    assert _post(client, payload).status_code == 200


# ---- app -----------------------------------------------------------------


@pytest.mark.parametrize("campo", ["meta_app_secret", "meta_webhook_verify_token"])
def test_app_refuses_to_start_without_secrets(sessions, campo):
    with pytest.raises(WebhookConfigError):
        create_app(_settings(**{campo: None}), sessions)


def test_health_and_docs_are_available(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200
