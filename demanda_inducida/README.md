# Demanda inducida – Ruta PyM por curso de vida

Envía un correo personalizado según el **curso de vida** a los pacientes **capitados PyM (Coosalud y FOMAG) activos** que **no tienen Valoración Integral en el año en curso** (consulta `890201` con finalidad `11`), invitándolos a agendar por **WhatsApp** con el botón **"Dar click aquí"** (`https://wa.me/573112720245` con el mensaje ya escrito).

| Regla | Criterio |
|---|---|
| Población | `usuariosporcontrato` con contratos `1125`, `1124`, `1118` + `usuarios.Estado = 'ACTIVO'` |
| Ya tiene valoración | `consultas` `890201` + finalidad `11` desde el 1 de enero del año en curso (`consultas` → `factura` → paciente) |
| Correo | `usuarios.email`, si no es válido `usuarios.CorreoElectrónico` |
| Curso de vida | Res. 3280: 0-5, 6-11, 12-17, 18-28, 29-59, 60+ (asunto, saludo y texto propios; tú para jóvenes, usted para adultos y mayores; a la familia en la infancia) |
| Ritmo | `LIMITE_POR_EJECUCION` (150) por día hábil a las `HORA_ENVIO` (09:00); festivos de Colombia excluidos |
| Sin repetir | Nadie recibe otro correo antes de `REENVIO_DIAS` (90) días |

La base se abre en solo lectura. Los logs no muestran correos ni nombres. El registro local (`data/registro_demanda.sqlite3`) guarda solo id del paciente, curso de vida, EPS y resultado. Los correos llevan la etiqueta `demanda-inducida` en Brevo (Transaccional → Email → Registros).

```bash
cp .env.example .env && chmod 600 .env
.venv/bin/python -m app.job --once                 # DRY_RUN=true: conteos, no envía
DRY_RUN=false .venv/bin/python -m app.job --once --limite 20
DRY_RUN=false .venv/bin/python -m app.job          # servicio: días hábiles 09:00
.venv/bin/pytest -q && .venv/bin/ruff check .
```

Las plantillas están en `app/mensajes.py`.
