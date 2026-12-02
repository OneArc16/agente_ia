# Campaña SMS — Valoración Integral

Objective: SMS invitation (Onurix) to schedule the "Valoración Integral de su Salud" for patients without a valoración integral, adapted to their life course.
Branch: `feat/campana-sms` (from `feat/reporte-atenciones`) · Delivery: ask-on-risk · Test runner: `pytest` (project `campana_sms/`).

## Specs

- **S1** — Provider: "Quitemos Onuryx, volvemos a brevo pero ya con creditos comprados" (supersedes Onurix, L5). Brevo transactional SMS (`POST https://api.brevo.com/v3/transactionalSMS/send`, header `api-key`, JSON `sender`, `recipient`, `content`, `type`). Credentials only from env (own SMS-only key). DRY_RUN default true.
- **S2** — Campaign (pending design, L1): "vamos hacer un mensaje de invitacion a agendar su cita de Valoracion Integral de Promocion y Mantenimiento, pero envialo solamente como Valoracion Intregal de su Salud, hazlo de acuerdo a su curso de vida ... calculo del curso de vida por su fecha de nacimiento ... verifica en la tabla si se atendio con la consulta de 890201 (Medicina General) con finalidad de valoracion integral. SI no se ha atendido se le envia el sms". Message ≤160 characters; user example: "Hola Daniel, en IPS SISM te invita a que agendes tu cita para tu chequeo general en salud de tu curso de vida, agendate aqui CRA 19 #26B-53 Los naranjos".
- **S3** — Population rule: "solo los sms se enviaran a los capitados de Coosalud y Fiduprevisora (FOMAG)" · "LA TABLA DE LOS CAPITADOS SE LLAMA USUARIOSPORCONTRATO VERIFICA PORFA, LOS CONTRATOS CAPITADOS SON LOS ASISTENCIAL Y PYM DE FOMAG Y COOSALUD". Capitated (PyM only, L10) = `usuariosporcontrato.idContrato IN (1125 COOSALUD CONT PYM, 1124 COSSALUD PYM, 1118 FOMAG PYP)`, joined to `usuarios` by `NoDocumento = Identificación_usuario`. AND `usuarios.Estado = 'ACTIVO'` (L11).

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S1 | inline | superseded by T3 | 498f3a9, 1535991 |
| T3 | S1 | inline | done | 14bd943 |
| T2 | S2, S3 | inline | done (blocked on Brevo SMS activation) | next |

- T1: Onurix client (send, balance, message state), test script for ONE phone, tests.
- T2: candidate query (life course, valoración integral lookback, capitados), message templates, campaign runner.

## Log

- **L1** (2026-12-01, user): campaign request (quoted in S2). Evidence: valoración integral = `consultas.Codigo_Tipo_consulta='890201' AND Finalidad_consulta='11'`, linked `consultas.No_interno -> factura.No_interno -> factura.IdUsuario` (1438/1439); agenda.Finalidad unreliable (mostly 44). Phone in `usuarios.Teléfono` (Celular empty). Active patients with mobile and no VI in 12 m: 46,738; attended in 24 m: 6,416.
- **L2** (user): "Antes de continuar una regla, solo los sms se enviaran a los capitados de Coosalud y Fiduprevisora (FOMAG)". Evidence: no capitados table; `usuarios.Capitado` and `usuarios.Contrato` empty; `afiliados` is another EPS (ESS133). Proposal: `usuarios.Codigo_eps IN ('EPS042','FIDU24') AND Estado='ACTIVO'` (FOMAG 33,363 + Coosalud 8,791). Coosalud PyM capitated contracts ended 2025-12-31. User: "En un rato seguimos con esta regla".
- **L3** (user): Brevo SMS replaced by Onurix (S1). Docs read: docs.onurix.com (send_sms, errors, balance, message_state, best_practices).
- **L4** (evidence, T1): Onurix balance 10 (free tier); test SMS to the user's phone accepted, state 'Enviado', 1 credit, balance 9. Free tier prefixes 'ONURIX.COM SMS DEMO: ' (21 chars) -> keep text <=139 chars while on the free tier. Live `messages-state` returns a list (docs show an object) -> client unwraps it. Paid tier needs RUT, cámara de comercio, ID and signed contract (CRC).
- **L5** (2026-12-01, user): "Quitemos Onuryx, volvemos a brevo pero ya con creditos comprados". Also asked about PAIWEB vaccination follow-up (separate process, no public API; recommended downloaded report or EPS lists; awaiting answer).
- **L6** (evidence, T3): Brevo SMS test to the user phone accepted (messageId returned), sender IPSSISM; /send response does not include credits (usedCredits/remainingCredits absent).
- **L7** (2026-12-01): Brevo SMS test rejected (aggregated report rejected=1, no reason in log): no SMS Sender ID registered. User submitted Sender ID request (Colombia) with sample = vaccination draft B: "IPS SISM: a SOFIA le faltan sus vacunas de los 5 años y son GRATIS. Ven con su carnet a Cra 19 #26B-53 Los Naranjos. ¡Vacunar es proteger!" (user chose B). Waiting approval. Vaccination process is separate; data source pending (PAIWEB report or EPS list).
- **L8** (evidence): sender "IPS SISM" approved (Colombia, promotional+transactional); /send still returns 201 but report shows rejected=2. Legacy /v3/transactionalSMS/sms returns synchronously 400 invalid_parameter: "Your SMS sending status is not yet activated. Please contact us at contact@sendinblue.com to request activation." -> account-level SMS activation needed from Brevo support.
- **L9** (2026-12-02, user): "LA TABLA DE LOS CAPITADOS SE LLAMA USUARIOSPORCONTRATO VERIFICA PORFA, LOS CONTRATOS CAPITADOS SON LOS ASISTENCIAL Y PYM DE FOMAG Y COOSALUD". Evidence: usuariosporcontrato (~1M rows: idContrato, TipoDocumento, NoDocumento, IdCentro). Rows: 1115=54,155, 1125=54,175, 1117=472, 1118=467; 99.98% match usuarios by document; ~1% different doc type (TI->CC). Only 7,190 of Coosalud capitated are usuarios.Estado=ACTIVO. Contracts 1124/1125 end 2025-12-31 in `contratos` (1125 still loaded). Distinct capitated: Coosalud 54,147, FOMAG 470; with VI in 12 m: 1,112; SMS candidates (mobile, no VI 12 m): 47,952 all / 6,081 only ACTIVO. Collations differ (utf8mb3_general_ci vs utf8mb4_spanish_ci) but join ran in 3 s.
- **L10** (2026-12-02, user): "SOLO TRABAJAREMOS SOLO CON PYM" -> contracts 1125, 1124, 1118 (asistencial 1115/1117 excluded).
- **L11** (2026-12-02, user): "Y ESTADO ACTIVO" -> 6,080 candidates. Assumptions (configurable, to confirm): VI lookback 12 months; no resend to the same patient within 90 days; send window 08:00-20:00 Bogota; batch limit per run; templates per life course = drafts proposed on 2026-12-01 (minors addressed to guardian, vejez in "usted").
- **L12** (evidence, T2): campaign runner implemented, 53 tests pass; dry run on production: capitados PyM ACTIVO 7,641, con VI 830, sin movil 733, pendientes 6,078 (primera infancia 207, infancia 312, adolescencia 312, juventud 1,428, adultez 2,971, vejez 848). No SMS sent.
- **L13** (2026-12-02, user): "cONSIDERA CON VALORACION A QUIEN LA TUVO A PARTIR DEL INICIO DE CADA AÑO, EL DE LOS 90 DIAS SI LO TIENES BIEN, TAMBIEN YA PEGUE EL DATABASE URL" -> VI window = from January 1 of the current year (replaces VI_MESES=12); REENVIO_DIAS=90 confirmed.
- **L14** (evidence): VI window = Jan 1 of current year; 53 tests pass; dry run with campana_sms/.env (DB URL set by user): capitados 7,641, con VI 2026: 638, sin movil 734, pendientes 6,269 (primera infancia 214, infancia 318, adolescencia 327, juventud 1,477, adultez 3,064, vejez 869). Note: on January 1 everyone without VI that year becomes eligible again (subject to the 90-day rule).
