"""Application settings loaded exclusively from environment variables."""

from functools import lru_cache

from pydantic import Field, SecretStr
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

    # Brevo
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
