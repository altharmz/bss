"""lab_worker_memory.py: `make lab-experiment NAME=worker-memory` (#683, K-15).

The worker's and the billing-worker pool's memory per pod, one allocator variant after
the other (VARIANTS, default `default,trim`), on the same restored dataset (DUMP, default
the settled seed100k dump) with no k6 load. Per variant:

1. the variant's environment is set on the worker and billing-worker Deployments
   (`kubectl set env`; the variants of loadtest/worker_soak.py), and the dump is restored
   (make lab-restore: every pod starts again, so memory starts from zero);
2. the pool is held at POOL billing workers (KEDA paused there, #784);
3. the worker's first wake-up: the full prepaid review of the date, drained by the
   coordinator and the pool (#783);
4. the operator's catch-up of the first unbilled date: the daily run of every account,
   drained by the coordinator and the pool (#782);
5. STEADY_SECONDS of the worker's ordinary wake-ups (no feed on the lab).

Every SAMPLE_SECONDS the harness reads each worker process's own report (worker_memory,
#683: role, pod, resident set, limit), which is what the api's /metrics exports and the
lab's memory dashboard draws per pod. Afterwards the Deployments get their environment back
from git (`kubectl apply` of the rendered manifests is make lab-apply's; here the variables
are removed again) and the pool goes back to KEDA.

The report (loadtest/out/lab-worker-memory-<time>/) gives, per variant and pod: the peak
RSS in each phase, the RSS at the end of each phase and the limit; per variant the review's
and the run's duration; and a Grafana link to the memory dashboard for each variant's
window.

Guide: docs/lab.md; results: docs/lab-experiments.md and docs/loadtest-results.md.
"""

# The SQL takes only constants of this file and run dates, never input.
# ruff: noqa: S608

import json
import os
import threading
import time
import urllib.parse
from datetime import date, datetime
from zoneinfo import ZoneInfo

import lab
import lab_experiment as ex
import lab_monitoring as monitoring
import lab_workloads as workloads

NAME = "worker-memory"
NAMESPACE = workloads.NAMESPACE
DEPLOYMENTS = ("worker", "billing-worker")
CONTAINERS = {"worker": "worker", "billing-worker": "billing-worker"}
# the variants of loadtest/worker_soak.py, written out in full so that each one also
# undoes the others' settings
VARIANTS = {
    "default": {"MALLOC_ARENA_MAX": None, "WORKER_MALLOC_TRIM": "false"},
    "arena2": {"MALLOC_ARENA_MAX": "2", "WORKER_MALLOC_TRIM": "false"},
    "trim": {"MALLOC_ARENA_MAX": None, "WORKER_MALLOC_TRIM": "true"},
    "arena2-trim": {"MALLOC_ARENA_MAX": "2", "WORKER_MALLOC_TRIM": "true"},
}
DEFAULT_VARIANTS = "default,trim"
POOL = 3
SAMPLE_SECONDS = 15
STEADY_SECONDS = 1800
RUN_TIMEOUT = 3 * 3600
PHASES = ("review", "run", "steady")
MIB = 1 << 20
MEMORY_SQL = """
SELECT m.role, m.host, m.rss_bytes, coalesce(m.limit_bytes, 0)
  FROM worker_memory m
  JOIN pg_stat_activity a ON a.pid = m.backend_pid AND a.datname = current_database()
 WHERE m.reported_at > now() - interval '5 minutes'
"""


# --- pure helpers (scripts/test_lab_worker_memory.py) ---------------------------------------


def variant_names(text):
    """The VARIANTS= list, each known, in order, without repeats."""
    names = []
    for name in (part.strip() for part in text.split(",")):
        if not name:
            continue
        if name not in VARIANTS:
            raise lab.LabError(f"unknown variant {name}: one of {', '.join(VARIANTS)}")
        if name not in names:
            names.append(name)
    if not names:
        raise lab.LabError("VARIANTS= names no variant")
    return names


def set_env_args(variant):
    """`kubectl set env` arguments for the variant: KEY=value, or KEY- to remove it."""
    return [
        f"{key}={value}" if value is not None else f"{key}-"
        for key, value in sorted(VARIANTS[variant].items())
    ]


def reset_env_args():
    """Every variable a variant may set, removed: the Deployments as in git."""
    return [f"{key}-" for key in sorted({k for v in VARIANTS.values() for k in v})]


def phase_of(t, marks):
    """The phase a sample at `t` belongs to, from the phases' start times, or None before
    the first."""
    current = None
    for name in PHASES:
        start = marks.get(name)
        if start is not None and t >= start:
            current = name
    return current


def pod_summary(samples, marks):
    """Per (role, pod): the limit, and per phase the peak and the last RSS in MiB."""
    pods = {}
    for sample in samples:
        phase = phase_of(sample["t"], marks)
        if phase is None:
            continue
        key = f"{sample['role']} {sample['pod']}"
        pod = pods.setdefault(
            key, {"role": sample["role"], "pod": sample["pod"], "limit_mib": None}
        )
        if sample["limit"]:
            pod["limit_mib"] = round(sample["limit"] / MIB, 1)
        rss = round(sample["rss"] / MIB, 1)
        entry = pod.setdefault(phase, {"peak_mib": rss, "last_mib": rss})
        entry["peak_mib"] = max(entry["peak_mib"], rss)
        entry["last_mib"] = rss
    return dict(sorted(pods.items()))


def grafana_link(start, end):
    return f"{monitoring.GRAFANA_URL}/d/bss-lab-memory?" + urllib.parse.urlencode(
        {"from": int(start * 1000), "to": int(end * 1000)}
    )


def markdown(report):
    lines = [
        f"# lab worker-memory ({report['started']})",
        "",
        f"Dump `{report['dump']}`, {report['pool']} billing workers held, steady phase"
        f" {report['steady_seconds']} s, revision {report['environment'].get('revision')}.",
        "",
    ]
    for result in report["variants"]:
        lines += [
            f"## {result['variant']}",
            "",
            f"Environment {result['environment']}; the review {result['review_seconds']} s,"
            f" the run of {result['day']} {result['run_seconds']} s ({result['run_status']});"
            f" [Grafana]({result['grafana']}).",
            "",
            "| Role | Pod | Limit MiB | Review peak | Review end | Run peak | Run end"
            " | Steady peak | Steady end |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for pod in result["pods"].values():
            cells = []
            for phase in PHASES:
                entry = pod.get(phase) or {}
                cells += [str(entry.get("peak_mib", "")), str(entry.get("last_mib", ""))]
            lines.append(
                f"| {pod['role']} | {pod['pod']} | {pod['limit_mib']} | " + " | ".join(cells) + " |"
            )
        lines.append("")
    return "\n".join(lines)


# --- the cluster ------------------------------------------------------------------------------


def set_env(args):
    for deployment in DEPLOYMENTS:
        ex.kubectl(
            "-n", NAMESPACE, "set", "env", f"deployment/{deployment}",
            f"--containers={CONTAINERS[deployment]}", *args,
        )  # fmt: skip


def memory_rows():
    return [
        {"role": role, "pod": pod, "rss": int(rss), "limit": int(limit)}
        for role, pod, rss, limit in ex.psql(MEMORY_SQL)
    ]


class Sampler:
    """Reads every worker's report every SAMPLE_SECONDS on its own thread."""

    def __init__(self):
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self.stop.is_set():
            now = time.time()
            try:
                for row in memory_rows():
                    self.samples.append({"t": now, **row})
            except Exception as error:  # noqa: BLE001 - a restart in progress: try again
                print(f"lab-experiment: memory sample failed: {error}", flush=True)
            self.stop.wait(SAMPLE_SECONDS)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def measure(run, variant, dump, pool, steady):
    run.event(f"{variant}: environment {VARIANTS[variant]}; restoring {dump}")
    set_env(set_env_args(variant))
    workloads.cmd_restore(dump)
    ex.scale_pool(pool)
    marks = {}
    with Sampler() as sampler:
        start = marks["review"] = run.event(f"{variant}: {pool} billing workers Ready")
        ex.wait_for(ex.worker_settled, ex.SETTLE_TIMEOUT, "the worker's first wake-up", every=5)
        review_end = marks["run"] = time.time()
        latest = ex.psql("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'")[0][0]
        today = datetime.now(ZoneInfo(ex.TZ)).date()
        day = ex.run_date_to_bill(date.fromisoformat(latest) if latest else None, today)
        run.users, run.token_ids = [], []
        run.create_operators(0)
        status, _ = ex.catch_up(run.admin_session(), day)
        if status != 202:
            raise lab.LabError(f"the catch-up of {day} answered {status}")
        run.event(f"{variant}: catch-up of {day} requested")
        final = ex.wait_for(
            lambda: (st := ex.billing_run(day)) and st["status"] != "running" and st,
            RUN_TIMEOUT, f"the run of {day} to end", every=5,
        )  # fmt: skip
        seconds, _, _, _ = ex.run_times(day)
        marks["steady"] = run.event(f"{variant}: run of {day} {final['status']} in {seconds:.0f} s")
        run.clean_up()
        time.sleep(steady)
        end = run.event(f"{variant}: steady phase over")
    return {
        "variant": variant,
        "environment": {k: v for k, v in VARIANTS[variant].items() if v is not None},
        "day": str(day),
        "review_seconds": round(review_end - start, 1),
        "run_seconds": round(seconds, 1),
        "run_status": final["status"],
        "marks": {k: ex.iso(v) for k, v in marks.items()},
        "pods": pod_summary(sampler.samples, marks),
        "grafana": grafana_link(start, end),
        "samples": sampler.samples,
    }


def cmd_worker_memory():
    workloads.require_cluster()
    variants = variant_names(os.environ.get("VARIANTS") or DEFAULT_VARIANTS)
    dump = os.environ.get("DUMP") or ex.SCALE_DUMP
    workloads.dump_path(dump)  # refused before anything changes when it is not there
    pool = int(os.environ.get("POOL") or POOL)
    steady = int(os.environ.get("STEADY_SECONDS") or STEADY_SECONDS)
    docs = workloads.rendered({})
    run = ex.Run(NAME)
    report = {
        "experiment": NAME,
        "started": ex.iso(time.time()),
        "dump": dump,
        "pool": pool,
        "steady_seconds": steady,
        "environment": ex.environment(run, docs),
        "variants": [],
    }
    try:
        for variant in variants:
            report["variants"].append(measure(run, variant, dump, pool, steady))
    finally:
        run.clean_up()
        set_env(reset_env_args())
        ex.release_pool(1)
    report["ended"] = ex.iso(time.time())
    report["events"] = run.events
    samples = {r["variant"]: r.pop("samples") for r in report["variants"]}
    (run.dir / "samples.json").write_text(json.dumps(samples))
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(markdown(report))
    secrets_found = ex.leaked(run.dir, run.secrets)
    if secrets_found:
        raise lab.LabError(f"a secret was in {secrets_found}; those files were deleted")
    print(markdown(report))
    print(f"lab-experiment: report {run.dir / 'report.md'}")
    return 0 if all(r["run_status"] == "completed" for r in report["variants"]) else 1
