"""Shared pieces for provider clients: send result, transient errors and retries."""

import re
from collections.abc import Callable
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


@dataclass(frozen=True)
class ResultadoEnvio:
    ok: bool
    dry_run: bool = False
    message_id: str | None = None
    http_status: int | None = None
    error_codigo: str | None = None
    error_detalle: str | None = None


class ErrorTransitorio(Exception):
    """Raised for retryable failures (network, 429, 5xx, provider throttling)."""

    def __init__(self, resultado: ResultadoEnvio) -> None:
        super().__init__(resultado.error_codigo)
        self.resultado = resultado


def espera_por_defecto() -> WaitBaseT:
    return wait_exponential(multiplier=1, min=1, max=20)


def sin_datos_personales(texto: str) -> str:
    """Drop digit runs that could be phone numbers and cap length."""
    return re.sub(r"\d{7,}", "<num>", texto)[:500]


def post_con_reintentos(
    http: httpx.Client | None,
    url: str,
    *,
    json: dict,
    headers: dict[str, str],
    interpretar: Callable[[httpx.Response], ResultadoEnvio],
    max_intentos: int,
    espera: WaitBaseT,
) -> ResultadoEnvio:
    """POST with retries on transient errors only.

    ``interpretar`` must raise ErrorTransitorio for retryable responses.
    Returns the last result when retries are exhausted.
    """

    def _post() -> ResultadoEnvio:
        cliente = http or httpx.Client(timeout=15.0)
        try:
            respuesta = cliente.post(url, json=json, headers=headers)
        except httpx.TransportError as exc:
            raise ErrorTransitorio(
                ResultadoEnvio(ok=False, error_codigo="network", error_detalle=type(exc).__name__)
            ) from None
        finally:
            if http is None:
                cliente.close()
        return interpretar(respuesta)

    try:
        for intento in Retrying(
            stop=stop_after_attempt(max_intentos),
            wait=espera,
            retry=retry_if_exception_type(ErrorTransitorio),
            reraise=False,
        ):
            with intento:
                resultado = _post()
    except RetryError as exc:
        resultado = exc.last_attempt.exception().resultado
    return resultado


def es_transitorio_http(status: int) -> bool:
    return status == 429 or status >= 500
