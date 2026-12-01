"""Brevo transactional SMS client.

POST https://api.brevo.com/v3/transactionalSMS/send   header: api-key
    body: {"sender", "recipient" (57XXXXXXXXXX), "content", "type": "transactional"}
    201 -> {"messageId": <long>, ...}
    400 -> {"code": "...", "message": "..."}  (e.g. not_enough_credits, invalid_parameter)
Docs: https://developers.brevo.com/reference/send-async-transactional-sms
The calling IP must be in Brevo "Authorised IPs" when IP blocking is on.
"""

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
from app.texto import enmascarar

logger = logging.getLogger(__name__)

SMS_URL = "https://api.brevo.com/v3/transactionalSMS/send"


class SmsConfigError(RuntimeError):
    pass


class _Transitorio(Exception):
    pass


@dataclass(frozen=True)
class ResultadoSms:
    ok: bool
    dry_run: bool = False
    message_id: str | None = None
    credits_used: float | None = None
    credits_left: float | None = None
    http_status: int | None = None
    error: str | None = None


def validar_config_sms(settings: Settings) -> None:
    faltantes = [
        nombre
        for nombre, valor in (
            ("BREVO_SMS_API_KEY", settings.brevo_sms_api_key),
            ("BREVO_SMS_SENDER", settings.brevo_sms_sender),
        )
        if not valor
    ]
    if faltantes:
        raise SmsConfigError(f"missing settings: {', '.join(faltantes)}")


def _codigo(respuesta: httpx.Response) -> str:
    """Error code only: Brevo messages can echo the phone number."""
    try:
        codigo = respuesta.json().get("code")
    except (ValueError, AttributeError):
        codigo = None
    return str(codigo or f"http_{respuesta.status_code}")


class ClienteSmsBrevo:
    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
        max_intentos: int = 3,
        espera: WaitBaseT | None = None,
    ) -> None:
        self._s = settings
        self._dry_run = settings.dry_run
        if not self._dry_run:
            validar_config_sms(settings)
        self._http = http_client or httpx.Client(timeout=30.0)
        self._max_intentos = max_intentos
        self._espera = espera or wait_exponential(multiplier=2, min=2, max=30)

    def enviar(self, telefono: str, mensaje: str) -> ResultadoSms:
        """Send one SMS. ``telefono`` must be in 57XXXXXXXXXX format."""
        if self._dry_run:
            logger.info("DRY_RUN sms not sent to=%s chars=%d", enmascarar(telefono), len(mensaje))
            return ResultadoSms(ok=True, dry_run=True)
        cuerpo = {
            "sender": self._s.brevo_sms_sender,
            "recipient": telefono,
            "content": mensaje,
            "type": "transactional",
        }
        try:
            for intento in Retrying(
                stop=stop_after_attempt(self._max_intentos),
                wait=self._espera,
                retry=retry_if_exception_type(_Transitorio),
            ):
                with intento:
                    resultado = self._enviar_una_vez(cuerpo)
        except RetryError as exc:
            resultado = ResultadoSms(ok=False, error=str(exc.last_attempt.exception()))
        if resultado.ok:
            logger.info(
                "sms sent to=%s message_id=%s credits_left=%s",
                enmascarar(telefono),
                resultado.message_id,
                resultado.credits_left,
            )
        else:
            logger.error(
                "sms failed to=%s status=%s error=%s",
                enmascarar(telefono),
                resultado.http_status,
                resultado.error,
            )
        return resultado

    def _enviar_una_vez(self, cuerpo: dict) -> ResultadoSms:
        try:
            respuesta = self._http.post(
                SMS_URL,
                json=cuerpo,
                headers={
                    "api-key": self._s.brevo_sms_api_key.get_secret_value(),
                    "accept": "application/json",
                },
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if respuesta.status_code == 429 or respuesta.status_code >= 500:
            raise _Transitorio(_codigo(respuesta))
        if not respuesta.is_success:
            return ResultadoSms(
                ok=False, http_status=respuesta.status_code, error=_codigo(respuesta)
            )
        try:
            datos = respuesta.json()
        except ValueError:
            datos = {}
        message_id = datos.get("messageId") if isinstance(datos, dict) else None
        return ResultadoSms(
            ok=True,
            http_status=respuesta.status_code,
            message_id=str(message_id) if message_id is not None else None,
            credits_used=datos.get("usedCredits") if isinstance(datos, dict) else None,
            credits_left=datos.get("remainingCredits") if isinstance(datos, dict) else None,
        )
