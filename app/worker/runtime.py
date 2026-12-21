"""The worker's clock, and the one test-only override of it (Q14).

The worker reads time only through a Clock. `WORKER_FAKE_NOW` (an ISO 8601 instant with
an offset) pins it to a FixedClock so tests can run the real worker process on a chosen
time - but only when APP_ENV is explicitly "test". Anywhere else (unset - which means
prod -, dev, staging, prod) the worker refuses to start: a pinned clock in a real
environment would bill the wrong dates. `WORKER_FAKE_CLOCK=running` (with WORKER_FAKE_NOW)
starts the clock there and lets it run with real time (RunningClock): a load test's pinned
business date with budgets that expire and a generated usage feed (#789); `fixed`, the
default, keeps it still.
"""

import os
from datetime import datetime, time

from app.clock import Clock, FixedClock, RunningClock, SystemClock
from app.config import Settings

FAKE_NOW = "WORKER_FAKE_NOW"
FAKE_CLOCK = "WORKER_FAKE_CLOCK"
FAKE_CLOCKS = ("fixed", "running")


class StartRefused(Exception):
    """The worker must not start with this configuration."""


def worker_clock(
    app_env: str, fake_now: str | None, tz: str | None = None, mode: str | None = None
) -> Clock:
    mode = mode or "fixed"
    if mode not in FAKE_CLOCKS:
        raise StartRefused(f"{FAKE_CLOCK}={mode!r}: one of {', '.join(FAKE_CLOCKS)}")
    if not fake_now:
        if mode != "fixed":
            raise StartRefused(f"{FAKE_CLOCK}={mode} needs {FAKE_NOW}")
        return SystemClock(tz)
    if app_env != "test":
        raise StartRefused(
            f"{FAKE_NOW} is set but APP_ENV is {app_env!r}: the clock override exists for"
            " tests only (APP_ENV=test)"
        )
    try:
        at = datetime.fromisoformat(fake_now)
    except ValueError:
        raise StartRefused(f"{FAKE_NOW}={fake_now!r} is not an ISO 8601 instant") from None
    if at.tzinfo is None:
        raise StartRefused(f"{FAKE_NOW}={fake_now!r} needs an offset (e.g. +03:00)")
    return RunningClock(at, tz) if mode == "running" else FixedClock(at, tz)


def check_run_at(value: str) -> time:
    """BILLING_RUN_AT as a time - refused unless strictly between 00:00 and 02:00 (D-W13):
    after midnight (the end-of-day rule), before the 02:15 backup and the 03:00 reboot."""
    at = time.fromisoformat(value)
    if not time(0, 0) < at < time(2, 0):
        raise StartRefused(f"BILLING_RUN_AT={value} must lie strictly between 00:00 and 02:00")
    return at


def clock_from_environment() -> Clock:
    """The clock for this process. Settings are read afresh, so APP_ENV unset means the
    default, prod."""
    return worker_clock(
        Settings().app_env, os.environ.get(FAKE_NOW), mode=os.environ.get(FAKE_CLOCK)
    )
