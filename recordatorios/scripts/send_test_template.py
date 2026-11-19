"""Send the reminder template with fictitious values to ONE test phone number.

Usage:
    python scripts/send_test_template.py --to 3001234567

Respects DRY_RUN (default true). Never reads phone numbers from the database
and never prints the access token.
"""

import argparse
import logging
import sys

from app.channels.whatsapp import WhatsAppClient, WhatsAppConfigError
from app.config import get_settings
from app.telefonos import enmascarar, normalizar_movil_co

VALORES_FICTICIOS = ("Paciente Prueba", "lunes 1 de enero", "8:00 a. m.", "Sede Prueba")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--to", required=True, help="Colombian mobile number of the test phone")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    to = normalizar_movil_co(args.to)
    if to is None:
        print("error: --to is not a valid Colombian mobile number", file=sys.stderr)
        return 2

    settings = get_settings()
    telefono_clinica = settings.clinica_telefono_contacto or "000 000 0000"
    try:
        cliente = WhatsAppClient(settings)
    except WhatsAppConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    resultado = cliente.enviar_plantilla(to, [*VALORES_FICTICIOS, telefono_clinica])

    print(f"to: {enmascarar(to)}")
    print(f"dry_run: {resultado.dry_run}")
    print(f"http_status: {resultado.http_status}")
    print(f"message_id: {resultado.message_id}")
    if not resultado.ok:
        print(f"error: {resultado.error_codigo} {resultado.error_detalle or ''}".rstrip())
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
