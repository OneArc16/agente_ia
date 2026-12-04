# Demanda inducida – Ruta PyM por curso de vida

Envía un correo personalizado según el **curso de vida** a los pacientes **capitados PyM (Coosalud y FOMAG) activos** que **no tienen Valoración Integral en el año en curso** (consulta `890201` con finalidad `11`), invitándolos a agendar por **WhatsApp** con el botón **"Dar click aquí"** (`https://wa.me/573112720245` con el mensaje ya escrito).

| Regla | Criterio |
|---|---|
| Población | `usuariosporcontrato` con contratos `1125`, `1124`, `1118` + `usuarios.Estado = 'ACTIVO'` |
| Ya tiene valoración | `consultas` `890201` + finalidad `11` desde el 1 de enero del año en curso (`consultas` → `factura` → paciente) |
| Correo | `usuarios.email`, si no es válido `usuarios.CorreoElectrónico` |
| Curso de vida | Res. 3280: 0-5, 6-11, 12-17, 18-28, 29-59, 60+ (asunto, saludo y texto propios; tú para jóvenes, usted para adultos y mayores; a la familia en la infancia) |
| Ya tiene cita | cita `890201` en estado `Asignada` desde hoy en `agenda`: no se le escribe |
| Un correo por dirección | Pacientes con el mismo correo reciben **un solo correo familiar** ("Hola, familia Pérez: Ana y Luis tienen pendiente…") |
| Secuencia | Máximo `MAX_PASOS` (3) correos por paciente al año, separados `DIAS_ENTRE_PASOS` (30) días: invitación, recordatorio, último aviso (textos distintos). El último aviso solo sale si se abrió alguno de los anteriores (eventos de Brevo); si no, conviene llamada o SMS |
| Mes de cumpleaños | La primera invitación sale en el mes de cumpleaños; los cumpleaños ya pasados del año se ponen al día. Los demás integrantes de la familia van en el mismo correo |
| Tope entre campañas | Ninguna dirección recibe este correo si ya recibió **cualquier** correo de IPS SISM en los últimos `DIAS_TOPE_SEMANAL` (7) días (vacunación tiene prioridad) |
| Volumen según agenda | Correos del día = mín(`LIMITE_POR_EJECUCION`, `FACTOR_CUPOS` (2,5) × cupos libres `890201` de los próximos `DIAS_CUPOS` (14) días ÷ días hábiles de esa ventana). Orden: recordatorios, cumpleañeros del mes, puesta al día |
| Bajas y avisos | Pie con *"No deseo recibir más invitaciones"* (Ley 1581) y *"¿No conoce a…?"*: ambos detienen los envíos a **toda la dirección** |
| SMS (`SMS_DEMANDA=true`, apagado por defecto) | A quien **no tiene correo** (con la regla del mes de cumpleaños) o a quien **le rebotó** la invitación (Brevo, últimos 7 días; van primero): **un SMS por paciente al año**, de máximo 160 caracteres, al celular (`Teléfono`, si no `Celular`), con texto por curso de vida, solo el primer nombre y enlace a AdrianaBOT. Quienes comparten celular reciben un solo SMS familiar. Máximo `LIMITE_SMS_POR_EJECUCION` (50) por día. Requiere `BREVO_SMS_API_KEY` y `BREVO_SMS_SENDER`. La estadística diaria y su Excel muestran los SMS |
| Ritmo | Días hábiles a las `HORA_ENVIO` (09:00); festivos de Colombia excluidos |

La base se abre en solo lectura. Los logs no muestran correos ni nombres. El registro local (`data/registro_demanda.sqlite3`) guarda solo id del paciente, curso de vida, EPS, paso de la secuencia, id del mensaje de Brevo y resultado (un correo familiar deja una fila por paciente). Los correos llevan la etiqueta `demanda-inducida` en Brevo (Transaccional → Email → Registros).

```bash
cp .env.example .env && chmod 600 .env
.venv/bin/python -m app.job --once                 # DRY_RUN=true: conteos, no envía
DRY_RUN=false .venv/bin/python -m app.job --once --limite 20
DRY_RUN=false .venv/bin/python -m app.job          # servicio: días hábiles 09:00
.venv/bin/pytest -q && .venv/bin/ruff check .
```

Las plantillas están en `app/mensajes.py`.

## Estadística diaria

Justo después de cada envío diario (y al final de `--once`) llega a los correos de `destinatarios.txt` la estadística del día, una sola vez por día: **filas = curso de vida, columnas = aseguradora (COOSALUD, FOMAG)** y en cada cruce los pacientes invitados ese día. Incluye totales por aseguradora, correos enviados (un correo familiar cuenta una vez) y correos fallidos. El cuerpo trae solo conteos. Si falla, se reintenta en la siguiente ejecución del día.

- **Excel adjunto** (`demanda_inducida_AAAA-MM-DD.xlsx`): una fila por paciente invitado ese día, con tipo y número de documento, nombres y apellidos, fecha de nacimiento, sexo, curso de vida, EPS, teléfono (`Teléfono`, si está vacío `Celular`), correo y estado ("Enviado", "Enviado (correo familiar, N pacientes)" o "No enviado (motivo)"). Contiene datos personales: compártalo solo con el equipo autorizado. Si DNA Plus falla, la estadística sale sin Excel y queda una alerta `ALERT`.

## Reporte semanal de resultados

Los lunes a la `HORA_REPORTE` (08:00) llega a los correos de `destinatarios.txt` (uno por línea, fuera de git) un resumen de los 7 días anteriores, **sin datos de pacientes**: correos enviados, pacientes incluidos, invitaciones/recordatorios/últimos avisos, entregados, abiertos y clics en AdrianaBOT (Brevo, etiqueta `demanda-inducida`), rebotes, valoraciones realizadas hasta 30 días después de un correo (semana y año), bajas voluntarias y avisos de correo equivocado.

```bash
.venv/bin/python -m app.job --reporte              # DRY_RUN=true: calcula, no envía
DRY_RUN=false .venv/bin/python -m app.job --reporte
```
