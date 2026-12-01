"""Onurix SMS API client.

Docs: https://docs.onurix.com/sms/send_sms/ · errors: https://docs.onurix.com/errors/
    POST https://www.onurix.com/api/v1/sms/send   form: client, key, phone (57XXXXXXXXXX), sms
    GET  https://www.onurix.com/api/v1/balance        ?client=&key=
    GET  https://www.onurix.com/api/v1/messages-state ?client=&key=&id=
Errors come as {"error": <code>, "msg": "..."} with HTTP 400 (do not retry) or 520 (retry once).
The calling server IP must be registered in Onurix "Seguridad API" (errors 1004/1005).
"""

import logging
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.texto import enmascarar

logger = logging.getLogger(__name__)

BASE_URL = "https://www.onurix.com/api/v1"

# Documented codes worth a clear hint in logs (https://docs.onurix.com/errors/).
PISTAS = {
    "1003": "client or key invalid (after changing them, wait ~5 minutes)",
    "1004": "server IP not registered in Onurix 'Seguridad API'",
    "1005": "server IP registered but not approved yet",
    "1007": "invalid phone",
    "1008": "insufficient credits",
    "1061": "insufficient credits",
    "1010": "number blocked or in RNE (commercial messages)",
    "1015": "outside the allowed sending window (08:00-20:00)",
    "1077": "SMS signature not configured (CRC rules)",
    "1114": "message longer than 960 characters",
}


class OnurixConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResultadoSms:
    ok: bool
    dry_run: bool = False
    id: str | None = None  # root "id": use it to query the message state
    credits: float | None = None
    state: str | None = None
    http_status: int | None = None
    error: str | None = None


class ClienteOnurix:
    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._s = settings
        self._dry_run = settings.dry_run
        if not self._dry_run and not (settings.onurix_client and settings.onurix_key):
            raise OnurixConfigError("missing settings: ONURIX_CLIENT and/or ONURIX_KEY")
        self._http = http_client or httpx.Client(timeout=30.0)

    # ---- credentials -------------------------------------------------------

    def _auth(self) -> dict[str, str]:
        if not (self._s.onurix_client and self._s.onurix_key):
            raise OnurixConfigError("missing settings: ONURIX_CLIENT and/or ONURIX_KEY")
        return {"client": self._s.onurix_client, "key": self._s.onurix_key.get_secret_value()}

    # ---- API ---------------------------------------------------------------

    def enviar(self, telefono: str, mensaje: str, transaccional: bool = True) -> ResultadoSms:
        """Send one SMS. ``telefono`` must already be in Onurix format (57XXXXXXXXXX)."""
        if self._dry_run:
            logger.info("DRY_RUN sms not sent to=%s chars=%d", enmascarar(telefono), len(mensaje))
            return ResultadoSms(ok=True, dry_run=True)
        datos = {
            **self._auth(),
            "phone": telefono,
            "sms": mensaje,
            "is-transactional": "1" if transaccional else "0",
        }
        resultado = self._post("/sms/send", datos)
        if resultado.ok:
            logger.info(
                "sms sent to=%s id=%s state=%s", enmascarar(telefono), resultado.id, resultado.state
            )
        else:
            logger.error(
                "sms failed to=%s error=%s (%s)",
                enmascarar(telefono),
                resultado.error,
                PISTAS.get(resultado.error or "", "see docs.onurix.com/errors"),
            )
        return resultado

    def saldo(self) -> dict:
        """Raw balance response (read-only, sends nothing)."""
        respuesta = self._http.get(f"{BASE_URL}/balance", params=self._auth())
        return _json(respuesta)

    def estado(self, mensaje_id: str) -> dict:
        """Message state. The live API returns a one-item list (docs show an object)."""
        respuesta = self._http.get(
            f"{BASE_URL}/messages-state", params={**self._auth(), "id": mensaje_id}
        )
        cuerpo = _json(respuesta)
        crudo = cuerpo.get("raw")
        if isinstance(crudo, list):
            return crudo[0] if crudo and isinstance(crudo[0], dict) else {}
        return cuerpo

    # ---- internals -----------------------------------------------------------

    def _post(self, ruta: str, datos: dict[str, str]) -> ResultadoSms:
        ultimo: ResultadoSms | None = None
        for _ in range(2):  # docs: retry a 520 once, never a 400
            try:
                respuesta = self._http.post(f"{BASE_URL}{ruta}", data=datos)
            except httpx.TransportError as exc:
                ultimo = ResultadoSms(ok=False, error=f"network:{type(exc).__name__}")
                continue
            ultimo = _interpretar(respuesta)
            if ultimo.ok or respuesta.status_code != 520:
                return ultimo
        return ultimo


def _json(respuesta: httpx.Response) -> dict:
    try:
        cuerpo = respuesta.json()
    except ValueError:
        cuerpo = {}
    return cuerpo if isinstance(cuerpo, dict) else {"raw": cuerpo}


def _interpretar(respuesta: httpx.Response) -> ResultadoSms:
    cuerpo = _json(respuesta)
    if respuesta.status_code == 200 and "error" not in cuerpo and cuerpo.get("id"):
        data = cuerpo.get("data") if isinstance(cuerpo.get("data"), dict) else {}
        return ResultadoSms(
            ok=True,
            id=str(cuerpo["id"]),
            credits=data.get("credits"),
            state=data.get("state"),
            http_status=200,
        )
    codigo = cuerpo.get("error")
    return ResultadoSms(
        ok=False,
        http_status=respuesta.status_code,
        error=str(codigo) if codigo is not None else f"http_{respuesta.status_code}",
    )
