"""Local send log (SQLite): one row per patient per attempt.

Stores patient id, life course, EPS, sequence step and Brevo message id only (no names/emails).
A family email produces one row per listed patient with the same message id.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path


@dataclass(frozen=True)
class Historial:
    pasos: int  # successful emails this calendar year
    ultimo: datetime  # last successful email
    mensajes: tuple[tuple[str, datetime], ...]  # (message_id, sent at) of those emails


class Registro:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # APScheduler runs jobs in a worker thread, not the thread that opened the connection
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS envios (
                   id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, curso TEXT NOT NULL,
                   eps TEXT, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL,
                   message_id TEXT, error TEXT)"""
        )
        columnas = {f[1] for f in self._conn.execute("PRAGMA table_info(envios)")}
        if "paso" not in columnas:  # logs created before the 3-step sequence: step 1
            self._conn.execute("ALTER TABLE envios ADD COLUMN paso INTEGER NOT NULL DEFAULT 1")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_envios ON envios (id_usuario, enviado_en)"
        )
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS sms (
                   id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, curso TEXT NOT NULL,
                   eps TEXT, motivo TEXT NOT NULL, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL,
                   message_id TEXT, error TEXT)"""
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS estadisticas_diarias "
            "(dia TEXT PRIMARY KEY, enviado_en TEXT)"
        )

    def historial(self, anio: int) -> dict[int, Historial]:
        """Successful emails per patient in calendar year ``anio`` (UTC timestamps)."""
        filas = self._conn.execute(
            "SELECT id_usuario, enviado_en, message_id FROM envios "
            "WHERE ok = 1 AND enviado_en >= ? AND enviado_en < ? ORDER BY enviado_en",
            (
                datetime(anio, 1, 1, tzinfo=UTC).isoformat(),
                datetime(anio + 1, 1, 1, tzinfo=UTC).isoformat(),
            ),
        )
        por_paciente: dict[int, list[tuple[str | None, datetime]]] = {}
        for id_usuario, enviado_en, message_id in filas:
            por_paciente.setdefault(id_usuario, []).append(
                (message_id, datetime.fromisoformat(enviado_en))
            )
        return {
            i: Historial(
                pasos=len(envios),
                ultimo=envios[-1][1],
                mensajes=tuple((m, t) for m, t in envios if m),
            )
            for i, envios in por_paciente.items()
        }

    def envios_entre(
        self, desde: datetime, hasta: datetime
    ) -> list[tuple[int, datetime, str | None, int, bool]]:
        """(id_usuario, sent at, message_id, paso, ok) of every attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT id_usuario, enviado_en, message_id, paso, ok FROM envios "
            "WHERE enviado_en >= ? AND enviado_en < ? ORDER BY enviado_en",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(i, datetime.fromisoformat(t), m, p, bool(ok)) for i, t, m, p, ok in filas]

    def detalle_entre(
        self, desde: datetime, hasta: datetime
    ) -> list[tuple[str, str, str | None, int, bool]]:
        """(curso, eps, message_id, paso, ok) of every attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT curso, COALESCE(eps, 'SIN EPS'), message_id, paso, ok FROM envios "
            "WHERE enviado_en >= ? AND enviado_en < ? ORDER BY id",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(c, e, m, p, bool(ok)) for c, e, m, p, ok in filas]

    def pacientes_entre(
        self, desde: datetime, hasta: datetime
    ) -> list[tuple[int, str, str, str | None, bool, str | None]]:
        """(id_usuario, curso, eps, message_id, ok, error) of every attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT id_usuario, curso, COALESCE(eps, 'SIN EPS'), message_id, ok, error "
            "FROM envios WHERE enviado_en >= ? AND enviado_en < ? ORDER BY id",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(i, c, e, m, bool(ok), err) for i, c, e, m, ok, err in filas]

    def registrar_sms(
        self,
        id_usuario: int,
        curso: str,
        eps: str,
        motivo: str,
        cuando: datetime,
        ok: bool,
        message_id: str | None,
        error: str | None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO sms (id_usuario, curso, eps, motivo, enviado_en, ok, message_id, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                id_usuario,
                curso,
                eps,
                motivo,
                cuando.astimezone(UTC).isoformat(),
                int(ok),
                message_id,
                error,
            ),
        )

    def con_sms(self, anio: int) -> set[int]:
        """Patients with a successful SMS in calendar year ``anio``."""
        filas = self._conn.execute(
            "SELECT DISTINCT id_usuario FROM sms "
            "WHERE ok = 1 AND enviado_en >= ? AND enviado_en < ?",
            (
                datetime(anio, 1, 1, tzinfo=UTC).isoformat(),
                datetime(anio + 1, 1, 1, tzinfo=UTC).isoformat(),
            ),
        )
        return {f[0] for f in filas}

    def sms_entre(
        self, desde: datetime, hasta: datetime
    ) -> list[tuple[int, str, str, str, bool, str | None]]:
        """(id_usuario, curso, eps, motivo, ok, error) of every SMS attempt in [desde, hasta)."""
        filas = self._conn.execute(
            "SELECT id_usuario, curso, COALESCE(eps, 'SIN EPS'), motivo, ok, error FROM sms "
            "WHERE enviado_en >= ? AND enviado_en < ? ORDER BY id",
            (desde.astimezone(UTC).isoformat(), hasta.astimezone(UTC).isoformat()),
        )
        return [(i, c, e, m, bool(ok), err) for i, c, e, m, ok, err in filas]

    def pacientes_por_mensaje(self, message_ids: list[str]) -> set[int]:
        """Patients of successful emails with these Brevo message ids."""
        salida: set[int] = set()
        for message_id in message_ids:
            filas = self._conn.execute(
                "SELECT id_usuario FROM envios WHERE message_id = ? AND ok = 1", (message_id,)
            )
            salida |= {f[0] for f in filas}
        return salida

    def estadistica_enviada(self, dia: date) -> bool:
        fila = self._conn.execute(
            "SELECT 1 FROM estadisticas_diarias WHERE dia = ?", (dia.isoformat(),)
        ).fetchone()
        return fila is not None

    def marcar_estadistica(self, dia: date, cuando: datetime) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO estadisticas_diarias (dia, enviado_en) VALUES (?, ?)",
            (dia.isoformat(), cuando.astimezone(UTC).isoformat()),
        )

    def registrar(
        self,
        id_usuario: int,
        curso: str,
        eps: str,
        cuando: datetime,
        ok: bool,
        message_id: str | None,
        error: str | None,
        paso: int = 1,
    ) -> None:
        self._conn.execute(
            "INSERT INTO envios (id_usuario, curso, eps, enviado_en, ok, message_id, error, paso) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                id_usuario,
                curso,
                eps,
                cuando.astimezone(UTC).isoformat(),
                int(ok),
                message_id,
                error,
                paso,
            ),
        )
