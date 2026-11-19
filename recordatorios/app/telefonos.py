"""Phone number normalization (E.164) and masking."""

import hashlib
import hmac

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberType

REGION_POR_DEFECTO = "CO"


def normalizar_movil_co(telefono: str) -> str | None:
    """Return the E.164 form (+573XXXXXXXXX) of a valid Colombian mobile number, else None."""
    try:
        numero = phonenumbers.parse(telefono, REGION_POR_DEFECTO)
    except NumberParseException:
        return None
    if numero.country_code != 57 or not phonenumbers.is_valid_number(numero):
        return None
    if phonenumbers.number_type(numero) != PhoneNumberType.MOBILE:
        return None
    return phonenumbers.format_number(numero, phonenumbers.PhoneNumberFormat.E164)


def enmascarar(telefono: str | None) -> str:
    """Mask a phone number for logs, keeping country code and last 4 digits: +57******1234."""
    if not telefono:
        return "<sin-telefono>"
    digitos = "".join(ch for ch in telefono if ch.isdigit())
    if len(digitos) <= 4:
        return "****"
    prefijo = "+57" if digitos.startswith("57") and len(digitos) > 10 else ""
    return f"{prefijo}******{digitos[-4:]}"


def hash_telefono(telefono_e164: str, clave: bytes) -> str:
    """Keyed hash (HMAC-SHA256) so stored hashes cannot be brute-forced without the key."""
    return hmac.new(clave, telefono_e164.encode(), hashlib.sha256).hexdigest()
