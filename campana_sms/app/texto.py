"""SMS text helpers: GSM-7 normalization (160 chars per SMS) and Colombian mobile numbers."""

import re
import unicodedata

MAX_SMS = 160

# GSM 03.38 basic set. Any other character forces UCS-2 (70 chars per SMS).
_GSM7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_MOVIL_CO = re.compile(r"^3\d{9}$")


def a_gsm7(texto: str) -> str:
    """'Valoración' -> 'Valoracion', keeps ñ/é; drops characters with no GSM-7 equivalent."""
    salida = []
    for ch in " ".join(texto.split()):
        if ch in _GSM7:
            salida.append(ch)
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        salida.append("".join(c for c in base if c in _GSM7))
    return "".join(salida)


def es_gsm7(texto: str) -> bool:
    return all(ch in _GSM7 for ch in texto)


def movil_onurix(telefono: str | None) -> str | None:
    """Colombian mobile in Onurix format (57 + 10 digits, no '+'), or None if not a mobile."""
    digitos = re.sub(r"\D", "", telefono or "")
    if digitos.startswith("57") and len(digitos) == 12:
        digitos = digitos[2:]
    return f"57{digitos}" if _MOVIL_CO.match(digitos) else None


def enmascarar(telefono: str | None) -> str:
    digitos = re.sub(r"\D", "", telefono or "")
    return f"******{digitos[-4:]}" if len(digitos) > 4 else "****"
