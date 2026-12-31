"""The minimum length of a shared secret outside dev and test (#703).

Shared by the app's and the mcp connector's settings. Empty still means "off". The error
names the variable, never its value.
"""

MIN_SECRET_LENGTH = 32
# The VPS runs APP_ENV=staging, and an unset APP_ENV reads as prod: only these two are local.
LOCAL_ENVS = frozenset({"dev", "test"})


def check_secret_lengths(app_env: str, secrets: dict[str, str]) -> None:
    """Raise ValueError naming every set secret shorter than MIN_SECRET_LENGTH, unless local."""
    if app_env in LOCAL_ENVS:
        return
    short = [name for name, value in secrets.items() if value and len(value) < MIN_SECRET_LENGTH]
    if short:
        raise ValueError(
            f"{', '.join(short)} must be at least {MIN_SECRET_LENGTH} characters with"
            f" APP_ENV={app_env!r} (generate one with `openssl rand -hex 32`)"
        )


def check_stripe_key(key: str) -> None:
    """Raise ValueError unless this is a secret or restricted key of Stripe's test mode. Never
    says what the key is: it may be a live one."""
    if not key.startswith(("sk_test_", "rk_test_")):
        raise ValueError(
            "BSS_PAYMENT_ADAPTER=stripe needs BSS_STRIPE_SECRET_KEY, a test-mode key"
            " (sk_test_ or rk_test_); a live key is refused"
        )
