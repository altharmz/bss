from pydantic import AnyHttpUrl, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.secret_rules import check_secret_lengths


class Settings(BaseSettings):
    """The mcp service's environment. No DATABASE_URL: it never touches the database."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore", hide_input_in_errors=True)

    # As in the app: unset reads as prod; compose sets dev locally and staging on the VPS.
    # Outside dev and test the secrets below, when set, must be at least 32 characters (#703).
    app_env: str = "prod"
    log_level: str = "info"
    # Seconds between reads of the runtime log level from the app; 0 = never (the tests).
    log_poll_seconds: int = Field(default=15, ge=0)
    # The bss app. In prod `http://bss:8080` (the alias on `shared`, where every project's
    # service is called `app`); locally `http://app:8080`.
    bss_api_url: str = "http://app:8080"
    bss_service_secret: str = ""
    # GET /metrics (bss_mcp/metrics.py): empty = off (404), else the bearer token the scraper
    # sends - the app's BSS_METRICS_TOKEN, the same value. BSS_BUILD is the image tag.
    bss_metrics_token: str = ""
    bss_build: str = "dev"
    # How clients reach this service (no trailing slash); the OAuth issuer and the
    # protected resource (`<url>/mcp`) are built from it.
    mcp_public_url: str = "http://localhost:8090"
    # Optional second public origin for the same MCP service and OAuth issuer.
    mcp_public_alias: AnyHttpUrl | None = None
    mcp_store: str = "/data/mcp.db"
    # per principal, on /mcp
    mcp_rate_per_min: int = Field(default=60, ge=1)
    # bytes, any request
    mcp_max_body: int = Field(default=65536, ge=1024)
    # seconds, one call to the app
    mcp_api_timeout: float = Field(default=10, gt=0)
    # seconds the startup identity check waits for an app that does not answer yet
    mcp_identity_wait: float = Field(default=60, ge=0)

    # --- OAuth (bss_mcp/oauth.py, bss_mcp/login.py); lifetimes in seconds ---
    mcp_access_ttl: float = Field(default=3600, gt=0)
    mcp_refresh_ttl: float = Field(default=30 * 86400, gt=0)
    mcp_code_ttl: float = Field(default=300, gt=0)
    # the login page's link (one /authorize request) stays valid this long ...
    mcp_login_ttl: float = Field(default=600, gt=0)
    # ... and survives this many wrong passwords
    mcp_login_attempts: int = Field(default=5, ge=1)
    # per client IP, on POST /login, /token, /register; per user name on failed logins
    mcp_auth_rate_per_min: int = Field(default=20, ge=1)
    # open registration, capped
    mcp_max_clients: int = Field(default=1000, ge=1)
    # Behind the shared Caddy (prod): the client IP is the last X-Forwarded-For entry,
    # which Caddy sets. Locally there is no proxy: the peer address.
    mcp_trust_forwarded: bool = False

    @model_validator(mode="after")
    def _secret_lengths(self) -> "Settings":
        check_secret_lengths(
            self.app_env,
            {
                "BSS_SERVICE_SECRET": self.bss_service_secret,
                "BSS_METRICS_TOKEN": self.bss_metrics_token,
            },
        )
        return self
