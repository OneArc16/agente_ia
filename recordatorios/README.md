# Recordatorios de citas (WhatsApp + SMS)

Job que cada 30 minutos busca las citas próximas y envía un recordatorio por WhatsApp (Meta Cloud API), con SMS por Brevo como respaldo. Es un proceso determinista, sin IA. Especificación completa: [`docs/recordatorios_citas_spec.md`](../docs/recordatorios_citas_spec.md).

> **Estado actual (Fase 1):** código completo y probado, **no desplegado**.
> - La fuente real de citas no está definida: solo existe una agenda de prueba (`AGENDA_BACKEND=stub`), que únicamente funciona con `DRY_RUN=true`.
> - SMS desactivado (`SMS_ENABLED=false`) hasta tener Brevo.
> - Webhook implementado pero **no configurado en Meta** (la URL sigue apuntando al bot existente).

## Inicio rápido (local, sin enviar nada)

Requisitos: Python 3.12+, Docker.

```bash
cd recordatorios
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env && chmod 600 .env      # completar valores; DRY_RUN=true
docker compose up -d                         # PostgreSQL local en el puerto 5433
.venv/bin/alembic upgrade head               # crear tablas
.venv/bin/python -m app.jobs --once          # una ejecución en modo simulación
```

Resultado esperado: un resumen en el log, sin envíos reales:

```
INFO run summary dry_run=True evaluadas=6 enviadas=3 omitidas=3 fallidas=0 ...
```

## Comandos

| Para qué | Comando (desde `recordatorios/`) |
|---|---|
| Job con scheduler (ahora y cada `JOB_INTERVAL_MINUTES`) | `.venv/bin/python -m app.jobs` |
| Una sola ejecución (para cron) | `.venv/bin/python -m app.jobs --once` |
| Probar la plantilla con **un** teléfono | `.venv/bin/python scripts/send_test_template.py --to 3001234567` |
| Webhook (documentación en `/docs`) | `.venv/bin/uvicorn --factory app.webhook:create_app --port 8000` |
| Migraciones | `.venv/bin/alembic upgrade head` |
| Tests y lint | `.venv/bin/pytest -q && .venv/bin/ruff check .` |

`DRY_RUN=true` (valor por defecto) registra lo que se enviaría sin llamar a Meta ni a Brevo y **no escribe en la base de datos**.

## Configuración

Todo se lee de variables de entorno (o de `.env`). Plantilla: [`.env.example`](.env.example).

| Variable | Obligatoria | Uso |
|---|---|---|
| `DATABASE_URL` | Siempre | PostgreSQL, p. ej. `postgresql+psycopg://user:pass@host:5432/db` |
| `DRY_RUN` | — | `true` por defecto. En `false` envía de verdad |
| `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `GRAPH_API_VERSION` | Si `DRY_RUN=false` | Envío por WhatsApp. Versión con formato `v23.0` (confirmar la vigente en Meta) |
| `META_WABA_ID` | — | Cuenta de WhatsApp Business (consulta de plantillas) |
| `WA_TEMPLATE_NAME`, `WA_TEMPLATE_LANG` | — | Plantilla aprobada (`recordatorio_cita`, `es`) |
| `TELEFONO_HASH_KEY` | Si `DRY_RUN=false` | Clave HMAC para guardar el teléfono como hash. **No cambiarla** después de usarla |
| `CLINICA_TELEFONO_CONTACTO` | Si `DRY_RUN=false` | Teléfono que aparece en el mensaje |
| `SMS_ENABLED` | — | `false` por defecto. En `true` exige `BREVO_API_KEY` y `BREVO_SMS_SENDER` al arrancar |
| `META_APP_SECRET`, `META_WEBHOOK_VERIFY_TOKEN` | Para el webhook | Validar firma y verificación de Meta |
| `RECORDATORIO_TIPOS` | — | `24h,2h` por defecto |
| `MIN_ANTICIPACION_HORAS` | — | Omitir citas creadas con menos de N horas de anticipación (`0` = desactivado) |
| `JOB_INTERVAL_MINUTES` | — | `30` por defecto |
| `PENDING_ALERTA_MINUTOS` | — | Filas `pending` más viejas que esto se marcan para revisión (`10`) |
| `AGENDA_BACKEND` | — | Solo `stub` por ahora (requiere `DRY_RUN=true`) |
| `TIMEZONE`, `LOG_LEVEL` | — | `America/Bogota`, `INFO` |

Generar `TELEFONO_HASH_KEY`: `python -c "import secrets; print(secrets.token_hex(32))"`.

## Cómo funciona

```
cada 30 min ─► ventana por tipo ─► agenda ─► filtros ─► reclamar fila ─► WhatsApp ─► registrar
                (24h y 2h)                   (estado,    (pending,        │
                                              opt-in,     única por       └─ si falla: SMS (si está
                                              teléfono)   cita/tipo/canal)    activo) o ALERTA
```

| Tema | Decisión |
|---|---|
| Ventanas | La primera es `[ahora+23h30, ahora+24h)` / `[ahora+1h30, ahora+2h)`. Las siguientes empiezan donde terminó la anterior (tabla `cursores_ventana`), así un retraso o una ejecución perdida no deja huecos. Nunca incluye citas que ya empezaron |
| Idempotencia | Antes de enviar se inserta la fila `pending` con la restricción única `(cita_id, tipo, canal)`. Si ya existe, se omite. Ejecutar el job dos veces no duplica envíos |
| Concurrencia | Un *advisory lock* de PostgreSQL impide dos ejecuciones simultáneas (cron + scheduler, varias instancias) |
| Caídas | Si el proceso muere entre el reclamo y el envío, la fila queda `pending`. **No se reenvía**: se marca `requiere_revision` y se emite una alerta |
| Reintentos | Solo errores transitorios (red, 429, 5xx, códigos de límite de Meta), con espera exponencial y máximo 3 intentos |
| Fallback a SMS | Solo ante error inmediato de Meta, con `SMS_ENABLED=true` y opt-in de SMS. Los `failed` que llegan por webhook generan alerta (no hay datos para armar el SMS) |
| Privacidad | Mensajes sin datos clínicos, solo primer nombre. Teléfonos guardados como HMAC. Logs con teléfonos enmascarados (`+57******1234`) y secretos redactados |

## Despliegue

1. **Base de datos:** PostgreSQL gestionado o propio. Crear usuario y base, definir `DATABASE_URL` y correr `alembic upgrade head` en cada versión nueva.
2. **Job:** elegir **una** de las dos formas.

   *Servicio systemd (scheduler interno)* — `/etc/systemd/system/recordatorios.service`:

   ```ini
   [Unit]
   Description=Recordatorios de citas
   After=network-online.target

   [Service]
   WorkingDirectory=/opt/recordatorios
   EnvironmentFile=/opt/recordatorios/.env
   ExecStart=/opt/recordatorios/.venv/bin/python -m app.jobs
   Restart=on-failure
   User=recordatorios

   [Install]
   WantedBy=multi-user.target
   ```

   *Cron del sistema* (una ejecución cada 30 minutos):

   ```cron
   */30 * * * * cd /opt/recordatorios && .venv/bin/python -m app.jobs --once >> /var/log/recordatorios.log 2>&1
   ```

3. **Webhook (solo cuando se decida activarlo):** servir con `uvicorn --factory app.webhook:create_app --host 127.0.0.1 --port 8000` detrás de un proxy con HTTPS (Nginx, Caddy). Meta exige una URL pública con certificado válido.

## Operación

- **Alertas:** toda situación que requiere seguimiento manual se registra con nivel `ERROR` y el texto `ALERT`. Conectar ese patrón al sistema de monitoreo o revisar con `grep ALERT`.
- **Resumen por ejecución:** línea `run summary` con evaluadas, enviadas, omitidas, fallidas, SMS y alertas.
- **Pendientes a revisar:**

  ```sql
  SELECT cita_id, tipo, canal, creado_en
  FROM recordatorios_enviados
  WHERE estado = 'pending' AND error_codigo = 'requiere_revision';
  ```

## Checklist de puesta en producción

**Meta / WhatsApp**
- [ ] Plantilla `recordatorio_cita` (o la existente) **aprobada**, categoría *Utility*, con las 5 variables en el mismo orden.
- [ ] Token **permanente** de usuario del sistema (no el temporal de 24 h).
- [ ] `GRAPH_API_VERSION` confirmada contra la documentación vigente de Meta.
- [ ] Prueba real con `send_test_template.py` a un teléfono interno (`DRY_RUN=false` solo para esa prueba).
- [ ] Decidido cómo se atienden las respuestas de pacientes antes de mover el webhook.

**Datos y configuración**
- [ ] Fuente real de citas implementada como `AgendaRepository` (reemplaza `stub`).
- [ ] Registro de consentimiento (opt-in) definido y reflejado en `opt_in_whatsapp` / `opt_in_sms`.
- [ ] `TELEFONO_HASH_KEY` generada y guardada en un gestor de secretos (perderla impide relacionar hashes).
- [ ] `CLINICA_TELEFONO_CONTACTO` correcto.
- [ ] `.env` con permisos `600`, fuera de git, solo en el servidor.

**Infraestructura**
- [ ] PostgreSQL con backups y `alembic upgrade head` aplicado.
- [ ] Job corriendo como servicio o cron (no ambos sin necesidad; el lock lo tolera).
- [ ] Alertas `ALERT` conectadas al monitoreo.
- [ ] Primera semana en producción con revisión diaria de `run summary` y alertas.

**SMS (cuando haya Brevo)**
- [ ] Remitente (Sender ID) registrado para Colombia en Brevo; verificar si Colombia acepta alfanumérico.
- [ ] Créditos cargados, `SMS_ENABLED=true`, prueba a un teléfono interno.

## Pendientes de definir

Preguntas abiertas de la especificación que bloquean producción:

- Origen de las citas (historia clínica, base propia, Google Calendar, Excel).
- Recordatorios a enviar (hoy: 24 h y 2 h, configurable).
- Lugar de despliegue (servidor propio, VPS, nube).
- Manejo de respuestas de pacientes mientras el webhook apunte al bot.
- Cómo se registra y comprueba el opt-in.
