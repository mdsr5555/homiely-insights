"""Settings read from environment variables (see .env.example)."""
from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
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


# Where this copy of the app runs. Only "prod" emails real people, runs the Amazon syncs on
# a schedule and talks to Asana without being told to.
ENVIRONMENTS = ("dev", "staging", "prod")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str
    # Required: dev, staging or prod (see ENVIRONMENTS). Each copy has its own .env.
    app_env: str
    sp_client_id: SecretStr = SecretStr("")
    sp_client_secret: SecretStr = SecretStr("")
    sp_refresh_token: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    app_domain: str = "insights.homiely.com"
    timezone: str = "Europe/London"
    # Comma-separated, e.g. "UK" or "UK,FR". The first is the main marketplace (where out-of-stock
    # days are judged; forecasts use every marketplace's sales). Stock (FBA inventory) is synced for
    # these and SALES_MARKETPLACES: each marketplace's stock is its own pool, shown apart on Stock.
    enabled_marketplaces: str = "UK"
    # Returns are synced for these, whatever ENABLED_MARKETPLACES says (the Returns tab).
    returns_marketplaces: str = "UK,FR"
    # Listings and sales (orders reports) are synced for these, each kept under its own
    # marketplace: Amazon France's for its listings links, Units sold and return rates.
    sales_marketplaces: str = "UK,FR"
    # Stock status (PLAN.md section 8), from the forecast's days of stock left: Order now (red)
    # at ORDER_NOW_DAYS or fewer, Order soon (orange) up to ORDER_SOON_DAYS, Healthy (green) over.
    order_now_days: int = 10
    order_soon_days: int = 60
    # Lead time: the gap between "order by" and "run out". Target cover: how many days a
    # suggested order should last after it arrives.
    lead_time_days: int = 60
    target_cover_days: int = 90
    # Storage is to be redesigned: until then receiving a shipment leg (Private UK), a DDP
    # delivery or reversing a receipt doesn't change Storage (false). Storage shows only what was
    # entered by hand.
    storage_automation: bool = False
    # Volumetric weight divisors (kg = L × W × H in cm ÷ divisor) per shipping method; a
    # freight forwarder can override any of them (Suppliers → the forwarder → Volumetric divisors).
    divisor_sea: int = 6000
    divisor_air: int = 6000
    divisor_express: int = 5000
    divisor_rail: int = 3000
    divisor_truck: int = 3000

    # Where uploaded files (the logo) are kept: a Docker volume, never git.
    upload_dir: str = "/data/uploads"
    # HR Management (app/hr): the Fernet key that encrypts sensitive HR fields and HR files.
    # Generate one with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Keep it in .env and in your password manager: without it HR data can't be read.
    # HR_ENCRYPTION_OLD_KEYS (comma-separated) still decrypts data after the key is rotated.
    hr_encryption_key: SecretStr = SecretStr("")
    hr_encryption_old_keys: SecretStr = SecretStr("")
    # HR files (encrypted) live apart from other uploads; backups encrypt this folder again.
    hr_upload_dir: str = ""

    # Email (invites, password resets). If SMTP_HOST or SMTP_FROM is blank, nothing is
    # emailed: links are shown on screen to the person who created them instead.
    smtp_host: str = ""
    smtp_port: int = 587  # 465 = SSL; anything else uses STARTTLS when offered
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    # Expenses → Export emails to accountants only: a second mailbox to send from (e.g. the
    # company's Gmail, with a Google app password). Blank: those go from SMTP_FROM like the rest.
    expenses_smtp_host: str = ""
    expenses_smtp_port: int = 465
    expenses_smtp_user: str = ""
    expenses_smtp_password: SecretStr = SecretStr("")
    expenses_smtp_from: str = ""
    # Used to build links in emails, e.g. https://insights.homiely.com
    app_base_url: str = ""
    # Outside production every email goes to this one address (the subject names who it was
    # for). Blank: nothing is emailed and links are shown on screen instead.
    mail_redirect_to: str = ""
    # Who to email if a backup fails when the database can't be asked for the super admins
    # (comma-separated). Optional.
    alert_emails: str = ""

    # The Amazon syncs on a schedule (worker). Default: on in production only. A one-off
    # sync works anywhere: python -m worker.main --once
    sync_enabled: bool | None = None
    # Separate, opt-in eBay reporting integration. Dev defaults to sandbox.
    ebay_client_id: SecretStr = SecretStr("")
    ebay_client_secret: SecretStr = SecretStr("")
    ebay_runame: str = ""
    ebay_redirect_uri: str = ""  # HTTPS callback URL; legacy RuName still accepted
    ebay_token_key: SecretStr = SecretStr("")  # dedicated Fernet encryption key
    ebay_environment: str = "sandbox"
    ebay_sync_enabled: bool = False
    # Support: the verification token typed in eBay's developer portal for Marketplace Account
    # Deletion notifications (32-80 letters, digits, _ or -). Blank: the endpoint answers 503.
    ebay_deletion_token: SecretStr = SecretStr("")
    # Support: replies and labels can only be sent where this is true (production, later).
    support_allow_writes: bool = False
    # Support's assistant (app/support/ai.py): the Anthropic API key (never shown or logged), the
    # model and its effort, and a hard monthly spend cap in US dollars (checked in code before
    # every call). Blank key: no suggestions, the queue still lists the cases.
    anthropic_api_key: SecretStr = SecretStr("")
    support_ai_model: str = "claude-opus-5-5"
    support_ai_effort: str = "medium"
    support_ai_monthly_budget_usd: float = 20.0
    # Listing Health's "Suggest with Claude" (app/services/listing_ai.py): same key, its own model
    # and hard monthly spend cap in US dollars (checked in code before every call).
    listing_ai_model: str = "claude-opus-5-5"
    listing_ai_monthly_budget_usd: float = 10.0
    # Support → eBay on a schedule (production): off until switched on; then every 30 minutes, day
    # and night. support_check_hours (a cron hour field: every 2 hours from 08:00 to 20:00) is for
    # the carriers' claim emails.
    support_ebay_scheduled: bool = False
    support_check_hours: str = "8-20/2"
    # Support → Carrier claims: the carriers' emails read from this mailbox (read-only, IMAP), on
    # production only. Gmail: an app password (Google Account → Security → App passwords), never
    # the account's own password. Blank: claims are updated by hand only.
    support_claims_mail_user: str = ""
    support_claims_mail_password: SecretStr = SecretStr("")
    support_claims_mail_host: str = "imap.gmail.com"
    support_claims_mail_scheduled: bool = False
    # Amazon Ads API (app/services/amazon_ads.py): the Login with Amazon app's keys, and the
    # Fernet key that encrypts the Ads refresh token (its own, one per environment). Blank:
    # Advertising shows "not connected" and Profit & Loss keeps estimating ad spend per SKU.
    amazon_ads_client_id: SecretStr = SecretStr("")
    amazon_ads_client_secret: SecretStr = SecretStr("")
    amazon_ads_token_key: SecretStr = SecretStr("")
    # Amazon's seller ID (merchant token, e.g. A1B2C3D4E5F6G7), for the Listings Items API (Listing
    # Health). Optional: without it, it's read from the Amazon Ads connection.
    amazon_seller_id: str = ""
    # Manual syncs (the Sync buttons): each kind at most once in this many minutes, so a mistake
    # can't flood eBay or Amazon (dev shares production's keysets and quotas).
    manual_sync_min_minutes: int = 10

    @property
    def ebay_oauth_runame(self) -> str:
        return self.ebay_runame or (self.ebay_redirect_uri if '://' not in self.ebay_redirect_uri else '')

    @model_validator(mode="after")
    def _hr_key(self):
        """A set HR key must be a valid Fernet key (a wrong one would make HR data unreadable)."""
        from cryptography.fernet import Fernet

        keys = [self.hr_encryption_key.get_secret_value()] + self.hr_encryption_old_keys.get_secret_value().split(",")
        for key in (k.strip() for k in keys):
            if key:
                try:
                    Fernet(key.encode())
                except (ValueError, TypeError):
                    raise ValueError("HR_ENCRYPTION_KEY (or an HR_ENCRYPTION_OLD_KEYS entry) isn't a valid Fernet key.") from None
        return self

    @property
    def hr_files_dir(self) -> str:
        return self.hr_upload_dir or f"{self.upload_dir.rstrip('/')}/hr"

    @model_validator(mode='after')
    def _ebay_credentials(self):
        values=(self.ebay_client_id.get_secret_value(), self.ebay_client_secret.get_secret_value(), self.ebay_oauth_runame)
        if any(values) and not all(values):
            raise ValueError('Set EBAY_CLIENT_ID, EBAY_CLIENT_SECRET and EBAY_RUNAME together.')
        if '://' in self.ebay_runame:
            raise ValueError('EBAY_RUNAME must be the eBay redirect URL name, not a URL.')
        if '://' in self.ebay_redirect_uri and not self.ebay_redirect_uri.startswith('https://'):
            raise ValueError('EBAY_REDIRECT_URI must be an HTTPS callback URL.')
        if all(values):
            from cryptography.fernet import Fernet
            try:
                Fernet(self.ebay_token_key.get_secret_value().encode())
            except (ValueError, TypeError):
                raise ValueError('Set a valid EBAY_TOKEN_KEY for encrypted eBay storage.') from None
        return self

    @model_validator(mode="after")
    def _amazon_ads(self):
        values = (self.amazon_ads_client_id.get_secret_value(), self.amazon_ads_client_secret.get_secret_value())
        if any(values) and not all(values):
            raise ValueError("Set AMAZON_ADS_CLIENT_ID and AMAZON_ADS_CLIENT_SECRET together.")
        if all(values):
            from cryptography.fernet import Fernet
            try:
                Fernet(self.amazon_ads_token_key.get_secret_value().encode())
            except (ValueError, TypeError):
                raise ValueError("Set a valid AMAZON_ADS_TOKEN_KEY (a Fernet key) for the Amazon Ads connection.") from None
        return self

    @property
    def amazon_ads_configured(self) -> bool:
        return bool(self.amazon_ads_client_id.get_secret_value() and self.amazon_ads_client_secret.get_secret_value()
                    and self.amazon_ads_token_key.get_secret_value())

    @field_validator("ebay_environment")
    @classmethod
    def _ebay_environment(cls, value: str) -> str:
        if value not in ("sandbox", "production"):
            raise ValueError("EBAY_ENVIRONMENT must be sandbox or production")
        return value

    @property
    def ebay_configured(self) -> bool:
        return bool(self.ebay_client_id.get_secret_value() and self.ebay_client_secret.get_secret_value()
                    and self.ebay_oauth_runame and self.ebay_token_key.get_secret_value())
    # Where the server's backups of this environment are mounted (read-only), for
    # Settings → Backups.
    backup_dir: str = "/backups"

    # Asana (PLAN.md section 9): a task for whoever finds the supplier for a new order.
    # Leave blank to switch it off; orders are always saved either way.
    asana_pat: SecretStr = SecretStr("")  # a personal access token
    asana_workspace_gid: str = ""
    asana_project_gid: str = ""
    # The project section a finished order's task moves to. Blank: one called "Done" or
    # "Completed" (ignoring case), if the project has one.
    asana_done_section: str = ""
    # Default: on in production only. Elsewhere set ASANA_ENABLED=true and a sandbox
    # project's ASANA_PROJECT_GID, so a test copy never touches the real tasks.
    asana_enabled: bool | None = None

    @field_validator("app_env")
    @classmethod
    def _check_env(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in ENVIRONMENTS:
            raise ValueError(f"APP_ENV must be one of {', '.join(ENVIRONMENTS)}")
        return value

    @field_validator("sync_enabled", "asana_enabled", mode="before")
    @classmethod
    def _blank_is_default(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"

    @property
    def syncs_scheduled(self) -> bool:
        """Amazon syncs on a schedule. Never on dev (it shares production's keysets: manual syncs
        only, whatever SYNC_ENABLED says); production by default; staging if SYNC_ENABLED."""
        if self.app_env == "dev":
            return False
        return self.is_prod if self.sync_enabled is None else self.sync_enabled

    @property
    def ebay_syncs_scheduled(self) -> bool:
        """eBay syncs on a schedule: EBAY_SYNC_ENABLED, and never on dev (manual syncs only)."""
        return self.ebay_sync_enabled and self.app_env != "dev"

    @property
    def asana_on(self) -> bool:
        return self.is_prod if self.asana_enabled is None else self.asana_enabled

    @field_validator("smtp_port", mode="before")
    @classmethod
    def _blank_port_is_default(cls, value: object) -> object:
        return 587 if value in ("", None) else value

    @field_validator("expenses_smtp_port", mode="before")
    @classmethod
    def _blank_expenses_port_is_465(cls, value: object) -> object:
        return 465 if value in ("", None) else value

    @property
    def expenses_smtp_configured(self) -> bool:
        """The accountants' own sender is set up (and, outside production, mail is redirected)."""
        smtp = bool(self.expenses_smtp_host.strip() and self.expenses_smtp_from.strip()
                    and self.expenses_smtp_user.strip() and self.expenses_smtp_password.get_secret_value())
        return smtp and (self.is_prod or bool(self.mail_redirect_to.strip()))

    @property
    def smtp_configured(self) -> bool:
        """Email can go out: SMTP is set up and, outside production, there's an address to
        redirect it all to (otherwise links are shown on screen)."""
        smtp = bool(self.smtp_host.strip() and self.smtp_from.strip())
        return smtp and (self.is_prod or bool(self.mail_redirect_to.strip()))

    @property
    def asana_configured(self) -> bool:
        return bool(
            self.asana_on
            and self.asana_pat.get_secret_value().strip()
            and self.asana_workspace_gid.strip()
            and self.asana_project_gid.strip()
        )

    @property
    def base_url(self) -> str:
        return (self.app_base_url or f"https://{self.app_domain}").rstrip("/")

    @field_validator("enabled_marketplaces", "returns_marketplaces", "sales_marketplaces")
    @classmethod
    def _check_marketplaces(cls, value: str) -> str:
        parse_marketplaces(value)
        return value

    @property
    def marketplaces(self) -> tuple[str, ...]:
        return parse_marketplaces(self.enabled_marketplaces)

    @property
    def returns_marketplace_list(self) -> tuple[str, ...]:
        return parse_marketplaces(self.returns_marketplaces)

    @property
    def stock_marketplace_list(self) -> tuple[str, ...]:
        """Stock (FBA inventory): the same marketplaces as listings and sales (UK first). Each is
        shown apart; days left and reorder suggestions count them all (the forecast sells from all)."""
        return self.sales_marketplace_list

    @property
    def sales_marketplace_list(self) -> tuple[str, ...]:
        """Listings and sales: the enabled marketplaces and SALES_MARKETPLACES (UK first)."""
        return parse_marketplaces(",".join((*self.marketplaces, *parse_marketplaces(self.sales_marketplaces))))


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # BaseSettings reads required values from the environment.
