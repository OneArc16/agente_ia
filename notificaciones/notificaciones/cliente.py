"""Helpers for the email senders: build the report link and check suppression.

from notificaciones.cliente import Notificaciones
n = Notificaciones(base_url, secreto, db_path)      # all three from the sender's .env
url = n.enlace(id_usuario, email, "di")             # None when not configured
if n.suprimido(id_usuario, email): skip
"""

from pathlib import Path

from notificaciones.almacen import Almacen
from notificaciones.tokens import firmar, hash_email


class Notificaciones:
    def __init__(self, base_url: str | None, secreto: str | None, db_path: str | None) -> None:
        self._base = (base_url or "").rstrip("/")
        self._secreto = secreto or ""
        self._db_path = db_path
        self._almacen: Almacen | None = None

    @property
    def activo(self) -> bool:
        return bool(self._base and self._secreto)

    def enlace(self, id_usuario: int, email: str, origen: str) -> str | None:
        if not self.activo:
            return None
        return f"{self._base}/r/{firmar(id_usuario, email, origen, self._secreto)}"

    def suprimido(self, id_usuario: int, email: str) -> bool:
        if not self._db_path or not Path(self._db_path).is_file():
            return False  # nothing reported yet
        if self._almacen is None:
            self._almacen = Almacen(self._db_path)
        return self._almacen.suprimido(id_usuario, hash_email(email))
