"""Settings loaded exclusively from environment variables (or .env)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
_HORA_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class DestinatariosError(ValueError):
    """The recipients file has invalid entries: nothing is sent rather than a partial list."""


def leer_destinatarios(archivo: Path) -> list[str]:
    correos: list[str] = []
    invalidos: list[str] = []
    for numero, linea in enumerate(archivo.read_text(encoding="utf-8-sig").splitlines(), 1):
        texto = linea.split("#", 1)[0].strip()
        for correo in (c.strip().lower() for c in re.split(r"[,;\s]+", texto) if c.strip()):
            (correos if _EMAIL_RE.match(correo) else invalidos).append(
                correo if _EMAIL_RE.match(correo) else f"line {numero}"
            )
    if invalidos:
        raise DestinatariosError(f"invalid email(s) in {archivo.name}: {', '.join(invalidos)}")
    return list(dict.fromkeys(correos))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Source database (DNA Plus, MySQL). Opened READ ONLY by the code.
    atenciones_database_url: SecretStr

    # Report
    timezone: str = "America/Bogota"
    reporte_hora: str = "08:00"  # HH:MM, local time
    reporte_dias: str = "mon-fri"  # APScheduler day_of_week; reports cover the previous day
    reporte_destinatarios: str = ""  # comma-separated emails (used only if the file is missing)
    # One email per line, "#" comments allowed. Re-read on every send, so edits apply
    # without restarting the service. Takes precedence over REPORTE_DESTINATARIOS.
    reporte_destinatarios_archivo: str = "destinatarios.txt"
    registro_path: str = "data/registro.sqlite3"  # local send log (avoids duplicate emails)

    # Brevo transactional email. Required when DRY_RUN=false.
    brevo_api_key: SecretStr | None = None
    reporte_remitente_email: str | None = None  # must be a sender verified in Brevo
    reporte_remitente_nombre: str = Field(default="Reporte de atenciones", max_length=70)

    dry_run: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    pending_alerta_minutos: int = Field(default=15, gt=0)

    @field_validator("reporte_hora")
    @classmethod
    def _validar_hora(cls, valor: str) -> str:
        if not _HORA_RE.match(valor):
            raise ValueError("REPORTE_HORA must be HH:MM (24h)")
        return valor

    @field_validator("reporte_destinatarios")
    @classmethod
    def _validar_destinatarios(cls, valor: str) -> str:
        correos = [c.strip() for c in re.split(r"[,;]", valor) if c.strip()]
        invalidos = [c for c in correos if not _EMAIL_RE.match(c)]
        if invalidos:
            raise ValueError(f"invalid email(s) in REPORTE_DESTINATARIOS: {invalidos}")
        return ",".join(dict.fromkeys(c.lower() for c in correos))

    @property
    def destinatarios(self) -> list[str]:
        archivo = Path(self.reporte_destinatarios_archivo)
        if archivo.is_file():
            return leer_destinatarios(archivo)
        return [c for c in self.reporte_destinatarios.split(",") if c]

    @property
    def hora_minuto(self) -> tuple[int, int]:
        hora, minuto = self.reporte_hora.split(":")
        return int(hora), int(minuto)


@lru_cache
def get_settings() -> Settings:
    return Settings()
