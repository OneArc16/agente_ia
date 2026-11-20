"""Meta WhatsApp Cloud API client (template messages).

Reference: https://developers.facebook.com/docs/whatsapp/cloud-api/reference/messages/
Errors:    https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes
"""

import logging
import re
from collections.abc import Sequence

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

__all__ = ["ResultadoEnvio", "WhatsAppClient", "WhatsAppConfigError"]

logger = logging.getLogger(__name__)

GRAPH_BASE_URL = "https://graph.facebook.com"
_VERSION_RE = re.compile(r"^v\d+\.\d+$")

# Meta recommends handling errors by error code, not HTTP status.
# Transient: API unknown/temporarily unavailable, app/WABA/number throughput limits.
CODIGOS_TRANSITORIOS = frozenset({1, 2, 4, 80007, 130429, 133004})


class WhatsAppConfigError(RuntimeError):
    pass


def sanitizar_parametro(valor: str) -> str:
    """Template text params cannot contain newlines/tabs or long runs of spaces."""
    return " ".join(str(valor).split())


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
        self._espera = espera or espera_por_defecto()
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

        token = self._settings.meta_access_token.get_secret_value()
        resultado = post_con_reintentos(
            self._http,
            self._url(),
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            interpretar=self._interpretar,
            max_intentos=self._max_intentos,
            espera=self._espera,
        )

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
            error_detalle=sin_datos_personales(detalle) or None,
        )
        if codigo in CODIGOS_TRANSITORIOS or es_transitorio_http(respuesta.status_code):
            raise ErrorTransitorio(resultado)
        return resultado
