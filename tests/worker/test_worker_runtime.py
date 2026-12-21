"""The worker's clock override (Q14): honoured only when APP_ENV is explicitly "test"."""

from datetime import datetime, timedelta

import pytest

from app.clock import FixedClock, RunningClock, SystemClock
from app.config import Settings
from app.worker.runtime import (
    FAKE_CLOCK,
    FAKE_NOW,
    StartRefused,
    clock_from_environment,
    worker_clock,
)

PINNED = "2026-10-01T00:30:00+03:00"


def test_app_env_unset_means_prod(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    assert Settings().app_env == "prod"


@pytest.mark.parametrize(
    "app_env", [None, "dev", "prod", "staging"], ids=["unset", "dev", "prod", "staging"]
)
def test_the_override_is_refused_outside_test(monkeypatch, app_env):
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv(FAKE_NOW, PINNED)
    with pytest.raises(StartRefused, match="tests only"):
        clock_from_environment()


def test_the_override_is_honoured_under_test(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(FAKE_NOW, PINNED)
    clock = clock_from_environment()
    assert isinstance(clock, FixedClock)
    assert clock.now() == datetime.fromisoformat(PINNED)


@pytest.mark.parametrize("app_env", [None, "dev", "test"], ids=["unset", "dev", "test"])
def test_without_the_override_the_clock_is_the_system_clock(monkeypatch, app_env):
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.delenv(FAKE_NOW, raising=False)
    assert isinstance(clock_from_environment(), SystemClock)


@pytest.mark.parametrize(
    ("value", "reason"),
    [("tomorrow", "not an ISO 8601 instant"), ("2026-10-01T00:30:00", "needs an offset")],
)
def test_a_malformed_override_is_refused_even_under_test(value, reason):
    with pytest.raises(StartRefused, match=reason):
        worker_clock("test", value)


def test_a_running_override_starts_at_the_pinned_instant_and_moves(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(FAKE_NOW, PINNED)
    monkeypatch.setenv(FAKE_CLOCK, "running")
    ticks = iter([100.0, 100.0, 162.5])
    monkeypatch.setattr("app.clock.monotonic", lambda: next(ticks))
    clock = clock_from_environment()
    assert isinstance(clock, RunningClock)
    assert clock.now() == datetime.fromisoformat(PINNED)
    assert clock.now() == datetime.fromisoformat(PINNED) + timedelta(seconds=62.5)


@pytest.mark.parametrize(
    ("fake_now", "mode", "reason"),
    [
        (PINNED, "sliding", "one of fixed, running"),
        (None, "running", "needs WORKER_FAKE_NOW"),
    ],
)
def test_a_malformed_clock_mode_is_refused(fake_now, mode, reason):
    with pytest.raises(StartRefused, match=reason):
        worker_clock("test", fake_now, mode=mode)


def test_the_clock_mode_is_test_only_too():
    with pytest.raises(StartRefused, match="tests only"):
        worker_clock("prod", PINNED, mode="running")
