"""Compact induced-demand SMS (GSM-7, one SMS of at most 160 characters) and Brevo SMS client.

Sent to patients without a valid email, or whose invitation email bounced: at most one SMS per
patient per calendar year; patients sharing a mobile get one family SMS.
"""

import logging
import re
import unicodedata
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

logger = logging.getLogger(__name__)

SMS_URL = "https://api.brevo.com/v3/transactionalSMS/send"
MAX_SMS = 160
TAG = "demanda-inducida"

# GSM 03.38 basic set. Any other character forces UCS-2 (70 chars per SMS).
_GSM7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_MOVIL_CO = re.compile(r"^3\d{9}$")

# {nombre}: first name + first surname in capitals; {wa}: wa.me link of AdrianaBOT
PLANTILLAS_SMS = {
    "primera_infancia": "IPS SISM: {nombre} tiene pendiente su Valoracion Integral del año. Agende gratis con AdrianaBOT 24/7: {wa} o en Cra 19 #26B-53",
    "infancia": "IPS SISM: {nombre} tiene pendiente su Valoracion Integral del año. Agende gratis con AdrianaBOT 24/7: {wa} o en Cra 19 #26B-53",
    "adolescencia": "IPS SISM: {nombre}, tu Valoracion Integral del año esta pendiente. Agenda gratis con AdrianaBOT 24/7: {wa} o en Cra 19 #26B-53",
    "juventud": "IPS SISM: {nombre}, regalate un chequeo este año. Agenda tu Valoracion Integral gratis con AdrianaBOT 24/7: {wa}",
    "adultez": "IPS SISM: {nombre}, prevenir es cuidarse. Agende su Valoracion Integral gratis con AdrianaBOT 24/7: {wa}",
    "vejez": "IPS SISM: {nombre}, le esperamos para su Valoracion Integral del año. Agende gratis con AdrianaBOT 24/7: {wa}",
}
PLANTILLA_FAMILIA = "IPS SISM: {n} personas de su familia tienen pendiente su Valoracion Integral del año. Agenden gratis con AdrianaBOT 24/7: {wa}"
_SIN_NOMBRE = {"primera_infancia": "SU HIJO O HIJA", "infancia": "SU HIJO O HIJA"}


def a_gsm7(texto: str) -> str:
    """'Valoración' -> 'Valoracion', keeps ñ/é; drops characters with no GSM-7 equivalent."""
    salida = []
    for ch in " ".join(texto.split()):
        if ch in _GSM7:
            salida.append(ch)
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        salida.append("".join(c for c in base if c in _GSM7))
    return "".join(salida)


def es_gsm7(texto: str) -> bool:
    return all(ch in _GSM7 for ch in texto)


def movil_co(telefono: str | None) -> str | None:
    """Colombian mobile as 57 + 10 digits (no "+"), or None if not a mobile."""
    digitos = re.sub(r"\D", "", telefono or "")
    if digitos.startswith("57") and len(digitos) == 12:
        digitos = digitos[2:]
    return f"57{digitos}" if _MOVIL_CO.match(digitos) else None


def enmascarar(telefono: str | None) -> str:
    digitos = re.sub(r"\D", "", telefono or "")
    return f"******{digitos[-4:]}" if len(digitos) > 4 else "****"


def mensaje_sms(curso: str, nombre: str, numero_whatsapp: str) -> str:
    """One-person SMS; the name is shortened if needed so it always fits one SMS."""
    base = PLANTILLAS_SMS[curso].replace("{wa}", f"wa.me/{numero_whatsapp}")
    nombre = a_gsm7(nombre).upper() or _SIN_NOMBRE.get(curso, "")
    if not nombre:  # no name on file: drop the vocative
        return a_gsm7(base.replace("{nombre}, ", "").replace("{nombre} ", ""))[:MAX_SMS]
    # measure with a 1-char name: an empty one would collapse two spaces into one
    espacio = MAX_SMS - len(a_gsm7(base.format(nombre="X"))) + 1
    return a_gsm7(base.format(nombre=nombre[: max(espacio, 0)].strip()))


def mensaje_sms_familia(n: int, numero_whatsapp: str) -> str:
    return a_gsm7(PLANTILLA_FAMILIA.format(n=n, wa=f"wa.me/{numero_whatsapp}"))


class SmsConfigError(RuntimeError):
    pass


class _Transitorio(Exception):
    pass


@dataclass(frozen=True)
class ResultadoSms:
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


class ClienteSms:
    """Brevo transactional SMS (POST /v3/transactionalSMS/send, header api-key)."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
        max_intentos: int = 3,
        espera: WaitBaseT | None = None,
    ) -> None:
        self._s = settings
        self._dry_run = settings.dry_run
        if not self._dry_run and not (settings.brevo_sms_api_key and settings.brevo_sms_sender):
            raise SmsConfigError("missing settings: BREVO_SMS_API_KEY and/or BREVO_SMS_SENDER")
        self._http = http_client or httpx.Client(timeout=30.0)
        self._max_intentos = max_intentos
        self._espera = espera or wait_exponential(multiplier=2, min=2, max=30)

    def enviar(self, telefono: str, mensaje: str) -> ResultadoSms:
        if self._dry_run:
            return ResultadoSms(ok=True, dry_run=True)
        cuerpo = {
            "sender": self._s.brevo_sms_sender,
            "recipient": telefono,
            "content": mensaje,
            "type": "transactional",
            "tag": TAG,
        }
        try:
            for intento in Retrying(
                stop=stop_after_attempt(self._max_intentos),
                wait=self._espera,
                retry=retry_if_exception_type(_Transitorio),
            ):
                with intento:
                    return self._enviar_una_vez(cuerpo)
        except RetryError as exc:
            return ResultadoSms(ok=False, error=str(exc.last_attempt.exception()))

    def _enviar_una_vez(self, cuerpo: dict) -> ResultadoSms:
        try:
            r = self._http.post(
                SMS_URL,
                json=cuerpo,
                headers={
                    "api-key": self._s.brevo_sms_api_key.get_secret_value(),
                    "accept": "application/json",
                },
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if r.status_code == 429 or r.status_code >= 500:
            raise _Transitorio(_codigo(r))
        if not r.is_success:
            return ResultadoSms(ok=False, http_status=r.status_code, error=_codigo(r))
        try:
            message_id = str(r.json().get("messageId") or "") or None
        except (ValueError, AttributeError):
            message_id = None
        return ResultadoSms(ok=True, http_status=r.status_code, message_id=message_id)
