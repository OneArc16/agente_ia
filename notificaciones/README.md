# Notificaciones – "Este correo no es para mí"

Cada correo a pacientes (demanda inducida, vacunación) lleva al pie: *"¿Este correo no es para usted? Avísenos aquí"*.

1. El enlace lleva un **token firmado (HMAC-SHA256)** con el id interno del paciente, el origen y un hash corto del correo. **No contiene nombres, documentos ni correos** y no se puede falsificar.
2. `GET /r/{token}` muestra una página de confirmación. **Solo el botón (POST) registra el aviso**, porque los antivirus de correo abren los enlaces automáticamente.
3. Al confirmar: se guarda el aviso (una vez por paciente y correo) y **ese correo deja de recibir mensajes de ese paciente** en todos los procesos.
4. Días hábiles a las 8:00 a. m., SIAU recibe un Excel con los avisos nuevos (tipo y número de documento, paciente, correo reportado, campo en DNA Plus y si ya fue corregido) para **corregir la ficha en DNA Plus**. La base sigue siendo de solo lectura para el sistema.

### Baja voluntaria y tope entre campañas

- `GET /b/{token}` confirma y `POST /b/{token}` registra *"No deseo recibir más invitaciones"* (Ley 1581): **la dirección completa** deja de recibir esa campaña (hoy: demanda inducida). Vacunación no se ve afectada.
- Tabla `contactos`: cada envío real de cualquier campaña registra el hash del correo y la fecha. Demanda inducida no escribe a una dirección que ya recibió un correo de IPS SISM en los últimos 7 días (vacunación tiene prioridad).
- Demanda inducida trata un aviso de "no es para mí" como supresión de **toda la dirección** (el correo familiar lista a varios pacientes).

## Local

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env && chmod 600 .env      # NOTIFICACIONES_SECRETO, ...
.venv/bin/uvicorn --factory notificaciones.web:create_app --host 127.0.0.1 --port 8090
.venv/bin/python -m notificaciones.job --once   # lista para SIAU (DRY_RUN=true: no envía)
```

En `demanda_inducida/.env` y `campana_sms/.env`:

```
NOTIFICACIONES_URL=http://localhost:8090            # en producción: https://<subdominio>
NOTIFICACIONES_SECRETO=<el mismo>
NOTIFICACIONES_DB_PATH=/ruta/a/notificaciones/data/notificaciones.sqlite3
```

y en sus entornos: `.venv/bin/pip install -e ../notificaciones`.

## Producción (VPS)

Subdominio con HTTPS (Caddy o Nginx + Let's Encrypt) apuntando a uvicorn en `127.0.0.1:8090`; `NOTIFICACIONES_URL=https://<subdominio>`. El servicio web y los procesos deben usar el mismo archivo SQLite.
