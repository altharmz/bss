"""The summary and statistics of repeated benchmark runs (loadtest/summary.py, #791): the
median with the minimum and maximum, the scaling efficiency, runs keyed by platform and
dataset, and the copies committed under docs/review/data/."""

import json

import pytest

from loadtest import summary


def test_spread_is_median_min_max_of_measured_values():
    assert summary.spread([30.0, 10.0, 20.0]) == {
        "median": 20.0,
        "min": 10.0,
        "max": 30.0,
        "runs": 3,
    }
    # an even count: the mean of the middle two
    assert summary.spread([4, 1, 3, 2])["median"] == 2.5
    # a value not measured in a run is left out, not counted as zero
    assert summary.spread([5.0, None, 7.0]) == {"median": 6.0, "min": 5.0, "max": 7.0, "runs": 2}
    assert summary.spread([None, None]) is None
    assert summary.spread([]) is None


def test_efficiency_is_throughput_over_n_times_the_single():
    assert summary.efficiency({1: 100.0, 2: 180.0, 4: 300.0}) == {1: 1.0, 2: 0.9, 4: 0.75}
    # a base above one: per unit of the base
    assert summary.efficiency({2: 200.0, 4: 360.0}) == {2: 1.0, 4: 0.9}
    assert summary.efficiency({}) == {}
    with pytest.raises(ValueError, match="no throughput"):
        summary.efficiency({1: 0.0, 2: 10.0})


def manifest(platform, dataset="10k"):
    return {
        "schema": 1,
        "platform": platform,
        "revision": "a" * 40,
        "dataset": {"name": dataset},
        "business_date": {"date": "2026-12-22"},
        "start": {"sha256": "daaca850" + "0" * 56},
    }


def report(p95, rps, cpu, passed=True, scale=None, others=None):
    doc = {
        "scenario": "steady",
        "seconds": 1800,
        "pass": passed,
        "groups": {
            "read": {"p50": p95 / 4, "p95": p95, "p99": p95 * 2, "rps": rps, "error_rate": 0.0},
            "write": {"p50": 40.0, "p95": 90.0, "p99": 150.0, "rps": 5.0, "error_rate": 0.001},
        },
        "containers": {
            "app": {"cpu_avg": cpu, "cpu_max": cpu * 2, "mem_avg_mb": 500.0, "mem_max_mb": 600.0}
        },
        "checks": {"reconciles": True, "error_rate": 0.0002},
    }
    if scale is not None:
        doc["scale"] = scale
    if others is not None:
        doc["context"] = {"other_containers": others}
    return doc


def write_run(root, platform, name, doc, dataset="10k"):
    parent = root / f"bench-{platform}-{dataset}-{name}"
    run = parent / f"steady-{name}"
    run.mkdir(parents=True)
    (parent / "manifest.json").write_text(json.dumps(manifest(platform, dataset)))
    (parent / "reconcile-start.json").write_text("{}")
    (run / "report.json").write_text(json.dumps(doc))
    (run / "report.md").write_text("# steady")
    return run


def test_runs_are_summarized_per_platform_and_dataset(tmp_path):
    runs = [
        write_run(tmp_path, "compose", "1", report(100.0, 25.0, 150.0)),
        write_run(tmp_path, "compose", "2", report(300.0, 24.0, 170.0)),
        write_run(tmp_path, "compose", "3", report(200.0, 26.0, 160.0, passed=False)),
        write_run(tmp_path, "lab", "1", report(400.0, 23.0, 250.0)),
    ]
    result = summary.summarize([summary.load_run(r) for r in runs])
    compose, lab = result["sets"]
    assert (compose["platform"], compose["dataset"], lab["platform"]) == ("compose", "10k", "lab")
    assert compose["passed"] == 2 and compose["reconciled"] == 3
    assert compose["groups"]["read"]["p95"] == {
        "median": 200.0,
        "min": 100.0,
        "max": 300.0,
        "runs": 3,
    }
    assert compose["groups"]["read"]["p50"]["median"] == 50.0
    # throughput: every group's requests a second together
    assert compose["throughput"] == {"median": 30.0, "min": 29.0, "max": 31.0, "runs": 3}
    assert compose["components"]["app"]["cpu_avg"]["median"] == 160.0
    assert lab["groups"]["read"]["p95"]["runs"] == 1
    text = summary.markdown("api-steady-10k", {"benchmark": "x", **result})
    assert "| read | 50.0 (25.0-75.0) | 200.0 (100.0-300.0) |" in text
    assert "## lab, 10k" in text


def test_efficiency_from_the_scaled_runs(tmp_path):
    runs = [
        write_run(tmp_path, "lab", "1", report(100.0, 95.0, 100.0, scale={"replicas": 1})),
        write_run(tmp_path, "lab", "2", report(100.0, 175.0, 100.0, scale={"replicas": 2})),
    ]
    result = summary.summarize([summary.load_run(r) for r in runs], by="replicas")
    # throughput 100 and 180 (the write group's 5 requests/s added)
    assert result["efficiency"] == {"lab 10k": {"1": 1.0, "2": 0.9}}
    with pytest.raises(ValueError, match="records no workers"):
        summary.summarize([summary.load_run(r) for r in runs], by="workers")


def test_a_run_without_a_manifest_is_refused(tmp_path):
    run = tmp_path / "steady-x"
    run.mkdir()
    (run / "report.json").write_text(json.dumps(report(1.0, 1.0, 1.0)))
    with pytest.raises(ValueError, match="no run manifest"):
        summary.load_run(run)
    assert summary.main(["--name", "x", "--out", str(tmp_path / "out"), str(run)]) == 2


def test_the_copies_hold_no_names_of_the_hosts_other_containers(tmp_path):
    others = [{"name": "someones-private-app", "cpu": "1.5%"}, {"name": "db", "cpu": "0.5%"}]
    run = write_run(tmp_path, "compose", "1", report(100.0, 25.0, 150.0, others=others))
    out = tmp_path / "data" / "api-steady-10k"
    assert summary.main(["--name", "api-steady-10k", "--out", str(out), str(run)]) == 0
    copied = out / "runs" / "bench-compose-10k-1" / "steady-1"
    text = (copied / "report.json").read_text()
    assert "someones-private-app" not in text
    assert json.loads(text)["context"]["other_containers"] == {"count": 2, "cpu_percent": 2.0}
    assert (copied.parent / "manifest.json").is_file()
    assert (copied.parent / "reconcile-start.json").is_file()
    assert json.loads((out / "summary.json").read_text())["benchmark"] == "api-steady-10k"
    assert (out / "summary.md").read_text().startswith("# api-steady-10k")
