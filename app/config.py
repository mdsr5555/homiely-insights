"""Settings read from environment variables (see .env.example)."""
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    sp_client_id: SecretStr = SecretStr("")
    sp_client_secret: SecretStr = SecretStr("")
    sp_refresh_token: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    app_domain: str = "inventory.homiely.com"
    timezone: str = "Europe/London"


@lru_cache
def get_settings() -> Settings:
    return Settings()
