"""Induced-demand email content and Brevo transactional email client."""

import base64
import html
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
from app.vacunacion.esquema import Hito

logger = logging.getLogger(__name__)

BREVO_EVENTS_URL = "https://api.brevo.com/v3/smtp/statistics/events"
TIPOS_REBOTE = ("hardBounces", "softBounces", "blocked", "invalid")
BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
DIRECCION = "Cra 19 #26B-53, Los Naranjos"
HORARIO = "lunes a viernes de 8:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:00 p. m."

_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def fecha_larga(dia: date) -> str:
    return f"{_DIAS[dia.weekday()]} {dia.day} de {_MESES[dia.month - 1]}"


@dataclass(frozen=True)
class Correo:
    asunto: str
    html: str
    texto: str
    adjuntos: tuple[tuple[str, bytes], ...] = ()  # (file name, content)


def _banner(url: str | None, alt: str) -> str:
    """Hosted banner image (data: URIs and attachments are blocked or shown as files)."""
    if not url:
        return ""
    return (
        f'<img src="{html.escape(url, quote=True)}" alt="{html.escape(alt, quote=True)}" width="600" '
        'style="display:block;width:100%;max-width:600px;height:auto;border:0">'
    )


def construir_correo(
    nombre: str,
    hito: Hito,
    fecha_hito: date,
    cabecera_url: str | None = None,
    pie_url: str | None = None,
    enlace_reporte: str | None = None,
) -> Correo:
    quien = nombre or "su niño o niña"
    pregunta = f"¿No conoce a {nombre}?" if nombre else "¿Este correo no es para usted?"
    e = html.escape
    asunto = f"{quien}: sus vacunas de los {hito.edad} - IPS SISM"
    filas = "".join(
        f'<tr><td style="padding:6px 10px;border:1px solid #d9e2ec"><b>{e(v.nombre)}</b><br>'
        f'<span style="color:#52606d">{e(v.dosis)}</span></td>'
        f'<td style="padding:6px 10px;border:1px solid #d9e2ec">{e(v.protege_de)}</td></tr>'
        for v in hito.vacunas
    )
    cabecera = _banner(
        cabecera_url, "IPS SISM - Programa Ampliado de Inmunizaciones. Vacunar es proteger"
    )
    pie = _banner(
        pie_url,
        "IPS SISM - Cra 19 #26B-53, Los Naranjos - Programa Ampliado de Inmunizaciones (PAI)",
    )
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#1f2933;max-width:600px">
{cabecera}
<div style="padding:0 8px">
<p>Hola, familia de <b>{e(quien)}</b>:</p>
<p>En <b>IPS SISM</b> queremos acompañar el crecimiento sano de {e(quien)}. El <b>{e(fecha_larga(fecha_hito))}</b>
cumple <b>{e(hito.edad)}</b> y, según el esquema nacional de vacunación (PAI), le corresponden estas vacunas:</p>
<table style="border-collapse:collapse;width:100%;margin:8px 0 14px">
<tr><th style="padding:6px 10px;border:1px solid #d9e2ec;background:#1f4e78;color:#fff;text-align:left">Vacuna</th>
<th style="padding:6px 10px;border:1px solid #d9e2ec;background:#1f4e78;color:#fff;text-align:left">Lo protege de</th></tr>
{filas}</table>
{f'<p style="background:#fff8e1;border-left:4px solid #f0b429;padding:8px 12px">{e(hito.nota.format(quien=quien))}</p>' if hito.nota else ""}
<p><b>Las vacunas son gratuitas</b> y son la forma más segura de proteger la salud de {e(quien)} frente a
enfermedades graves, hoy y en el futuro. Aplicarlas a tiempo evita complicaciones, hospitalizaciones y
contagios a otros niños de la familia.</p>
<p><b>Le esperamos en IPS SISM: {e(DIRECCION)}.</b><br>
<b>Horario de vacunación:</b> {e(HORARIO)}.<br>
Recuerde traer el <b>carnet de vacunación</b> y el <b>documento de identidad</b> del niño o niña.</p>
<p style="color:#52606d;font-size:13px">Si ya recibió estas vacunas, puede ignorar este mensaje y traer el
carnet en su próxima visita para mantener su registro al día.</p>
{f'<div style="margin:18px 0;padding:12px 14px;border:1px solid #f3c2c8;background:#fff5f6;border-radius:8px;font-size:14px">{e(pregunta)} <a href="{e(enlace_reporte, quote=True)}" style="color:#c8102e;font-weight:bold">Dé clic aquí</a> para cancelar el envío de los próximos recordatorios de vacunación a este correo.</div>' if enlace_reporte else ""}
<p style="color:#9aa5b1;font-size:12px">IPS SISM · Programa Ampliado de Inmunizaciones (PAI). Este correo se
envía a los afiliados de nuestra IPS para recordar el esquema de vacunación.</p>
</div>
{pie}
</div>"""
    texto = (
        f"Hola, familia de {quien}.\n"
        f"El {fecha_larga(fecha_hito)} cumple {hito.edad} y le corresponden estas vacunas:\n"
        + "".join(f"- {v.nombre} ({v.dosis}): protege de {v.protege_de}.\n" for v in hito.vacunas)
        + (f"{hito.nota.format(quien=quien)}\n" if hito.nota else "")
        + "Las vacunas son gratuitas y protegen su salud de enfermedades graves, hoy y en el futuro.\n"
        f"Le esperamos en IPS SISM, {DIRECCION}.\n"
        f"Horario de vacunación: {HORARIO}.\n"
        "Traiga el carnet de vacunación y el documento.\n"
        "Si ya recibió estas vacunas, puede ignorar este mensaje."
        + (
            f"\n{pregunta} Dé clic aquí para cancelar el envío de los próximos recordatorios: {enlace_reporte}"
            if enlace_reporte
            else ""
        )
    )
    return Correo(asunto, cuerpo, texto)


# ---- Brevo client -------------------------------------------------------------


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


class ClienteCorreoBrevo:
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
            "tags": ["vacunacion"],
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

    def rebotes(self, desde: date, hasta: date) -> list[tuple[str, str]] | None:
        """(messageId, bounce type) of vaccination emails between two dates.

        None when Brevo cannot be read (no API key, HTTP or network error).
        """
        if not self._s.brevo_email_api_key:
            return None
        salida: list[tuple[str, str]] = []
        for tipo in TIPOS_REBOTE:
            try:
                r = self._http.get(
                    BREVO_EVENTS_URL,
                    params={
                        "tags": "vacunacion",
                        "event": tipo,
                        "startDate": desde.isoformat(),
                        "endDate": hasta.isoformat(),
                        "limit": 2500,
                    },
                    headers={
                        "api-key": self._s.brevo_email_api_key.get_secret_value(),
                        "accept": "application/json",
                    },
                )
                if not r.is_success:
                    logger.warning("brevo bounces unavailable: %s", _codigo(r))
                    return None
                eventos = r.json().get("events") or []
            except (httpx.TransportError, ValueError, AttributeError):
                return None
            salida += [(e["messageId"], tipo) for e in eventos if e.get("messageId")]
        return salida
