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
