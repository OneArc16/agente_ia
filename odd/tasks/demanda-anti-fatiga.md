# Demanda inducida sin fatiga

Objective: make induced-demand emails non-massive and non-repetitive (one email per family, capped sequence, birthday timing, cross-campaign weekly cap, capacity-based volume, voluntary opt-out, results report).
Branch: `feat/demanda-anti-fatiga` · Projects: `notificaciones/`, `demanda_inducida/`, `campana_sms/` · Test runner: `pytest`.

## Specs

- **S1** — User (L1): "como haremos para que los envios no sean masivos en la de demanda inducida y que no se repitan para no ser cansones" + "si haz la implementatcion como me indicas" (L2), i.e. the 7 recommendations below.
- **S2** (rec. 3) — One email per address: patients sharing an email get a single family email listing them.
- **S3** (rec. 2) — Max 3 contacts per patient per calendar year (invitation, reminder ~30 days, last notice ~60 days), distinct texts; stop when: valoración integral done, 890201 appointment scheduled, wrong-recipient report, opt-out; skip the 3rd email if none of the previous ones was opened.
- **S4** (rec. 6) — Voluntary opt-out link "No deseo recibir más invitaciones" (Ley 1581), per address, scope induced demand.
- **S5** (rec. 1) — First invitation in the patient's birthday month; catch-up for birthdays already past this year.
- **S6** (rec. 4) — Cross-campaign cap: at most one IPS SISM email per address per 7 days; vaccination has priority (it records, induced demand checks).
- **S7** (rec. 5) — Daily volume = min(LIMITE_POR_EJECUCION, FACTOR_CUPOS x free 890201 slots in the next 14 days).
- **S8** (rec. 7) — Weekly results email: sent, opened, clicked, valoraciones done after the email, opt-outs, wrong-recipient reports, bounces.

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S2, S4, S6 | inline | done (RED 9 failed → GREEN 40 passed) | 5559960 |
| T2 | S2, S3, S5, S6, S7 | inline | done (RED import errors → GREEN 70 passed) | 150252a |
| T3 | S6 | inline | done (RED 1 failed → GREEN 99 passed) | d2d88f6 |
| T4 | S8 | inline | done (78 passed demanda, 41 notificaciones) | ef4170d |
| T5 | all | inline | done | (this commit) |

- T1: notificaciones: address-level suppression, opt-out store + /b/{token} page, shared contact log.
- T2: demanda_inducida: family grouping, 3-step sequence with stops, birthday timing + catch-up, weekly cap, capacity-based limit, templates per step/family, opt-out link.
- T3: campana_sms vaccination records its sends in the shared contact log.
- T4: weekly results email for induced demand.
- T5: READMEs, .env.example, deployment guide.

## Log

- **L1** (2026-12-03, user): question quoted in S1; recommendations given (3, 2, 6 first; then 1; then 4, 5; 7 measurement).
- **L2** (2026-12-03, user): "si haz la implementatcion como me indicas".
- **L3** (decisions): REENVIO_DIAS (90) replaced by DIAS_ENTRE_PASOS (30) + MAX_PASOS (3) per calendar year (valoración integral also resets on January 1). Wrong-recipient suppression becomes address-level (a family shares the address). Opt-out is address-level for induced demand only; vaccination reminders are not affected.
- **L4** (2026-12-03, scope): SIAU list keeps one row per reported patient (expanding to every patient of the address would need email-hash lookups in DNA Plus); induced demand still suppresses the whole address.
- **L5** (evidence): production dry run 2026-12-03 — 7,644 capitated, 638 with VI, 86 with scheduled 890201, 4,157 pending → 3,488 addresses; 411 free 890201 slots / business days × 2.5 → limit 114 emails covering 192 patients. Weekly report dry run OK (reads DNA Plus, Brevo aggregated report, recipients file). Real send log had 0 rows (column migration trivial; covered by test).
- **L6** (next): deploy notificaciones (opt-out page) before enabling DRY_RUN=false; vaccination must share NOTIFICACIONES_DB_PATH so the weekly cap sees its sends.
