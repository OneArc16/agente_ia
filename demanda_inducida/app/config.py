"""Settings loaded exclusively from environment variables (or .env)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_HTTPS = r"^https://\S+$"
_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")


def leer_destinatarios(archivo: Path) -> list[str]:
    """One email per line ('#' comments, commas/semicolons allowed); invalid entries raise."""
    correos: list[str] = []
    for numero, linea in enumerate(archivo.read_text(encoding="utf-8-sig").splitlines(), 1):
        texto = linea.split("#", 1)[0]
        for correo in (c.strip().lower() for c in re.split(r"[,;\s]+", texto) if c.strip()):
            if not _EMAIL_RE.match(correo):
                raise ValueError(f"invalid email in {archivo.name}: line {numero}")
            correos.append(correo)
    return list(dict.fromkeys(correos))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    # Source database (DNA Plus, MySQL), opened READ ONLY by the code.
    atenciones_database_url: SecretStr | None = None
    contratos_pym: str = "1125,1124,1118"  # COOSALUD CONT PYM, COSSALUD PYM, FOMAG PYP

    # Brevo transactional email (also accepts the reporte_atenciones variable names)
    brevo_email_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("BREVO_EMAIL_API_KEY", "BREVO_API_KEY")
    )
    email_remitente: str | None = Field(
        default=None, validation_alias=AliasChoices("EMAIL_REMITENTE", "REPORTE_REMITENTE_EMAIL")
    )
    email_remitente_nombre: str = Field(default="IPS SISM", max_length=70)
    img_cabecera_url: str | None = Field(default=None, pattern=r"^https://\S+$")
    img_pie_url: str | None = Field(default=None, pattern=r"^https://\S+$")
    # Per life course banners (Brevo > Multimedia); fall back to IMG_CABECERA_URL / IMG_PIE_URL
    img_cabecera_url_primera_infancia: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_primera_infancia: str | None = Field(default=None, pattern=_HTTPS)
    img_cabecera_url_infancia: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_infancia: str | None = Field(default=None, pattern=_HTTPS)
    img_cabecera_url_adolescencia: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_adolescencia: str | None = Field(default=None, pattern=_HTTPS)
    img_cabecera_url_juventud: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_juventud: str | None = Field(default=None, pattern=_HTTPS)
    img_cabecera_url_adultez: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_adultez: str | None = Field(default=None, pattern=_HTTPS)
    img_cabecera_url_vejez: str | None = Field(default=None, pattern=_HTTPS)
    img_pie_url_vejez: str | None = Field(default=None, pattern=_HTTPS)

    # WhatsApp booking channel
    whatsapp_numero: str = Field(default="573112720245", pattern=r"^57\d{10}$")
    whatsapp_texto: str = "Hola, quiero agendar mi Valoración Integral de Salud"

    # Sending policy (anti-fatigue)
    max_pasos: int = Field(default=3, ge=1, le=3)  # emails per patient per calendar year
    dias_entre_pasos: int = Field(default=30, gt=0)  # invitation -> reminder -> last notice
    dias_tope_semanal: int = Field(default=7, ge=0)  # any IPS SISM email to the address; 0 = off
    limite_por_ejecucion: int = Field(default=150, gt=0)  # max emails (addresses) per run
    factor_cupos: float = Field(default=2.5, ge=0)  # emails per free 890201 slot; 0 = off
    dias_cupos: int = Field(default=14, gt=0)  # window of free slots looked at
    hora_envio: str = Field(default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str = "America/Bogota"
    registro_path: str = "data/registro_demanda.sqlite3"

    # SMS (Brevo transactional SMS): patients without email or whose email bounced. Off by default.
    sms_demanda: bool = False
    brevo_sms_api_key: SecretStr | None = None
    brevo_sms_sender: str | None = Field(default=None, max_length=11)
    limite_sms_por_ejecucion: int = Field(default=50, ge=0)

    # Weekly results email (Mondays): recipients file kept out of git, one email per line
    reporte_destinatarios_archivo: str = "destinatarios.txt"
    hora_reporte: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")

    # "This email is not for me" (shared with the notificaciones service)
    notificaciones_url: str | None = (
        None  # e.g. http://localhost:8090 or https://notificaciones.sism.com.co
    )
    notificaciones_secreto: SecretStr | None = None
    notificaciones_db_path: str | None = None  # path to notificaciones/data/notificaciones.sqlite3

    dry_run: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    def banner(self, tipo: str, curso: str) -> str | None:
        """tipo: 'cabecera' | 'pie'. Life-course banner if configured, else the generic one."""
        return getattr(self, f"img_{tipo}_url_{curso}", None) or getattr(self, f"img_{tipo}_url")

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
