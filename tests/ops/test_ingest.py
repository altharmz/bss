"""The usage ingestion measurement's parameters and its reading of the worker's log
(loadtest/ingest.py, #789)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from loadtest import ingest

T0 = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def feed(seconds: float, queued: int, made: int, lag: float, dropped: int = 0) -> str:
    at = (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
    message = (
        f"stub usage load: queued={queued} made={made} dropped={dropped} lag_seconds={lag:.1f}"
    )
    return json.dumps({"ts": at, "level": "INFO", "msg": message})


def wake(seconds: float, durations: dict) -> str:
    at = (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
    message = f"wake-up: Tick(backed_off=False, reviewed=0, durations={durations!r})"
    return json.dumps({"ts": at, "level": "INFO", "msg": message})


def test_the_rate_is_the_peak_hours_and_the_feed_settings_are_the_workers():
    assert ingest.daily_rate(70) == pytest.approx(23.026, abs=0.001)
    env = ingest.feed_environment(2100, 3600)
    assert env == {
        "LOADTEST_STUB_USAGE_RATE": str(ingest.daily_rate(2100)),
        "LOADTEST_STUB_USAGE_HOUR": "20",
        "LOADTEST_STUB_USAGE_BACKLOG": "3600",
        "LOADTEST_WORKER_FAKE_CLOCK": "running",
    }
    # the generator's peak hour gives the rate back
    from app.integrations.network.usage_load import SHAPE

    assert float(env["LOADTEST_STUB_USAGE_RATE"]) * SHAPE[20] == pytest.approx(2100, rel=1e-6)
    with pytest.raises(ValueError, match="RATE"):
        ingest.daily_rate(0)
    with pytest.raises(ValueError, match="BACKLOG"):
        ingest.feed_environment(70, -1)


def test_throughput_lag_and_the_backlogs_drain_come_from_the_feed_lines():
    log = "\n".join(
        [
            '{"ts": "2026-12-22T09:59:00Z", "msg": "stub usage load: prefix=lt-gen-20261218T213100'
            ' rate=23.0 hour=20 backlog_seconds=3600"}',
            feed(0, 252_000, 252_000, 3600),  # the backlog, made at once
            feed(60, 230_000, 256_200, 3000),
            feed(400, 100_000, 280_000, 900),
            feed(600, 400, 294_000, 40),  # drained: less than a batch waiting
            feed(900, 300, 315_000, 30),
        ]
    )
    lines = ingest.feed_lines(log)
    assert ingest.run_prefix(log) == "lt-gen-20261218T213100"
    summary = ingest.feed_summary(lines, T0, T0 + timedelta(hours=1), 70, 3600)
    assert summary["stored"] == (315_000 - 300) - 0
    assert summary["stored_per_second"] == pytest.approx(314_700 / 900, abs=0.1)
    assert summary["backlog_records"] == 252_000
    assert summary["drained_after_seconds"] == 600
    assert summary["lag_seconds"]["max"] == 3600 and summary["lag_seconds"]["last"] == 30
    assert summary["max_queued"] == 252_000 and summary["made"] == 315_000
    assert [w["from_minute"] for w in summary["windows"]] == [0.0, 5.0, 10.0]
    # lines outside the window do not count; without a backlog nothing is "drained"
    later = ingest.feed_summary(lines, T0 + timedelta(seconds=500), T0 + timedelta(hours=1), 70, 0)
    assert later["samples"] == 2 and later["drained_after_seconds"] is None
    # the backlog is made before the window opens (the worker starts with the prepare): its
    # size and drain still count from the worker's first feed call
    late = ingest.feed_summary(lines, T0 + timedelta(seconds=30), T0 + timedelta(hours=1), 70, 3600)
    assert late["backlog_records"] == 252_000 and late["drained_after_seconds"] == 600


def test_one_prefix_per_run():
    with pytest.raises(ValueError, match="one generator prefix"):
        ingest.run_prefix("no generator here")


def test_wake_ups_report_the_feeds_step_share():
    log = "\n".join(
        [
            wake(10, {"billing": 0.1, "prepaid_commands": 119.9}),
            wake(200, {"billing": 0.1, "prepaid_commands": 59.9, "lifecycle": 40.0}),
            wake(99999, {"prepaid_commands": 1.0}),  # after the window
        ]
    )
    summary = ingest.wakeups(log, T0, T0 + timedelta(hours=1))
    assert summary["count"] == 2
    assert summary["median_seconds"] == 110.0
    assert summary["prepaid_commands_share"] == pytest.approx(179.8 / 220.0, abs=0.001)


def test_integrity_wants_every_record_once_and_no_gap():
    assert ingest.integrity(["1000", "1000", "999"], 900)["pass"]
    assert not ingest.integrity(["999", "999", "999"], 900)["pass"]  # one missing
    assert not ingest.integrity(["1000", "999", "999"], 900)["pass"]  # one twice
    assert not ingest.integrity(["800", "800", "799"], 900)["pass"]  # fewer than stored


def test_reconcile_allows_the_starts_legacy_findings_but_nothing_new():
    start = {
        "checks": [
            {"name": "usage_charges", "status": "pass", "violations": 0},
            {"name": "line_tax", "status": "fail", "violations": 526},
        ]
    }
    same = {
        "checks": [
            {"name": "usage_charges", "status": "pass", "violations": 0},
            {"name": "line_tax", "status": "fail", "violations": 526},
        ]
    }
    assert ingest.reconcile_verdict(start, same)["pass"]
    worse = json.loads(json.dumps(same))
    worse["checks"][0] = {"name": "usage_charges", "status": "fail", "violations": 1}
    assert not ingest.reconcile_verdict(start, worse)["pass"]
    more = json.loads(json.dumps(same))
    more["checks"][1]["violations"] = 527
    assert not ingest.reconcile_verdict(start, more)["pass"]


def test_database_load_per_stored_record():
    before = {"db": [100, 1000, 0, 0], "idx:usage_record_2026_12_pkey": [10, 50, 0, 0]}
    after = {
        "db": [2100, 9000, 5000, 40],
        "idx:usage_record_2026_12_pkey": [510, 900, 0, 0],
        "size:usage_record_2026_12": [2**30, 2**29, 0, 0],
    }
    load = ingest.database_load(before, after, 1000)
    assert load["blocks_read_per_record"] == 2.0
    assert load["hit_ratio"] == pytest.approx(8000 / 10000)
    assert load["usage_index_reads"] == {"usage_record_2026_12_pkey": 500}
    assert load["usage_partitions_after"] == {
        "usage_record_2026_12": {"heap_mb": 1024.0, "indexes_mb": 512.0}
    }
