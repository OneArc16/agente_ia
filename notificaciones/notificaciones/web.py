"""Public pages for the "this email is not for me" link.

    uvicorn --factory notificaciones.web:create_app --port 8090

GET  /r/{token}  confirmation page (mail scanners open links, so GET never registers anything)
POST /r/{token}  registers the report (idempotent) and suppresses that email for the patient
GET  /b/{token}  voluntary opt-out confirmation ("No deseo recibir más invitaciones")
POST /b/{token}  registers the opt-out for that address and campaign (idempotent)
GET  /           friendly landing (links that lost their path end up here)
GET  /static/sism-logo.png, /health
"""

import html
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from notificaciones.almacen import Almacen
from notificaciones.config import Settings, get_settings
from notificaciones.tokens import verificar

logger = logging.getLogger(__name__)

LOGO = Path(__file__).parent / "static" / "sism-logo.png"
# Palette of https://sism.com.co (styles.css: .btn-primary, .btn-secondary, .btn-tertiary, .btn-fourth)
PRIMARIO = "#2BB6D7"
PRIMARIO_HOVER = "#238CA5"
SECUNDARIO = "#2DD3CD"
SECUNDARIO_OSCURO = "#009A94"
CORAL = "#FF6969"
ACERO_OSCURO = "#295273"
TEXTO = "#303030"
CORREO_SIAU = "citasmedicas@sism.com.co"
WHATSAPP_ASESORES = "573205184998"  # shown as 320 518 4998

_ICONOS = {
    "pregunta": f'<svg viewBox="0 0 48 48" width="56" height="56" aria-hidden="true"><circle cx="24" cy="24" r="22" fill="{PRIMARIO}"/><path d="M14 17h20v14H14z" fill="none" stroke="#fff" stroke-width="2.4" stroke-linejoin="round"/><path d="M14 17l10 8 10-8" fill="none" stroke="#fff" stroke-width="2.4" stroke-linejoin="round"/></svg>',
    "ok": f'<svg viewBox="0 0 48 48" width="56" height="56" aria-hidden="true"><circle cx="24" cy="24" r="22" fill="{SECUNDARIO_OSCURO}"/><path d="M14 25l7 7 13-15" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    "error": f'<svg viewBox="0 0 48 48" width="56" height="56" aria-hidden="true"><circle cx="24" cy="24" r="22" fill="{CORAL}"/><path d="M24 13v14M24 33v1" stroke="#fff" stroke-width="3.6" stroke-linecap="round"/></svg>',
}


class ConfigError(RuntimeError):
    pass


def _pagina(titulo: str, cuerpo: str, icono: str) -> str:
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">
<title>{html.escape(titulo)} · IPS SISM</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:#F3FAFC;color:{TEXTO};min-height:100vh;display:flex;flex-direction:column}}
header{{background:#fff;padding:14px 20px;display:flex;justify-content:center;box-shadow:0 1px 6px rgba(0,0,0,.06)}}
header img{{height:56px;width:auto}}
.franja{{height:6px;background:linear-gradient(90deg,{PRIMARIO},{SECUNDARIO})}}
main{{flex:1;width:100%;max-width:560px;margin:28px auto;padding:0 16px}}
.tarjeta{{background:#fff;border-radius:16px;padding:28px 24px;box-shadow:0 6px 24px rgba(41,82,115,.12);text-align:center}}
h1{{font-size:22px;color:{ACERO_OSCURO};margin:14px 0 10px}}
p{{line-height:1.55;margin:10px 0;font-size:16px}}
.nota{{background:#EAFAF9;border-left:4px solid {SECUNDARIO};text-align:left;padding:10px 14px;border-radius:8px;font-size:14px}}
a{{color:{PRIMARIO_HOVER};font-weight:600}}
button{{width:100%;margin-top:18px;background:{PRIMARIO};color:#fff;border:0;border-radius:10px;padding:15px 18px;font-size:17px;font-weight:700;cursor:pointer;transition:background .15s}}
button:hover{{background:{PRIMARIO_HOVER}}} button:focus-visible{{outline:3px solid {ACERO_OSCURO};outline-offset:2px}}
small{{display:block;margin-top:14px;color:#636464;font-size:13px}}
.contacto{{margin-top:18px;font-size:14px}}
footer{{background:{ACERO_OSCURO};color:#fff;text-align:center;font-size:12px;padding:16px;line-height:1.6}}
footer a{{color:#fff}}
</style></head><body>
<header><img src="/static/sism-logo.png" alt="IPS SISM - Servicios Integrales de Salud del Magdalena. Su salud en buenas manos"></header>
<div class="franja"></div>
<main><div class="tarjeta">{_ICONOS[icono]}<h1>{html.escape(titulo)}</h1>{cuerpo}</div></main>
<footer><b>IPS SISM</b> · Servicios Integrales de Salud del Magdalena<br>Cra 19 #26B-53, Los Naranjos · <a href="mailto:{CORREO_SIAU}">{CORREO_SIAU}</a><br>WhatsApp asesores: <a href="https://wa.me/{WHATSAPP_ASESORES}" target="_blank" rel="noopener">320 518 4998</a></footer>
</body></html>"""


_INVALIDO = _pagina(
    "Enlace no válido",
    "<p>Este enlace no es válido o está incompleto.</p>"
    '<p class="nota">Si recibió un correo de IPS SISM que no es para usted, use el enlace '
    "<b>“Avísenos aquí”</b> que aparece al final de ese correo.</p>"
    f'<p class="contacto">O puede escribirnos al correo de Atención al Usuario: <a href="mailto:{CORREO_SIAU}">{CORREO_SIAU}</a><br>o al WhatsApp de nuestros asesores: <a href="https://wa.me/{WHATSAPP_ASESORES}" target="_blank" rel="noopener">320 518 4998</a></p>',
    "error",
)

_INICIO = _pagina(
    "IPS SISM",
    "<p>Esta página recibe los avisos de personas que recibieron un correo de IPS SISM que no "
    "les corresponde.</p>"
    '<p class="nota">Para avisarnos, use el enlace <b>“Avísenos aquí”</b> que aparece al final '
    "del correo que recibió.</p>"
    f'<p class="contacto">O puede escribirnos al correo de Atención al Usuario: <a href="mailto:{CORREO_SIAU}">{CORREO_SIAU}</a><br>o al WhatsApp de nuestros asesores: <a href="https://wa.me/{WHATSAPP_ASESORES}" target="_blank" rel="noopener">320 518 4998</a></p>',
    "pregunta",
)


def create_app(settings: Settings | None = None, almacen: Almacen | None = None) -> FastAPI:
    settings = settings or get_settings()
    if (
        not settings.notificaciones_secreto
        or len(settings.notificaciones_secreto.get_secret_value()) < 32
    ):
        raise ConfigError("NOTIFICACIONES_SECRETO is required (at least 32 characters)")
    secreto = settings.notificaciones_secreto.get_secret_value()
    store = almacen or Almacen(settings.notificaciones_db_path)
    app = FastAPI(title="IPS SISM notificaciones", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/static/sism-logo.png")
    def logo() -> FileResponse:
        return FileResponse(
            LOGO, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"}
        )

    @app.get("/", response_class=HTMLResponse)
    def inicio() -> HTMLResponse:
        return HTMLResponse(_INICIO)

    @app.get("/r/{token}", response_class=HTMLResponse)
    def confirmar(token: str) -> HTMLResponse:
        if verificar(token, secreto) is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        cuerpo = (
            "<p>Usted llegó aquí desde un correo de <b>IPS SISM</b>.</p>"
            "<p>Si el mensaje <b>no está dirigido a usted ni a una persona de su núcleo familiar</b>, confírmelo con el botón. "
            "Dejaremos de enviar estos correos a su dirección y nuestro equipo de "
            "<b>Atención al Usuario</b> corregirá el registro.</p>"
            f'<form method="post" action="/r/{html.escape(token, quote=True)}">'
            '<button type="submit">Confirmar: este correo no es para mí</button></form>'
            f'<p class="contacto">O puede escribirnos al correo de Atención al Usuario: <a href="mailto:{CORREO_SIAU}">{CORREO_SIAU}</a><br>o al WhatsApp de nuestros asesores: <a href="https://wa.me/{WHATSAPP_ASESORES}" target="_blank" rel="noopener">320 518 4998</a></p>'
            "<small>No le pediremos datos personales, contraseñas ni pagos.</small>"
        )
        return HTMLResponse(_pagina("¿Este correo no es para usted?", cuerpo, "pregunta"))

    @app.post("/r/{token}", response_class=HTMLResponse)
    def registrar(token: str) -> HTMLResponse:
        payload = verificar(token, secreto)
        if payload is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        nuevo = store.registrar(payload.id_usuario, payload.origen, payload.email_hash)
        logger.info("wrong-recipient report origen=%s new=%s", payload.origen, nuevo)
        cuerpo = (
            "<p>Gracias por avisarnos. <b>No volverá a recibir estos correos</b> en esta "
            "dirección.</p>"
            '<p class="nota">Nuestro equipo de Atención al Usuario revisará y corregirá el '
            "registro.</p>"
            "<small>Ya puede cerrar esta página.</small>"
        )
        return HTMLResponse(_pagina("Aviso recibido", cuerpo, "ok"))

    @app.get("/b/{token}", response_class=HTMLResponse)
    def confirmar_baja(token: str) -> HTMLResponse:
        if verificar(token, secreto) is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        cuerpo = (
            "<p>Usted llegó aquí desde una invitación de <b>IPS SISM</b>.</p>"
            "<p>Si confirma, <b>dejaremos de enviar estas invitaciones</b> a su correo. "
            "Seguirá recibiendo la atención de siempre en nuestra sede.</p>"
            f'<form method="post" action="/b/{html.escape(token, quote=True)}">'
            '<button type="submit">No deseo recibir más invitaciones</button></form>'
            f'<p class="contacto">Si cambia de opinión, escríbanos a <a href="mailto:{CORREO_SIAU}">{CORREO_SIAU}</a><br>o al WhatsApp de nuestros asesores: <a href="https://wa.me/{WHATSAPP_ASESORES}" target="_blank" rel="noopener">320 518 4998</a></p>'
            "<small>Sus datos se tratan conforme a la Ley 1581 de 2012.</small>"
        )
        return HTMLResponse(_pagina("¿Desea dejar de recibir invitaciones?", cuerpo, "pregunta"))

    @app.post("/b/{token}", response_class=HTMLResponse)
    def registrar_baja(token: str) -> HTMLResponse:
        payload = verificar(token, secreto)
        if payload is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        nuevo = store.registrar_baja(payload.email_hash, payload.origen)
        logger.info("opt-out origen=%s new=%s", payload.origen, nuevo)
        cuerpo = (
            "<p>Listo. <b>No volverá a recibir estas invitaciones</b> en esta dirección.</p>"
            '<p class="nota">Puede agendar su cita cuando lo desee con nuestros asesores.</p>'
            "<small>Ya puede cerrar esta página.</small>"
        )
        return HTMLResponse(_pagina("Solicitud recibida", cuerpo, "ok"))

    return app
