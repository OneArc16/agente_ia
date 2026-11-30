"""Microsoft Graph mail client (app-only / client credentials).

Token:    POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token
Send:     POST https://graph.microsoft.com/v1.0/users/{sender}/sendMail  -> 202 Accepted
Docs:     https://learn.microsoft.com/en-us/graph/api/user-sendmail
Attachments sent inline in sendMail are limited to 3 MB.
"""

import base64
import logging
import time
from dataclasses import dataclass
from urllib.parse import quote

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
from app.reporte import XLSX_MIME, Reporte

logger = logging.getLogger(__name__)

LOGIN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SENDMAIL_URL = "https://graph.microsoft.com/v1.0/users/{remitente}/sendMail"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
MAX_ADJUNTO_BYTES = 3 * 1024 * 1024


class CorreoConfigError(RuntimeError):
    pass


class CorreoError(RuntimeError):
    """Permanent send failure (bad credentials, permissions, invalid request)."""


class _Transitorio(Exception):
    pass


@dataclass(frozen=True)
class ResultadoCorreo:
    ok: bool
    dry_run: bool = False
    http_status: int | None = None
    error: str | None = None


def validar_config_correo(settings: Settings) -> None:
    faltantes = [
        nombre
        for nombre, valor in (
            ("MS_TENANT_ID", settings.ms_tenant_id),
            ("MS_CLIENT_ID", settings.ms_client_id),
            ("MS_CLIENT_SECRET", settings.ms_client_secret),
            ("MS_REMITENTE", settings.ms_remitente),
            ("REPORTE_DESTINATARIOS", settings.destinatarios),
        )
        if not valor
    ]
    if faltantes:
        raise CorreoConfigError(f"missing settings: {', '.join(faltantes)}")


def construir_mensaje(reporte: Reporte, destinatarios: list[str]) -> dict:
    if len(reporte.adjunto_bytes) > MAX_ADJUNTO_BYTES:
        raise CorreoError(
            f"attachment is {len(reporte.adjunto_bytes)} bytes; sendMail allows up to 3 MB"
        )
    return {
        "message": {
            "subject": reporte.asunto,
            "body": {"contentType": "HTML", "content": reporte.cuerpo_html},
            "toRecipients": [{"emailAddress": {"address": d}} for d in destinatarios],
            "attachments": [
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": reporte.adjunto_nombre,
                    "contentType": XLSX_MIME,
                    "contentBytes": base64.b64encode(reporte.adjunto_bytes).decode("ascii"),
                }
            ],
        },
        "saveToSentItems": True,
    }


def _error_graph(respuesta: httpx.Response) -> str:
    """Error code only (Graph messages can echo addresses)."""
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return f"http_{respuesta.status_code}"
    error = cuerpo.get("error")
    if isinstance(error, dict):
        return str(error.get("code") or f"http_{respuesta.status_code}")
    return str(
        error or f"http_{respuesta.status_code}"
    )  # token endpoint: {"error": "invalid_client"}


class ClienteGraph:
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
        self._token: str | None = None
        self._token_expira = 0.0

    def enviar(self, reporte: Reporte, destinatarios: list[str]) -> ResultadoCorreo:
        mensaje = construir_mensaje(reporte, destinatarios)
        if self._dry_run:
            logger.info(
                "DRY_RUN email not sent: recipients=%d attachment_bytes=%d total=%d",
                len(destinatarios),
                len(reporte.adjunto_bytes),
                reporte.total,
            )
            return ResultadoCorreo(ok=True, dry_run=True)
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
        url = SENDMAIL_URL.format(remitente=quote(self._s.ms_remitente, safe="@"))
        try:
            respuesta = self._http.post(
                url, json=mensaje, headers={"Authorization": f"Bearer {self._obtener_token()}"}
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if respuesta.status_code == 401:
            self._token = None  # expired/revoked token: fetch a new one on retry
            raise _Transitorio("http_401")
        if respuesta.status_code == 429 or respuesta.status_code >= 500:
            raise _Transitorio(_error_graph(respuesta))
        if respuesta.is_success:
            return ResultadoCorreo(ok=True, http_status=respuesta.status_code)
        return ResultadoCorreo(
            ok=False, http_status=respuesta.status_code, error=_error_graph(respuesta)
        )

    def _obtener_token(self) -> str:
        if self._token and time.monotonic() < self._token_expira:
            return self._token
        try:
            respuesta = self._http.post(
                LOGIN_URL.format(tenant=self._s.ms_tenant_id),
                data={
                    "client_id": self._s.ms_client_id,
                    "client_secret": self._s.ms_client_secret.get_secret_value(),
                    "scope": GRAPH_SCOPE,
                    "grant_type": "client_credentials",
                },
            )
        except httpx.TransportError as exc:
            raise _Transitorio(f"network:{type(exc).__name__}") from None
        if respuesta.status_code == 429 or respuesta.status_code >= 500:
            raise _Transitorio(_error_graph(respuesta))
        if not respuesta.is_success:
            raise CorreoError(f"token request failed: {_error_graph(respuesta)}")
        cuerpo = respuesta.json()
        self._token = cuerpo["access_token"]
        self._token_expira = time.monotonic() + int(cuerpo.get("expires_in", 3600)) - 120
        return self._token
