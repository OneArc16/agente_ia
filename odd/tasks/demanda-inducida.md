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
| T2 | L4 | inline | done | next |
| T3 | L4 | — | pending decision | |
| T1 | S1-S4 | inline | done (pending .env + go-live decision) | next |

## Log

- **L1** (2026-12-03, user): request quoted in S1-S3. Evidence: PyM ACTIVO without VI in 2026: 7,006; with valid email 4,223 (Coosalud 4,034, FOMAG 189). Brevo plan: 5,000 emails/month.
- **L2** (assumptions, configurable): one email per patient, no resend within 90 days; batches of 150 per business day at 09:00 (~3,000/month); no "gratis" claim (to confirm); no opening hours in the email (not provided).
- **L3** (evidence, T1): 27 tests pass. Dry run on production 2026-12-03: capitados PyM ACTIVO 7,644, con VI 2026 638, sin correo 2,783, pendientes 4,223 (adultez 2,034, juventud 967, infancia 232, adolescencia 234, primera infancia 166, vejez 590; COOSALUD 4,034, FOMAG 189). At 150/business day ~ 28 business days to cover all.
- **L4** (2026-12-03, user): previews delivered OK. Changes requested: "el mensaje antes del boton de whatsapp, que diga algo como Agenda tu cita con nuestro asistente virtual AdrianaBOT que esta disponible 24/7 y agregar los horarios de atencion en nuestra sede Lunea a jueves de 7am a 12m y 1pm a 4:30pm y viernes 7am a 12m y 1pm a 4pm, en el correo decirle al afiliado quien es su asegurador y que IPS SISM es su ips de su atencion primaria en salud para evitar desconfianza al paciente pensando de que sea fraude, adicional creanos un enlace donde el usuario nos notifique de que ese correo no corresponde a la persona que lo esta recibiendo y necesitamos solucion para que nos notifique y se genere un listado y nosotros podamos hacer la actualizacion en la bd." -> T2 (AdrianaBOT CTA, opening hours, insurer + primary-care IPS line) inline now; T3 (wrong-recipient link) pending design decision.
- **L5** (evidence, T2): CTA "AdrianaBOT, nuestro asistente virtual disponible 24/7" (tú/usted/ustedes), opening hours block, trust line with insurer (Coosalud EPS / FOMAG full name) and "IPS de atención primaria en salud" before the button. 39 tests pass.
- **L6** (2026-12-03, user): "En el correo no este el primer nombre, sino el primer nombre y el primer apelliido para que sea mas facil la identificacion" -> demanda inducida greets/subjects with first name + first surname. 48 tests pass.
- **L7** (2026-12-03, user): 12 life-course banners (cabecera/pie x 6) generated and uploaded to Brevo Multimedia. Code: IMG_CABECERA_URL_<CURSO> / IMG_PIE_URL_<CURSO> with fallback to IMG_CABECERA_URL / IMG_PIE_URL. 51 tests pass. Pending: the 12 URLs in demanda_inducida/.env.
- **L8** (evidence): 12 banner URLs verified (public, img.mailinblue.com, 1200x360 / 1200x260, no duplicates, visually mapped to the right life course). 6 previews with banners + name/surname + insurer line delivered to fcorrea.
- **L9** (2026-12-03, user): "En el correo de valoreciones no visualizo el enlace para cancelar el correo, pregunta que si no conoce al destinatario dar clic aqui para cancelar el envio en en los proximos induciones" -> cause: NOTIFICACIONES_* missing in demanda_inducida/.env (link hidden by design). Text changed to a visible box: "¿No conoce a {nombre}? Dé clic aquí para cancelar el envío de las próximas invitaciones a este correo." 52 tests pass.
