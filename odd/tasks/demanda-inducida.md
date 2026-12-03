# Demanda inducida – Ruta PyM por curso de vida

Objective: personalized email per life course inviting PyM capitated patients (Coosalud, FOMAG) without a valoración integral in the current year to book through WhatsApp.
Branch: `feat/campana-sms` · Project: `demanda_inducida/` · Test runner: `pytest`.

## Specs

- **S1** — "creemos otra carpeta que se llame demanda_inducida, que sera para la ruta de PYM por curso de vida".
- **S2** — Population: "inducir a los pacientes del contrato de PYM de Coosalud y FOMAG que en le año 2026 no han atendido en el consulta de Medicina General con la finalidad 11" = usuariosporcontrato 1125/1124/1118 + usuarios.Estado='ACTIVO' (same rule as campana-sms S3), without consultas 890201 + Finalidad_consulta '11' since January 1 of the current year.
- **S3** — Content: "diseñes un correo personalizado de acuerdo a su curso de vida motivandolo a agendar su cita atraves de nuestro canal virtual (WhatsApp) que diga Dar click aqui". WhatsApp: "el número de WhatsApp es 3112720245" -> https://wa.me/573112720245 with prefilled text.
- **S4** — Drafts per life course given on 2026-12-03 (accepted implicitly; user replied with the WhatsApp number).

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S1-S4 | inline | done (pending .env + go-live decision) | next |

## Log

- **L1** (2026-12-03, user): request quoted in S1-S3. Evidence: PyM ACTIVO without VI in 2026: 7,006; with valid email 4,223 (Coosalud 4,034, FOMAG 189). Brevo plan: 5,000 emails/month.
- **L2** (assumptions, configurable): one email per patient, no resend within 90 days; batches of 150 per business day at 09:00 (~3,000/month); no "gratis" claim (to confirm); no opening hours in the email (not provided).
- **L3** (evidence, T1): 27 tests pass. Dry run on production 2026-12-03: capitados PyM ACTIVO 7,644, con VI 2026 638, sin correo 2,783, pendientes 4,223 (adultez 2,034, juventud 967, infancia 232, adolescencia 234, primera infancia 166, vejez 590; COOSALUD 4,034, FOMAG 189). At 150/business day ~ 28 business days to cover all.
