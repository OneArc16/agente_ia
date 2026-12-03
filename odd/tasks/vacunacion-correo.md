# Recordatorio de vacunación por correo

Objective: automatic daily email (Brevo) to guardians of PyM capitated ACTIVO children, 7 days before each vaccination milestone of the PAI schedule, as induced demand from IPS SISM.
Branch: `feat/campana-sms` · Project: `campana_sms/` (module `app/vacunacion/`) · Test runner: `pytest`.

## Specs

- **S1** — Schedule source: `docs/Esquema_Vacunacion_Menores_5_Anos_PAI_Colombia.xlsx` ("ESTE ES EL ESQUEMA DE VACUNACION EN COLOMBIA PARA MENORES DE 5 AÑOS").
- **S2** — Population: "TODOS LOS AFILIADOS CAPITADOS DEL CONTRATO DE PYM ACTIVOS" = usuariosporcontrato 1125/1124/1118 + usuarios.Estado='ACTIVO' (same rule as campana-sms S3).
- **S3** — Timing: "7 DIAS ANTES QU EL NIÑO NECESITE COLOCAR LA VACUNA. EJEMPLO SI LA VACUNA ES A LOS 2 MESES DE EDAD QUE ENVIE EL CORREO AL MES 7 DIAS ANTES QUE CUMPLA LA EDAD INCLUYENDO LA VACUNA QUE SE LE TIENE APLICAR".
- **S4** — Recipient: "EL CORREO LO SACAS DE LA BD DEL USUARIO" (usuarios.email, fallback usuarios.CorreoElectrónico).
- **S5** — Automation: "HAZ LA CONFIGURACION DE CODIGO PARA QUE SE HAGA AUTOMATICAMENTE".
- **S6** — Content: "EL CORREO DEBE SER UN INDUCCION A LA DEMANDA DE PARTE DE IPS SISM PARA QUE TRAIGAN AL NIÑO Y SE VACUNE, DANDOLE LA IMPORTANCIA DE QUE LA VACUNA LES PROTEGE SU SALUD DE ENFERMEDADES FUTURAS."

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T2 | L9 | inline | done | next |
| T1 | S1-S6 | inline | done (pending Brevo email key + sender in campana_sms/.env) | next |

- T1: milestones from the sheet, child selection, Brevo email client, email content, daily scheduler with idempotent send log, tests, README.

## Log

- **L1** (2026-12-02, user): request quoted in S1-S6.
- **L2** (evidence): PyM ACTIVO children born since 2020-12-01: 245; valid email 181 (`email` 176, `CorreoElectrónico` 15); by age: 0-11 m 12 (7 with email), 12-23 m 21 (13), 2-5 y 212 (161).
- **L3** (assumptions, to confirm): milestone ages = standard target of each range (2, 4, 6, 7, 9, 12, 18 months; influenza annual at 2, 3, 4 years; 5 years). Newborn doses excluded (applied at birth). Measles-rubella "dosis cero" excluded (conditional on circular). No vaccination history available (no PAIWEB access), so the email says the vaccines "le corresponden" and asks to ignore if already applied.
- **L4** (evidence, T1): 73 tests pass. Dry run on production 2026-12-02: ninos 245, con correo 181, due today 11 (4 without email; by milestone 4a 1, 3a 2, 5a 2, 12m 1, 18m 1). Forecast next 30 days: 15 emails, max 3/day.
- **L5** (2026-12-02): email settings accept reporte names (BREVO_API_KEY, REPORTE_REMITENTE_EMAIL) via aliases; preview email (fictitious child "Tomas", 2m) to fcorrea@sism.com.co: Brevo 201, event delivered 11:53:26. 74 tests pass.
- **L6** (2026-12-02, user): "LLEGÓ BIEN, SE NOS OLVIDO COLOCAR LOS HORARIOS DE VACUNACION LUNES A VIERNES DE 8:00AM 12:00M A 01:00PM A 04:00PM" -> email shows "Horario de vacunación: lunes a viernes de 8:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:00 p. m." (HTML and text). 75 tests pass.
- **L7** (2026-12-02, user): "EN @campana_sms/img/ TE DEJE DOS IMAGENES LA CEBECERA Y EL PIE DE PAGINA PARA EL CORREO, COLOCALOS PARA LOS CORREOS DE VACUNACION". Banners 1200x360 (128 KB) and 1200x260 (101 KB). Email clients block data: URIs (Gmail) and attachments do not render inline, so banners are referenced by public https URL (VACUNACION_IMG_CABECERA_URL / VACUNACION_IMG_PIE_URL); without URLs the email renders without images. Pending: user uploads to Brevo Biblioteca and provides URLs. 81 tests pass.
- **L8** (evidence): banner URLs hosted on img.mailinblue.com, public, 1200x360 / 1200x260 (originals). Preview email with both banners to fcorrea@sism.com.co delivered 16:00:26.
- **L9** (2026-12-02, user): "en el proyecto de campaña sms, hay que generar un reporte y enviarlo a los destinatarios de esta ruta @campana_sms/destinatarios.txt , en el reporte deben ir las estadisticas de correos enviados por vacunas segun el esquema que te dimos, con una columna pivote por las EPS del contrato de PYM." + frequency: "Despues de haber enviado todos los correos del dia". -> T2: daily stats email after the vaccination run; rows = schedule vaccine/dose, columns = PyM EPS (Coosalud EPS042, FOMAG FIDU24) + total; sent even when 0 (assumption, configurable); recipients file campana_sms/destinatarios.txt (6 valid @sism.com.co, git-ignored). Send log stores EPS per email from now on.
- **L10** (evidence, T2): stats email (vaccine/dose rows x EPS columns + total, failures), sent once per day after the run; send log now stores EPS (old DBs migrated). Recipients file: 6 valid @sism.com.co. Dry run 2026-12-02: run ok, stats total=0 (dry run records nothing). 94 tests pass.
- **L11** (2026-12-02, user): "llegó bien, actívalo con DRY_RUN=false por el dia de hoy, porque mañana lo subo a produccion en una vps". Ran once with DRY_RUN=false (env override, .env untouched): 7 reminders sent, 0 failed at API; stats report sent to 6 recipients (total=7). Brevo events: 1 hard bounce (5a COOSALUD, gmail account does not exist), 1 soft bounce (4a COOSALUD, mailbox full). Bounces are recorded as sent locally (accepted by Brevo); Brevo blocklists hard bounces automatically. Pending: VPS deployment tomorrow.
- **L12** (2026-12-03, user): test child RC (Coosalud, 2m) with user email; reminders-only run sent 2 (2m test to user, 18m FOMAG real), both delivered. Then "NO quiero prueba, manda los correos hoy como si fueran produccioy tambien las estadisticas, es oficial": full run with DRY_RUN=false: 0 new reminders (9 already sent, 3 without email), stats for 2026-12-03 sent to 6 recipients (total=2, includes the 2m email that went to the user address).
- **L13** (2026-12-03, user): "sí, cámbialo también en vacunación" -> vaccination reminders use the child first name + first surname. 97 tests pass.
- **L14** (2026-12-03, user): "sí, cámbialo también en vacunación" -> vaccination reminders use the same visible box: "¿No conoce a {nombre}? Dé clic aquí para cancelar el envío de los próximos recordatorios de vacunación a este correo." 98 tests pass.
