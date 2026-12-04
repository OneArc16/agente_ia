"""Local send log (SQLite) so each report date is emailed at most once.

States per date: pending -> sent | failed.
- sent: never sent again (unless forced).
- failed: may be retried.
- pending: a run is in progress, or a run died mid-send. Older than the alert
  threshold, it is reported for manual review and NOT resent automatically
  (the email may already have gone out); use --forzar to resend.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

PENDING, SENT, FAILED = "pending", "sent", "failed"


@dataclass(frozen=True)
class Reclamo:
    ok: bool
    motivo: str  # claimed | ya_enviado | en_curso | pendiente_revision


class RegistroEnvios:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # APScheduler runs jobs in a worker thread, not the thread that opened the connection
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS envios (
                   fecha TEXT PRIMARY KEY,
                   estado TEXT NOT NULL CHECK (estado IN ('pending','sent','failed')),
                   total INTEGER,
                   error TEXT,
                   actualizado_en TEXT NOT NULL)"""
        )

    def estado(self, fecha: date) -> str | None:
        fila = self._conn.execute(
            "SELECT estado FROM envios WHERE fecha = ?", (fecha.isoformat(),)
        ).fetchone()
        return fila[0] if fila else None

    def reclamar(
        self, fecha: date, ahora: datetime, alerta: timedelta, forzar: bool = False
    ) -> Reclamo:
        clave = fecha.isoformat()
        self._conn.execute("BEGIN IMMEDIATE")  # serialize concurrent claims
        try:
            fila = self._conn.execute(
                "SELECT estado, actualizado_en FROM envios WHERE fecha = ?", (clave,)
            ).fetchone()
            if fila and not forzar:
                estado, actualizado = fila[0], datetime.fromisoformat(fila[1])
                if estado == SENT:
                    self._conn.execute("ROLLBACK")
                    return Reclamo(False, "ya_enviado")
                if estado == PENDING:
                    self._conn.execute("ROLLBACK")
                    viejo = ahora - actualizado > alerta
                    return Reclamo(False, "pendiente_revision" if viejo else "en_curso")
            self._conn.execute(
                "INSERT INTO envios (fecha, estado, actualizado_en) VALUES (?, ?, ?) "
                "ON CONFLICT(fecha) DO UPDATE SET estado = excluded.estado, error = NULL, "
                "actualizado_en = excluded.actualizado_en",
                (clave, PENDING, ahora.isoformat()),
            )
            self._conn.execute("COMMIT")
            return Reclamo(True, "claimed")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def marcar(
        self, fecha: date, estado: str, total: int | None = None, error: str | None = None
    ) -> None:
        self._conn.execute(
            "UPDATE envios SET estado = ?, total = ?, error = ?, actualizado_en = ? "
            "WHERE fecha = ?",
            (estado, total, error, datetime.now(UTC).isoformat(), fecha.isoformat()),
        )
