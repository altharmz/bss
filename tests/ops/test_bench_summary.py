"""The summary and statistics of repeated benchmark runs (loadtest/summary.py, #791): the
median with the minimum and maximum, the scaling efficiency, runs keyed by platform and
dataset, and the copies committed under docs/review/data/."""

import gzip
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


def test_the_copied_k6_summary_holds_no_session(tmp_path):
    """k6's summary keeps setup()'s data, the operators' session cookies: not copied."""
    run = write_run(tmp_path, "compose", "1", report(100.0, 25.0, 150.0))
    (run / "k6-summary.json").write_text(
        json.dumps({"metrics": {}, "setup_data": {"sessions": ["bss_session=abc"]}})
    )
    out = tmp_path / "out"
    assert summary.main(["--name", "x", "--out", str(out), str(run)]) == 0
    copied = (out / "runs" / "bench-compose-10k-1" / "steady-1" / "k6-summary.json").read_text()
    assert "bss_session" not in copied
    assert json.loads(copied) == {"metrics": {}}


def test_the_copied_report_has_no_trailing_spaces(tmp_path):
    # `git diff --check` in `make commit` refuses them
    run = write_run(tmp_path, "compose", "steady-1", report(1.0, 1.0, 1.0))
    (run / "report.md").write_text("# steady\n\n30|1.0|SELECT a, \nend")
    out = tmp_path / "out"
    summary.main(["--name", "x", "--out", str(out), str(run)])
    copied = next(out.glob("runs/*/*/report.md")).read_text()
    assert copied == "# steady\n\n30|1.0|SELECT a,\nend\n"


def k6_csv(path, rows, milli=False):
    """k6's CSV output with one http_req_duration and http_req_failed row per request."""
    lines = ["metric_name,timestamp,metric_value,extra_tags"]
    for at, grp, ms, failed in rows:
        stamp = int(at * 1000) if milli else int(at)
        lines.append(f"http_req_duration,{stamp},{ms},grp={grp}")
        lines.append(f"http_req_failed,{stamp},{1 if failed else 0},grp={grp}")
    with gzip.open(path, "wt") as stream:
        stream.write("\n".join(lines) + "\n")


@pytest.mark.parametrize("milli", [False, True])
def test_steady_runs_are_measured_after_the_warm_up(tmp_path, milli):
    """The first 60 s of load (cold start, the sign-ins) are left out of a steady run's
    groups, on either platform's CSV timestamps; the whole run stays in its report."""
    t0 = 1_800_000_000
    rows = [(t0 + 1, "setup", 5.0, False)]  # setup's own requests: never measured
    rows += [(t0 + 2, "auth", 100.0, False)]
    rows += [(t0 + 10 + i * 0.1, "read", 3000.0, True) for i in range(50)]  # the cold start
    rows += [(t0 + 70 + i, "read", 10.0 + i, False) for i in range(100)]
    rows += [(t0 + 70 + i, "write", 50.0, i == 0) for i in range(100)]
    run = write_run(tmp_path, "lab", "1", report(5000.0, 1.0, 100.0, passed=False))
    k6_csv(run / "k6.csv.gz", rows, milli)
    loaded = summary.load_run(run)
    read, write = loaded["groups"]["read"], loaded["groups"]["write"]
    assert loaded["window"] == {
        "warmup_seconds": 60, "seconds": 99, "requests": 200, "failed": 1, "error_rate": 0.005
    }  # fmt: skip
    assert read["count"] == 100  # from t0 + 70 on: none of the cold start
    assert (read["p50"], read["p95"], read["p99"]) == (59.0, 104.0, 108.0)
    assert read["error_rate"] == 0.0 and read["pass"]
    assert write["error_rate"] == 0.01 and not write["pass"]
    assert "auth" not in loaded["groups"]
    assert loaded["pass"] is False  # the write group's 1 % errors
    assert loaded["whole_run"]["pass"] is False


def test_a_steady_run_passes_without_its_sign_ins_in_the_window(tmp_path):
    t0 = 1_800_000_000
    groups = ("read", "list", "write", "ui", "mcp", "usage-post")
    rows = [(t0, "auth", 100.0, False)]
    rows += [(t0 + 1 + i, g, 20.0, False) for i in range(100) for g in groups]
    run = write_run(tmp_path, "compose", "1", report(100.0, 1.0, 100.0))
    k6_csv(run / "k6.csv.gz", rows)
    loaded = summary.load_run(run)
    assert set(loaded["groups"]) == set(groups)
    assert loaded["pass"] is True


PACED = ("read", "list", "write", "ui", "mcp", "usage-post")


def judged(tmp_path, refused_at, scenario="steady", **checks):
    """A run with ten `ui` requests refused `refused_at` seconds into the load, judged as the
    two runners judge it; written down, so the summary can read it back."""
    t0 = 1_800_000_000
    rows = [(t0 - 5, "auth", 100.0, False)]
    rows += [(t0 + i, g, 20.0, False) for i in range(200) for g in PACED]
    rows += [(t0 + refused_at, "ui", 1.0, True) for _ in range(10)]
    doc = report(100.0, 1.0, 100.0) | {"scenario": scenario}
    doc["checks"] = {
        "thresholds (k6 exit 0)": False,
        "every group meets the targets": False,
        "no dropped iterations": True,
        "error_rate": 0.008,
        "reconciles": True,
        **checks,
    }
    run = write_run(tmp_path, "lab", f"{scenario}-{refused_at}-{len(checks)}", doc)
    k6_csv(run / "k6.csv.gz", rows)
    summary.judge(doc, run)
    (run / "report.json").write_text(json.dumps(doc))
    return doc, summary.load_run(run)


def test_refusals_at_the_start_do_not_fail_a_steady_run(tmp_path):
    """#953: the run's own verdict is the summary's, and the start stays visible."""
    doc, loaded = judged(tmp_path, refused_at=1)
    assert doc["pass"] is True and loaded["pass"] is True
    assert doc["whole_run"] == {"pass": False, "error_rate": 0.008}
    assert loaded["whole_run"]["pass"] is False
    assert doc["window"]["failed"] == 0 and set(doc["window"]["groups"]) == set(PACED)
    text = "\n".join(summary.window_markdown(doc))
    assert "The whole run, its start included: FAIL, errors 0.800%." in text


def test_refusals_in_the_window_still_fail_a_steady_run(tmp_path):
    doc, loaded = judged(tmp_path, refused_at=100)
    assert doc["pass"] is False and loaded["pass"] is False
    assert doc["window"]["groups"]["ui"]["pass"] is False


def test_a_steady_run_needs_its_other_checks_too(tmp_path):
    assert judged(tmp_path, 1, reconciles=False)[0]["pass"] is False
    assert judged(tmp_path, 1, **{"feed lag < 5 min": False, "x": True})[0]["pass"] is False


def test_other_scenarios_and_a_run_without_its_csv_keep_the_whole_run_s_verdict(tmp_path):
    doc, _ = judged(tmp_path, refused_at=1, scenario="soak")
    assert doc["pass"] is False and "window" not in doc
    doc = {"scenario": "steady", "checks": {"reconciles": True, "k6 summary collected": False}}
    summary.judge(doc, tmp_path)
    assert doc["pass"] is False and "window" not in doc
    assert summary.window_markdown(doc) == []


def test_a_single_run_says_it_has_no_spread(tmp_path):
    one = write_run(tmp_path, "lab", "1", report(50.0, 40.0, 80.0))
    two = write_run(tmp_path, "lab", "2", report(60.0, 40.0, 80.0))
    single = summary.markdown("x", summary.summarize([summary.load_run(one)]))
    assert summary.SINGLE_RUN in single
    assert "1 run (" in single
    pair = summary.markdown("x", summary.summarize([summary.load_run(d) for d in (one, two)]))
    assert summary.SINGLE_RUN not in pair


def test_efficiency_counts_only_answered_requests(tmp_path):
    """An overloaded api refuses with an instant 503: more requests, no more throughput."""
    small = report(50.0, 100.0, 80.0, scale={"replicas": 1})
    small["groups"] = {"read": {**small["groups"]["read"], "error_rate": 0.5}}
    large = report(50.0, 100.0, 80.0, scale={"replicas": 2})
    large["groups"] = {"read": large["groups"]["read"]}
    runs = [
        summary.load_run(write_run(tmp_path, "lab", str(n), doc))
        for n, doc in ((1, small), (2, large))
    ]
    found = summary.summarize(runs, "replicas")
    assert [s["throughput"]["median"] for s in found["sets"]] == [100.0, 100.0]
    assert [s["answered"]["median"] for s in found["sets"]] == [50.0, 100.0]
    assert found["efficiency"] == {"lab 10k": {"1": 1.0, "2": 1.0}}


def test_a_stress_run_has_a_row_per_load_step(tmp_path):
    group = {"p50": 5.0, "p95": 20.0, "p99": 40.0, "rps": None, "error_rate": 0.0, "pass": True}
    doc = report(50.0, 40.0, 80.0, passed=None)
    doc.update(
        scenario="stress",
        seconds=200,
        steps={
            "1": {"read": {**group, "count": 1000}},
            "5": {
                "read": {**group, "count": 3000, "error_rate": 0.5, "p95": 2000.0, "pass": False},
                "write": {**group, "count": 1000},
            },
        },
    )
    found = summary.summarize([summary.load_run(write_run(tmp_path, "lab", "1", doc))])
    steps = found["sets"][0]["steps"]
    assert steps["1"]["answered"]["median"] == 10.0  # 1,000 requests in a 100 s step
    assert steps["5"]["answered"]["median"] == 25.0
    assert steps["5"]["error_rate"]["median"] == 0.375
    assert steps["5"]["missed"] == ["read"]
    assert "| 5x | 25.00 | 37.500 % | 2000.0 | 40.0 | read |" in summary.markdown("x", found)


def test_a_worker_scaling_run_is_measured_in_accounts(tmp_path):
    runs = []
    for workers, seconds in ((1, 1000.0), (4, 400.0)):
        doc = report(1.0, 1.0, 80.0, scale={"workers": workers, "autoscaler": "held"})
        doc.update(
            scenario="billing-scale",
            groups={},
            throughput=100000 / seconds,
            work={"what": "Daily run", "count": 100000, "seconds": seconds},
        )
        runs.append(summary.load_run(write_run(tmp_path, "lab", str(workers), doc)))
    found = summary.summarize(runs, "workers")
    assert found["efficiency"] == {"lab 10k": {"1": 1.0, "4": 0.625}}
    text = summary.markdown("x", found)
    assert "Daily run: 100000 accounts in 400.0 s, 250.00 accounts/s." in text
    assert "| Group |" not in text
