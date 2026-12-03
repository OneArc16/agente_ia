"""Helpers for the email senders: build links, check suppression/opt-out, log contacts.

from notificaciones.cliente import Notificaciones
n = Notificaciones(base_url, secreto, db_path)      # all three from the sender's .env
url = n.enlace(id_usuario, email, "di")             # wrong-recipient link (None if not configured)
baja = n.enlace_baja(id_usuario, email, "di")       # voluntary opt-out link
if n.suprimido(id_usuario, email): skip
n.registrar_contacto(email, "di", ahora)            # after each email actually sent
"""

from datetime import datetime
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

    def _link(self, ruta: str, id_usuario: int, email: str, origen: str) -> str | None:
        if not self.activo:
            return None
        return f"{self._base}/{ruta}/{firmar(id_usuario, email, origen, self._secreto)}"

    def enlace(self, id_usuario: int, email: str, origen: str) -> str | None:
        return self._link("r", id_usuario, email, origen)

    def enlace_baja(self, id_usuario: int, email: str, origen: str) -> str | None:
        return self._link("b", id_usuario, email, origen)

    def _store(self, crear: bool = False) -> Almacen | None:
        if self._almacen is None:
            if not self._db_path or (not crear and not Path(self._db_path).is_file()):
                return None  # nothing stored yet
            self._almacen = Almacen(self._db_path)
        return self._almacen

    def suprimido(self, id_usuario: int, email: str) -> bool:
        store = self._store()
        return store is not None and store.suprimido(id_usuario, hash_email(email))

    def correo_reportado(self, email: str) -> bool:
        store = self._store()
        return store is not None and store.correo_reportado(hash_email(email))

    def dado_de_baja(self, email: str, origen: str) -> bool:
        store = self._store()
        return store is not None and store.dado_de_baja(hash_email(email), origen)

    def contactados_desde(self, desde: datetime) -> set[str]:
        """Email hashes contacted by any campaign since `desde` (compare with hash_email)."""
        store = self._store()
        return set() if store is None else store.contactados_desde(desde)

    def reportes_desde(self, origen: str, desde: datetime) -> int:
        store = self._store()
        return 0 if store is None else store.reportes_desde(origen, desde)

    def bajas_desde(self, origen: str, desde: datetime) -> int:
        store = self._store()
        return 0 if store is None else store.bajas_desde(origen, desde)

    def registrar_contacto(self, email: str, origen: str, cuando: datetime) -> None:
        store = self._store(crear=True)
        if store is not None:
            store.registrar_contacto(hash_email(email), origen, cuando)
