"""Onurix checks without touching patients.

    python scripts/prueba_sms.py saldo                      # balance only, sends nothing
    python scripts/prueba_sms.py enviar --to 3001234567     # ONE test SMS (needs DRY_RUN=false)
    python scripts/prueba_sms.py estado --id <id>           # state of a sent message

The phone comes only from --to (never from the database). Credentials are never printed.
"""

import argparse
import json
import logging
import sys

from app.config import get_settings
from app.onurix import PISTAS, ClienteOnurix, OnurixConfigError
from app.texto import MAX_SMS, a_gsm7, enmascarar, es_gsm7, movil_onurix

MENSAJE_PRUEBA = (
    "Hola DANIEL, IPS SISM te invita a tu Valoracion Integral de su Salud. "
    "Agenda tu cita en CRA 19 #26B-53 Los Naranjos. Tu salud es primero."
)


def _sin_secretos(datos: dict, secretos: list[str]) -> str:
    texto = json.dumps(datos, ensure_ascii=False)
    for s in secretos:
        if s:
            texto = texto.replace(s, "***")
    return texto


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Onurix connectivity and test SMS")
    sub = parser.add_subparsers(dest="accion", required=True)
    sub.add_parser("saldo")
    p_env = sub.add_parser("enviar")
    p_env.add_argument("--to", required=True, help="Colombian mobile, e.g. 3001234567")
    p_env.add_argument("--mensaje", default=MENSAJE_PRUEBA)
    p_est = sub.add_parser("estado")
    p_est.add_argument("--id", required=True)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    secretos = [settings.onurix_key.get_secret_value() if settings.onurix_key else ""]

    try:
        cliente = ClienteOnurix(settings)
        if args.accion == "saldo":
            print(_sin_secretos(cliente.saldo(), secretos))
            return 0
        if args.accion == "estado":
            estado = cliente.estado(args.id)
            if "phone" in estado:
                estado["phone"] = enmascarar(str(estado["phone"]))
            estado.pop("sms", None)  # message text may contain the patient's name
            print(_sin_secretos(estado, secretos))
            return 0
    except OnurixConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    telefono = movil_onurix(args.to)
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
    resultado = cliente.enviar(telefono, mensaje)
    print(
        f"dry_run: {resultado.dry_run} | ok: {resultado.ok} | id: {resultado.id} | "
        f"state: {resultado.state} | credits: {resultado.credits}"
    )
    if not resultado.ok:
        print(f"error: {resultado.error} {PISTAS.get(resultado.error or '', '')}".rstrip())
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
