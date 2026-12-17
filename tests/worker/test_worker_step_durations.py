"""The wake-up records how long each step took and warns on a slow one (#704,
app/worker/loop.py, `tick`): a slow step holds up every later step, and #603 and #340 were
found only by load tests because the wake-up line did not say where the time went.

Time is virtual: the loop's monotonic clock is a counter that only a stubbed step moves, so
the test takes no real time and host load cannot make a fast tick look slow.
"""

import logging

import pytest

from app.worker import db as worker_db
from app.worker import loop
from app.worker.loop import tick
from tests.builders.worker.logs import worker_lines
from tests.builders.worker.worker_process import DEC1, at
from tests.builders.worker.worker_schedule import RUN_AT
from tests.timeline import TZ

STEPS = [
    "billing",
    "requests",
    "prepaid_renewals",
    "lifecycle",
    "prepaid_commands",
    "entitlements",
    "dunning",
    "notifications",
    "deliveries",
    "housekeeping",
]


@pytest.fixture
def worker(migrated_db_url):
    conn = worker_db.connect(migrated_db_url)
    try:
        yield conn
    finally:
        conn.close()


class VirtualTime:
    now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def virtual_time(monkeypatch) -> VirtualTime:
    clock = VirtualTime()
    monkeypatch.setattr(loop, "monotonic", clock)
    return clock


def slow_warnings(caplog) -> list[str]:
    return [
        line
        for line in worker_lines(caplog, logging.WARNING)
        if line.startswith("slow worker step")
    ]


def test_a_slow_step_is_timed_and_warned_about(api, worker, virtual_time, monkeypatch, caplog):
    real = loop.process_requests

    def slow_requests(*args, **kwargs):
        virtual_time.now += 61.5
        return real(*args, **kwargs)

    monkeypatch.setattr(loop, "process_requests", slow_requests)
    api.clock.set(at(DEC1, 12))
    with caplog.at_level(logging.INFO, logger="app.worker"):
        result = tick(worker, clock=api.clock, tz=TZ, run_at=RUN_AT)
    assert list(result.durations) == STEPS
    assert result.durations["requests"] == 61.5
    assert all(seconds == 0.0 for name, seconds in result.durations.items() if name != "requests")
    assert slow_warnings(caplog) == ["slow worker step requests: 61.5 s"]
    assert "durations={'billing': 0.0, 'requests': 61.5," in repr(result)  # the wake-up line


def test_a_fast_tick_logs_no_warning(api, worker, virtual_time, monkeypatch, caplog):
    real = loop.process_dunning

    def busy_dunning(*args, **kwargs):
        virtual_time.now += loop.SLOW_STEP_SECONDS  # at the limit, not over it
        return real(*args, **kwargs)

    monkeypatch.setattr(loop, "process_dunning", busy_dunning)
    api.clock.set(at(DEC1, 12))
    with caplog.at_level(logging.INFO, logger="app.worker"):
        result = tick(worker, clock=api.clock, tz=TZ, run_at=RUN_AT)
    assert list(result.durations) == STEPS
    assert result.durations["dunning"] == loop.SLOW_STEP_SECONDS
    assert slow_warnings(caplog) == []
