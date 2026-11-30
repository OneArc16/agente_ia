"""Brevo transactional email client.

POST https://api.brevo.com/v3/smtp/email   (header: api-key)  -> 201 {"messageId": "<...>"}
Docs: https://developers.brevo.com/reference/send-transac-email
The sender must be verified in Brevo (Senders, Domains & Dedicated IPs).
"""

import base64
import logging
from dataclasses import dataclass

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
from app.reporte import Reporte

logger = logging.getLogger(__name__)

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


class CorreoConfigError(RuntimeError):
    pass


class _Transitorio(Exception):
    pass


@dataclass(frozen=True)
class ResultadoCorreo:
    ok: bool
    dry_run: bool = False
    http_status: int | None = None
    message_id: str | None = None
    error: str | None = None


def validar_config_correo(settings: Settings) -> None:
    faltantes = [
        nombre
        for nombre, valor in (
            ("BREVO_API_KEY", settings.brevo_api_key),
            ("REPORTE_REMITENTE_EMAIL", settings.reporte_remitente_email),
            ("REPORTE_DESTINATARIOS", settings.destinatarios),
        )
        if not valor
    ]
    if faltantes:
        raise CorreoConfigError(f"missing settings: {', '.join(faltantes)}")


def construir_mensaje(settings: Settings, reporte: Reporte, destinatarios: list[str]) -> dict:
    return {
        "sender": {
            "name": settings.reporte_remitente_nombre,
            "email": settings.reporte_remitente_email,
        },
        "to": [{"email": d} for d in destinatarios],
        "subject": reporte.asunto,
        "htmlContent": reporte.cuerpo_html,
        "attachment": [
            {
                "name": reporte.adjunto_nombre,
                "content": base64.b64encode(reporte.adjunto_bytes).decode("ascii"),
            }
        ],
        "tags": ["reporte-atenciones"],
    }


def _codigo_error(respuesta: httpx.Response) -> str:
    """Error code only: Brevo messages can echo addresses."""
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
        max_intentos: int = 4,
        espera: WaitBaseT | None = None,
    ) -> None:
        self._s = settings
        self._dry_run = settings.dry_run
        if not self._dry_run:
            validar_config_correo(settings)
        self._http = http_client or httpx.Client(timeout=30.0)
        self._max_intentos = max_intentos
        self._espera = espera or wait_exponential(multiplier=2, min=2, max=60)

    def enviar(self, reporte: Reporte, destinatarios: list[str]) -> ResultadoCorreo:
        if self._dry_run:
            logger.info(
                "DRY_RUN email not sent: recipients=%d attachment_bytes=%d total=%d",
                len(destinatarios),
                len(reporte.adjunto_bytes),
                reporte.total,
            )
            return ResultadoCorreo(ok=True, dry_run=True)

        mensaje = construir_mensaje(self._s, reporte, destinatarios)
        try:
            for intento in Retrying(
                stop=stop_after_attempt(self._max_intentos),
                wait=self._espera,
                retry=retry_if_exception_type(_Transitorio),
            ):
                with intento:
                    resultado = self._enviar_una_vez(mensaje)
        except RetryError as exc:
            resultado = ResultadoCorreo(ok=False, error=str(exc.last_attempt.exception()))

        if resultado.ok:
            logger.info(
                "email sent recipients=%d status=%s", len(destinatarios), resultado.http_status
            )
        else:
            logger.error("email failed status=%s error=%s", resultado.http_status, resultado.error)
        return resultado

    def _enviar_una_vez(self, mensaje: dict) -> ResultadoCorreo:
        try:
            respuesta = self._http.post(
                BREVO_EMAIL_URL,
                json=mensaje,
                headers={
                    "api-key": self._s.brevo_api_key.get_secret_value(),
                    "accept": "application/json",
                },
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if respuesta.status_code == 429 or respuesta.status_code >= 500:
            raise _Transitorio(_codigo_error(respuesta))
        if respuesta.is_success:
            try:
                message_id = respuesta.json().get("messageId")
            except (ValueError, AttributeError):
                message_id = None
            return ResultadoCorreo(
                ok=True, http_status=respuesta.status_code, message_id=message_id
            )
        return ResultadoCorreo(
            ok=False, http_status=respuesta.status_code, error=_codigo_error(respuesta)
        )
