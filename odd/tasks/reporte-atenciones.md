# Reporte diario de atenciones

Objective: daily 5:30 p.m. (America/Bogota) email with the day's completed attentions (summary in body + Excel attachment) from the clinic's MySQL (DNA Plus).
Branch: `feat/reporte-atenciones` · Delivery: ask-on-risk · Test runner: `pytest` (project `reporte_atenciones/`).

## Specs

- **S1** — Source: "las atenciones salen de una BD que te dare en el .env". MySQL ("el motor es MySQL"), variable `ATENCIONES_DATABASE_URL`. Access is read-only from the code (the provided user has write privileges; every session is opened `READ ONLY`). Never selects clinical columns.
- **S2** — Filter: "un agente que filtre las atenciones realizadas en el dia". Completed attention = `agenda.Estado = 'Atendido'` with `fecha_cita` = the report date (America/Bogota). User: "Atendido es como su nombre lo dice que se atendio, y Cumplida es que se activo su cita". `Cumplida` is NOT counted as attended; shown separately as "activated, not closed" (assumption, proposed to the user).
- **S3** — Schedule: "que nvie diario a las 5:30pm". Daily at 17:30 America/Bogota. One email per report date (idempotent across restarts).
- **S4** — Recipients: "un correo a los correos que yo te de". Configurable list `REPORTE_DESTINATARIOS` (pending: user will provide the addresses).
- **S5** — Content: "las dos cosas" = totals in the email body + detailed list as Excel attachment. Body: per doctor and per entity: atendidos (`Atendido`), inasistentes (`Asignada`), no se atendieron (`Cumplida`), cupos libres (`Sin asignar`) (L15-L16); by site and appointment type: attended counts. Entity = contract entity, else patient EPS (`usuarios.Codigo_eps` -> `tventidades`); free slots have no entity -> row "Sin entidad (cupos libres)". Excel: one row per attention: hour, document type, document, patient name, doctor, site, entity, appointment type name — `agenda.TipoCita` is a CUPS code, shown as its name from `tipoconsultas` (L13) (`Programa` dropped: always NULL in production, see L8). No clinical data (Ley 1581).
- **S6** — Sending: "pásalo a Brevo" (supersedes Microsoft Graph, see L11). Brevo transactional email API (`POST https://api.brevo.com/v3/smtp/email`, header `api-key`), HTML body + base64 `.xlsx` attachment, from a sender verified in Brevo. Excel goes through a third party (Brevo): must be covered as data processor (Ley 1581).
- **S7** — Safety (carried from prior work): `DRY_RUN=true` by default (build report, do not send); secrets only from env; logs never contain secrets, full documents, phones or full patient names.

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S1, S7 | inline | done | 4be8647 |
| T2 | S1, S2 | inline | done | 7533bfa |
| T3 | S5 | inline | done | ce3a301 |
| T4 | S6, S7 | inline | superseded by T7 | e0ace05 |
| T5 | S3, S4 | inline | done | 1a08838 |
| T6 | S6 | inline | done | 2d20791, ec66e55 |
| T8 | S5 | inline | done | c5cd7cf |
| T9 | S5 | inline | done | fd8c555 |
| T7 | S6, S7 | inline | done | 0f59f74 |

- T1: scaffold `reporte_atenciones/` (pyproject, config, read-only MySQL engine, masked logging).
- T2: attentions repository: schema join discovery + query for a date (attended rows + Cumplida count).
- T3: report builder: body summary (HTML + text) and Excel attachment.
- T4: Microsoft Graph mail client (token + sendMail with attachment, retries, DRY_RUN).
- T5: scheduler 17:30 Bogota + `--once` / `--fecha`, idempotent send log, recipients config.
- T7: replace Graph client with Brevo email client (settings, client, tests, job wiring).
- T6: README with Microsoft 365 admin setup (app registration + RBAC scope) and deployment.

Route evidence: no Writer trigger (units depend on each other; single session) — all inline.

## Log

- **L1** (2026-11-30, user): "Ya no haremos los recordatorios porque ya lo solucionaron en su apartado original, ahora haremos esto, un agente que filtre las atenciones realizadas en el dia, que nvie diario a las 5:30pm un correo a los correos que yo te de. Entediste?"
- **L2** (user): "las atenciones salen de una BD que te dare en el .env" · "el motor es MySQL".
- **L3** (user): content = "las dos cosas" (totals + listing).
- **L4** (user): "Atendido es como su nombre lo dice que se atendio, y Cumplida es que se activo su cita".
- **L5** (user): "Nustros correos son Outlook" · "si, es Microsoft 365 y tenemos nuestro dominio".
- **L6** (evidence): DB `dnaplus_web_magdalena`, MySQL 8.0.42, 824 tables. `agenda` last 30 days: Atendido 2147, Asignada 704, Sin asignar 693, Cumplida 68; column `Cumplida` always NULL. Lookup tables: `usuarios`, `sedes`, `entidades_adm`. DB user has write privileges → code enforces READ ONLY sessions.
- **L7** (decision): new project folder `reporte_atenciones/`; recordatorios paused (kept intact). Local SQLite file for the send log (single table, no extra infra).
- **L8** (evidence, T2): joins verified on production with aggregate counts (620/620 last 7 days): usuarios.IdUsuario, empleados.`Código_empleado`, sedes.IdSede, contratos.idContrato -> tventidades.Codigo (entidades_adm does not match: codes carry regime suffixes). `agenda.Programa` always NULL -> dropped. Session read-only verified (`@@transaction_read_only = 1`). 2026-11-27: 117 attended, 6 activated-not-closed, 0 missing fields, 3.4 s.
- **L9** (evidence, T5): dry run against production: 2026-11-27 atendidas=117 activadas_sin_cerrar=6 attachment 13,784 bytes; 2026-11-30 (08:09) atendidas=11. 63 tests pass.
- **L10** (evidence, T6): Graph app-only scoped with Exchange RBAC for Applications; Entra Mail.Send must NOT be granted (additive tenant-wide). README documents admin setup. Pending from user: recipients, sender mailbox, deploy host, Graph app registration.
- **L11** (2026-11-30, user): "pásalo a Brevo" — after being told Graph vs Brevo tradeoffs. S6 rewritten; T6 reopened; T7 added. Brevo docs: 201 {messageId}; sender must be verified; xlsx allowed.
- **L12** (evidence, T7): Brevo client in place, 61 tests pass; dry run against production 2026-11-30 16:04: atendidas=82, activadas_sin_cerrar=7, attachment 11,681 bytes.
- **L13** (2026-11-30, user): "si, llegó bien, ahora modificar que por tipo de cita me traiga su nombre y no el cups". Test email via Brevo delivered (201). Evidence: `tipoconsultas` (CUPS -> Tipo_Consulta) matches 2225/2225 attended in 30 days; it has 1 duplicated CUPS -> aggregate to one name per code; fallback to the raw code if missing. T8 added.
- **L14** (evidence, T8): production 2026-11-27 rows=117 (=expected), 2026-11-30 rows=84 (=expected); no unnamed codes. 62 tests pass.
- **L15** (2026-11-30, user): "En el cuerpo del correo coloca que por cada medico muestre cuantos atendidos tuvo, cuantos innasistentes (eso son los que tienen el estado de Asiganada), cuantos no se atendieron, y cuantos cupos libres (del estado sin asignar), tambien en el cuadro por entidad dame ese mismo detalle."
- **L16** (user): "si, Cumplida son los que no se atendieron". Evidence: states last year Atendido 25320, Asignada 8242, Sin asignar 7224, Cumplida 583, Bloqueada 49 (excluded). Asignada has agenda.Entidad in 2/645 -> patient EPS covers 645/645; patient EPS == contract entity for 2222/2225 attended. Sin asignar has no patient. Agenda hours 02:00-16:00 (all past at 17:30).
- **L17** (evidence, T9): production 2026-11-27 totals Atendido 117 / Asignada 33 / Cumplida 6 / Sin asignar 33 == direct agenda counts; matrix sums == totals; 2026-11-30 84/20/5/69 match. 68 tests pass.
- **L18** (2026-12-02, user): "son varios correos de destinatarios, hay una forma para no poner los correos en el .env?" -> chose file option; recipients read from reporte_atenciones/destinatarios.txt (one per line, # comments, re-read on every send, invalid entry => run fails with ALERT, nothing sent), git-ignored; REPORTE_DESTINATARIOS kept as fallback. User file: 4 valid @sism.com.co. 73 tests pass.
- **L19** (2026-12-02, user): "El correo de reportes coloca que se envie a las 8am de lunes a viernes con la informacion del dia anterior" + "la opción 1, el lunes que mande el viernes". Evidence: weekend attentions last 12 m: Saturday 53 (3 days), Sunday 1. Rule: Tue-Fri report previous day; Monday reports Friday plus Saturday/Sunday only if they had attentions (separate emails). Cron mon-fri 08:00. Dry run 2026-12-02 -> report 2026-12-01 (102 attended). 79 tests pass.
- **L20** (2026-12-02, user): "sí, agrega los festivos de Colombia". Package holidays 0.110 (CO, Ley Emiliani; includes Ley 2578 de 2026 Virgen de Chiquinquirá, verified in news). Rule: report = last business day before today; non-business days in between reported only if they had attentions; no send on holidays. 86 tests pass.
