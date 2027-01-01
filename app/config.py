from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.secret_rules import LOCAL_ENVS, check_secret_lengths, check_stripe_key


class Settings(BaseSettings):
    """All configuration comes from the environment - no config files."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore", hide_input_in_errors=True)

    # Unset means prod: the safe reading (make seed refuses it, the worker's clock override
    # needs an explicit "test"). compose sets it everywhere: dev locally, staging on the VPS.
    app_env: str = "prod"
    log_level: str = "info"
    # Seconds between reads of the runtime log level (app/logsetup.py, LevelPoller); 0 = never
    # (the tests set it). Only OUR_LOGGERS follow it.
    log_poll_seconds: int = Field(default=15, ge=0)
    # Rollback drill only (docs/operations.md "Rollback"): "unhealthy" makes /healthz answer
    # 503, so the release scripts/deploy.sh starts under BSS_DEPLOY_DRILL=unhealthy really
    # fails the health gate. Empty everywhere else.
    bss_health_drill: Literal["", "unhealthy"] = ""
    # The schema version check (app/schema_version.py, #722): "off" only for tests that run
    # the app or the worker against a schema they built themselves.
    bss_schema_check: Literal["on", "off"] = "on"
    # GET /metrics (app/metrics.py): empty = off (404), else the bearer token the scraper sends.
    # The same value for the app and mcp. BSS_BUILD is the image tag, shown as bss_build_info.
    bss_metrics_token: str = ""
    # Tracing (app/tracing.py, #935): the collector's OTLP/HTTP URL for traces, for example
    # http://tempo:4318/v1/traces. Empty = off: no exporter starts and nothing is sent. The
    # share of the requests that is traced, decided when one arrives.
    bss_tracing_url: str = ""
    bss_tracing_sample: float = Field(default=0.1, ge=0, le=1)
    build: str = Field(default="dev", validation_alias=AliasChoices("BSS_BUILD", "build"))
    database_url: str = "postgresql://app:app@db:5432/app"
    # Seconds per connection attempt, and the longest a request waits for a pooled
    # connection. 3 s turned a short database stall into 500s, so 10 s (docs/decisions/infra.md).
    db_connect_timeout: int = 10
    # The API's connection pool (app/db.py): at most this many connections to postgres,
    # whatever the number of requests in flight (37 usable on the VPS's postgres).
    db_pool_size: int = Field(default=10, ge=1)
    # The longest one statement of the API's pooled connections runs before postgres
    # cancels it (503 statementTimeout, #679); 0 = no bound. The worker's connections and
    # the billing run are not affected (docs/decisions/infra.md, "DB connection pool").
    db_statement_timeout_ms: int = Field(default=15000, ge=0)
    # Requests one app process serves at once (app/overload.py, #341); beyond it a 503 at
    # once. Unset = DB_POOL_SIZE: more only wait for a pooled connection and hold memory
    # (measured: docs/decisions/infra.md, "Request bound").
    bss_max_body_bytes: int = Field(default=1_048_576, ge=1)
    bss_max_in_flight: int | None = Field(default=None, ge=1)
    # "Today" for billing is the calendar date in this zone (see app/clock.py).
    billing_tz: str = "Europe/Istanbul"
    msisdn_quarantine_days: int = Field(default=0, ge=0)
    # Local time (BILLING_TZ, HH:MM) of the daily billing run. It must come after 00:00
    # (the run of D sees orders completed before 00:00 of D), before the 02:15 backup,
    # and well before the 03:00 reboot. Stage 4's worker reads it; the UI only shows it.
    billing_run_at: str = Field(default="00:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # Days from a bill's date to its paymentDueDate. Read when a bill is written: a change
    # never moves the due date of an existing bill (docs/archive/bill-lifecycle-design.md, 6.6).
    bill_payment_term_days: int = Field(default=30, ge=1, le=365)
    # The one currency the admin UI works in (the backend stays multi-currency).
    ui_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    session_idle_seconds: int = Field(default=8 * 3600, ge=1)
    session_absolute_seconds: int = Field(default=7 * 86400, ge=1)
    # Behind Caddy (prod): the sign-in throttle keys on the last X-Forwarded-For entry,
    # which Caddy sets and a client cannot choose. Off: the peer address only.
    app_trust_forwarded: bool = False
    # Network provisioning (docs/decisions/network.md): `stub` (the default) or `tmf641`, a
    # TMF641 service ordering client (#661); an unknown value fails startup. Temporary errors:
    # attempts before an operator must retry, and the waits between them (minutes: 1, 5, 15,
    # 60 ...).
    network_adapter: Literal["stub", "tmf641"] = Field(
        default="stub", validation_alias=AliasChoices("BSS_NETWORK_ADAPTER", "network_adapter")
    )
    # The TMF641 adapter only (#661): the partner's serviceOrdering API root (https outside
    # dev and test; required with BSS_NETWORK_ADAPTER=tmf641), the bearer token it gives us
    # (empty: no Authorization header) and the seconds one request may take.
    tmf641_url: str = Field(
        default="", validation_alias=AliasChoices("BSS_TMF641_URL", "tmf641_url")
    )
    tmf641_token: str = Field(
        default="", validation_alias=AliasChoices("BSS_TMF641_TOKEN", "tmf641_token")
    )
    tmf641_timeout: float = Field(
        default=10.0,
        gt=0,
        le=120,
        validation_alias=AliasChoices("BSS_TMF641_TIMEOUT", "tmf641_timeout"),
    )
    network_max_attempts: int = Field(default=5, ge=1)
    # An accepted network command without a final answer after this long is exhausted (#660).
    network_answer_timeout_hours: int = Field(default=24, ge=1)
    # Load tests only (#281, docs/loadtest.md): the stub network produces usage at this daily
    # average in records/s, shaped over the day. 0 = off; anything else needs APP_ENV=test.
    stub_usage_rate: float = Field(
        default=0, ge=0, validation_alias=AliasChoices("BSS_STUB_USAGE_RATE", "stub_usage_rate")
    )
    # The local hour (0-23) whose share of the daily shape the generator keeps for the whole
    # run: 20 is the peak, 4 the night. -1 = follow the clock.
    stub_usage_hour: int = Field(
        default=-1,
        ge=-1,
        le=23,
        validation_alias=AliasChoices("BSS_STUB_USAGE_HOUR", "stub_usage_hour"),
    )
    # The generator starts this many seconds before the clock, so its first call makes a
    # backlog of them at once, as after an intake outage (#789). 0 = none.
    stub_usage_backlog: int = Field(
        default=0,
        ge=0,
        validation_alias=AliasChoices("BSS_STUB_USAGE_BACKLOG", "stub_usage_backlog"),
    )
    # The worker gives the C heap's free pages back to the kernel (glibc malloc_trim(0))
    # after each wake-up and each drained burst of a billing worker (#683,
    # docs/decisions/worker.md "Worker memory"): on, the soak's choice; false turns it off.
    worker_malloc_trim: bool = True
    # Number Transfer PIN validity in days (docs/decisions/numbers.md); optional.
    number_transfer_pin_days: int = Field(
        default=7,
        ge=1,
        validation_alias=AliasChoices("BSS_NUMBER_TRANSFER_PIN_DAYS", "number_transfer_pin_days"),
    )
    # Tax engine (docs/decisions/taxes.md). Only the stub exists; an unknown value fails
    # startup. A prepaid line needs a service address (the tax is on its place of primary
    # use); off, the order is accepted without one and the flat price tax applies.
    tax_adapter: Literal["stub"] = Field(
        default="stub", validation_alias=AliasChoices("BSS_TAX_ADAPTER", "tax_adapter")
    )
    tax_require_service_address: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "BSS_TAX_REQUIRE_SERVICE_ADDRESS", "tax_require_service_address"
        ),
    )
    # Payment gateway (docs/decisions/payments.md): `stub` (the default) or `stripe`, test mode
    # only (#922); an unknown value fails startup. Temporary errors: attempts before an
    # operator must retry.
    payment_adapter: Literal["stub", "stripe"] = Field(
        default="stub", validation_alias=AliasChoices("BSS_PAYMENT_ADAPTER", "payment_adapter")
    )
    # The Stripe adapter only: its test-mode secret key (required with it; a live key fails
    # startup) and the seconds one request may take.
    stripe_secret_key: str = Field(
        default="", validation_alias=AliasChoices("BSS_STRIPE_SECRET_KEY", "stripe_secret_key")
    )
    stripe_timeout: float = Field(
        default=10.0,
        gt=0,
        le=120,
        validation_alias=AliasChoices("BSS_STRIPE_TIMEOUT", "stripe_timeout"),
    )
    # The signing secret (whsec_...) of its webhook endpoint (#923). Empty: the endpoint is
    # off (404) and the worker's polling alone reads the charges.
    stripe_webhook_secret: str = Field(
        default="",
        validation_alias=AliasChoices("BSS_STRIPE_WEBHOOK_SECRET", "stripe_webhook_secret"),
    )
    payment_max_attempts: int = Field(default=5, ge=1)
    # Customer notifications (docs/decisions/notifications.md). Only the `log` sender exists;
    # an unknown value fails startup. Send attempts before a message is `failed`; how far back
    # the detectors look for events (so a deploy does not replay history); the low-balance and
    # plan-expiry thresholds; SMS quiet hours in BILLING_TZ (HH:MM); the sender addresses.
    notify_adapter: Literal["log"] = Field(
        default="log", validation_alias=AliasChoices("BSS_NOTIFY_ADAPTER", "notify_adapter")
    )
    notify_max_attempts: int = Field(default=5, ge=1)
    notify_lookback_days: int = Field(default=2, ge=1, le=30)
    notify_low_balance: Decimal = Field(default=Decimal("5.00"), ge=0)
    notify_expiring_days: int = Field(default=3, ge=1, le=60)
    notify_quiet_start: str = Field(default="21:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    notify_quiet_end: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    notify_sender_email: str = "no-reply@bss.example.test"
    notify_sender_sms: str = "18005550100"
    # Bill PDFs and delivery (docs/decisions/bills.md, "PDF documents and email delivery"): the
    # issuer printed in every PDF's header (address lines separated by "\n" or ";"), and
    # whether bills of accounts with the `email` presentation medium are emailed (the human's
    # switch in production).
    bill_issuer_name: str = Field(
        default="BSS Mobile",
        min_length=1,
        validation_alias=AliasChoices("BSS_BILL_ISSUER_NAME", "bill_issuer_name"),
    )
    bill_issuer_address: str = Field(
        default="",
        validation_alias=AliasChoices("BSS_BILL_ISSUER_ADDRESS", "bill_issuer_address"),
    )
    bill_email_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("BSS_BILL_EMAIL_ENABLED", "bill_email_enabled"),
    )
    # Account security (docs/decisions/accounts.md): whether sensitive actions on a protected
    # customer (a live prepaid product) demand the account PIN (the rollout switch; locks and
    # the audit log always apply), consecutive wrong PINs before verification locks, and for how
    # long.
    account_pin_required: bool = Field(
        default=True,
        validation_alias=AliasChoices("BSS_ACCOUNT_PIN_REQUIRED", "account_pin_required"),
    )
    pin_max_attempts: int = Field(
        default=5,
        ge=1,
        le=20,
        validation_alias=AliasChoices("BSS_PIN_MAX_ATTEMPTS", "pin_max_attempts"),
    )
    pin_lockout_minutes: int = Field(
        default=30,
        ge=1,
        le=1440,
        validation_alias=AliasChoices("BSS_PIN_LOCKOUT_MINUTES", "pin_lockout_minutes"),
    )
    # Separate credentials: smoke can only read; MCP cannot access user/session APIs.
    # Outside dev and test each one that is set (and BSS_METRICS_TOKEN) must be at least
    # 32 characters, or startup fails (app/secret_rules.py, #703).
    bss_service_secret: str = ""
    bss_smoke_secret: str = ""
    bss_selfcare_secret: str = ""
    # warn logs and counts the self-care requests not bound to one customer, enforce
    # refuses them (app/selfcare_binding.py, #732)
    bss_selfcare_binding: Literal["warn", "enforce"] = "warn"

    @field_validator("bss_max_in_flight", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # compose passes ${VAR:-} through as an empty string
        return None if value == "" else value

    @model_validator(mode="after")
    def _derived_defaults(self) -> "Settings":
        if self.bss_selfcare_secret and self.bss_selfcare_secret in (
            self.bss_service_secret,
            self.bss_smoke_secret,
        ):
            raise ValueError("the self-care credential must differ from MCP and smoke")
        check_secret_lengths(
            self.app_env,
            {
                "BSS_SERVICE_SECRET": self.bss_service_secret,
                "BSS_SMOKE_SECRET": self.bss_smoke_secret,
                "BSS_SELFCARE_SECRET": self.bss_selfcare_secret,
                "BSS_METRICS_TOKEN": self.bss_metrics_token,
                "BSS_STRIPE_WEBHOOK_SECRET": self.stripe_webhook_secret,
            },
        )
        if self.bss_max_in_flight is None:
            self.bss_max_in_flight = self.db_pool_size
        if self.network_adapter == "tmf641":
            check_tmf641_url(self.app_env, self.tmf641_url)
        check_tracing_url(self.bss_tracing_url)
        if self.payment_adapter == "stripe":
            check_stripe_key(self.stripe_secret_key)
        return self


def check_tracing_url(url: str) -> None:
    """BSS_TRACING_URL is empty or an absolute http(s) URL without credentials: the exporter
    logs it when the collector does not answer."""
    if not url:
        return
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
        raise ValueError("BSS_TRACING_URL must be an http(s) URL with a host and no credentials")


def check_tmf641_url(app_env: str, url: str) -> None:
    """BSS_TMF641_URL must be an absolute http(s) URL with a host, and https outside dev and
    test: the token and the lines' identifiers travel on it."""
    parts = urlsplit(url)
    if not url or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("BSS_NETWORK_ADAPTER=tmf641 needs BSS_TMF641_URL, an http(s) URL")
    if parts.scheme != "https" and app_env not in LOCAL_ENVS:
        raise ValueError(f"BSS_TMF641_URL must be https with APP_ENV={app_env!r}")
    if parts.query or parts.fragment:
        raise ValueError("BSS_TMF641_URL is the API root: no query or fragment")


settings = Settings()
