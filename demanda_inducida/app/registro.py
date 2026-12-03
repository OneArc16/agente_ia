"""Local send log (SQLite): one row per attempt. Stores patient id, life course and EPS only."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path


class Registro:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS envios (
                   id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, curso TEXT NOT NULL,
                   eps TEXT, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL,
                   message_id TEXT, error TEXT)"""
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_envios ON envios (id_usuario, enviado_en)"
        )

    def bloqueados(self, ahora: datetime, dias: int) -> set[int]:
        """Patients successfully emailed in the last ``dias`` days."""
        desde = (ahora - timedelta(days=dias)).astimezone(UTC).isoformat()
        filas = self._conn.execute(
            "SELECT DISTINCT id_usuario FROM envios WHERE ok = 1 AND enviado_en >= ?", (desde,)
        )
        return {f[0] for f in filas}

    def registrar(
        self,
        id_usuario: int,
        curso: str,
        eps: str,
        cuando: datetime,
        ok: bool,
        message_id: str | None,
        error: str | None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO envios (id_usuario, curso, eps, enviado_en, ok, message_id, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                id_usuario,
                curso,
                eps,
                cuando.astimezone(UTC).isoformat(),
                int(ok),
                message_id,
                error,
            ),
        )
