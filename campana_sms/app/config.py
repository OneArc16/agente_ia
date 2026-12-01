"""Settings loaded exclusively from environment variables (or .env)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Brevo transactional SMS: a key with only the "SMS transaccionales" permission.
    brevo_sms_api_key: SecretStr | None = None
    brevo_sms_sender: str | None = Field(
        default=None, max_length=11, pattern=r"^[A-Za-z0-9]+( [A-Za-z0-9]+)*$"
    )  # exactly as approved in Brevo, e.g. "IPS SISM"

    atenciones_database_url: SecretStr | None = None

    dry_run: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
