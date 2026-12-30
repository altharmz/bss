"""Guard against measuring the wrong billing date and hiding failed endpoint groups."""

import json
import threading
from datetime import UTC, date, datetime

import pytest

from loadtest import run as runner
from loadtest.run import (
    billing_date,
    feed_checks,
    feed_lag,
    feed_of,
    groups_of,
    mcp_tokens,
    settled,
    sut_total,
)


def test_billing_night_catches_up_the_first_unbilled_date_before_today():
    today = date(2026, 11, 12)
    assert billing_date("2026-11-04", today) == date(2026, 11, 5)
    assert billing_date("2026-11-10", today) == date(2026, 11, 11)
    # today's own run belongs to the worker's schedule, and a billed-up dataset has no date
    for last in ("", "2026-11-11", "2026-11-12", "2026-11-13"):
        with pytest.raises(ValueError, match="billing-night needs"):
            billing_date(last, today)


def test_the_feed_runs_at_the_peak_hour_except_in_smoke_and_billing_night():
    assert feed_of("smoke") == (0.0, -1)
    assert feed_of("billing-night") == (23.0, 4)
    for scenario in ("steady", "stress", "soak", "prod-shaped"):
        assert feed_of(scenario) == (23.0, 20)


def test_mcp_tokens_keep_every_principal_under_60_calls_a_minute():
    steps = [1.0, 2.0, 3.0, 5.0]
    assert mcp_tokens("smoke", 1, steps) == 3  # 2/s = 120 a minute over 3 tokens
    assert mcp_tokens("stress", 1, steps) == 15  # 10/s at the 5x step
    assert mcp_tokens("billing-night", 1, steps) == 1  # 20 % of the mix: 24 a minute
    for scenario, mult in (("steady", 1), ("steady", 20), ("soak", 2.5)):
        assert 2 * mult * 60 / mcp_tokens(scenario, mult, steps) <= 40


def test_report_does_not_hide_an_http_error_behind_fast_responses():
    summary = {
        "metrics": {
            "http_req_duration{grp:read}": {
                "values": {
                    "count": 1000,
                    "med": 10,
                    "p(95)": 20,
                    "p(99)": 30,
                    "max": 40,
                }
            },
            "http_req_failed{grp:read}": {"values": {"rate": 0.002}},
        }
    }
    row = groups_of(summary, 100)["read"]
    assert row["rps"] == 10
    assert row["pass"] is False


def feed_line(ts, queued, made, lag):
    return (
        f'lt-worker-1  | {{"ts": "{ts}", "level": "INFO", "msg": "stub usage load:'
        f' queued={queued} made={made} dropped=0 lag_seconds={lag}", "process": "worker"}}\n'
    )


LOG = (
    feed_line("2026-11-13T18:05:58.361Z", 39074, 40574, 558.8)
    + feed_line("2026-11-13T18:07:00.000Z", 8000, 45000, 350.1)
    + feed_line("2026-11-13T18:08:00.000Z", 500, 49500, 20.0)
)


def test_feed_lag_report_retains_the_worst_backlog_even_if_it_recovers():
    report = feed_lag(LOG)
    assert report["max_lag_seconds"] == 558.8
    assert report["last_lag_seconds"] == 20
    assert report["max_queued"] == 39074 and report["records_made"] == 49500


def test_feed_lag_counts_only_the_measured_window():
    report = feed_lag(LOG, datetime(2026, 11, 13, 18, 6, 30, tzinfo=UTC))
    assert report["samples"] == 2 and report["max_lag_seconds"] == 350.1
    assert feed_lag("", None)["max_lag_seconds"] is None


def test_every_scenario_with_a_feed_judges_its_lag_billing_night_included():
    for scenario in ("steady", "soak", "billing-night"):
        rate, _ = feed_of(scenario)
        assert feed_checks(rate, {"max_lag_seconds": 299.0}) == {"feed lag < 5 min": True}
        assert feed_checks(rate, {"max_lag_seconds": 1720.7}) == {"feed lag < 5 min": False}
        assert feed_checks(rate, {"max_lag_seconds": None}) == {"feed lag < 5 min": False}
    assert feed_checks(feed_of("smoke")[0], {"max_lag_seconds": None}) == {}


def test_the_run_waits_for_a_finished_wake_up_and_a_caught_up_feed():
    woke = 'lt-worker-1  | {"msg": "wake-up: Tick(...)"}\n'
    assert not settled(LOG, feed=True)  # no wake-up finished yet
    assert settled(woke, feed=False)
    assert not settled(woke, feed=True)  # the feed has not been fetched since
    # the first wake-up's own fetch says nothing about what was made while it ran
    assert not settled(feed_line("2026-11-13T18:00:00.000Z", 0, 0, 0.0) + woke, feed=True)
    assert not settled(woke + feed_line("2026-11-13T18:07:00.000Z", 8000, 45000, 350.1), feed=True)
    assert settled(woke + LOG, feed=True)


def test_the_whole_stack_is_summed_per_sample(tmp_path):
    """The system under test's total (#791), comparable with the lab's nodes: every lt-*
    container of a sample summed, error lines left out."""
    path = tmp_path / "stats.jsonl"
    rows = [
        {
            "t": "1",
            "lt-app": {"cpu": 50.0, "mem_mb": 400.0},
            "lt-db": {"cpu": 30.0, "mem_mb": 600.0},
        },
        {"error": "docker stats failed"},
        {
            "t": "2",
            "lt-app": {"cpu": 150.0, "mem_mb": 500.0},
            "lt-db": {"cpu": 50.0, "mem_mb": 700.0},
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert sut_total(path) == {
        "cpu_avg": 140.0,
        "cpu_max": 200.0,
        "mem_avg_mb": 1100.0,
        "mem_max_mb": 1200.0,
    }
    path.write_text("")
    assert sut_total(path) is None


def test_only_the_night_and_the_soak_keep_the_feed_in_a_controlled_run():
    """#862: the API benchmarks measure the API alone; a feed needs a clock that runs."""
    for scenario in ("smoke", "steady", "stress"):
        assert runner.bench_feed(scenario) == (0.0, -1)
        assert runner.bench_settings(scenario) == ([], {})
    for scenario in ("soak", "billing-night"):
        assert runner.bench_feed(scenario) == feed_of(scenario)
        options, environment = runner.bench_settings(scenario)
        assert options == ["--at", runner.BENCH_AT]
        assert environment["LOADTEST_WORKER_FAKE_CLOCK"] == "running"
        assert float(environment["LOADTEST_STUB_USAGE_RATE"]) == feed_of(scenario)[0]


def test_the_nights_run_is_timed_on_the_hosts_clock(monkeypatch):
    """#862: under a controlled run the worker's started_at and finished_at are on the
    business date, so neither the window nor the duration may come from them."""
    rows = ["", "running|1766181600||100|0|0", "completed|1766181600|1766181600|100|100|0"]
    # running first seen at 1000, ended at 1300 (each read of a run also checks the dump's slot)
    clock = iter([1000.0, 1000.0, 1300.0, 1300.0])
    monkeypatch.setattr(runner, "psql", lambda sql: rows.pop(0))
    monkeypatch.setattr(runner.time, "time", lambda: next(clock))
    monkeypatch.setattr(runner.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "DUMP_AFTER", 300)
    result = {}
    runner.billing_watch(date(2026, 11, 5), result, threading.Event(), every=0)
    assert result["run_seconds"] == 300.0
    assert result["run_started"] == datetime.fromtimestamp(1000, UTC).isoformat()
    assert result["run_finished"] == datetime.fromtimestamp(1300, UTC).isoformat()
