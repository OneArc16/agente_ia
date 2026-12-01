"""Send ONE test SMS through Brevo, to a phone given on the command line.

    DRY_RUN=false python scripts/prueba_sms.py --to 3001234567

The phone comes only from --to (never from the database). Credentials are never printed.
Remaining SMS credits are printed when Brevo returns them.
"""

import argparse
import logging
import sys

from app.brevo_sms import ClienteSmsBrevo, SmsConfigError
from app.config import get_settings
from app.texto import MAX_SMS, a_gsm7, enmascarar, es_gsm7, movil_co

MENSAJE_PRUEBA = (
    "Hola DANIEL, IPS SISM te invita a tu Valoracion Integral de su Salud. "
    "Agenda tu cita en CRA 19 #26B-53 Los Naranjos. Tu salud es primero."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Brevo test SMS to one phone")
    parser.add_argument("--to", required=True, help="Colombian mobile, e.g. 3001234567")
    parser.add_argument("--mensaje", default=MENSAJE_PRUEBA)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    telefono = movil_co(args.to)
    if telefono is None:
        print("error: --to is not a valid Colombian mobile number", file=sys.stderr)
        return 2
    mensaje = a_gsm7(args.mensaje)
    print(
        f"to: {enmascarar(telefono)} | chars: {len(mensaje)}/{MAX_SMS} | gsm7: {es_gsm7(mensaje)}"
    )
    if len(mensaje) > MAX_SMS:
        print("error: message longer than 160 characters", file=sys.stderr)
        return 2
    try:
        cliente = ClienteSmsBrevo(get_settings())
    except SmsConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    r = cliente.enviar(telefono, mensaje)
    print(
        f"dry_run: {r.dry_run} | ok: {r.ok} | message_id: {r.message_id} | "
        f"credits_used: {r.credits_used} | credits_left: {r.credits_left}"
    )
    if not r.ok:
        print(f"error: {r.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
