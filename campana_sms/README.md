# Campaña SMS – Valoración Integral

Envía por SMS (Brevo) una invitación a agendar la **Valoración Integral de su Salud** a los pacientes capitados PyM que no la tienen, con un mensaje según su curso de vida.

## Reglas

| Regla | Criterio |
|---|---|
| Población | `usuariosporcontrato` con contratos PyM `1125` (COOSALUD CONT PYM), `1124` (COSSALUD PYM), `1118` (FOMAG PYP) → `usuarios` por documento, `Estado = 'ACTIVO'` |
| Ya tiene valoración | `consultas` con CUPS `890201` y finalidad `11` desde el **1 de enero del año en curso** (enlace `consultas` → `factura` → paciente) |
| Teléfono | `usuarios.Teléfono` como celular colombiano (`3XXXXXXXXX`) |
| Curso de vida | Por fecha de nacimiento (Res. 3280): 0-5, 6-11, 12-17, 18-28, 29-59, 60+ |
| No repetir | A un paciente no se le reenvía antes de `REENVIO_DIAS` días |
| Horario | Solo entre `HORA_INICIO` y `HORA_FIN` (hora de Bogotá) |

La base se abre en **solo lectura**. Los logs no muestran nombres ni teléfonos completos. El registro local (`data/registro_sms.sqlite3`) guarda solo el id del paciente.

## Mensajes (≤160 caracteres, sin tildes no soportadas por SMS)

| Curso | Texto |
|---|---|
| Menores (al acudiente) | Hola, IPS SISM invita a ANA a su Valoracion Integral de su Salud. Agende su cita en CRA 19 #26B-53 Los Naranjos. Cuidamos su crecimiento. |
| Juventud y adultez | Hola LUIS, IPS SISM te invita a tu Valoracion Integral de su Salud. Agenda tu cita en CRA 19 #26B-53 Los Naranjos. Tu salud es primero. |
| Vejez | Hola EVA, IPS SISM le invita a su Valoracion Integral de su Salud. Agende su cita en CRA 19 #26B-53 Los Naranjos. Le esperamos. |

## Uso (desde `campana_sms/`)

```bash
cp .env.example .env && chmod 600 .env            # BREVO_SMS_API_KEY, BREVO_SMS_SENDER, ATENCIONES_DATABASE_URL
.venv/bin/python -m app.campana                    # DRY_RUN=true: conteos y un ejemplo, no envía
DRY_RUN=false .venv/bin/python -m app.campana --limite 50    # envía hasta 50
DRY_RUN=false .venv/bin/python scripts/prueba_sms.py --to 3XXXXXXXXX   # un SMS de prueba
.venv/bin/pytest -q && .venv/bin/ruff check .
```

## Requisitos en Brevo

- Clave API solo con "SMS transaccionales", IP autorizada, Id. de remitente `IPS SISM` verificado para Colombia.
- **Envío de SMS activado en la cuenta** (lo habilita soporte de Brevo). Sin esto, Brevo acepta la petición y luego la rechaza.

---

# Recordatorio de vacunación por correo

Todos los días, a `VACUNACION_HORA` (07:00, hora de Bogotá), envía un correo de **inducción a la demanda** a la familia de cada niño capitado PyM activo **7 días antes** de que cumpla la edad de una vacuna del esquema PAI, con las vacunas que le corresponden y por qué lo protegen.

| Regla | Criterio |
|---|---|
| Población | Contratos PyM `1125`, `1124`, `1118` + `usuarios.Estado = 'ACTIVO'`, nacidos en los últimos 11 años (hasta el hito de 10 años) |
| Correo | `usuarios.email` (si no es válido, `usuarios.CorreoElectrónico`) |
| Cuándo | Desde 7 días antes de la edad objetivo hasta ese mismo día (si el proceso no corre un día, envía al siguiente) |
| Una sola vez | Cada niño recibe un correo por hito; si el envío falla, se reintenta al día siguiente |
| SMS (`SMS_VACUNACION=true`, apagado por defecto) | A los niños **sin correo** y a los que su **correo rebotó** (Brevo, últimos 7 días) se les envía un SMS de 160 caracteres al celular (`Teléfono`, si no `Celular`): *"IPS SISM: a TOMAS PEREZ le tocan las vacunas de los 2 meses desde el 09/12. Gratis en Cra 19 #26B-53 Los Naranjos, L-V 8-12 y 1-4pm. Traiga el carnet."* Uno por niño y edad del esquema; si falla se reintenta al día siguiente. Requiere `BREVO_SMS_API_KEY` y `BREVO_SMS_SENDER`. El Excel diario muestra el estado del SMS |
| Prioridad | Vacunación siempre envía y registra cada correo en el log compartido de `notificaciones` (`NOTIFICACIONES_DB_PATH`); demanda inducida espera 7 días para escribir a esa dirección |

**Hitos** (edad objetivo de cada rango del esquema `docs/Esquema_Vacunacion_Menores_5_Anos_PAI_Colombia.xlsx`): 2, 4, 6, 7, 9, 12 y 18 meses; influenza anual a los 2, 3 y 4 años; cierre a los 5 años. **Dengue (tetravalente)**, protege contra los cuatro serotipos del virus: primera dosis a los 9 años, segunda a los 9 años y 3 meses (el esquema es de dos dosis con tres meses de diferencia) y recordatorio a los 10 años para quien aún no complete el esquema. Según MinSalud (introducción escalonada 2026), Santa Marta es municipio priorizado; los lineamientos nacionales hablan de 9 años cumplidos o cuarto de primaria, y la inclusión de los 10 años es decisión de IPS SISM. El correo de dengue recuerda esperar tres meses si el niño tuvo dengue recientemente y que la vacuna no reemplaza la prevención. No se incluyen las dosis del recién nacido (se aplican al nacer) ni la dosis cero de sarampión-rubéola (depende de circular vigente). Se editan en `app/vacunacion/esquema.py`.

No hay acceso a PAIWEB, así que el correo dice que las vacunas "le corresponden" e invita a ignorarlo si ya se aplicaron.

```bash
.venv/bin/python -m app.vacunacion.job --once     # DRY_RUN=true: conteos, no envía
DRY_RUN=false .venv/bin/python -m app.vacunacion.job       # servicio diario a las 07:00
```

Variables: `BREVO_EMAIL_API_KEY` (clave con "Emails transaccionales"), `EMAIL_REMITENTE` (remitente verificado en Brevo, dominio `sism.com.co`), `EMAIL_REMITENTE_NOMBRE`, `DIAS_ANTICIPACION`, `VACUNACION_HORA`.

## Reporte diario de recordatorios de vacunación

Justo después de cada ejecución diaria del recordatorio, se envía un correo con las **estadísticas de correos enviados ese día por vacuna del esquema**, con una **columna por EPS del contrato PyM** (COOSALUD, FOMAG) y el total. Incluye cuántos correos fallaron. El cuerpo del correo trae solo conteos.

- **Excel adjunto** (`recordatorios_vacunacion_AAAA-MM-DD.xlsx`): una fila por niño al que se le escribió ese día, con tipo y número de documento, nombres y apellidos, fecha de nacimiento, sexo, EPS, teléfono (`Teléfono`, si está vacío `Celular`), correo, edad del esquema, **vacunas a aplicar** y estado del correo. Contiene datos personales: compártalo solo con el equipo de vacunación. No se adjunta si no hay nada que listar; si DNA Plus falla, el reporte sale sin Excel y queda una alerta `ALERT`.
- El Excel también lista, para llamarlos por teléfono:
  - **Niños sin correo**: les toca un hito del esquema pero no tienen correo válido. Cada niño aparece una sola vez por hito (el día en que el proceso lo detecta por primera vez).
  - **Correos rebotados**: recordatorios de los últimos 7 días que Brevo reporta como rebote definitivo, temporal, bloqueado o inválido. Los rebotes llegan después del envío, por eso aparecen en el reporte del día siguiente. Cada rebote aparece una sola vez; si el reporte falla, se repite en el siguiente.
  - El cuerpo del correo muestra cuántos hay de cada uno.

- Destinatarios: `destinatarios.txt` (un correo por línea, `#` para comentarios; no se sube a git). Se relee en cada envío; si tiene un correo inválido o no existe, no se envía y queda una alerta `ALERT`.
- Se envía una vez por día, aunque el total sea 0 (`REPORTE_SOLO_CON_ENVIOS=true` para omitirlo en días sin envíos).
- Cada correo de recordatorio corresponde a una edad e incluye todas sus vacunas, por eso suma en cada vacuna de esa edad; la fila "Correos enviados" cuenta correos.
