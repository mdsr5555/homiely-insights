"""Settings read from environment variables (see .env.example)."""
from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.models import MARKETPLACES


def parse_marketplaces(value: str) -> tuple[str, ...]:
    """'uk, fr' -> ('UK', 'FR'), always in the standard order."""
    wanted = {m.strip().upper() for m in value.split(",") if m.strip()}
    unknown = wanted - set(MARKETPLACES)
    if unknown:
        raise ValueError(f"unknown marketplace(s): {', '.join(sorted(unknown))}")
    if not wanted:
        raise ValueError("at least one marketplace must be enabled")
    return tuple(m for m in MARKETPLACES if m in wanted)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    sp_client_id: SecretStr = SecretStr("")
    sp_client_secret: SecretStr = SecretStr("")
    sp_refresh_token: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    app_domain: str = "inventory.homiely.com"
    timezone: str = "Europe/London"
    # Comma-separated, e.g. "UK" or "UK,FR". Only these are synced and shown.
    enabled_marketplaces: str = "UK"
    # Where uploaded files (the logo) are kept: a Docker volume, never git.
    upload_dir: str = "/data/uploads"

    @field_validator("enabled_marketplaces")
    @classmethod
    def _check_marketplaces(cls, value: str) -> str:
        parse_marketplaces(value)
        return value

    @property
    def marketplaces(self) -> tuple[str, ...]:
        return parse_marketplaces(self.enabled_marketplaces)


@lru_cache
def get_settings() -> Settings:
    return Settings()
