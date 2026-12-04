"""Settings loaded exclusively from environment variables (or .env)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


class DestinatariosError(ValueError):
    """The recipients file has invalid entries: nothing is sent rather than a partial list."""


def leer_destinatarios(archivo: Path) -> list[str]:
    """One email per line, '#' comments; invalid entries raise with their line number."""
    correos: list[str] = []
    invalidos: list[str] = []
    for numero, linea in enumerate(archivo.read_text(encoding="utf-8-sig").splitlines(), 1):
        texto = linea.split("#", 1)[0].strip()
        for correo in (c.strip().lower() for c in re.split(r"[,;\s]+", texto) if c.strip()):
            if _EMAIL_RE.match(correo):
                correos.append(correo)
            else:
                invalidos.append(f"line {numero}")
    if invalidos:
        raise DestinatariosError(f"invalid email(s) in {archivo.name}: {', '.join(invalidos)}")
    return list(dict.fromkeys(correos))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    # Brevo transactional SMS: a key with only the "SMS transaccionales" permission.
    brevo_sms_api_key: SecretStr | None = None
    brevo_sms_sender: str | None = Field(
        default=None, max_length=11, pattern=r"^[A-Za-z0-9]+( [A-Za-z0-9]+)*$"
    )  # exactly as approved in Brevo, e.g. "IPS SISM"

    atenciones_database_url: SecretStr | None = None

    # Valoración integral campaign
    contratos_pym: str = "1125,1124,1118"  # COOSALUD CONT PYM, COSSALUD PYM, FOMAG PYP
    reenvio_dias: int = Field(default=90, gt=0)  # never SMS the same patient again within N days
    hora_inicio: int = Field(default=8, ge=0, le=23)  # send window, Bogota local hour
    hora_fin: int = Field(default=20, ge=1, le=24)
    limite_por_ejecucion: int = Field(default=200, gt=0)
    timezone: str = "America/Bogota"
    registro_path: str = "data/registro_sms.sqlite3"
    # SMS for vaccination reminders: children without email or whose email bounced (off by default)
    sms_vacunacion: bool = False

    # Vaccination reminder emails (Brevo transactional email key, not the SMS key)
    # Also accepts the names used by reporte_atenciones (BREVO_API_KEY, REPORTE_REMITENTE_EMAIL).
    brevo_email_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("BREVO_EMAIL_API_KEY", "BREVO_API_KEY")
    )
    email_remitente: str | None = Field(  # sender verified in Brevo
        default=None, validation_alias=AliasChoices("EMAIL_REMITENTE", "REPORTE_REMITENTE_EMAIL")
    )
    email_remitente_nombre: str = Field(default="IPS SISM - Vacunación", max_length=70)
    dias_anticipacion: int = Field(default=7, ge=0)
    vacunacion_hora: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # Public https URLs of the email banners (e.g. uploaded to Brevo > Biblioteca > Imágenes)
    vacunacion_img_cabecera_url: str | None = Field(default=None, pattern=r"^https://\S+$")
    vacunacion_img_pie_url: str | None = Field(default=None, pattern=r"^https://\S+$")
    # Daily statistics email sent right after the vaccination run
    reporte_destinatarios_archivo: str = "destinatarios.txt"
    reporte_solo_con_envios: bool = False  # true: skip the stats email on days with 0 sends

    # "This email is not for me" (shared with the notificaciones service)
    notificaciones_url: str | None = None
    notificaciones_secreto: SecretStr | None = None
    notificaciones_db_path: str | None = None

    dry_run: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @property
    def destinatarios_reporte(self) -> list[str]:
        """Re-read on every access, so edits apply without restarting the service."""
        archivo = Path(self.reporte_destinatarios_archivo)
        return leer_destinatarios(archivo) if archivo.is_file() else []

    @property
    def ids_contratos(self) -> list[int]:
        return [int(x) for x in self.contratos_pym.split(",") if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
