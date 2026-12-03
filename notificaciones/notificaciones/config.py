"""Settings loaded exclusively from environment variables (or .env)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


class DestinatariosError(ValueError):
    pass


def leer_destinatarios(archivo: Path) -> list[str]:
    correos, invalidos = [], []
    for numero, linea in enumerate(archivo.read_text(encoding="utf-8-sig").splitlines(), 1):
        for c in (
            x.strip().lower() for x in re.split(r"[,;\s]+", linea.split("#", 1)[0]) if x.strip()
        ):
            (correos if _EMAIL_RE.match(c) else invalidos).append(
                c if _EMAIL_RE.match(c) else f"line {numero}"
            )
    if invalidos:
        raise DestinatariosError(f"invalid email(s) in {archivo.name}: {', '.join(invalidos)}")
    return list(dict.fromkeys(correos))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    # Shared with the senders: same secret and store path in their .env
    notificaciones_secreto: SecretStr | None = None  # >= 32 chars
    notificaciones_db_path: str = "data/notificaciones.sqlite3"

    # Daily SIAU list
    atenciones_database_url: SecretStr | None = None
    brevo_email_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("BREVO_EMAIL_API_KEY", "BREVO_API_KEY")
    )
    email_remitente: str | None = Field(
        default=None, validation_alias=AliasChoices("EMAIL_REMITENTE", "REPORTE_REMITENTE_EMAIL")
    )
    email_remitente_nombre: str = "IPS SISM - Notificaciones"
    destinatarios_archivo: str = "destinatarios.txt"  # SIAU recipients, one per line
    hora_reporte: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str = "America/Bogota"

    dry_run: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @property
    def destinatarios(self) -> list[str]:
        archivo = Path(self.destinatarios_archivo)
        return leer_destinatarios(archivo) if archivo.is_file() else []


@lru_cache
def get_settings() -> Settings:
    return Settings()
