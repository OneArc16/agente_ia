"""Public pages for the "this email is not for me" link.

    uvicorn --factory notificaciones.web:create_app --port 8090

GET  /r/{token}  confirmation page (mail scanners open links, so GET never registers anything)
POST /r/{token}  registers the report (idempotent) and suppresses that email for the patient
GET  /health
"""

import logging

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from notificaciones.almacen import Almacen
from notificaciones.config import Settings, get_settings
from notificaciones.tokens import verificar

logger = logging.getLogger(__name__)


class ConfigError(RuntimeError):
    pass


def _pagina(titulo: str, cuerpo: str) -> str:
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{titulo} - IPS SISM</title>
<style>
body{{margin:0;font-family:Segoe UI,Arial,sans-serif;background:#eef4fb;color:#1f2933}}
.top{{background:linear-gradient(90deg,#0b2a5b,#2f6fb3);color:#fff;padding:18px 20px;border-bottom:4px solid #c8102e}}
.top b{{font-size:20px}} .top span{{display:block;font-size:13px;opacity:.85}}
main{{max-width:560px;margin:24px auto;background:#fff;border-radius:12px;padding:24px;box-shadow:0 2px 10px #0001}}
h1{{font-size:21px;margin-top:0;color:#0b2a5b}} p{{line-height:1.5}}
button{{background:#c8102e;color:#fff;border:0;border-radius:8px;padding:13px 22px;font-size:16px;font-weight:bold;cursor:pointer}}
small{{color:#52606d}}
</style></head><body>
<div class="top"><b>IPS SISM</b><span>Servicios Integrales de Salud del Magdalena · Su salud en buenas manos</span></div>
<main><h1>{titulo}</h1>{cuerpo}</main></body></html>"""


_INVALIDO = _pagina(
    "Enlace no válido",
    "<p>Este enlace no es válido o está incompleto. Si recibió un correo de IPS SISM que no es "
    "para usted, puede escribirnos a nuestros canales de atención.</p>",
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

    @app.get("/r/{token}", response_class=HTMLResponse)
    def confirmar(token: str) -> HTMLResponse:
        if verificar(token, secreto) is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        cuerpo = (
            "<p>Recibimos su aviso desde un correo de <b>IPS SISM</b>. Si este mensaje no estaba "
            "dirigido a usted, confírmelo con el botón. Dejaremos de enviar estos correos a su "
            "dirección y nuestro equipo de atención al usuario actualizará el registro.</p>"
            f'<form method="post" action="/r/{token}"><button type="submit">'
            "Confirmar: este correo no es para mí</button></form>"
            "<p><small>No le pediremos datos personales ni contraseñas.</small></p>"
        )
        return HTMLResponse(_pagina("¿Este correo no es para usted?", cuerpo))

    @app.post("/r/{token}", response_class=HTMLResponse)
    def registrar(token: str) -> HTMLResponse:
        payload = verificar(token, secreto)
        if payload is None:
            return HTMLResponse(_INVALIDO, status_code=400)
        nuevo = store.registrar(payload.id_usuario, payload.origen, payload.email_hash)
        logger.info("wrong-recipient report origen=%s new=%s", payload.origen, nuevo)
        cuerpo = (
            "<p>Gracias por avisarnos. <b>No volverá a recibir estos correos</b> en esta "
            "dirección, y nuestro equipo de atención al usuario corregirá el registro.</p>"
            "<p><small>Ya puede cerrar esta página.</small></p>"
        )
        return HTMLResponse(_pagina("Aviso recibido", cuerpo))

    return app
