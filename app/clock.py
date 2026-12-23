"""The only place in app/ allowed to read the wall clock (enforced by tests/ops/test_clock.py).

Everything time-dependent receives a Clock, or a `now`/`today` value derived from one, so
tests can pin time with FixedClock.
"""

from datetime import UTC, date, datetime, timedelta
from time import monotonic, time_ns
from typing import Protocol
from zoneinfo import ZoneInfo

from app.config import settings


def wall_ms() -> int:
    """The wall clock in Unix milliseconds, for time-ordered ids only (app/ids.py, #818): an
    id orders rows by when they were made, not by the business time, so it never follows an
    injected clock."""
    return time_ns() // 1_000_000


class Clock(Protocol):
    def now(self) -> datetime:
        """Current instant, timezone-aware."""
        ...

    def today(self) -> date:
        """Current calendar date in the billing timezone."""
        ...


class SystemClock:
    def __init__(self, tz: str | None = None) -> None:
        self.tz = ZoneInfo(tz or settings.billing_tz)

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().astimezone(self.tz).date()


class FixedClock:
    """A clock that stands still (or moves only when told to). For tests."""

    def __init__(self, at: datetime, tz: str | None = None) -> None:
        if at.tzinfo is None:
            raise ValueError("FixedClock needs a timezone-aware datetime")
        self.at = at
        self.tz = ZoneInfo(tz or settings.billing_tz)

    def now(self) -> datetime:
        return self.at

    def today(self) -> date:
        return self.at.astimezone(self.tz).date()

    def set(self, at: datetime) -> None:
        if at.tzinfo is None:
            raise ValueError("FixedClock needs a timezone-aware datetime")
        self.at = at


class RunningClock:
    """A clock that starts at a chosen instant and then runs with real time. For load
    tests that need a pinned business date and a clock that moves (budgets, generated
    usage): WORKER_FAKE_CLOCK=running (app/worker/runtime.py)."""

    def __init__(self, at: datetime, tz: str | None = None) -> None:
        if at.tzinfo is None:
            raise ValueError("RunningClock needs a timezone-aware datetime")
        self.at = at
        self.origin = monotonic()
        self.tz = ZoneInfo(tz or settings.billing_tz)

    def now(self) -> datetime:
        return self.at + timedelta(seconds=monotonic() - self.origin)

    def today(self) -> date:
        return self.now().astimezone(self.tz).date()
