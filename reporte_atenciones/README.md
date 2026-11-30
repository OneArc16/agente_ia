# Reporte diario de atenciones

Todos los días a las **5:30 p. m. (hora de Bogotá)** consulta en DNA Plus (MySQL) las atenciones realizadas en el día y envía un correo desde Microsoft 365 con:

- **Cuerpo:** total de atendidas, citas activadas sin cerrar y desglose por médico, sede, entidad y tipo de cita.
- **Adjunto:** Excel `atenciones_AAAA-MM-DD.xlsx` con una fila por atención (hora, documento, paciente, médico, sede, entidad, tipo de cita) y una hoja de resumen.

> **Seguridad:** la base se abre siempre en modo **solo lectura** (`SET SESSION TRANSACTION READ ONLY`). El correo y el Excel **no incluyen datos clínicos**, pero el Excel sí contiene datos personales (Ley 1581 de 2012): enviar solo a correos institucionales.

## Inicio rápido (sin enviar correos)

Requisitos: Python 3.12+ y acceso de red al MySQL de DNA Plus.

```bash
cd reporte_atenciones
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env && chmod 600 .env       # completar ATENCIONES_DATABASE_URL; DRY_RUN=true
.venv/bin/python -m app.jobs --once           # arma el reporte de hoy, no envía nada
```

Resultado esperado:

```
INFO app.correo DRY_RUN email not sent: recipients=0 attachment_bytes=13784 total=117
INFO app.jobs report 2026-11-27 built: atendidas=117 activadas_sin_cerrar=6 dry_run=True
```

Para revisar el Excel generado: `.venv/bin/python -m app.jobs --once --guardar-excel salidas/` (la carpeta `salidas/` está en `.gitignore`; borrar los archivos después de revisarlos).

## Comandos

| Para qué | Comando (desde `reporte_atenciones/`) |
|---|---|
| Servicio: todos los días a `REPORTE_HORA` | `.venv/bin/python -m app.jobs` |
| Enviar ahora el reporte de hoy | `.venv/bin/python -m app.jobs --once` |
| Reporte de otra fecha | `.venv/bin/python -m app.jobs --fecha 2026-11-27` |
| Reenviar un día ya enviado | `.venv/bin/python -m app.jobs --fecha 2026-11-27 --forzar` |
| Tests y lint | `.venv/bin/pytest -q && .venv/bin/ruff check .` |

## Configuración

Variables de entorno o `.env` (plantilla: [`.env.example`](.env.example)).

| Variable | Obligatoria | Uso |
|---|---|---|
| `ATENCIONES_DATABASE_URL` | Siempre | `mysql+pymysql://usuario:clave@host:3306/base?charset=utf8mb4`. Caracteres especiales de la clave codificados (`@` → `%40`) |
| `DRY_RUN` | — | `true` por defecto: arma el reporte sin enviarlo |
| `REPORTE_DESTINATARIOS` | Si `DRY_RUN=false` | Correos separados por coma |
| `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_REMITENTE` | Si `DRY_RUN=false` | App de Microsoft 365 (ver abajo) y casilla desde la que se envía |
| `REPORTE_HORA` | — | `17:30` por defecto (HH:MM, hora local) |
| `TIMEZONE` | — | `America/Bogota` |
| `REGISTRO_PATH` | — | Registro local de envíos (`data/registro.sqlite3`) |
| `PENDING_ALERTA_MINUTOS`, `LOG_LEVEL` | — | `15`, `INFO` |

## Cómo funciona

| Tema | Decisión |
|---|---|
| Atención realizada | Cita de `agenda` con `Estado = 'Atendido'` y `fecha_cita` = fecha del reporte |
| Activadas sin cerrar | Citas con `Estado = 'Cumplida'` (el paciente llegó, no se cerró como atendida). Se informan aparte, no suman |
| Datos | `usuarios` (paciente), `empleados` (médico), `sedes`, `contratos` → `tventidades` (entidad). Solo columnas no clínicas |
| Un correo por día | Registro local: un día enviado no se reenvía (salvo `--forzar`). Si falla, se reintenta a los 15 min, hasta 3 veces |
| Caída a mitad de envío | El día queda `pending`; pasados 15 min se alerta y **no** se reenvía solo (el correo pudo haber salido). Revisar Enviados y usar `--forzar` |
| Equipo apagado a las 5:30 | Si el servicio arranca antes de las 7:30 p. m., envía igual ese día |
| Día sin atenciones | Se envía igual, indicando 0 |
| Logs | Solo conteos. Secretos redactados y números largos enmascarados |

## Configuración en Microsoft 365 (una vez, administrador)

Se usa Microsoft Graph con una aplicación propia restringida a **una sola casilla**. No se usa SMTP con contraseña: Microsoft lo desactiva por defecto a fines de diciembre de 2026.

1. **Casilla remitente:** crear o elegir una casilla (por ejemplo `reportes@<dominio>`). Una *shared mailbox* sirve y no requiere licencia.
2. **Registrar la aplicación** en [Entra ID](https://entra.microsoft.com) → *App registrations* → *New registration* (nombre: `Reporte atenciones`, una sola organización). Anotar **Application (client) ID** y **Directory (tenant) ID**.
3. **Crear un secreto:** *Certificates & secrets* → *New client secret* (anotar la fecha de vencimiento). Copiar el valor a `MS_CLIENT_SECRET`.
4. **No** agregar el permiso `Mail.Send` en *API permissions*. Ese permiso de Entra vale para todo el tenant y se suma a la restricción de Exchange. Si ya existe, quitarlo y revocar el consentimiento en *Enterprise applications*.
5. **Restringir a la casilla con RBAC for Applications** (Exchange Online PowerShell). Los IDs del paso a) salen de *Enterprise applications*, no de *App registrations*:

   ```powershell
   Connect-ExchangeOnline
   # a) puntero a la aplicación
   New-ServicePrincipal -AppId <client-id> -ObjectId <enterprise-app-object-id> -DisplayName "Reporte atenciones"
   # b) alcance: solo la casilla remitente
   New-ManagementScope -Name "Reporte atenciones - remitente" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'reportes@<dominio>'"
   # c) permiso de envío limitado a ese alcance
   New-ManagementRoleAssignment -App <client-id> -Role "Application Mail.Send" -CustomResourceScope "Reporte atenciones - remitente"
   # d) verificar: InScope = True para la remitente y False para cualquier otra casilla
   Test-ServicePrincipalAuthorization -Identity <client-id> -Resource reportes@<dominio>
   Test-ServicePrincipalAuthorization -Identity <client-id> -Resource otra.persona@<dominio>
   ```

   Los cambios tardan entre 30 minutos y 2 horas en aplicarse.
6. Completar `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_REMITENTE` y `REPORTE_DESTINATARIOS`, poner `DRY_RUN=false` y probar con `--once`.

## Despliegue

El equipo donde corra debe estar **encendido a las 5:30 p. m.** y llegar al MySQL de DNA Plus.

*Servicio systemd* — `/etc/systemd/system/reporte-atenciones.service`:

```ini
[Unit]
Description=Reporte diario de atenciones
After=network-online.target

[Service]
WorkingDirectory=/opt/reporte_atenciones
EnvironmentFile=/opt/reporte_atenciones/.env
ExecStart=/opt/reporte_atenciones/.venv/bin/python -m app.jobs
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

*Alternativa con cron* (sin reintentos automáticos):

```cron
30 17 * * * cd /opt/reporte_atenciones && .venv/bin/python -m app.jobs --once >> /var/log/reporte_atenciones.log 2>&1
```

Con cron, el servidor debe estar en hora de Bogotá (`TZ=America/Bogota`).

## Operación

- **Alertas:** líneas con nivel `ERROR` y texto `ALERT` (reporte no enviado o envío a medio camino). Conectarlas al monitoreo o revisar con `grep ALERT`.
- **Historial de envíos:** `sqlite3 data/registro.sqlite3 "SELECT * FROM envios ORDER BY fecha DESC LIMIT 10;"`.
- **Vencimiento del secreto:** renovar `MS_CLIENT_SECRET` antes de la fecha anotada en el paso 3.

## Checklist de puesta en producción

- [ ] Usuario de MySQL de **solo lectura** (el actual tiene permisos de escritura; el código igual fuerza solo lectura).
- [ ] Casilla remitente creada y app registrada **sin** `Mail.Send` en Entra.
- [ ] RBAC verificado: `InScope = True` solo para la casilla remitente.
- [ ] Destinatarios confirmados, todos institucionales.
- [ ] Prueba con `DRY_RUN=false --once` recibida por todos los destinatarios.
- [ ] Servicio instalado en un equipo encendido a las 5:30 p. m.
- [ ] Fecha de vencimiento del secreto agendada.
