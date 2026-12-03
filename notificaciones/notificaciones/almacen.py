"""Shared SQLite store of the IPS SISM email senders.

- reportes: wrong-recipient reports (suppression list; the daily job lists them for SIAU).
- bajas: voluntary opt-outs per address and campaign ("No deseo recibir más invitaciones").
- contactos: one row per email sent by any campaign (cross-campaign weekly cap).
The web service writes reportes/bajas; the senders read them and write contactos.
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
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS bajas (
                   email_hash TEXT NOT NULL,
                   origen TEXT NOT NULL,
                   creado_en TEXT NOT NULL,
                   PRIMARY KEY (email_hash, origen))"""
        )
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS contactos (
                   id INTEGER PRIMARY KEY,
                   email_hash TEXT NOT NULL,
                   origen TEXT NOT NULL,
                   enviado_en TEXT NOT NULL)"""
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_contactos_enviado ON contactos (enviado_en)"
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
            (
                id_usuario,
                origen,
                email_hash,
                (cuando or datetime.now(UTC)).astimezone(UTC).isoformat(),
            ),
        )
        return cursor.rowcount == 1

    def suprimido(self, id_usuario: int, email_hash: str) -> bool:
        with self._lock:
            fila = self._conn.execute(
                "SELECT 1 FROM reportes WHERE id_usuario = ? AND email_hash = ?",
                (id_usuario, email_hash),
            ).fetchone()
        return fila is not None

    def correo_reportado(self, email_hash: str) -> bool:
        """True if any patient was reported as wrong recipient at this address."""
        with self._lock:
            fila = self._conn.execute(
                "SELECT 1 FROM reportes WHERE email_hash = ? LIMIT 1", (email_hash,)
            ).fetchone()
        return fila is not None

    def reportes_desde(self, origen: str, desde: datetime) -> int:
        with self._lock:
            (n,) = self._conn.execute(
                "SELECT COUNT(*) FROM reportes WHERE origen = ? AND creado_en >= ?",
                (origen, desde.astimezone(UTC).isoformat()),
            ).fetchone()
        return n

    def registrar_baja(self, email_hash: str, origen: str, cuando: datetime | None = None) -> bool:
        """Store an opt-out. Returns False if the address had already opted out."""
        cursor = self._ejecutar(
            "INSERT OR IGNORE INTO bajas (email_hash, origen, creado_en) VALUES (?, ?, ?)",
            (email_hash, origen, (cuando or datetime.now(UTC)).astimezone(UTC).isoformat()),
        )
        return cursor.rowcount == 1

    def dado_de_baja(self, email_hash: str, origen: str) -> bool:
        with self._lock:
            fila = self._conn.execute(
                "SELECT 1 FROM bajas WHERE email_hash = ? AND origen = ?", (email_hash, origen)
            ).fetchone()
        return fila is not None

    def bajas_desde(self, origen: str, desde: datetime) -> int:
        with self._lock:
            (n,) = self._conn.execute(
                "SELECT COUNT(*) FROM bajas WHERE origen = ? AND creado_en >= ?",
                (origen, desde.astimezone(UTC).isoformat()),
            ).fetchone()
        return n

    def registrar_contacto(self, email_hash: str, origen: str, cuando: datetime) -> None:
        self._ejecutar(
            "INSERT INTO contactos (email_hash, origen, enviado_en) VALUES (?, ?, ?)",
            (email_hash, origen, cuando.astimezone(UTC).isoformat()),
        )

    def contactados_desde(self, desde: datetime) -> set[str]:
        """Addresses that received any IPS SISM email at or after `desde`."""
        with self._lock:
            filas = self._conn.execute(
                "SELECT DISTINCT email_hash FROM contactos WHERE enviado_en >= ?",
                (desde.astimezone(UTC).isoformat(),),
            ).fetchall()
        return {f[0] for f in filas}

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
