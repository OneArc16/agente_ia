# Proyecto: Job de recordatorios de citas médicas (WhatsApp + SMS)

## Contexto

Clínica (Servicios Integrales De Salud Del Magdalena S.A.S, Colombia) con un bot de WhatsApp existente que **no está enviando mensajes** y del cual **no tenemos el código**. Este proyecto es una pieza nueva e independiente que envía recordatorios de citas.

- Cada **30 minutos** se filtran las citas próximas y se envía un recordatorio.
- Canal principal: **WhatsApp Cloud API de Meta (directo)**, usando **el mismo número del bot**.
- Respaldo: **SMS por Brevo**.
- **No se usa IA en esta fase.** Es un proceso determinista (consulta, plantilla, envío, registro).

## Fases (este documento cubre solo la Fase 1)

1. **Fase 1 (este proyecto):** job de recordatorios con WhatsApp + SMS de respaldo y registro de estados.
2. Fase 2: confirmar/cancelar con respuestas simples (botones o palabras clave).
3. Fase 3: agente con IA para reprogramar en conversación libre.
4. Fase 4: reporte de no-shows en Excel por correo.

## Reglas de trabajo (importante)

- **Nunca** pegues, imprimas ni registres en logs el token de Meta ni la API key de Brevo. Se leen solo de variables de entorno.
- **Nunca** crees ni modifiques archivos `.env` reales. Crea solo `.env.example`.
- Modo **`DRY_RUN=true` por defecto**: registra lo que enviaría, sin llamar a Meta ni a Brevo.
- **No** configures ni cambies el webhook de la app de Meta en producción. El webhook actual apunta al bot existente. Solo se implementa el código del endpoint (ver sección Webhook).
- **No** revoques tokens ni modifiques la app o la WABA.
- Los mensajes **no deben incluir datos clínicos** (diagnóstico, especialidad sensible, motivo de consulta). Solo nombre, fecha, hora, sede y teléfono de contacto.
- En los logs, **enmascara teléfonos** (ej. `+57******1234`) y no registres nombres completos.
- Antes de asumir endpoints, versiones de la Graph API o formatos de Brevo, **consulta la documentación oficial vigente**. La versión de la Graph API debe ser configurable.

## Stack

- Python 3.12+
- `httpx` (llamadas a Meta y Brevo)
- `FastAPI` + `uvicorn` (webhook de estados)
- `SQLAlchemy` 2.x + `Alembic` + PostgreSQL (SQLite permitido solo en tests)
- `APScheduler` (job cada 30 min) o cron del sistema, configurable
- `pydantic-settings` (configuración)
- `tenacity` (reintentos con espera exponencial)
- `phonenumbers` (validación y normalización E.164)
- `pytest`, `ruff`

## Estructura sugerida

```
recordatorios/
  app/
    config.py            # Settings desde variables de entorno
    db.py                # Engine y sesiones
    models.py            # Modelo RecordatorioEnviado
    agenda/
      base.py            # Interfaz AgendaRepository (abstracta)
      stub.py            # Implementación de ejemplo con datos falsos
    channels/
      whatsapp.py        # Cliente Meta Cloud API
      sms.py             # Cliente Brevo SMS
    services/
      ventanas.py        # Cálculo de ventanas de tiempo
      recordatorios.py   # Lógica principal (idempotencia, fallback)
    jobs.py              # Scheduler / entrypoint del job
    webhook.py           # FastAPI: verificación y estados de Meta
    logging_utils.py     # Enmascaramiento de datos sensibles
  scripts/
    send_test_template.py  # Envía una plantilla a UN número de prueba
  tests/
  alembic/
  .env.example
  pyproject.toml
  README.md
```

## Variables de entorno (`.env.example`)

```
# Meta WhatsApp Cloud API
META_ACCESS_TOKEN=            # Token permanente de usuario del sistema
META_PHONE_NUMBER_ID=
META_WABA_ID=
META_APP_SECRET=              # Para validar X-Hub-Signature-256 del webhook
META_WEBHOOK_VERIFY_TOKEN=
GRAPH_API_VERSION=            # Configurable; verificar la vigente en docs de Meta

# Plantilla de WhatsApp
WA_TEMPLATE_NAME=recordatorio_cita
WA_TEMPLATE_LANG=es

# Brevo
BREVO_API_KEY=
BREVO_SMS_SENDER=             # Remitente SMS (máx. 11 caracteres alfanuméricos)

# General
DATABASE_URL=
TIMEZONE=America/Bogota
DRY_RUN=true
CLINICA_TELEFONO_CONTACTO=
JOB_INTERVAL_MINUTES=30
SMS_FALLBACK_DELAY_MINUTES=30
```

## Modelo de datos

Tabla `recordatorios_enviados`:

| Campo | Tipo | Nota |
|---|---|---|
| id | PK | |
| cita_id | string | ID de la cita en el sistema de agenda |
| tipo | enum | `24h`, `2h` |
| canal | enum | `whatsapp`, `sms` |
| estado | enum | `pending`, `sent`, `delivered`, `read`, `failed`, `skipped` |
| provider_message_id | string null | `wamid...` en WhatsApp, id de Brevo en SMS |
| error_codigo / error_detalle | string null | Sin datos personales |
| telefono_hash | string | Hash del teléfono, no el número en claro |
| creado_en / actualizado_en | timestamptz | UTC |

Restricción única: **(`cita_id`, `tipo`, `canal`)**.

## Fuente de datos de las citas

**Aún no está definida** (puede ser software de historia clínica, Google Calendar, base de datos propia o Excel). Implementa la interfaz abstracta y un stub con datos de ejemplo:

```python
class AgendaRepository(Protocol):
    def citas_entre(self, desde_utc: datetime, hasta_utc: datetime) -> list[Cita]: ...

@dataclass
class Cita:
    id: str
    paciente_nombre: str
    telefono: str          # se normaliza a E.164 antes de usar
    inicio_utc: datetime
    sede: str
    estado: str            # programada, confirmada, cancelada, etc.
    opt_in_whatsapp: bool = True
    opt_in_sms: bool = True
```

Solo se envía recordatorio a citas en estado **programada o confirmada**. Se excluyen citas canceladas, ya atendidas y creadas con menos de X horas de anticipación (parámetro configurable).

## Lógica del job (cada 30 minutos)

1. Calcular la hora actual en UTC y las **ventanas** de tiempo (guardar en UTC, calcular días y horas en `America/Bogota`):
   - Recordatorio `24h`: citas con inicio entre `ahora + 23h30` y `ahora + 24h`.
   - Recordatorio `2h`: citas con inicio entre `ahora + 1h30` y `ahora + 2h`.
   - Las ventanas deben ser contiguas y sin huecos entre ejecuciones. Cubre con tests el caso de que el job se retrase o se salte una ejecución.
2. Consultar la agenda con `AgendaRepository`.
3. Para cada cita, **reclamar antes de enviar** (idempotencia):
   - Insertar la fila con estado `pending` usando la restricción única. Si ya existe, **omitir**.
   - Solo después de la inserción exitosa, llamar a la API.
4. Validar el teléfono (E.164, número móvil colombiano `+573...`). Si es inválido, estado `skipped` y registrar el motivo.
5. Enviar WhatsApp (plantilla). Actualizar estado y `provider_message_id`.
6. **Fallback a SMS** solo si:
   - la API de Meta devuelve error de envío, o
   - el estado llega como `failed`, o
   - pasaron `SMS_FALLBACK_DELAY_MINUTES` sin `delivered`.
   No enviar ambos canales por defecto. El SMS debe tener su propio registro (canal `sms`) y respetar la restricción única.
7. Si el proceso se cae entre el reclamo y el envío, la fila queda en `pending`. **No reenviar automáticamente**: marcar para revisión y generar alerta (preferible a un duplicado).
8. Reintentos con `tenacity` solo ante errores transitorios (red, 429, 5xx), con espera creciente y un máximo de intentos.
9. Registrar un resumen por ejecución: citas evaluadas, enviadas, omitidas, fallidas.

## Integración WhatsApp (Meta Cloud API)

- Endpoint: `POST https://graph.facebook.com/{GRAPH_API_VERSION}/{PHONE_NUMBER_ID}/messages`
- Header: `Authorization: Bearer {META_ACCESS_TOKEN}`
- Mensaje de tipo plantilla (obligatorio para mensajes iniciados por la clínica fuera de la ventana de 24 h):

```json
{
  "messaging_product": "whatsapp",
  "to": "573XXXXXXXXX",
  "type": "template",
  "template": {
    "name": "recordatorio_cita",
    "language": { "code": "es" },
    "components": [
      {
        "type": "body",
        "parameters": [
          { "type": "text", "text": "NOMBRE" },
          { "type": "text", "text": "FECHA" },
          { "type": "text", "text": "HORA" },
          { "type": "text", "text": "SEDE" },
          { "type": "text", "text": "TELEFONO_CLINICA" }
        ]
      }
    ]
  }
}
```

### Plantilla sugerida (a crear y aprobar en WhatsApp Manager, categoría *Utility*)

> Hola {{1}}, te recordamos tu cita el {{2}} a las {{3}} en {{4}}. Si no puedes asistir, comunícate al {{5}}. ¡Te esperamos!

Si ya existe una plantilla aprobada en la cuenta, el nombre y las variables deben **coincidir exactamente** con ella; consultar la lista de plantillas por API antes de crear una nueva.

## Integración SMS (Brevo)

- Usar la API de SMS transaccional de Brevo con el header `api-key`.
- **Verificar en la documentación oficial vigente** el endpoint y el formato exacto del cuerpo (remitente, destinatario, contenido, tipo).
- Texto (máx. ~160 caracteres para no fragmentar): `Recordatorio: cita el {fecha} {hora} en {sede}. Info: {telefono}.`
- Verificar si el remitente alfanumérico requiere registro para Colombia.

## Webhook de estados (código listo, sin activar)

`webhook.py` con FastAPI:

- `GET /webhook`: verificación de Meta (`hub.mode`, `hub.verify_token`, `hub.challenge`).
- `POST /webhook`: validar la firma `X-Hub-Signature-256` con `META_APP_SECRET`, procesar los eventos de `statuses` (`sent`, `delivered`, `read`, `failed`) y actualizar la tabla por `provider_message_id`.
- Responder 200 rápido y procesar sin bloquear; ignorar eventos duplicados de forma idempotente.

**Advertencia:** una app de Meta tiene una URL de webhook configurada. Hoy apunta al bot existente. **No cambiarla** hasta decidir cómo manejar las respuestas de pacientes. Mientras no esté activa, el fallback a SMS solo puede basarse en errores síncronos del envío.

## Script de prueba

`scripts/send_test_template.py`:
- Recibe el teléfono por argumento (`--to`), **nunca** desde la base de datos.
- Envía la plantilla con valores ficticios.
- Respeta `DRY_RUN`.
- Imprime el código HTTP y el id del mensaje, sin mostrar el token.

## Tests mínimos

- Cálculo de ventanas (incluida zona horaria y cambio de día).
- Idempotencia: ejecutar el job dos veces no duplica envíos.
- Exclusión de citas canceladas y sin opt-in.
- Teléfonos inválidos.
- Lógica de fallback a SMS.
- Enmascaramiento de datos en logs.
- Clientes de Meta y Brevo con respuestas simuladas (sin llamadas reales).

## Orden de trabajo sugerido

1. Estructura del proyecto, configuración y modelo de datos con migración.
2. Interfaz `AgendaRepository` y stub.
3. Cálculo de ventanas + tests.
4. Cliente de WhatsApp + script de prueba (en `DRY_RUN`).
5. Lógica de recordatorios con idempotencia + tests.
6. Cliente de SMS y fallback.
7. Scheduler (cada 30 min) y logging con enmascaramiento.
8. Webhook (código y tests, sin activar).
9. README con instrucciones de despliegue y checklist de puesta en producción.

## Preguntas abiertas (preguntar al usuario antes de implementar lo que dependa de ellas)

- ¿De dónde se leen las citas (sistema, base de datos, Google Calendar, Excel)?
- ¿Qué recordatorios se envían (24 h, 2 h, otro)?
- ¿Nombre y estado de las plantillas ya existentes en WhatsApp Manager?
- ¿Dónde se desplegará (servidor propio, VPS, nube)?
- ¿Cómo se atenderán las respuestas de los pacientes mientras el webhook siga apuntando al bot existente?
- ¿Cómo se registra y comprueba el consentimiento (opt-in) del paciente?
