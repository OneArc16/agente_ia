"""Application settings loaded exclusively from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Meta WhatsApp Cloud API (secrets are SecretStr so they never appear in repr/logs)
    meta_access_token: SecretStr | None = None
    meta_phone_number_id: str | None = None
    meta_waba_id: str | None = None
    meta_app_secret: SecretStr | None = None
    meta_webhook_verify_token: SecretStr | None = None
    graph_api_version: str | None = None

    # WhatsApp template
    wa_template_name: str = "recordatorio_cita"
    wa_template_lang: str = "es"

    # Brevo SMS fallback (disabled by default; Brevo settings are only required when enabled)
    sms_enabled: bool = False
    brevo_api_key: SecretStr | None = None
    brevo_sms_sender: str | None = Field(default=None, max_length=11)

    # General
    database_url: str
    timezone: str = "America/Bogota"
    dry_run: bool = True
    clinica_telefono_contacto: str | None = None
    job_interval_minutes: int = Field(default=30, gt=0)
    sms_fallback_delay_minutes: int = Field(default=30, gt=0)
    min_anticipacion_horas: int = Field(default=0, ge=0)
    recordatorio_tipos: str = "24h,2h"  # comma-separated subset of: 24h, 2h
    telefono_hash_key: SecretStr | None = (
        None  # HMAC key for telefono_hash; required if not DRY_RUN
    )
    pending_alerta_minutos: int = Field(default=10, gt=0)  # stale 'pending' rows -> review alert
    agenda_backend: Literal["stub"] = "stub"  # real source not defined yet; stub needs DRY_RUN
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("recordatorio_tipos")
    @classmethod
    def _validar_tipos(cls, valor: str) -> str:
        tipos = [t.strip() for t in valor.split(",") if t.strip()]
        invalidos = sorted(set(tipos) - {"24h", "2h"})
        if not tipos or invalidos:
            raise ValueError(f"RECORDATORIO_TIPOS must be a subset of 24h,2h (got {valor!r})")
        return ",".join(dict.fromkeys(tipos))


@lru_cache
def get_settings() -> Settings:
    return Settings()
