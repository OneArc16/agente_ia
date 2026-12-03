# Notificaciones – "Este correo no es para mí"

Objective: wrong-recipient reporting for patient emails: signed link in each email -> confirmation page -> report stored + email suppressed for that patient in all senders -> daily Excel list to SIAU to fix the record in DNA Plus. Local first.
Branch: `feat/campana-sms` · Project: `notificaciones/` (FastAPI + SQLite, installable package used by the senders) · Test runner: `pytest`.

## Specs

- **S1** — User (L1): "creanos un enlace donde el usuario nos notifique de que ese correo no corresponde a la persona que lo esta recibiendo y necesitamos solucion para que nos notifique y se genere un listado y nosotros podamos hacer la actualizacion en la bd."
- **S2** — Approved design (L2: "Queremos crear la implementacion que nos recomendaste, vamos hacerlo local para hacer las pruebas"): HMAC-signed link without personal data; GET shows a confirmation page, only POST registers (mail scanners pre-open links); report idempotent; email suppressed for that patient in demanda inducida and vacunación; daily business-day 08:00 email to SIAU with an Excel (document type/number, name, reported email, date, origin); DNA Plus stays read-only (humans update).

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S2 | inline | done | 807ae0f |
| T2 | S2 | inline | done | 933cb79 |
| T3 | S2 | inline | done (pending local e2e) | next |

- T1: package `notificaciones`: tokens, store, sender helpers (link + suppression), web confirmation pages.
- T2: daily SIAU report (Excel from DNA Plus read-only + Brevo).
- T3: integrate senders: demanda_inducida and campana_sms vacunación (footer link + skip suppressed).

## Log

- **L1** (2026-12-03, user): request quoted in S1.
- **L2** (2026-12-03, user): approved recommended design, local testing first.
- **L3** (decisions): token payload = internal patient id + origin + short SHA-256 of the email, HMAC-SHA256 signed, base64url (no names, documents or emails in the URL). Suppression key = (patient id, email hash): a corrected email in DNA Plus is not suppressed.
- **L4** (evidence, T1-T3): notificaciones 22 tests; demanda_inducida 42; campana_sms 96. Senders install the package with `pip install -e ../notificaciones`; without NOTIFICACIONES_* config they send without link (backward compatible).
- **L5** (local e2e, 2026-12-03): service running on localhost:8090 with a scratch secret (not in .env); test email (primera infancia, child RC test record with the user address, link id_usuario 605634 origin di) delivered. Waiting for the user to click "Avísenos aquí" and confirm; then run the SIAU list once.
