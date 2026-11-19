"""Meta WhatsApp Cloud API client (template messages).

Reference: https://developers.facebook.com/docs/whatsapp/cloud-api/reference/messages/
Errors:    https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes
"""

import logging
import re
from collections.abc import Sequence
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
from app.telefonos import enmascarar

logger = logging.getLogger(__name__)

GRAPH_BASE_URL = "https://graph.facebook.com"
_VERSION_RE = re.compile(r"^v\d+\.\d+$")

# Meta recommends handling errors by error code, not HTTP status.
# Transient: API unknown/temporarily unavailable, app/WABA/number throughput limits.
CODIGOS_TRANSITORIOS = frozenset({1, 2, 4, 80007, 130429, 133004})


class WhatsAppConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResultadoEnvio:
    ok: bool
    dry_run: bool = False
    message_id: str | None = None
    http_status: int | None = None
    error_codigo: str | None = None
    error_detalle: str | None = None


class _ErrorTransitorio(Exception):
    def __init__(self, resultado: ResultadoEnvio) -> None:
        super().__init__(resultado.error_codigo)
        self.resultado = resultado


def sanitizar_parametro(valor: str) -> str:
    """Template text params cannot contain newlines/tabs or long runs of spaces."""
    return " ".join(str(valor).split())


def _sin_datos_personales(texto: str) -> str:
    """Drop digit runs that could be phone numbers and cap length."""
    return re.sub(r"\d{7,}", "<num>", texto)[:500]


class WhatsAppClient:
    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
        max_intentos: int = 3,
        espera: WaitBaseT | None = None,
    ) -> None:
        self._settings = settings
        self._dry_run = settings.dry_run
        self._http = http_client
        self._max_intentos = max_intentos
        self._espera = espera or wait_exponential(multiplier=1, min=1, max=20)
        if not self._dry_run:
            self._validar_config()

    def _validar_config(self) -> None:
        s = self._settings
        faltantes = [
            nombre
            for nombre, valor in (
                ("META_ACCESS_TOKEN", s.meta_access_token),
                ("META_PHONE_NUMBER_ID", s.meta_phone_number_id),
                ("GRAPH_API_VERSION", s.graph_api_version),
            )
            if not valor
        ]
        if faltantes:
            raise WhatsAppConfigError(f"missing settings: {', '.join(faltantes)}")
        if not _VERSION_RE.match(s.graph_api_version):
            raise WhatsAppConfigError("GRAPH_API_VERSION must look like 'v23.0'")

    def _url(self) -> str:
        s = self._settings
        return f"{GRAPH_BASE_URL}/{s.graph_api_version}/{s.meta_phone_number_id}/messages"

    def construir_payload(self, to_e164: str, parametros: Sequence[str]) -> dict:
        return {
            "messaging_product": "whatsapp",
            "to": to_e164.lstrip("+"),
            "type": "template",
            "template": {
                "name": self._settings.wa_template_name,
                "language": {"code": self._settings.wa_template_lang},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": sanitizar_parametro(p)} for p in parametros
                        ],
                    }
                ],
            },
        }

    def enviar_plantilla(self, to_e164: str, parametros: Sequence[str]) -> ResultadoEnvio:
        payload = self.construir_payload(to_e164, parametros)
        destino = enmascarar(to_e164)
        if self._dry_run:
            logger.info(
                "DRY_RUN whatsapp template=%s to=%s params=%d",
                self._settings.wa_template_name,
                destino,
                len(parametros),
            )
            return ResultadoEnvio(ok=True, dry_run=True)

        try:
            for intento in Retrying(
                stop=stop_after_attempt(self._max_intentos),
                wait=self._espera,
                retry=retry_if_exception_type(_ErrorTransitorio),
                reraise=False,
            ):
                with intento:
                    resultado = self._post(payload)
        except RetryError as exc:
            resultado = exc.last_attempt.exception().resultado

        if resultado.ok:
            logger.info("whatsapp sent to=%s status=%s", destino, resultado.http_status)
        else:
            logger.warning(
                "whatsapp failed to=%s status=%s code=%s",
                destino,
                resultado.http_status,
                resultado.error_codigo,
            )
        return resultado

    def _post(self, payload: dict) -> ResultadoEnvio:
        token = self._settings.meta_access_token.get_secret_value()
        headers = {"Authorization": f"Bearer {token}"}
        cliente = self._http or httpx.Client(timeout=15.0)
        try:
            respuesta = cliente.post(self._url(), json=payload, headers=headers)
        except httpx.TransportError as exc:
            raise _ErrorTransitorio(
                ResultadoEnvio(ok=False, error_codigo="network", error_detalle=type(exc).__name__)
            ) from None
        finally:
            if self._http is None:
                cliente.close()
        return self._interpretar(respuesta)

    def _interpretar(self, respuesta: httpx.Response) -> ResultadoEnvio:
        try:
            cuerpo = respuesta.json()
        except ValueError:
            cuerpo = {}

        if respuesta.is_success:
            mensajes = cuerpo.get("messages") or [{}]
            return ResultadoEnvio(
                ok=True, message_id=mensajes[0].get("id"), http_status=respuesta.status_code
            )

        error = cuerpo.get("error") or {}
        codigo = error.get("code")
        detalle = (error.get("error_data") or {}).get("details") or error.get("message") or ""
        resultado = ResultadoEnvio(
            ok=False,
            http_status=respuesta.status_code,
            error_codigo=str(codigo) if codigo is not None else f"http_{respuesta.status_code}",
            error_detalle=_sin_datos_personales(detalle) or None,
        )
        transitorio = (
            codigo in CODIGOS_TRANSITORIOS
            or respuesta.status_code == 429
            or respuesta.status_code >= 500
        )
        if transitorio:
            raise _ErrorTransitorio(resultado)
        return resultado
