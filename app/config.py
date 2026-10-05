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
    # Stock status (PLAN.md section 8). Lead time: red below this many days of stock, and
    # the gap between "order by" and "run out". Target cover: orange below this many days,
    # and how many days a suggested order should last after it arrives.
    lead_time_days: int = 60
    target_cover_days: int = 90

    # Where uploaded files (the logo) are kept: a Docker volume, never git.
    upload_dir: str = "/data/uploads"

    # Email (invites, password resets). If SMTP_HOST or SMTP_FROM is blank, nothing is
    # emailed: links are shown on screen to the person who created them instead.
    smtp_host: str = ""
    smtp_port: int = 587  # 465 = SSL; anything else uses STARTTLS when offered
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    # Used to build links in emails, e.g. https://inventory.homiely.com
    app_base_url: str = ""

    # Asana (PLAN.md section 9): a task for whoever finds the supplier for a new order.
    # Leave blank to switch it off; orders are always saved either way.
    asana_pat: SecretStr = SecretStr("")  # a personal access token
    asana_workspace_gid: str = ""
    asana_project_gid: str = ""

    @field_validator("smtp_port", mode="before")
    @classmethod
    def _blank_port_is_default(cls, value: object) -> object:
        return 587 if value in ("", None) else value

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_from.strip())

    @property
    def asana_configured(self) -> bool:
        return bool(
            self.asana_pat.get_secret_value().strip()
            and self.asana_workspace_gid.strip()
            and self.asana_project_gid.strip()
        )

    @property
    def base_url(self) -> str:
        return (self.app_base_url or f"https://{self.app_domain}").rstrip("/")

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
