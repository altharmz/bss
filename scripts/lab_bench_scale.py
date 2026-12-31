"""lab_bench_scale.py: `make lab-bench-scale`, the worker scaling benchmarks as controlled
runs (#862).

    make lab-bench-scale NAME=billing-scale|review-scale DATASET=10k|100k DATE=YYYY-MM-DD
                         [WORKERS="1 2 4 keda"] [DUMP=<dump>] [REVISION=<commit SHA>]

`make lab-experiment NAME=billing-scale|review-scale` (#782, #783) restores a dump per count
and runs on the system clock; this runs the same two measurements under K-17. For each count
of WORKERS (the coordinator and count - 1 billing workers; `keda`, billing-scale only: the
pool left to KEDA, from 0):

1. make lab-bench-prepare (scripts/lab_bench.py) with the worker held at 0: a fresh copy of
   the dataset's template, the start state measured, a run manifest;
2. the node containers on the system under test's cpuset, as make lab-bench-api pins them;
3. the pool at its count, then the worker, and
   - billing-scale: one daily run, timed on the harness's clock. On a dataset billed up to
     the day before DATE that is DATE's own scheduled run, in the worker's first wake-up
     (10k); on one with a gap, which the worker leaves to the operator, the catch-up of the
     first unbilled date, asked for once the first wake-up has ended (100k);
   - review-scale: the worker's first wake-up, DATE's full prepaid review: the seconds of
     its lifecycle and entitlement passes. The workers' clock starts at DATE and runs
     (WORKER_FAKE_CLOCK=running), so the prepaid commands between the two passes stop at
     their 60 s budget, as on the system clock; on a clock that stands still they take over
     an hour at 100k (#824);
4. make reconcile, which must hold against the start state, and the digest of the billed date
   (billing-scale) or of the review (review-scale), which must be the first count's;
5. report.json and report.md beside the run manifest, for make bench-summary BY=workers. A
   `keda` run records `autoscaler: free` instead of a count, so it is summarized apart.

No k6. After the last count make lab-bench-release gives the lab back.
"""

import json
import os
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

import lab
import lab_bench
import lab_bench_api as api
import lab_experiment as ex
import lab_manifests as manifests
import lab_workloads as workloads

NAMES = (ex.SCALE, ex.REVIEW_SCALE)
KEDA = "keda"
DEFAULT_WORKERS = {ex.SCALE: "1 2 4 keda", ex.REVIEW_SCALE: "1 2 4"}
RUNNING_CLOCK = "WORKER_FAKE_CLOCK"
WORKERS_ENV = ("worker", "billing-worker")


def worker_counts(name, text, most):
    """WORKERS=: counts from 1 to `most`, and for billing-scale `keda` (the pool left to
    KEDA), in the order given."""
    parts = (text or DEFAULT_WORKERS[name]).split()
    if KEDA in parts and name != ex.SCALE:
        raise lab.LabError(f"WORKERS={KEDA} is for {ex.SCALE} only")
    numbers = [p for p in parts if p != KEDA]
    counts = ex.scale_counts(" ".join(numbers), most) if numbers else []
    left = iter(counts)
    return [KEDA if p == KEDA else next(left) for p in parts]


def run_to_time(latest, day):
    """The daily run billing-scale times on the business date `day`: (its date, whether the
    worker runs it by itself). With only `day` missing the first wake-up bills it; with an
    older gap (more than the automatic window's two dates) the worker bills nothing and the
    operator catches up the first unbilled date."""
    if latest is None:
        raise lab.LabError("no daily billing run in the dataset")
    first = latest + timedelta(days=1)
    if first == day:
        return first, True
    if first < day - timedelta(days=1):
        return first, False
    raise lab.LabError(
        f"the dataset is billed up to {latest}: on {day} the first wake-up would bill no date"
        " or two; choose the DATE after the latest run, or a later one"
    )


def scale_of(count, rows):
    """A report's `scale`: the count held, or for KEDA the most billing workers the samples
    saw (no `workers`: an efficiency over a count KEDA chose would mix two variables)."""
    seen = [r["pods"].get("billing-worker", 0) for r in rows if "pods" in r]
    if count == KEDA:
        return {"autoscaler": "free", "billing_workers_max": max(seen, default=0)}
    return {"workers": count, "autoscaler": "held"}


def markdown(report):
    work, scale = report["work"], report["scale"]
    workers = scale.get("workers") or f"KEDA, up to {scale['billing_workers_max']} billing workers"
    lines = [
        f"# lab {report['scenario']} ({report['started']})",
        "",
        f"Verdict: **{'PASS' if report['pass'] else 'FAIL'}**. Run manifest {report['manifest']};"
        f" workers: {workers}; the nodes on cpuset {report['sut_cpuset']}; no k6.",
        "",
        f"{work['what']}: {work['count']} accounts in {work['seconds']} s,"
        f" {report['throughput']} accounts/s.",
        "",
        "| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |",
        "|---|---|---|---|---|",
    ]
    rows = dict(report["containers"])
    if report.get("platform_total"):
        rows["(all nodes)"] = report["platform_total"]
    for name, r in rows.items():
        lines.append(
            f"| {name} | {r['cpu_avg']} | {r['cpu_max']} | {r['mem_avg_mb']} | {r['mem_max_mb']} |"
        )
    lines += ["", "```", json.dumps({"checks": report["checks"], "facts": report["facts"]},
                                    indent=1), "```"]  # fmt: skip
    if report["reconcile_failures"]:
        lines += ["", "Reconciliation: " + "; ".join(report["reconcile_failures"])]
    return "\n".join(lines) + "\n"


# --- one count ----------------------------------------------------------------------------


def start_worker(replicas):
    ex.kubectl(
        "-n", ex.NAMESPACE, "scale", "deployment/worker", f"--replicas={replicas}"
    )  # fmt: skip


def set_clock(value):
    """WORKER_FAKE_CLOCK of the workers, or None to remove it (as in git)."""
    setting = f"{RUNNING_CLOCK}={value}" if value else f"{RUNNING_CLOCK}-"
    for deployment in WORKERS_ENV:
        ex.kubectl("-n", ex.NAMESPACE, "set", "env", f"deployment/{deployment}", setting)


def time_billing(run, replicas):
    """One daily run timed; (the window's start and end, the work, the facts, the date)."""
    latest = ex.psql("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'")[0][0]
    day, own = run_to_time(date.fromisoformat(latest) if latest else None, ex.business_today())
    if own:
        watch = ex.RunWatch(day)
        start_worker(replicas)
        run.event(f"the worker started: its first wake-up runs {day} by itself")
    else:
        start_worker(replicas)
        ex.wait_for_worker(
            run, ex.worker_settled, ex.SETTLE_TIMEOUT, "the worker's first wake-up", every=15
        )
        ex.wait_for(ex.review_queue_empty, ex.SETTLE_TIMEOUT, "an empty review queue", every=5)
        run.create_operators(0)
        cookie = run.admin_session()
        watch = ex.RunWatch(day)
        status, _ = ex.catch_up(cookie, day)
        if status != 202:
            raise lab.LabError(f"the catch-up of {day} answered {status}")
        run.event(f"catch-up of {day} requested")
    final = watch.wait(ex.SCALE_RUN_TIMEOUT)
    seconds = round(watch.seconds, 1)
    run.event(f"run of {day} {final['status']} in {seconds} s")
    facts = {
        "run date": str(day),
        "started by": "the schedule" if own else "the operator's catch-up",
        "status": final["status"],
        "attempt": final["attempt"],
        "accounts ok": final["ok"],
        "accounts failed": final["failed"],
        "seconds from the request": round(watch.seconds_from_request, 1),
    }
    work = {"what": "Daily run", "count": final["members"], "seconds": seconds}
    return (watch.started, watch.ended), work, facts, day


def time_review(run, replicas):
    """The first wake-up's full review; as time_billing, with the review's digest."""
    started = time.time()
    start_worker(replicas)
    run.event("the worker started: its first wake-up is the date's full review")
    ex.wait_for_worker(
        run, ex.worker_settled, ex.SETTLE_TIMEOUT, "the worker's first wake-up", every=15
    )
    ended = time.time()
    found = ex.review_result(run, "after-review")
    count = sum(found["accounts"]["lifecycle"].values())
    facts = {
        "business date": found["day"],
        "lifecycle (s)": found["durations"].get("lifecycle"),
        "entitlements (s)": found["durations"].get("entitlements"),
        "whole wake-up (s)": round(sum(found["durations"].values()), 1),
        "durations": found["durations"],
        "accounts (coordinator, pool)": found["accounts"],
        "review digest": found["digest"],
    }
    work = {"what": "Full review (lifecycle and entitlements)", "count": count,
            "seconds": found["review"]}  # fmt: skip
    return (started, ended), work, facts, None


def one_count(name, count, first, docs):
    """One controlled run at `count` workers; its report. `first` is the first count's
    (its reconcile-after.json, its review digest), or None."""
    replicas = manifests.find(docs, "Deployment", "worker")["spec"]["replicas"]
    print(f"lab-bench-scale: {name}, {count} workers: the controlled start state", flush=True)
    lab_bench.cmd_prepare(held=("worker",))
    manifest_dir = Path((lab_bench.saved_state() or {})["manifest"]).parent
    before = json.loads((manifest_dir / "reconcile-start.json").read_text())
    review = name == ex.REVIEW_SCALE
    run = api.BenchRun(name, manifest_dir)
    names = api.node_containers()
    cpus = api.pin_nodes(names, api.SUT_CPUS)
    sampler = api.Sampler(names)
    try:
        run.event(f"node containers on cpuset {api.SUT_CPUS}")
        if review:
            set_clock("running")
        if count != KEDA:
            ex.scale_pool(count - 1)
            run.event(f"{count - 1} billing workers Ready, held")
        else:
            run.event("the pool left to KEDA")
        sampler.start()
        window, work, facts, day = (time_review if review else time_billing)(run, replicas)
        expect = None if review or first is None else first["reconcile"]
        after = ex.reconcile(run, "after", day, expect)
    finally:
        sampler.stop.set()
        run.clean_up()
        if review:
            set_clock(None)
        api.unpin_nodes(cpus)
        ex.release_pool(1)
    criteria = ex.reconcile_criteria(before, after, expect is not None)
    digest = criteria.pop("digest equals the uninterrupted run's", True)
    if review and first is not None:
        digest = all(
            facts["review digest"].get(part) == first["digest"].get(part)
            for part in ex.REVIEW_OUTCOME
        )
    failures = [k for k, v in criteria.items() if v is not True]
    rows = api.window(sampler.rows, *window)
    checks = {
        "completed": review or (facts["status"] == "completed" and facts["accounts failed"] == 0),
        "reconciles": not failures,
        "digest equals the first count's": digest is True,
    }
    report = {
        "scenario": name,
        "manifest": manifest_dir.name,
        "started": ex.iso(window[0]),
        "ended": ex.iso(window[1]),
        "seconds": round(window[1] - window[0]),
        "sut_cpuset": api.SUT_CPUS,
        "work": work,
        "throughput": round(work["count"] / work["seconds"], 2) if work["seconds"] else None,
        "groups": {},
        "containers": api.component_stats(rows),
        "platform_total": api.series_stats([r["nodes"] for r in rows]),
        "scale": scale_of(count, rows),
        "facts": facts,
        "checks": checks,
        "reconcile_failures": failures,
        "error_rate": None,
        "events": run.events,
        "pass": all(checks.values()),
    }
    (run.dir / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in sampler.rows))
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str) + "\n")
    (run.dir / "report.md").write_text(markdown(report))
    leaked = ex.leaked(run.dir, run.secrets)
    if leaked:
        raise lab.LabError(f"a secret was in {leaked}; those files were deleted")
    print(markdown(report))
    print(f"lab-bench-scale: report {run.dir / 'report.md'}", flush=True)
    return report, {
        "reconcile": run.dir / "reconcile-after.json",
        "digest": facts.get("review digest"),
    }


def cmd_bench_scale(name):
    if name not in NAMES:
        raise lab.LabError(f"NAME= one of {', '.join(NAMES)}")
    for key in ("DATASET", "DATE"):
        if not (os.environ.get(key) or "").strip():
            raise lab.LabError("DATASET= and DATE= are required: each count is a controlled run")
    workloads.require_cluster()
    docs = workloads.rendered({})
    counts = worker_counts(
        name, os.environ.get("WORKERS"), manifests.pool_max_replicas(docs) + 1
    )  # fmt: skip
    first, worst = None, 0
    try:
        for count in counts:
            try:
                report, found = one_count(name, count, first, docs)
            except (lab.LabError, subprocess.CalledProcessError) as error:
                # the next count starts from a fresh copy anyway
                print(f"lab-bench-scale: {count} workers: error: {error}", flush=True)
                worst = 1
                continue
            first = first or found
            worst = max(worst, 0 if report["pass"] else 1)
    finally:
        lab_bench.cmd_release()
    return worst
