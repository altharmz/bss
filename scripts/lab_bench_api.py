"""lab_bench_api.py: `make lab-bench-api`, the API benchmark on the lab (#791).

    make lab-bench-api SCENARIO=steady|stress|smoke DATASET=10k|100k DATE=YYYY-MM-DD
                       [RUNS=3] [REVISION=<commit SHA>] [DURATION=30m] [STEP=10m]
                       [REPLICAS=N|hpa]

The lab's side of the Compose against Kubernetes comparison; `make loadtest-bench-api`
(loadtest/run.py) is the load-test stack's. RUNS controlled runs (K-17), each:

1. make lab-bench-prepare (scripts/lab_bench.py): Argo CD pinned to REVISION and paused,
   the database copied from the dataset's frozen template, the start state measured, the
   workers on the business date, a run manifest in loadtest/out/bench-lab-*/;
2. the lab's node containers pinned to the system under test's cpuset, SUT_CPUS (default
   4-7, the load-test stack's LOADTEST_SUT_CPUS): both platforms get the same four CPUs,
   and k6 keeps its own (8-9, K-16). The node containers' own cpusets are put back at the
   end;
3. the wait for the first wake-up's review and an idle billing pool (as the 1x
   experiments, #790), then the api held at its autoscaler's maximum (the 1x peak's size),
   at REPLICAS=N pods (the horizontal scaling benchmark, #826: the autoscaler's minimum and
   maximum both N), or with REPLICAS=hpa left to its autoscaler; then IDLE_SECONDS of
   samples with no load: the platform's idle cost;
4. k6's scenario through the ingress (lab_experiment.py's k6: one client address,
   throwaway operators and MCP tokens), with `kubectl top pods` per component and `docker
   stats` of the node containers every SAMPLE_SECONDS;
5. make reconcile, which must hold against the start state (every check that passed
   passes, a known finding does not grow);
6. the containers that restarted during the load (pods in every namespace, and the node
   containers), so that an overload that ends in restarts shows without Prometheus (#899);
7. report.json and report.md beside the run manifest, in loadtest/run.py's format (the
   groups from k6's summary: p50, p95, p99, requests a second, errors; the CPU and memory
   per component) plus the platform's total and idle cost, for loadtest/summary.py; its
   `scale` records the api's pods (`replicas`, or `autoscaler: free` with REPLICAS=hpa),
   so make bench-summary BY=replicas gives the scaling efficiency.

With the traces profile on (make lab-traces-on SAMPLE=, #938) the run is traced: its `scale`
records the share as `sample` (0 when off) for make bench-summary BY=sample, and `traces` how
the time of the traced requests divides into waiting for a connection, SQL and the rest, per
load step in a stress run.

After the last run make lab-bench-release gives the lab back to the revision Argo CD
followed (automated sync and self-heal on). The usage feed stays off, as in
make loadtest-bench-api: the API is measured alone; the feed has its own benchmark (#789).
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import lab
import lab_bench
import lab_experiment as ex
import lab_logs
import lab_traces

sys.path.insert(0, str(lab.ROOT))
from loadtest import run as compose_run  # noqa: E402 - the repository root on the path first
from loadtest import summary as summary_of_runs  # noqa: E402

SCENARIOS = ("smoke", "steady", "stress")
SUT_CPUS = os.environ.get("LAB_SUT_CPUS", "4-7")
NODE_PREFIX = "k3d-bss-lab-"
REGISTRY = "k3d-bss-lab-registry"  # not a node: it serves images, idle during a run
IDLE_SECONDS = 120
SAMPLE_SECONDS = 15
END_GRACE = 600  # seconds k6 may run past its scenario's length
SCENARIO_SECONDS = {"smoke": 120, "steady": 30 * 60, "stress": 42 * 60}
STRESS_STEPS = ("1", "2", "3", "5")  # main.js's STEPS; each after a 30 s ramp
RAMP, STEP_MARGIN = 30, 45  # seconds; the margin keeps a step's figures clear of its edges
# bss pods by the start of their name; everything else is the platform, per namespace
COMPONENTS = ("billing-worker", "api", "worker", "web", "mcp", "bss-db")


# --- the samples ------------------------------------------------------------------------


def component_of(namespace, pod):
    """The component a pod's resources count towards."""
    if namespace == "bss":
        for name in COMPONENTS:
            if pod.startswith(f"{name}-"):
                return "db" if name == "bss-db" else name
        return "bss (other)"
    if namespace == "kube-system" and (pod.startswith("traefik-") or pod.startswith("svclb-")):
        return "ingress"
    return f"platform: {namespace}"


def cpu_percent(text):
    """kubectl top's CPU (`250m`, `2`) in % of one CPU, as docker stats counts it."""
    if text.endswith("m"):
        return float(text[:-1]) / 10
    if text.endswith("n"):
        return float(text[:-1]) / 1e7
    return float(text) * 100


def memory_mb(text):
    """kubectl top's memory (`120Mi`, `1Gi`, `900Ki`) in MiB."""
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024, "Ti": 1024 * 1024}
    for unit, factor in units.items():
        if text.endswith(unit):
            return float(text[: -len(unit)]) * factor
    return float(text) / 2**20


def top_components(text):
    """`kubectl top pods -A --no-headers` summed per component: {component: (cpu, mem)}."""
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        namespace, pod, cpu, mem = parts[:4]
        name = component_of(namespace, pod)
        old = found.get(name, (0.0, 0.0))
        found[name] = (old[0] + cpu_percent(cpu), old[1] + memory_mb(mem))
    return {k: {"cpu": round(c, 1), "mem_mb": round(m, 1)} for k, (c, m) in found.items()}


def pod_counts(text):
    """`kubectl top pods -A --no-headers`: the number of pods per component."""
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            name = component_of(parts[0], parts[1])
            found[name] = found.get(name, 0) + 1
    return found


def node_containers():
    names = lab.run(
        ["docker", "ps", "--format", "{{.Names}}", "--filter", f"name={NODE_PREFIX}"], capture=True
    ).stdout.split()
    return sorted(n for n in names if n.startswith(NODE_PREFIX) and n != REGISTRY)


def node_totals(names):
    """docker stats of the node containers, summed: CPU % (100 = one CPU) and MiB."""
    out = lab.run(
        ["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}\t{{.MemUsage}}", *names],
        capture=True,
    ).stdout
    cpu = mem = 0.0
    for line in out.splitlines():
        percent, usage = line.split("\t")
        cpu += float(percent.rstrip("%"))
        mem += compose_run.parse_mem(usage)
    return {"cpu": round(cpu, 1), "mem_mb": round(mem, 1)}


class Sampler(threading.Thread):
    """Every SAMPLE_SECONDS: the components (kubectl top) and the node containers."""

    def __init__(self, names):
        super().__init__(daemon=True)
        self.names, self.rows, self.stop = names, [], threading.Event()

    def run(self):
        while not self.stop.is_set():
            started = time.monotonic()
            row = {"t": time.time()}
            try:
                top = ex.kubectl("top", "pods", "-A", "--no-headers", check=False)
                row["components"] = top_components(top.stdout)
                row["pods"] = pod_counts(top.stdout)
                row["nodes"] = node_totals(self.names)
            except (subprocess.CalledProcessError, ValueError) as error:
                row["error"] = str(error)[:200]
            self.rows.append(row)
            self.stop.wait(max(0.0, SAMPLE_SECONDS - (time.monotonic() - started)))


def window(rows, start, end):
    return [r for r in rows if start <= r["t"] <= end and "error" not in r]


def series_stats(samples):
    """loadtest/run.py's container_stats of one series of {cpu, mem_mb}."""
    if not samples:
        return None
    cpu = [s["cpu"] for s in samples]
    mem = [s["mem_mb"] for s in samples]
    n = max(1, len(mem) // 10)
    first, last = sum(mem[:n]) / n, sum(mem[-n:]) / n
    return {
        "cpu_avg": round(sum(cpu) / len(cpu), 1),
        "cpu_max": round(max(cpu), 1),
        "mem_avg_mb": round(sum(mem) / len(mem), 1),
        "mem_max_mb": round(max(mem), 1),
        "mem_growth": round((last - first) / first, 3) if first else None,
    }


def component_stats(rows):
    names = sorted({c for r in rows for c in r.get("components", {})})
    out = {}
    for name in names:
        stats = series_stats([r["components"][name] for r in rows if name in r["components"]])
        if stats:
            out[name] = stats
    return out


# --- the restarts -------------------------------------------------------------------------


def container_restarts(listed):
    """`kubectl get pods -A -o json`: {(namespace, pod, uid, container): (restart count, how
    the last one ended)}."""
    found = {}
    for item in listed["items"]:
        meta = item["metadata"]
        for status in item.get("status", {}).get("containerStatuses") or []:
            ended = (status.get("lastState") or {}).get("terminated") or {}
            key = (meta["namespace"], meta["name"], meta["uid"], status["name"])
            found[key] = (status.get("restartCount", 0), ended)
    return found


def restarts_between(before, after):
    """The containers that restarted between two container_restarts, a pod created meanwhile
    counted from 0, with the last restart's reason, exit code and time."""
    rows = []
    for key, (count, ended) in sorted(after.items()):
        more = count - before.get(key, (0, None))[0]
        if more > 0:
            namespace, pod, _, container = key
            rows.append(
                {
                    "namespace": namespace,
                    "pod": pod,
                    "container": container,
                    "restarts": more,
                    "reason": ended.get("reason"),
                    "exit_code": ended.get("exitCode"),
                    "last_ended": ended.get("finishedAt"),
                }
            )
    return rows


def nodes_restarted(before, after):
    """The node containers (their start times before and after) that started again."""
    return sorted(name for name, at in after.items() if before.get(name, at) != at)


def restart_state(names):
    """The restart counts of every pod and the start times of the node containers. The API
    server may still be recovering from the load: a few tries."""
    for left in (4, 3, 2, 1, 0):
        try:
            pods = json.loads(ex.kubectl("get", "pods", "-A", "-o", "json").stdout)
            break
        except (subprocess.CalledProcessError, ValueError):
            if not left:
                raise
            time.sleep(15)
    nodes = {
        name: lab.run(
            ["docker", "inspect", "-f", "{{.State.StartedAt}}", name], capture=True
        ).stdout.strip()
        for name in names
    }
    return container_restarts(pods), nodes


def restarts_markdown(restarts):
    """The report's lines on the restarts; none for a report from before #899."""
    if restarts is None:
        return []
    if restarts.get("error"):
        return ["", f"Container restarts during the load: unknown ({restarts['error']})."]
    pods, nodes = restarts["containers"], restarts["nodes"]
    if not pods and not nodes:
        return ["", "Container restarts during the load: none."]
    lines = ["", "**Container restarts during the load:**", ""]
    for r in pods:
        lines.append(
            f"- {r['namespace']}/{r['pod']} ({r['container']}): {r['restarts']}, the last"
            f" {r['reason'] or 'for an unknown reason'} (exit code {r['exit_code']})"
            f" at {r['last_ended']}"
        )
    return lines + [f"- the node container {name}" for name in nodes]


# --- the node cpusets ---------------------------------------------------------------------


def cpusets(names):
    found = {}
    for name in names:
        out = lab.run(
            ["docker", "inspect", "-f", "{{.HostConfig.CpusetCpus}}", name], capture=True
        ).stdout
        found[name] = out.strip()
    return found


def pin_nodes(names, cpus):
    """Every node container on `cpus`; their cpusets before (empty: every CPU)."""
    before = cpusets(names)
    for name in names:
        lab.run(["docker", "update", "--cpuset-cpus", cpus, name], capture=True)
    return before


def unpin_nodes(before):
    """The node containers' cpusets back; an empty one (every CPU) as the whole range."""
    every = f"0-{(os.cpu_count() or 1) - 1}"
    for name, cpus in before.items():
        lab.run(
            ["docker", "update", "--cpuset-cpus", cpus or every, name], capture=True, check=False
        )


# --- the api's pods ----------------------------------------------------------------------


def replicas_setting(text):
    """REPLICAS=: None (the autoscaler's maximum), a pod count N >= 1, or "hpa" (the
    autoscaler left free between its own minimum and maximum)."""
    text = (text or "").strip().lower()
    if not text:
        return None
    if text == "hpa":
        return "hpa"
    if text.isdigit() and int(text) >= 1:
        return int(text)
    raise lab.LabError(f"REPLICAS= a pod count of 1 or more, or hpa (not {text!r})")


def hpa_hold(spec, replicas):
    """The merge patch of the api's autoscaler for a run: None (REPLICAS=hpa: untouched),
    its minimum at its maximum, or both at N (N may be above the maximum)."""
    if replicas == "hpa":
        return None
    if replicas is None:
        return {"spec": {"minReplicas": spec["maxReplicas"]}}
    return {"spec": {"minReplicas": replicas, "maxReplicas": replicas}}


def scale_of(spec, replicas, rows):
    """A report's `scale`: the api's pods as held, or the autoscaler's range and the pods it
    ran (from the samples' pod counts) with REPLICAS=hpa. A sample without any pod is a
    `kubectl top` that an overloaded node did not answer, not an api at 0 pods."""
    seen = [r["pods"].get("api", 0) for r in rows if r.get("pods")]
    pods = {"api_pods_min": min(seen), "api_pods_max": max(seen)} if seen else {}
    if replicas == "hpa":
        return {"autoscaler": "free", "min": spec["minReplicas"], "max": spec["maxReplicas"],
                **pods}  # fmt: skip
    held = spec["maxReplicas"] if replicas is None else replicas
    return {"replicas": held, "autoscaler": "held", **pods}


def api_held(run, replicas):
    """The api's autoscaler set for the run and every pod Ready; returns its spec before, to
    put back with api_release."""
    spec = ex.kube_json("get", "hpa", "api")["spec"]
    patch = hpa_hold(spec, replicas)
    if patch is None:
        run.event(
            f"api left to its autoscaler ({spec['minReplicas']} to {spec['maxReplicas']} pods)"
        )
        return spec
    ex.kubectl("-n", ex.NAMESPACE, "patch", "hpa", "api", "--type=merge", "-p", json.dumps(patch))
    count = patch["spec"]["minReplicas"]

    def settled():
        status = ex.kube_json("get", "deployment", "api").get("status", {})
        return status.get("replicas") == count and status.get("readyReplicas") == count

    ex.wait_for(settled, 600, f"the api at {count} Ready pods", every=5)
    if replicas is None:
        run.event(f"api held at its autoscaler's maximum, {count} pods (the 1x peak's size)")
    else:
        run.event(f"api held at {count} pods (autoscaler minimum and maximum {count})")
    return spec


def api_release(run, spec):
    """The api's autoscaler back at its minimum and maximum before the run."""
    patch = {"spec": {"minReplicas": spec["minReplicas"], "maxReplicas": spec["maxReplicas"]}}
    ex.kubectl("-n", ex.NAMESPACE, "patch", "hpa", "api", "--type=merge", "-p", json.dumps(patch))
    run.event(f"the api's autoscaler back at {spec['minReplicas']} to {spec['maxReplicas']} pods")


# --- one run ------------------------------------------------------------------------------


class BenchRun(ex.Run):
    """lab_experiment's Run with its directory beside the run manifest."""

    def __init__(self, scenario, manifest_dir):
        super().__init__("bench")
        self.dir.rmdir()  # lab_experiment's own directory, still empty
        self.label = f"{manifest_dir.name}/{scenario}-{self.stamp}"
        self.dir = ex.OUT / self.label
        self.dir.mkdir(parents=True)
        self.mult = 1


def checks_of(summary, groups, failures):
    reqs = compose_run.metric(summary, "http_reqs") or {}
    failed = compose_run.metric(summary, "http_req_failed") or {}
    dropped = (compose_run.metric(summary, "dropped_iterations") or {}).get("count", 0)
    return {
        "k6 summary collected": bool(summary.get("metrics")),
        "requests": int(reqs.get("count", 0)),
        "error_rate": round(failed.get("rate", 0.0), 5),
        "all endpoint groups measured": set(groups) == set(compose_run.GROUPS),
        "every group meets the targets": bool(groups) and all(g["pass"] for g in groups.values()),
        "no dropped iterations": dropped == 0,
        "reconciles": not failures,
    }


def api_line(report):
    """How the api's pods were set; a report from before #826 has only api_replicas."""
    scale = report.get("scale") or {}
    if scale.get("autoscaler") == "free":
        ran = (
            f", ran {scale['api_pods_min']} to {scale['api_pods_max']}"
            if "api_pods_max" in scale
            else ""
        )
        return f"api left to its autoscaler ({scale['min']} to {scale['max']} pods{ran})"
    return f"api held at {scale.get('replicas', report.get('api_replicas'))} pods"


def traces_markdown(traces):
    """Where the traced requests' time went, per window; nothing for a run without tracing."""
    if not traces:
        return []
    if "error" in traces:
        return ["", f"Traces: not read ({traces['error']})."]
    lines = [
        "",
        "| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest |"
        " Statements | ms each |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, row in traces.items():
        if row is None:
            lines.append(f"| {name} | 0 | - | - | - | - | - | - | - |")
            continue
        parts = " | ".join(
            f"{row[p]['mean_ms']} ms, {row[p]['share']:.0%}" for p in ("wait", "sql", "other")
        )
        lines.append(
            f"| {name} | {row['requests']} | {row['p50']} | {row['p95']} | {parts} |"
            f" {row['statements']} | {row['statement_ms']} |"
        )
    return lines


def report_markdown(report):
    verdict = {True: "PASS", False: "FAIL", None: "a ceiling, no verdict"}[report["pass"]]
    lines = [
        f"# lab {report['scenario']} ({report['started']})",
        "",
        f"Verdict: **{verdict}**."
        f" Run manifest {report['manifest']}; the nodes on cpuset {report['sut_cpuset']},"
        f" k6 on {report['k6_cpuset']}; {api_line(report)}.",
        "",
        *summary_of_runs.window_markdown(report),
        "| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g, r in report["groups"].items():
        lines.append(
            f"| {g} | {r['count']} | {r['rps']} | {r['p50']} | {r['p95']} | {r['p99']} |"
            f" {(r['error_rate'] or 0):.3%} | {'yes' if r['pass'] else 'no'} |"
        )
    lines += ["", "| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |",
              "|---|---|---|---|---|"]  # fmt: skip
    rows = dict(report["containers"])
    if report.get("platform_total"):
        rows["(all nodes)"] = report["platform_total"]
    for c, r in rows.items():
        lines.append(
            f"| {c} | {r['cpu_avg']} | {r['cpu_max']} | {r['mem_avg_mb']} | {r['mem_max_mb']} |"
        )
    if report.get("idle"):
        lines += ["", f"Idle before the load (all nodes): CPU {report['idle']['cpu_avg']} %,"
                      f" memory {report['idle']['mem_avg_mb']} MiB."]  # fmt: skip
    lines += traces_markdown(report.get("traces"))
    lines += restarts_markdown(report.get("restarts"))
    lines += ["", "```", json.dumps(report["checks"], indent=1), "```"]
    if report.get("reconcile_failures"):
        lines += ["", "Reconciliation: " + "; ".join(report["reconcile_failures"])]
    return "\n".join(lines) + "\n"


def step_minutes(text):
    """STEP=: whole minutes per load step of a stress run (main.js takes no other)."""
    text = (text or "").strip() or "10m"
    if not re.fullmatch(r"[1-9][0-9]?m", text):
        raise lab.LabError(f"STEP={text!r}: whole minutes, such as 4m")
    return int(text[:-1])


def step_windows(ended, minutes):
    """{step: (start, end)} of a stress run's load steps, counted back from its end (setup's
    paced sign-ins come before the first), without the margins."""
    length = minutes * 60 + RAMP
    windows = {}
    for i, step in enumerate(reversed(STRESS_STEPS)):
        end = ended - i * length
        windows[step] = (end - minutes * 60 + STEP_MARGIN, end - STEP_MARGIN)
    return dict(reversed(windows.items()))


def traced(windows):
    """How the traced requests of each window spent their time, through Grafana."""
    import lab_tls  # noqa: PLC0415 - only on a traced run

    password = lab_logs.grafana_password()
    found = {}
    for name, (start, end) in windows.items():
        rows = lab_traces.requests_between(
            start, end, lambda p: lab_traces.grafana_get(p, password, lab_tls.urlopen)
        )
        found[name] = lab_traces.time_shares(rows)
    return found


def measure(scenario, manifest_dir, duration, replicas=None, minutes=10):
    """One run on the prepared lab, the api's pods as REPLICAS= says; its report."""
    names = node_containers()
    before_cpus = pin_nodes(names, SUT_CPUS)
    run = BenchRun(scenario, manifest_dir)
    run.event(f"node containers on cpuset {SUT_CPUS} (k6 on {ex.K6_CPUS})")
    sampler = Sampler(names)
    spec = None
    report = {"scenario": scenario, "mult": "1", "manifest": manifest_dir.name}
    try:
        ex.wait_for(ex.billing_idle, ex.SETTLE_TIMEOUT, "the billing work after the copy", every=15)
        run.event("the first wake-up's review done and the billing pool idle")
        spec = api_held(run, replicas)
        sampler.start()
        idle_start = time.time()
        time.sleep(IDLE_SECONDS)
        idle = series_stats([r["nodes"] for r in window(sampler.rows, idle_start, time.time())])
        run.event(f"idle cost sampled for {IDLE_SECONDS} s")
        (run.dir / "data.json").write_text(
            ex.psql((lab.ROOT / "loadtest" / "k6-data.sql").read_text())[0][0]
        )
        run.create_operators()
        run.create_tokens(ex.mcp_tokens(5 if scenario == "stress" else 1))
        extra = ["-e", f"DURATION={duration}"] if duration else []
        if scenario == "stress":
            extra += ["-e", f"STEP={minutes}m"]
        if scenario == "steady" and not duration:
            extra = ["-e", "DURATION=30m"]
        before_restarts = restart_state(names)
        started = time.time()
        run.start_k6(scenario, extra)
        length = SCENARIO_SECONDS[scenario]
        if scenario == "stress":
            length = len(STRESS_STEPS) * (minutes * 60 + RAMP)
        run.wait_k6_end(length + END_GRACE)
        ended = run.event(f"k6 {scenario} ended")
        run.stop_k6()
        try:
            pods, nodes = restart_state(names)
            restarts = {
                "containers": restarts_between(before_restarts[0], pods),
                "nodes": nodes_restarted(before_restarts[1], nodes),
            }
        except (subprocess.CalledProcessError, ValueError) as error:
            restarts = {"error": str(error)[:200]}  # the measurement is still worth its report
    finally:
        sampler.stop.set()
        run.stop_k6()
        if spec is not None:
            api_release(run, spec)
        run.clean_up()
        unpin_nodes(before_cpus)
        run.event("node containers back on their own cpusets")
    seconds = ended - started
    start_report = manifest_dir / "reconcile-start.json"
    after = ex.reconcile(run, "after")
    before = json.loads(start_report.read_text()) if start_report.is_file() else None
    failures = [k for k, v in ex.reconcile_criteria(before, after, False).items() if v is not True]
    summary_path = run.dir / "k6-summary.json"
    ex.strip_setup_data(summary_path)
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {"metrics": {}}
    groups = compose_run.groups_of(summary, seconds)
    measured = window(sampler.rows, started, ended)
    report.update(
        {
            "started": ex.iso(started),
            "ended": ex.iso(ended),
            "seconds": round(seconds),
            "sut_cpuset": SUT_CPUS,
            "k6_cpuset": ex.K6_CPUS,
            "groups": groups,
            "containers": component_stats(measured),
            "platform_total": series_stats([r["nodes"] for r in measured]),
            "scale": scale_of(spec, replicas, measured),
            "api_replicas": None if replicas == "hpa" else replicas or spec["maxReplicas"],
            "idle": idle,
            "restarts": restarts,
            "reconcile_failures": failures,
            "events": run.events,
        }
    )
    sample = json.loads((manifest_dir / "manifest.json").read_text())["configuration"].get(
        "tracing_sample", 0.0
    )
    report["scale"]["sample"] = sample
    windows = {"run": (started + 60, ended)}
    if scenario == "stress":
        windows = step_windows(ended, minutes)
        report["step_components"] = {
            step: component_stats(window(sampler.rows, *edges)) for step, edges in windows.items()
        }
        report["step_totals"] = {
            step: series_stats([r["nodes"] for r in window(sampler.rows, *edges)])
            for step, edges in windows.items()
        }
    if sample:
        try:
            report["traces"] = traced(windows)
        except (lab.LabError, OSError, ValueError) as error:
            report["traces"] = {"error": str(error)[:200]}  # the rest is still worth its report
    report["checks"] = checks_of(summary, groups, failures)
    report["error_rate"] = report["checks"]["error_rate"]
    if scenario == "stress":
        steps = {s: compose_run.groups_of(summary, 0, step=s) for s in ("1", "2", "3", "5")}
        report["steps"] = steps
        broken = [(s, g) for s, gs in steps.items() for g, r in gs.items() if not r["pass"]]
        report["first_break"] = broken[0] if broken else None
        report["pass"] = None  # a ceiling to find, not a verdict (loadtest/run.py)
    else:
        summary_of_runs.judge(report, run.dir)
    (run.dir / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in sampler.rows))
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(report_markdown(report))
    leaked = ex.leaked(run.dir, run.secrets)
    if leaked:
        raise lab.LabError(f"a secret was in {leaked}; those files were deleted")
    print(report_markdown(report))
    print(f"lab-bench-api: report {run.dir / 'report.md'}", flush=True)
    return report


def cmd_bench_api():
    environ = os.environ
    scenario = (environ.get("SCENARIO") or "").strip()
    if scenario not in SCENARIOS:
        raise lab.LabError(f"SCENARIO= one of {', '.join(SCENARIOS)}")
    for key in ("DATASET", "DATE"):
        if not (environ.get(key) or "").strip():
            raise lab.LabError("DATASET= and DATE= are required: each run is a controlled run")
    runs = int((environ.get("RUNS") or "3").strip())
    duration = (environ.get("DURATION") or "").strip()
    replicas = replicas_setting(environ.get("REPLICAS"))
    minutes = step_minutes(environ.get("STEP"))
    worst = 0
    try:
        for number in range(1, runs + 1):
            pods = "" if replicas is None else f", REPLICAS={replicas}"
            print(f"lab-bench-api: run {number} of {runs}: {scenario}{pods}", flush=True)
            lab_bench.cmd_prepare()
            saved = (lab_bench.saved_state() or {}).get("manifest")
            if not saved:
                raise lab.LabError("make lab-bench-prepare recorded no run manifest")
            report = measure(scenario, Path(saved).parent, duration, replicas, minutes)
            if report["pass"] is False:
                worst = 1
    finally:
        lab_bench.cmd_release()
    print(f"lab-bench-api: {runs} runs done at {datetime.now():%H:%M:%S}", flush=True)
    return worst
