"""Shared SQLite store of wrong-recipient reports (also the suppression list).

The senders (demanda inducida, vacunación) read it to skip suppressed (patient, email) pairs;
the web service writes it; the daily job lists pending reports for SIAU.
"""

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Reporte:
    id: int
    id_usuario: int
    origen: str
    email_hash: str
    creado_en: str


class Almacen:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # The web service handles requests in worker threads: one connection, one lock.
        self._conn = sqlite3.connect(
            path, isolation_level=None, timeout=10, check_same_thread=False
        )
        self._lock = threading.Lock()
        self._conn.execute("PRAGMA journal_mode=WAL")  # web service and jobs use it at once
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS reportes (
                   id INTEGER PRIMARY KEY,
                   id_usuario INTEGER NOT NULL,
                   origen TEXT NOT NULL,
                   email_hash TEXT NOT NULL,
                   creado_en TEXT NOT NULL,
                   notificado_en TEXT,
                   UNIQUE (id_usuario, email_hash))"""
        )

    def _ejecutar(self, sql: str, parametros=()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, parametros)

    def registrar(
        self, id_usuario: int, origen: str, email_hash: str, cuando: datetime | None = None
    ) -> bool:
        """Store a report. Returns False if this (patient, email) was already reported."""
        cursor = self._ejecutar(
            "INSERT OR IGNORE INTO reportes (id_usuario, origen, email_hash, creado_en) "
            "VALUES (?, ?, ?, ?)",
            (id_usuario, origen, email_hash, (cuando or datetime.now(UTC)).isoformat()),
        )
        return cursor.rowcount == 1

    def suprimido(self, id_usuario: int, email_hash: str) -> bool:
        with self._lock:
            fila = self._conn.execute(
                "SELECT 1 FROM reportes WHERE id_usuario = ? AND email_hash = ?",
                (id_usuario, email_hash),
            ).fetchone()
        return fila is not None

    def pendientes(self) -> list[Reporte]:
        with self._lock:
            filas = self._conn.execute(
                "SELECT id, id_usuario, origen, email_hash, creado_en FROM reportes "
                "WHERE notificado_en IS NULL ORDER BY creado_en"
            ).fetchall()
        return [Reporte(*f) for f in filas]

    def marcar_notificados(self, ids: list[int], cuando: datetime | None = None) -> None:
        marca = (cuando or datetime.now(UTC)).isoformat()
        with self._lock:
            self._conn.executemany(
                "UPDATE reportes SET notificado_en = ? WHERE id = ?", [(marca, i) for i in ids]
            )
