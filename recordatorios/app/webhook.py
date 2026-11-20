"""Meta WhatsApp webhook: verification and message status updates.

NOT ACTIVE: the Meta app's webhook URL currently points to the existing bot.
Do not change it until patient replies are handled (see spec).

Run locally:
    uvicorn --factory app.webhook:create_app --port 8000

- GET  /webhook  Meta verification handshake (hub.mode / hub.verify_token / hub.challenge)
- POST /webhook  validates X-Hub-Signature-256 with META_APP_SECRET, answers 200 at once
                 and applies `statuses` events in the background, idempotently.
"""

import hashlib
import hmac
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import BackgroundTasks, FastAPI, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import make_engine, make_session_factory
from app.models import Canal, EstadoRecordatorio, RecordatorioEnviado
from app.telefonos import enmascarar

logger = logging.getLogger(__name__)

# Statuses only move forward; late or duplicated events never downgrade a row.
_ORDEN = {
    EstadoRecordatorio.PENDING: 0,
    EstadoRecordatorio.SENT: 1,
    EstadoRecordatorio.DELIVERED: 2,
    EstadoRecordatorio.READ: 3,
}
_ESTADOS_META = {
    "sent": EstadoRecordatorio.SENT,
    "delivered": EstadoRecordatorio.DELIVERED,
    "read": EstadoRecordatorio.READ,
    "failed": EstadoRecordatorio.FAILED,
}


class WebhookConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class EventoEstado:
    message_id: str
    estado: EstadoRecordatorio
    recipient: str | None = None
    error_codigo: str | None = None
    error_detalle: str | None = None


def firma_valida(cuerpo: bytes, cabecera: str | None, app_secret: str) -> bool:
    if not cabecera or not cabecera.startswith("sha256="):
        return False
    esperada = hmac.new(app_secret.encode(), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada, cabecera.removeprefix("sha256="))


def extraer_estados(payload: dict) -> Iterator[EventoEstado]:
    """Yield status events from a WhatsApp Business Account webhook payload."""
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for status in value.get("statuses") or []:
                estado = _ESTADOS_META.get(status.get("status"))
                message_id = status.get("id")
                if estado is None or not message_id:
                    continue
                error = (status.get("errors") or [{}])[0]
                detalle = (error.get("error_data") or {}).get("details") or error.get("title")
                yield EventoEstado(
                    message_id=message_id,
                    estado=estado,
                    recipient=status.get("recipient_id"),
                    error_codigo=str(error["code"]) if error.get("code") is not None else None,
                    error_detalle=str(detalle)[:500] if detalle else None,
                )


def aplicar_evento(session: Session, evento: EventoEstado) -> bool:
    """Apply one status event. Returns True if the row changed."""
    fila = session.scalars(
        select(RecordatorioEnviado).where(
            RecordatorioEnviado.provider_message_id == evento.message_id,
            RecordatorioEnviado.canal == Canal.WHATSAPP,
        )
    ).one_or_none()
    if fila is None:
        # Messages sent by the existing bot share this number; they are not ours.
        logger.debug("status for unknown message ignored")
        return False

    actual = fila.estado
    if evento.estado is EstadoRecordatorio.FAILED:
        if actual in (EstadoRecordatorio.FAILED, EstadoRecordatorio.SKIPPED):
            return False
        fila.estado = EstadoRecordatorio.FAILED
        fila.error_codigo = evento.error_codigo
        fila.error_detalle = evento.error_detalle
        session.commit()
        logger.error(
            "ALERT reminder not delivered, manual follow-up required cita=%s tipo=%s "
            "motivo=whatsapp_failed_webhook wa_error=%s to=%s",
            fila.cita_id,
            fila.tipo,
            evento.error_codigo,
            enmascarar(evento.recipient),
        )
        return True

    if actual not in _ORDEN or _ORDEN[evento.estado] <= _ORDEN[actual]:
        return False  # duplicate, out of order, or row already terminal
    fila.estado = evento.estado
    session.commit()
    logger.info("status update cita=%s tipo=%s estado=%s", fila.cita_id, fila.tipo, evento.estado)
    return True


def procesar_payload(session_factory: sessionmaker[Session], payload: dict) -> int:
    cambios = 0
    with session_factory() as session:
        for evento in extraer_estados(payload):
            try:
                cambios += aplicar_evento(session, evento)
            except Exception:
                session.rollback()
                logger.exception("failed to apply status event")
    return cambios


def create_app(
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if settings.meta_app_secret is None or settings.meta_webhook_verify_token is None:
        raise WebhookConfigError("META_APP_SECRET and META_WEBHOOK_VERIFY_TOKEN are required")
    app_secret = settings.meta_app_secret.get_secret_value()
    verify_token = settings.meta_webhook_verify_token.get_secret_value()
    sessions = session_factory or make_session_factory(make_engine(settings.database_url))

    app = FastAPI(title="Recordatorios webhook", docs_url="/docs", redoc_url=None)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/webhook", response_class=PlainTextResponse)
    def verificar(
        mode: str | None = Query(None, alias="hub.mode"),
        token: str | None = Query(None, alias="hub.verify_token"),
        challenge: str | None = Query(None, alias="hub.challenge"),
    ) -> Response:
        if (
            mode == "subscribe"
            and token is not None
            and hmac.compare_digest(token, verify_token)
            and challenge
        ):
            return PlainTextResponse(challenge)
        return PlainTextResponse("forbidden", status_code=403)

    @app.post("/webhook")
    async def recibir(request: Request, tareas: BackgroundTasks) -> Response:
        cuerpo = await request.body()
        if not firma_valida(cuerpo, request.headers.get("X-Hub-Signature-256"), app_secret):
            logger.warning("webhook rejected: invalid signature")
            return Response(status_code=403)
        try:
            payload = json.loads(cuerpo)
        except ValueError:
            return Response(status_code=400)
        # Answer 200 right away; Meta retries slow or failed deliveries.
        tareas.add_task(procesar_payload, sessions, payload)
        return Response(status_code=200)

    return app
