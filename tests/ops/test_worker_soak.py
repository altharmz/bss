"""The worker soak's reading of its samples and logs (loadtest/worker_soak.py, #683)."""

import json

import pytest

from loadtest import worker_soak as soak

MIB = 1 << 20


def wake_line(ts: str, durations: dict, billed: str = "", reviewed: str = "0") -> str:
    message = (
        f"wake-up: Tick(backed_off=False, gap=None, retried=[], billed=[{billed}],"
        f" requests=[], prepaid_renewals=[UUID('5f0c1c3e-8f2a-4a51-9d3c-1b2c3d4e5f60')],"
        f" reviewed={reviewed}, housekeeping=Housekeeping(rows=1), stopped=False,"
        f" durations={durations!r})"
    )
    return json.dumps({"ts": ts, "level": "INFO", "msg": message, "process": "worker"})


def test_wake_ups_sum_their_steps_and_tell_a_catch_up_from_a_steady_one():
    log = "\n".join(
        [
            wake_line(
                "2026-12-20T13:00:00Z",
                {"billing": 1500.0, "review": 60.5},
                billed="datetime.date(2026, 12, 20)",
                reviewed="None",
            ),
            '{"ts": "2026-12-20T13:01:00Z", "level": "INFO", "msg": "stub usage load: queued=1"}',
            "not json at all",
            wake_line("2026-12-20T13:02:00Z", {"requests": 0.25, "usage": 1.5}),
            wake_line("2026-12-20T13:03:00Z", {"usage": 2.0}, reviewed="None"),
        ]
    )
    assert soak.wake_ups(log) == [
        {
            "ts": "2026-12-20T13:00:00Z",
            "seconds": 1560.5,
            "catch_up": True,
            "steps": {"billing": 1500.0, "review": 60.5},
        },
        {
            "ts": "2026-12-20T13:02:00Z",
            "seconds": 1.75,
            "catch_up": False,
            "steps": {"requests": 0.25, "usage": 1.5},
        },
        {"ts": "2026-12-20T13:03:00Z", "seconds": 2.0, "catch_up": True, "steps": {"usage": 2.0}},
    ]


def test_the_slope_is_a_least_squares_fit_in_mib_an_hour():
    assert soak.slope([(0.0, 100.0), (1.0, 126.0), (2.0, 152.0)]) == pytest.approx(26.0)
    assert soak.slope([(0.0, 150.0), (1.0, 151.0), (2.0, 149.0)]) == pytest.approx(-0.5)
    assert soak.slope([(1.0, 100.0)]) is None
    assert soak.slope([(1.0, 100.0), (1.0, 120.0)]) is None


def test_docker_stats_sizes_are_read_in_mib():
    assert soak.mib("123.5MiB") == 123.5
    assert soak.mib("1.5GiB") == 1536.0
    assert soak.mib("512KiB") == 0.5
    with pytest.raises(ValueError, match="unknown size"):
        soak.mib("12 parsecs")


def test_each_variant_runs_its_own_clone_with_the_soak_feed_and_its_allocator_settings():
    assert soak.clone("arena2-trim") == "soak_arena2_trim"
    command = soak.worker_command("soak_trim")
    assert command[:2] == ["sh", "-c"]
    assert 'DATABASE_URL="${DATABASE_URL%/*}/soak_trim"' in command[2]
    assert command[2].endswith("exec python -m app.worker")
    assert soak.environment("default") == {
        "BSS_STUB_USAGE_RATE": "23.0",
        "BSS_STUB_USAGE_HOUR": "20",
        "WORKER_FAKE_NOW": "",
        "WORKER_MALLOC_TRIM": "false",  # the worker trims by default since #683
    }
    assert soak.environment("arena2-trim")["MALLOC_ARENA_MAX"] == "2"
    assert soak.environment("arena2-trim")["WORKER_MALLOC_TRIM"] == "true"
    assert soak.environment("arena2")["WORKER_MALLOC_TRIM"] == "false"


def test_the_summary_gives_hourly_rss_the_last_hours_slope_and_steady_wake_ups():
    samples = []
    for minute in range(0, 5 * 60, 30):  # 5 hours, a sample every 30 minutes
        hours = minute / 60
        samples.append(
            {
                "t": 1000 + minute * 60,
                "variant": "default",
                "rss": int((100 + 10 * hours) * MIB),
                "container": 120 + 10 * hours,
            }
        )
        samples.append(
            {"t": 1000 + minute * 60, "variant": "trim", "rss": int(100 * MIB), "container": 110}
        )
    samples.append({"t": 1000, "variant": "trim", "rss": None, "container": None})
    steady = "\n".join(
        wake_line(f"2026-12-20T13:{i:02d}:00Z", {"usage": 1.0 + i / 100}) for i in range(20)
    )
    summary = soak.summarise(samples, {"default": steady}, hours=5)
    default, trim = summary["variants"]["default"], summary["variants"]["trim"]
    assert list(summary["variants"]) == ["default", "trim"]
    assert default["rss_mib_by_hour"] == {0: 102.5, 1: 112.5, 2: 122.5, 3: 132.5, 4: 142.5}
    assert default["slope_mib_per_hour_last"] == pytest.approx(10.0, abs=0.01)
    assert default["rss_mib_peak"] == 145.0
    assert default["container_mib_peak"] == 165.0
    assert (default["steady_wake_ups"], default["steady_seconds_median"]) == (20, 1.095)
    assert default["steady_seconds_p95"] == pytest.approx(1.1895, abs=0.001)
    assert trim["slope_mib_per_hour_last"] == 0
    assert (trim["samples"], trim["wake_ups"], trim["steady_seconds_median"]) == (10, 0, None)
    text = soak.markdown("worker-soak-x", summary)
    assert "| 4 | 142.5 | 100.0 |" in text
    assert "| default | 145.0 | 145.0 | 10.0 | 165.0 | 20 | 1.095 |" in text


def test_container_memory_is_matched_by_the_short_id_docker_stats_prints():
    full = {"default": "89aa41afeeac77253509e40440eaf3ca", "trim": "de901d25fd81b8ff13e34c42"}
    stats = "89aa41afeeac\t150.5MiB / 1GiB\nde901d25fd81\t1.25GiB / 1GiB\n"
    assert soak.memory_by_variant(stats, full) == {"default": 150.5, "trim": 1280.0}
    assert soak.memory_by_variant("", full) == {}
