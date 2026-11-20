"""Brevo transactional SMS client.

Reference: https://developers.brevo.com/reference/send-async-transactional-sms
POST https://api.brevo.com/v3/transactionalSMS/send  (header: api-key) -> 201 {"messageId": <long>}
"""

import logging
import unicodedata

import httpx
from tenacity.wait import WaitBaseT

from app.channels.comun import (
    ErrorTransitorio,
    ResultadoEnvio,
    es_transitorio_http,
    espera_por_defecto,
    post_con_reintentos,
    sin_datos_personales,
)
from app.config import Settings
from app.telefonos import enmascarar

logger = logging.getLogger(__name__)

BREVO_SMS_URL = "https://api.brevo.com/v3/transactionalSMS/send"
MAX_CARACTERES_SMS = 160

# GSM 03.38 basic character set. Anything outside it forces UCS-2 encoding,
# which drops the single-SMS limit from 160 to 70 characters.
_GSM7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)


class SmsConfigError(RuntimeError):
    pass


def a_gsm7(texto: str) -> str:
    """Map text to GSM-7 so one SMS fits 160 chars ('miércoles' keeps é, 'sábado' -> 'sabado')."""
    salida = []
    for ch in texto:
        if ch in _GSM7:
            salida.append(ch)
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        salida.append("".join(c for c in base if c in _GSM7) or "?")
    return "".join(salida)


def texto_recordatorio(fecha: str, hora: str, sede: str, telefono: str) -> str:
    """Spec text, GSM-7 only and at most 160 chars (the sede is truncated if needed)."""
    plantilla = "Recordatorio: cita el {fecha} {hora} en {sede}. Info: {telefono}."
    sin_sede = a_gsm7(plantilla.format(fecha=fecha, hora=hora, sede="", telefono=telefono))
    espacio = MAX_CARACTERES_SMS - len(sin_sede)
    sede_gsm = a_gsm7(" ".join(sede.split()))
    if len(sede_gsm) > espacio:
        sede_gsm = sede_gsm[: max(espacio, 0)].rstrip()
    texto = a_gsm7(plantilla.format(fecha=fecha, hora=hora, sede=sede_gsm, telefono=telefono))
    return texto[:MAX_CARACTERES_SMS]


class BrevoSmsClient:
    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
        max_intentos: int = 3,
        espera: WaitBaseT | None = None,
    ) -> None:
        validar_config_sms(settings)
        self._settings = settings
        self._dry_run = settings.dry_run
        self._http = http_client
        self._max_intentos = max_intentos
        self._espera = espera or espera_por_defecto()

    def construir_payload(self, to_e164: str, contenido: str) -> dict:
        return {
            "sender": self._settings.brevo_sms_sender,
            "recipient": to_e164.lstrip("+"),
            "content": contenido,
            "type": "transactional",
        }

    def enviar_sms(self, to_e164: str, contenido: str) -> ResultadoEnvio:
        payload = self.construir_payload(to_e164, contenido)
        destino = enmascarar(to_e164)
        if self._dry_run:
            logger.info("DRY_RUN sms to=%s chars=%d", destino, len(contenido))
            return ResultadoEnvio(ok=True, dry_run=True)

        resultado = post_con_reintentos(
            self._http,
            BREVO_SMS_URL,
            json=payload,
            headers={"api-key": self._settings.brevo_api_key.get_secret_value()},
            interpretar=self._interpretar,
            max_intentos=self._max_intentos,
            espera=self._espera,
        )
        if resultado.ok:
            logger.info("sms sent to=%s status=%s", destino, resultado.http_status)
        else:
            logger.warning(
                "sms failed to=%s status=%s code=%s",
                destino,
                resultado.http_status,
                resultado.error_codigo,
            )
        return resultado

    @staticmethod
    def _interpretar(respuesta: httpx.Response) -> ResultadoEnvio:
        try:
            cuerpo = respuesta.json()
        except ValueError:
            cuerpo = {}
        if respuesta.is_success:
            message_id = cuerpo.get("messageId")
            return ResultadoEnvio(
                ok=True,
                message_id=str(message_id) if message_id is not None else None,
                http_status=respuesta.status_code,
            )
        resultado = ResultadoEnvio(
            ok=False,
            http_status=respuesta.status_code,
            error_codigo=str(cuerpo.get("code") or f"http_{respuesta.status_code}"),
            error_detalle=sin_datos_personales(str(cuerpo.get("message") or "")) or None,
        )
        if es_transitorio_http(respuesta.status_code):
            raise ErrorTransitorio(resultado)
        return resultado


def validar_config_sms(settings: Settings) -> None:
    """Required whenever SMS is enabled (even in DRY_RUN), so misconfiguration fails at startup."""
    faltantes = [
        nombre
        for nombre, valor in (
            ("BREVO_API_KEY", settings.brevo_api_key),
            ("BREVO_SMS_SENDER", settings.brevo_sms_sender),
        )
        if not valor
    ]
    if faltantes:
        raise SmsConfigError(f"SMS_ENABLED=true but missing settings: {', '.join(faltantes)}")
