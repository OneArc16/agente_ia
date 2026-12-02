"""Local SMS send log (SQLite): one row per send, used to avoid re-sending within N days.

Stores the patient id (not the phone or the name).
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

CAMPANA_VI = "valoracion_integral"


class RegistroSms:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS envios (
                   id INTEGER PRIMARY KEY,
                   campana TEXT NOT NULL,
                   id_usuario INTEGER NOT NULL,
                   enviado_en TEXT NOT NULL,
                   ok INTEGER NOT NULL,
                   message_id TEXT,
                   error TEXT)"""
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_envios ON envios (campana, id_usuario, enviado_en)"
        )

    def enviados_desde(self, campana: str, desde: datetime) -> set[int]:
        """Patients with a successful send since ``desde`` (they must not be messaged again)."""
        filas = self._conn.execute(
            "SELECT DISTINCT id_usuario FROM envios "
            "WHERE campana = ? AND ok = 1 AND enviado_en >= ?",
            (campana, desde.isoformat()),
        )
        return {f[0] for f in filas}

    def registrar(
        self,
        campana: str,
        id_usuario: int,
        cuando: datetime,
        ok: bool,
        message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO envios (campana, id_usuario, enviado_en, ok, message_id, error) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (campana, id_usuario, cuando.isoformat(), int(ok), message_id, error),
        )

    def bloqueados(self, campana: str, ahora: datetime, dias: int) -> set[int]:
        return self.enviados_desde(campana, ahora - timedelta(days=dias))
