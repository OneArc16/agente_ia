# Reporte diario de atenciones

Los **días hábiles a las 8:00 a. m. (hora de Bogotá)** consulta en DNA Plus (MySQL) las atenciones del **último día hábil** (el lunes, las del viernes; tras un festivo, las del día hábil anterior) y envía un correo por **Brevo** con:

- **Cuerpo:** totales del día y, **por médico y por entidad**, cuántos atendidos, inasistentes, no se atendieron y cupos libres. Además, atendidos por sede y por tipo de cita.
- **Adjunto:** Excel `atenciones_AAAA-MM-DD.xlsx` con una fila por atención (hora, documento, paciente, médico, sede, entidad, tipo de cita) y una hoja de resumen.

> **Seguridad:** la base se abre siempre en modo **solo lectura** (`SET SESSION TRANSACTION READ ONLY`). El correo y el Excel **no incluyen datos clínicos**, pero el Excel sí contiene datos personales (Ley 1581 de 2012): enviar solo a correos institucionales. El Excel pasa por Brevo, que actúa como encargado del tratamiento: debe estar cubierto en el contrato o los términos aceptados con Brevo.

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
| Servicio: `REPORTE_DIAS` a `REPORTE_HORA` | `.venv/bin/python -m app.jobs` |
| Enviar ahora lo que tocaría hoy (día anterior; lunes → viernes) | `.venv/bin/python -m app.jobs --once` |
| Reporte de otra fecha | `.venv/bin/python -m app.jobs --fecha 2026-11-27` |
| Reenviar un día ya enviado | `.venv/bin/python -m app.jobs --fecha 2026-11-27 --forzar` |
| Tests y lint | `.venv/bin/pytest -q && .venv/bin/ruff check .` |

## Configuración

Variables de entorno o `.env` (plantilla: [`.env.example`](.env.example)).

| Variable | Obligatoria | Uso |
|---|---|---|
| `ATENCIONES_DATABASE_URL` | Siempre | `mysql+pymysql://usuario:clave@host:3306/base?charset=utf8mb4`. Caracteres especiales de la clave codificados (`@` → `%40`) |
| `DRY_RUN` | — | `true` por defecto: arma el reporte sin enviarlo |
| `REPORTE_DESTINATARIOS_ARCHIVO` | — | Archivo de destinatarios (`destinatarios.txt`): un correo por línea, `#` para comentarios. Se relee en cada envío; si tiene un correo inválido, el reporte no se envía y queda una alerta. Plantilla: [`destinatarios.example.txt`](destinatarios.example.txt) |
| `REPORTE_DESTINATARIOS` | Si no hay archivo | Correos separados por coma (alternativa al archivo) |
| `BREVO_API_KEY` | Si `DRY_RUN=false` | API key de Brevo (ver abajo) |
| `REPORTE_REMITENTE_EMAIL` | Si `DRY_RUN=false` | Remitente **verificado en Brevo** |
| `REPORTE_REMITENTE_NOMBRE` | — | `Reporte de atenciones` |
| `REPORTE_HORA` | — | `08:00` por defecto (HH:MM, hora local) |
| `REPORTE_DIAS` | — | `mon-fri` por defecto (días de envío) |
| `TIMEZONE` | — | `America/Bogota` |
| `REGISTRO_PATH` | — | Registro local de envíos (`data/registro.sqlite3`) |
| `PENDING_ALERTA_MINUTOS`, `LOG_LEVEL` | — | `15`, `INFO` |

## Cómo funciona

| Tema | Decisión |
|---|---|
| Qué día se reporta | El **último día hábil** anterior (lunes → viernes; después de un festivo → el día hábil previo). Fines de semana y festivos solo se reportan si tuvieron atenciones, cada uno en su propio correo |
| Festivos | Calendario de Colombia del paquete `holidays` (Ley Emiliani y Ley 2578 de 2026 incluidas). En festivos no se envía. Mantener el paquete actualizado si cambian los festivos |
| Atención realizada | Cita de `agenda` con `Estado = 'Atendido'` y `fecha_cita` = fecha del reporte |
| Inasistentes | `Estado = 'Asignada'` (cita asignada a la que el paciente no asistió) |
| No se atendieron | `Estado = 'Cumplida'` (cita activada, no cerrada como atendida) |
| Cupos libres | `Estado = 'Sin asignar'`. No tienen paciente ni entidad: en el cuadro por entidad van en la fila "Sin entidad (cupos libres)" |
| Entidad | La del contrato de la cita; si no tiene, la EPS registrada del paciente |
| Tipo de cita | Nombre según `tipoconsultas` (no el código CUPS) |
| Datos | `usuarios` (paciente), `empleados` (médico), `sedes`, `contratos` → `tventidades` (entidad). Solo columnas no clínicas |
| Un correo por día | Registro local: un día enviado no se reenvía (salvo `--forzar`). Si falla, se reintenta a los 15 min, hasta 3 veces |
| Caída a mitad de envío | El día queda `pending`; pasados 15 min se alerta y **no** se reenvía solo (el correo pudo haber salido). Revisar Enviados y usar `--forzar` |
| Equipo apagado a la hora de envío | Si el servicio arranca dentro de las 2 horas siguientes, envía igual |
| Día sin atenciones | Se envía igual, indicando 0 |
| Logs | Solo conteos. Secretos redactados y números largos enmascarados |

## Configuración en Brevo (una vez)

1. **API key:** en Brevo → *SMTP & API* → *API Keys* → *Generate a new API key*. Copiarla a `BREVO_API_KEY` (solo se muestra una vez).
2. **Remitente:** en *Senders, Domains & Dedicated IPs* → *Senders* agregar el correo remitente (por ejemplo `reportes@<dominio>`) y verificarlo. Copiarlo a `REPORTE_REMITENTE_EMAIL`.
3. **Autenticar el dominio** (recomendado, casi obligatorio para no caer en spam): en *Domains* agregar el dominio de la clínica y cargar en el DNS los registros que indica Brevo (código de verificación, DKIM y, si no existe, DMARC). Si el dominio tiene política DMARC estricta y no está autenticado, Brevo rechaza el envío con `DMARC policy requires domain authentication`.
4. **Restricción por IP** (opcional): en *Security* → *Authorised IPs*, permitir solo la IP del servidor donde corre el reporte.
5. Completar `REPORTE_DESTINATARIOS`, poner `DRY_RUN=false` y probar con `--once`.

## Despliegue

El equipo donde corra debe estar **encendido a las 8:00 a. m. de lunes a viernes** y llegar al MySQL de DNA Plus.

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
0 8 * * 1-5 cd /opt/reporte_atenciones && .venv/bin/python -m app.jobs --once >> /var/log/reporte_atenciones.log 2>&1
```

Con cron, el servidor debe estar en hora de Bogotá (`TZ=America/Bogota`).

## Operación

- **Alertas:** líneas con nivel `ERROR` y texto `ALERT` (reporte no enviado o envío a medio camino). Conectarlas al monitoreo o revisar con `grep ALERT`.
- **Historial de envíos:** `sqlite3 data/registro.sqlite3 "SELECT * FROM envios ORDER BY fecha DESC LIMIT 10;"`.
- **Errores de Brevo:** el log muestra solo el código (`unauthorized`, `not_enough_credits`, `DMARC policy requires domain authentication`, etc.). Los envíos también se ven en Brevo → *Transactional* → *Logs* (etiqueta `reporte-atenciones`).

## Checklist de puesta en producción

- [ ] Usuario de MySQL de **solo lectura** (el actual tiene permisos de escritura; el código igual fuerza solo lectura).
- [ ] API key de Brevo creada y remitente verificado.
- [ ] Dominio autenticado en Brevo (DKIM/DMARC) para evitar spam y rechazos.
- [ ] Tratamiento de datos por Brevo cubierto (encargado, Ley 1581).
- [ ] Destinatarios confirmados, todos institucionales.
- [ ] Prueba con `DRY_RUN=false --once` recibida por todos los destinatarios.
- [ ] Servicio instalado en un equipo encendido a las 8:00 a. m. de lunes a viernes.
