"""Brevo transactional email client (POST /v3/smtp/email, header api-key)."""

import base64
import logging
from dataclasses import dataclass
from datetime import date

import httpx
from tenacity import (
    RetryError,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from tenacity.wait import WaitBaseT

from app.config import Settings
from app.mensajes import Correo

logger = logging.getLogger(__name__)

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_EVENTS_URL = "https://api.brevo.com/v3/smtp/statistics/events"
BREVO_AGGREGATED_URL = "https://api.brevo.com/v3/smtp/statistics/aggregatedReport"
TAG = "demanda-inducida"
TIPOS_REBOTE = ("hardBounces", "softBounces", "blocked", "invalid")


class CorreoConfigError(RuntimeError):
    pass


class _Transitorio(Exception):
    pass


@dataclass(frozen=True)
class ResultadoCorreo:
    ok: bool
    dry_run: bool = False
    message_id: str | None = None
    http_status: int | None = None
    error: str | None = None


def _codigo(respuesta: httpx.Response) -> str:
    try:
        codigo = respuesta.json().get("code")
    except (ValueError, AttributeError):
        codigo = None
    return str(codigo or f"http_{respuesta.status_code}")


class ClienteBrevo:
    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
        max_intentos: int = 3,
        espera: WaitBaseT | None = None,
    ) -> None:
        self._s = settings
        self._dry_run = settings.dry_run
        if not self._dry_run and not (settings.brevo_email_api_key and settings.email_remitente):
            raise CorreoConfigError("missing settings: BREVO_EMAIL_API_KEY and/or EMAIL_REMITENTE")
        self._http = http_client or httpx.Client(timeout=30.0)
        self._max_intentos = max_intentos
        self._espera = espera or wait_exponential(multiplier=2, min=2, max=30)

    def enviar(self, destino: str | list[str], correo: Correo) -> ResultadoCorreo:
        if self._dry_run:
            return ResultadoCorreo(ok=True, dry_run=True)
        cuerpo = {
            "sender": {"name": self._s.email_remitente_nombre, "email": self._s.email_remitente},
            "to": [{"email": d} for d in ([destino] if isinstance(destino, str) else destino)],
            "subject": correo.asunto,
            "htmlContent": correo.html,
            "textContent": correo.texto,
            "tags": [TAG],
        }
        if correo.adjuntos:
            cuerpo["attachment"] = [
                {"name": nombre, "content": base64.b64encode(contenido).decode("ascii")}
                for nombre, contenido in correo.adjuntos
            ]
        try:
            for intento in Retrying(
                stop=stop_after_attempt(self._max_intentos),
                wait=self._espera,
                retry=retry_if_exception_type(_Transitorio),
            ):
                with intento:
                    return self._enviar_una_vez(cuerpo)
        except RetryError as exc:
            return ResultadoCorreo(ok=False, error=str(exc.last_attempt.exception()))

    def _enviar_una_vez(self, cuerpo: dict) -> ResultadoCorreo:
        try:
            r = self._http.post(
                BREVO_EMAIL_URL,
                json=cuerpo,
                headers={
                    "api-key": self._s.brevo_email_api_key.get_secret_value(),
                    "accept": "application/json",
                },
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if r.status_code == 429 or r.status_code >= 500:
            raise _Transitorio(_codigo(r))
        if not r.is_success:
            return ResultadoCorreo(ok=False, http_status=r.status_code, error=_codigo(r))
        try:
            message_id = r.json().get("messageId")
        except (ValueError, AttributeError):
            message_id = None
        return ResultadoCorreo(ok=True, http_status=r.status_code, message_id=message_id)

    def _leer(self, url: str, params: dict) -> dict | None:
        """GET a Brevo statistics endpoint; None when unavailable (no key, HTTP/network error)."""
        if not self._s.brevo_email_api_key:
            return None
        try:
            r = self._http.get(
                url,
                params=params,
                headers={
                    "api-key": self._s.brevo_email_api_key.get_secret_value(),
                    "accept": "application/json",
                },
            )
        except httpx.TransportError:
            return None
        if not r.is_success:
            logger.warning("brevo statistics unavailable: %s", _codigo(r))
            return None
        try:
            datos = r.json()
        except ValueError:
            return None
        return datos if isinstance(datos, dict) else None

    def estadisticas(self, desde: date, hasta: date) -> dict | None:
        """Aggregated counters of this campaign's tag (uniqueOpens, uniqueClicks, ...)."""
        return self._leer(
            BREVO_AGGREGATED_URL,
            {"startDate": desde.isoformat(), "endDate": hasta.isoformat(), "tag": TAG},
        )

    def eventos(self, message_id: str, desde: date, hasta: date) -> set[str] | None:
        """Event names Brevo recorded for one message (opened, clicks, delivered, ...).

        None when they cannot be read: callers must treat that as "unknown", never as "opened".
        """
        datos = self._leer(
            BREVO_EVENTS_URL,
            {
                "messageId": message_id,
                "startDate": desde.isoformat(),
                "endDate": hasta.isoformat(),
                "limit": 100,
            },
        )
        if datos is None:
            return None
        eventos = datos.get("events") or []
        return {e.get("event") for e in eventos if isinstance(e, dict) and e.get("event")}

    def rebotes(self, desde: date, hasta: date) -> list[tuple[str, str]] | None:
        """(messageId, bounce type) of this campaign's emails; None if Brevo can't be read."""
        salida: list[tuple[str, str]] = []
        for tipo in TIPOS_REBOTE:
            datos = self._leer(
                BREVO_EVENTS_URL,
                {
                    "tags": TAG,
                    "event": tipo,
                    "startDate": desde.isoformat(),
                    "endDate": hasta.isoformat(),
                    "limit": 2500,
                },
            )
            if datos is None:
                return None
            eventos = datos.get("events") or []
            salida += [
                (e["messageId"], tipo)
                for e in eventos
                if isinstance(e, dict) and e.get("messageId")
            ]
        return salida
