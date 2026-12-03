"""Signed, personal-data-free tokens for the "this email is not for me" link.

token = base64url("<id_usuario>.<origen>.<email_hash>") + "." + base64url(HMAC-SHA256[:16])

- id_usuario: internal DNA Plus patient id (no name, no document, no email in the URL).
- origen: which sender wrote the email (see ORIGENES).
- email_hash: first 16 hex chars of SHA-256 of the lowercased email the message went to.
Anyone can read the payload, nobody can forge or alter it without the secret.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass

ORIGENES = {"di": "Demanda inducida", "vac": "Vacunación"}


@dataclass(frozen=True)
class Payload:
    id_usuario: int
    origen: str
    email_hash: str


def hash_email(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def _unb64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def _firma(cuerpo: str, secreto: str) -> str:
    return _b64(hmac.new(secreto.encode(), cuerpo.encode(), hashlib.sha256).digest()[:16])


def firmar(id_usuario: int, email: str, origen: str, secreto: str) -> str:
    if origen not in ORIGENES:
        raise ValueError(f"unknown origin: {origen}")
    if len(secreto) < 32:
        raise ValueError("secret must be at least 32 characters")
    cuerpo = _b64(f"{int(id_usuario)}.{origen}.{hash_email(email)}".encode())
    return f"{cuerpo}.{_firma(cuerpo, secreto)}"


def verificar(token: str, secreto: str) -> Payload | None:
    """Payload if the token is authentic and well formed, else None."""
    try:
        cuerpo, firma = token.split(".")
        if not hmac.compare_digest(firma, _firma(cuerpo, secreto)):
            return None
        id_txt, origen, email_hash = _unb64(cuerpo).decode("ascii").split(".")
        if origen not in ORIGENES or len(email_hash) != 16:
            return None
        return Payload(int(id_txt), origen, email_hash)
    except (ValueError, UnicodeDecodeError):
        return None
