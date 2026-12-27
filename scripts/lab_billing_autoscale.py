"""lab_billing_autoscale.py: `make lab-experiment NAME=billing-autoscale` (#784, K-15).

KEDA's scaling of the billing-worker pool, judged on one daily run of a restored dataset
(DUMP, default the settled seed100k dump) with no k6 load, in phases:

1. normal operation: after the restore and the worker's first wake-up (whose full prepaid
   review may scale the pool out and back), no account is due and no billing worker runs;
2. scale-out from 0: the operator's catch-up of the first unbilled date queues every
   account, and KEDA starts billing workers up to the maximum;
3. the coordinator killed during scaling: as soon as the pool's Deployment asks for more
   billing workers than are Ready, the worker holding the billing lock is deleted with no
   grace; the standby takes the run over and the pool reaches its maximum;
4. scale-in with claimed accounts: with SCALE_IN_AT of the run done, the ScaledObject's
   maximum is cut to 1, so the HPA KEDA drives terminates the other billing workers in
   the middle of their accounts' transactions (their open transactions are sampled just
   before); each must finish its account and stop within its grace period. The maximum
   is then set back from git;
5. the metric missing, then stale: Prometheus is stopped (the triggers' queries fail),
   the api's ServiceMonitor deleted and Prometheus started again. Its last samples, from
   before the stop, are still returned by a plain query until they are 5 minutes old (no
   staleness marker is written on a stop): the stale metric, which the triggers' freshness
   guard turns into an error. Then the samples are gone: the metric removed. Throughout,
   the fallback must hold at least its replicas and never scale the pool in. The
   ServiceMonitor is applied again from git and Prometheus is left running;
6. recovery: the run completes with every account billed once, the pool is back at 0
   after the cooldown, the slowest account of every drainer fits the grace period, and
   `make reconcile` keeps what passed before; with EXPECT= (or the latest billing-scale
   1-worker report of the date in loadtest/out) the digest equals the single-process run.

Every SAMPLE_SECONDS the harness records the pool (replicas, Ready, the ScaledObject's
Active and Fallback conditions, the HPA's desired count) and the queues on the database;
the billing workers' logs are read every 5 s (over and over while one stops). The
report goes to loadtest/out/lab-billing-autoscale-<time>/ with a Grafana link to the
window.

Guide: docs/lab.md ("Autoscaling"); results: docs/lab-experiments.md.
"""

# The SQL takes only constants of this file and run dates, never input.
# ruff: noqa: S608

import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import lab
import lab_autoscaling as keda
import lab_experiment as ex
import lab_manifests as manifests
import lab_monitoring as monitoring
import lab_workloads as workloads

NAME = "billing-autoscale"
NAMESPACE = workloads.NAMESPACE
POOL = keda.POOL
HPA = f"keda-hpa-{POOL}"
SAMPLE_SECONDS = 5
IDLE_SECONDS = 120  # normal operation: watched at 0 this long
ZERO_TIMEOUT = 1200  # the wait for the pool at 0 (the cooldown and the metric's delay)
SCALE_TIMEOUT = 600
SCALE_IN_AT = 0.2  # the share of the run done at the forced scale-in
STALE_SECONDS = 90  # the triggers' freshness guard (scaledobject.yaml)
LOOKBACK = 300  # Prometheus's lookback: a sample without a staleness marker stays this long
REMOVED_HOLD = 60  # the metric removed: watched this long
# The fallback follows failureThreshold (3) failing polls 15 s apart, and the sampler sees it
# within one more sample: from the first failing poll, at most this long.
FALLBACK_DELAY = 60
PROMETHEUS_PORT = 8484
PROMETHEUS = "kps-prometheus"
SERVICE_MONITOR = "api"  # the api's ServiceMonitor (deploy/k8s/monitoring/monitors.yaml)
# The pool's metric lags the queue: the api caches it 30 s, Prometheus scrapes every 30 s
# and KEDA polls every 15 s; the pool may reach 0 this long after the cooldown.
METRIC_DELAY = 120
DUE_SQL = (
    "SELECT (SELECT count(*) FROM billing_run_queue q JOIN billing_run r ON r.id = q.run_id"
    " WHERE r.status = 'running'), (SELECT count(*) FROM review_queue)"
)
OPEN_SQL = (
    "SELECT host(client_addr), count(*) FILTER (WHERE xact_start IS NOT NULL) FROM"
    " pg_stat_activity WHERE application_name = 'bss-billing-worker' GROUP BY 1"
)
SIGNAL = "finishing the account in hand, then stopping"
BILLED = re.compile(
    r"(this billing worker|the coordinator) billed (\d+) accounts of the run of"
    r" (\d{4}-\d\d-\d\d) \(attempt (\d+)\), the slowest in ([0-9.]+) s"
)
QUERY = 'max(bss_billing_accounts_due{job="bss-app"})'
AGE = 'time() - max(timestamp(bss_billing_accounts_due{job="bss-app"}))'


# --- pure helpers (scripts/test_lab_billing_autoscale.py) -----------------------------------


def first_at(samples, predicate, since=0.0):
    """The time of the first sample at or after `since` that meets `predicate`, or None."""
    for sample in samples:
        if sample["t"] >= since and "error" not in sample and predicate(sample):
            return sample["t"]
    return None


def window(samples, start, end):
    """The good samples from `start` to `end`."""
    return [s for s in samples if start <= s["t"] <= end and "error" not in s]


def idle_criteria(samples):
    """Normal operation: nothing due and no billing worker, in every sample."""
    return {
        "watched for the whole idle period": bool(samples),
        "no accounts due": bool(samples)
        and all(s["billing_due"] == 0 and s["review_due"] == 0 for s in samples),
        "0 billing workers": bool(samples)
        and all(s["replicas"] == 0 and s["ready"] == 0 for s in samples),
    }


def scaling_out(deployment):
    """The Deployment asks for more pods than are Ready."""
    ready = deployment.get("status", {}).get("readyReplicas") or 0
    return (deployment["spec"].get("replicas") or 0) > ready


def open_by_pod(rows, pod_ips):
    """{pod: open transactions} from OPEN_SQL's rows (address, count) and {address: pod}."""
    found = {}
    for address, count in rows:
        pod = pod_ips.get(address)
        if pod is not None:
            found[pod] = found.get(pod, 0) + int(count)
    return found


def shares(log, day):
    """[(who, accounts, attempt, slowest seconds)] a log reports for the run of `day`."""
    return [
        (who, int(n), int(attempt), float(slowest))
        for who, n, run_day, attempt, slowest in BILLED.findall(log)
        if run_day == str(day)
    ]


def stopped_cleanly(log, day):
    """A billing worker's log shows SIGTERM, then its share of the run: it finished the
    account in hand and left the loop (the share is logged on the way out)."""
    if SIGNAL not in log:
        return False
    return bool(shares(log[log.index(SIGNAL) :], day))


def loss_findings(samples, probes, fallback, start, end):
    """The metric-loss phase: (facts, criteria). `samples` from `start` (Prometheus
    stopped) to `end` (the ServiceMonitor back); `probes` are the plain and guarded
    queries after the restart: {"t", "age" (None when the plain query is empty),
    "guarded" (whether the guarded query returned a value)}. Right after the restart the
    last sample is younger than the guard's 90 s, so it is a value and the fallback may end;
    once it is older the guard fails the polls, and the fallback must follow within
    FALLBACK_DELAY and hold through every later probe."""
    watched = window(samples, start, end)
    at_start = watched[0]["replicas"] if watched else None
    fell_back = first_at(watched, lambda s: s["fallback"] == "True", start)
    falling_back = [s for s in watched if s["fallback"] == "True"]
    stale = [p for p in probes if p["age"] is not None and p["age"] > STALE_SECONDS]
    removed = [p for p in probes if p["age"] is None]
    went_stale = stale[0]["t"] if stale else None
    stale_fallback = (
        first_at(watched, lambda s: s["fallback"] == "True", went_stale) if stale else None
    )
    least = min((s["replicas"] for s in falling_back), default=None)
    facts = {
        "billing workers when Prometheus stopped": at_start,
        "fallback active after Prometheus stopped (s)": round(fell_back - start, 1)
        if fell_back
        else None,
        "fewest billing workers in the whole phase": min(
            (s["replicas"] for s in watched), default=None
        ),
        "fewest billing workers while falling back": least,
        "stale probes (plain query older than 90 s, guarded query empty)": len(stale),
        "oldest stale sample seen (s)": round(max((p["age"] for p in stale), default=0), 1),
        "fallback active after the metric went stale (s)": round(stale_fallback - went_stale, 1)
        if stale_fallback
        else None,
        "probes with the metric removed": len(removed),
    }
    criteria = {
        "the fallback became active": fell_back is not None,
        f"the fallback held at least {fallback} billing workers": least is not None
        and least >= fallback,
        "the pool was never scaled in during the metric loss": bool(watched)
        and all(s["replicas"] >= at_start for s in watched),
        "the stale metric was seen and refused by the guard": bool(stale)
        and not any(p["guarded"] for p in stale),
        f"the fallback followed the stale metric within {FALLBACK_DELAY} s and held": (
            stale_fallback is not None
            and stale_fallback - went_stale <= FALLBACK_DELAY
            and all(fallback_at(samples, p["t"]) for p in stale if p["t"] >= stale_fallback)
        ),
        "the metric removed was seen": bool(removed),
        "the fallback held while the metric was removed": bool(removed)
        and all(fallback_at(samples, p["t"]) for p in removed),
    }
    return facts, criteria


def fallback_at(samples, t):
    """The ScaledObject's Fallback condition in the last good sample at or before `t`."""
    earlier = [s for s in samples if s["t"] <= t and "error" not in s]
    return bool(earlier) and earlier[-1]["fallback"] == "True"


def timeline(samples, every=30):
    """One sample per `every` seconds, for the report."""
    rows, last = [], None
    for sample in samples:
        if "error" in sample:
            continue
        if last is None or sample["t"] - last >= every:
            rows.append(sample)
            last = sample["t"]
    return rows


def grafana_link(start, end):
    return f"{monitoring.GRAFANA_URL}/d/bss-lab-billing?" + urllib.parse.urlencode(
        {"from": int(start * 1000), "to": int(end * 1000)}
    )


def expected_digest(day, out=ex.OUT):
    """The newest billing-scale run's 1-worker reconciliation of `day`: the single-process
    run of the same date from the same dump, or None."""
    for path in sorted(out.glob("lab-billing-scale-*/reconcile-workers-1.json"), reverse=True):
        report = json.loads(path.read_text())
        if (report.get("digest") or {}).get("date") == str(day):
            return path
    return None


# --- the cluster ------------------------------------------------------------------------------


class Sampler:
    """The pool and the queues every SAMPLE_SECONDS, and the billing workers' logs."""

    def __init__(self, directory):
        self.samples = []
        self.directory = directory
        self.stop = threading.Event()
        self.followers = {}  # pod -> its log file
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def start(self):
        self.thread.start()

    def loop(self):
        while not self.stop.is_set():
            self.samples.append(self.sample())
            self.follow()
            self.stop.wait(SAMPLE_SECONDS)

    def sample(self):
        now = time.time()
        try:
            status = ex.kube_json("get", "deployment", POOL)
            obj = keda.scaled_object()
            states = keda.conditions(obj)
            hpa = ex.kubectl("-n", NAMESPACE, "get", "hpa", HPA, "-o", "json", check=False)
            desired = (
                json.loads(hpa.stdout).get("status", {}).get("desiredReplicas")
                if hpa.returncode == 0
                else None
            )
            (billing_due, review_due), *_ = ex.psql(DUE_SQL)
            return {
                "t": now,
                "replicas": status["spec"].get("replicas", 0),
                "ready": int(status.get("status", {}).get("readyReplicas", 0)),
                "hpa_desired": desired,
                "active": states.get("Active"),
                "fallback": states.get("Fallback"),
                "paused": keda.paused_at(obj),
                "max": (obj or {}).get("spec", {}).get("maxReplicaCount"),
                "billing_due": int(billing_due),
                "review_due": int(review_due),
            }
        except (subprocess.CalledProcessError, lab.LabError, ValueError, KeyError) as error:
            return {"t": now, "error": str(error)[:200]}

    def follow(self, names=None):
        """The logs of every billing-worker pod (or of `names`), each kept in its own file
        and replaced by a longer read. `kubectl logs -f` is not used: the lab's nodes run
        out of inotify instances for it."""
        if names is None:
            names = [p["name"] for p in ex.pods() if p["component"] == POOL and p["phase"]]
        for name in names:
            result = ex.kubectl("-n", NAMESPACE, "logs", name, "-c", POOL, check=False)
            if result.returncode or not result.stdout:
                continue
            path = self.directory / f"{name}.log"
            if not path.exists() or len(result.stdout) > path.stat().st_size:
                path.write_text(result.stdout)
            self.followers[name] = path

    def close(self):
        self.stop.set()
        if self.thread.ident is not None:  # started
            self.thread.join(timeout=60)

    def logs(self):
        return {name: path.read_text(errors="ignore") for name, path in self.followers.items()}


def wait_for(condition, timeout, what, every=2.0):
    return ex.wait_for(condition, timeout, what, every=every)


def pool_pods():
    return [p for p in ex.pods() if p["component"] == POOL]


def ready_pool():
    return [p for p in pool_pods() if p["ready"] and not p["deleting"]]


def patch_max(count):
    ex.kubectl(
        "-n", NAMESPACE, "patch", f"scaledobject/{POOL}", "--type", "merge",
        "-p", json.dumps({"spec": {"maxReplicaCount": count}}),
    )  # fmt: skip


def apply_from_git(directory, kinds):
    docs = manifests.render(directory, lab.tool("kustomize"))
    workloads.apply([d for d in docs if d["kind"] in kinds])


def prometheus_replicas(count):
    ex.kubectl(
        "-n", monitoring.NAMESPACE, "patch", "prometheus", PROMETHEUS, "--type", "merge",
        "-p", json.dumps({"spec": {"replicas": count}}),
    )  # fmt: skip


def wait_prometheus(timeout=600):
    """Prometheus's pod created again and Ready (the StatefulSet reports its rollout done
    before the operator has scaled it up)."""
    pod = f"pod/prometheus-{PROMETHEUS}-0"
    wait_for(
        lambda: ex.kubectl("-n", monitoring.NAMESPACE, "get", pod, check=False).returncode == 0,
        timeout, "Prometheus's pod", every=2,
    )  # fmt: skip
    ex.kubectl(
        "-n", monitoring.NAMESPACE, "wait", "--for=condition=Ready", pod, f"--timeout={timeout}s"
    )


def prometheus_query(base, query):
    url = f"{base}/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - a local port-forward
        result = json.load(response)["data"]["result"]
    return float(result[0]["value"][1]) if result else None


def restore_monitoring():
    """Prometheus running and the api's ServiceMonitor applied, as make lab-monitoring
    leaves them; safe to call twice."""
    prometheus_replicas(1)
    apply_from_git(monitoring.MONITORING, ("ServiceMonitor",))


# --- the phases -------------------------------------------------------------------------------


def normal_phase(run, sampler):
    """Phase 1: the pool at 0 with nothing due, watched for IDLE_SECONDS."""
    wait_for(
        lambda: (s := sampler.samples[-1:]) and "error" not in s[0] and s[0]["replicas"] == 0
        and s[0]["billing_due"] == 0 and s[0]["review_due"] == 0,
        ZERO_TIMEOUT, "the pool at 0 with nothing due", every=SAMPLE_SECONDS,
    )  # fmt: skip
    start = run.event("normal: the pool at 0, nothing due")
    time.sleep(IDLE_SECONDS)
    end = run.event(f"normal: watched for {IDLE_SECONDS} s")
    return idle_criteria(window(sampler.samples, start, end)), start


def review_cooldown(samples, until):
    """The settle phase's full prepaid review: whether it scaled the pool out, and the
    seconds from its queue's end to the pool at 0 (the cooldown), or None."""
    early = [s for s in samples if s["t"] <= until and "error" not in s]
    peak = max((s["replicas"] for s in early), default=0)
    if not peak:
        return {"the review scaled the pool out": "no (it ended before KEDA saw it)"}
    up = first_at(early, lambda s: s["replicas"] > 0)
    drained = first_at(early, lambda s: s["review_due"] == 0 and s["billing_due"] == 0, up)
    zero = first_at(early, lambda s: s["replicas"] == 0, drained or up)
    facts = {"the review scaled the pool out to": peak}
    if drained and zero:
        facts["pool at 0 after the review's queue emptied (s)"] = round(zero - drained, 1)
    return facts


def scale_out_and_kill(run, day, members):
    """Phases 2 and 3: the coordinator killed as soon as the pool's Deployment asks for more
    billing workers than are Ready, then the takeover and the pool at its maximum. Not at
    the first Ready billing worker: KEDA asks for all of them at once, and they may all turn
    Ready between two polls (#894)."""
    maximum = keda.scaled_object()["spec"]["maxReplicaCount"]
    t_request = run.event(f"scale-out: catch-up of {day} requested ({members} members)")

    def target():
        # The pool is read last, so nothing slow stands between seeing it scale and the kill.
        address = ex.lock_address()
        victim = ex.holder_pod(address, ex.pods())
        return victim and scaling_out(ex.kube_json("get", "deployment", POOL)) and (address, victim)

    address, victim = wait_for(
        target, SCALE_TIMEOUT, "the pool scaling out with the billing lock held", every=0.5
    )
    t_kill = run.event(f"coordinator: {victim} killed, the pool scaling out")
    ex.kubectl(
        "-n", NAMESPACE, "delete", "pod", victim, "--grace-period=0", "--force", "--wait=false"
    )
    ready = len(ready_pool())  # read after the kill: fewer than the maximum proves it was inside
    run.event(f"coordinator: {ready} of {maximum} billing workers Ready just after the kill")
    done = ex.billing_run(day)["done"]
    seen = {}

    def progress():
        count = len(ready_pool())
        if count and "first" not in seen:
            seen["first"] = run.event("scale-out: the first billing worker Ready")
        if count >= maximum and "maximum" not in seen:
            seen["maximum"] = run.event(f"scale-out: {maximum} billing workers Ready")
        if "lock" not in seen:
            taken = ex.lock_address()
            holder = taken and taken != address and ex.holder_pod(taken, ex.pods())
            if holder:
                seen["holder"] = holder
                seen["lock"] = run.event(f"coordinator: {holder} holds the billing lock")
        return {"first", "maximum", "lock"} <= seen.keys()

    wait_for(
        progress,
        SCALE_TIMEOUT,
        f"the standby to take the lock and {maximum} billing workers Ready",
        every=1,
    )
    t_first, t_max, t_lock, holder = (seen[k] for k in ("first", "maximum", "lock", "holder"))
    scale_out = {
        "facts": {
            "first billing worker Ready after the catch-up (s)": round(t_first - t_request, 1),
            f"{maximum} billing workers Ready after the catch-up (s)": round(t_max - t_request, 1),
        },
        "criteria": {
            "scaled out from 0": True,
            f"reached the maximum of {maximum}": True,
        },
    }
    coordinator = {
        "facts": {
            "killed": victim,
            "billing workers Ready when killed": f"{ready} of {maximum}",
            "accounts done just after the kill": done,
            "new lock holder": holder,
            "lock taken after (s)": round(t_lock - t_kill, 1),
        },
        "criteria": {
            "killed while the pool was scaling out": ready < maximum,
            "another worker holds the lock within one wake-up": t_lock - t_kill <= ex.LOCK_LIMIT,
        },
    }
    return scale_out, coordinator


def scale_in(run, day, sampler):
    """Phase 4: the maximum cut to 1 with SCALE_IN_AT of the run done; the open
    transactions of the billing workers just before; each terminated one must finish its
    account and stop within the grace period. The maximum is set back from git."""
    wait_for(
        lambda: (s := ex.billing_run(day)) and s["done"] >= SCALE_IN_AT * s["members"],
        3600, f"{SCALE_IN_AT:.0%} of the run", every=2,
    )  # fmt: skip
    before = {p["name"]: p for p in ready_pool()}
    rows = ex.psql(OPEN_SQL)
    open_tx = open_by_pod(rows, {p["ip"]: p["name"] for p in before.values()})
    done = ex.billing_run(day)["done"]
    t0 = run.event(f"scale-in: maximum 1 with {len(before)} billing workers, {done} accounts"
                   f" done, open transactions {open_tx}")  # fmt: skip
    # A billing worker logs nothing per account, and a stopped one is deleted a moment after
    # its last line: each pod's log is read over and over from now until it is gone.
    gone = {}
    readers = [
        threading.Thread(target=read_until_gone, args=(sampler, name, gone), daemon=True)
        for name in before
    ]
    for reader in readers:
        reader.start()
    patch_max(1)
    survivors = wait_for(
        lambda: (s := [p["name"] for p in pool_pods() if p["name"] in before and not p["deleting"]])
        and len(s) <= 1 and s,
        120, "the billing workers to be terminated", every=0.5,
    )  # fmt: skip
    victims = sorted(set(before) - set(survivors))

    def all_gone():
        names = {p["name"] for p in pool_pods()}
        for name in victims:
            if name not in names and name not in gone:
                gone[name] = time.time()
        return len(gone) == len(victims)

    grace = ex.kube_json("get", "deployment", POOL)["spec"]["template"]["spec"][
        "terminationGracePeriodSeconds"
    ]
    wait_for(all_gone, grace + 60, "the terminated billing workers to stop", every=0.5)
    for name in survivors:
        gone.setdefault(name, None)  # its reader stops
    for reader in readers:
        reader.join(timeout=30)
    run.event(f"scale-in: {', '.join(victims)} stopped")
    apply_from_git(manifests.AUTOSCALING, ("ScaledObject",))
    maximum = keda.scaled_object()["spec"]["maxReplicaCount"]
    run.event(f"scale-in: the maximum back at {maximum} (from git)")
    logs = sampler.logs()
    clean = {name: stopped_cleanly(logs.get(name, ""), day) for name in victims}
    seconds = {name: round(gone[name] - t0, 1) for name in victims}
    return {
        "facts": {
            "billing workers before": len(before),
            "terminated": ", ".join(victims),
            "open transactions just before (per pod)": open_tx,
            "stopped after (s)": seconds,
            "grace period (s)": grace,
            "logged the signal, then its share of the run": clean,
        },
        "criteria": {
            "terminated billing workers had open transactions": sum(
                open_tx.get(name, 0) for name in victims
            )
            > 0,
            "every terminated billing worker finished its account and stopped": bool(victims)
            and all(clean.values()),
            "every one stopped within its grace period": all(s < grace for s in seconds.values()),
        },
    }


def read_until_gone(sampler, name, gone, timeout=180):
    """Read pod `name`'s log until it is in `gone` (or `timeout`), as often as kubectl
    answers, so the lines it writes just before it stops are kept."""
    deadline = time.monotonic() + timeout
    while name not in gone and time.monotonic() < deadline:
        sampler.follow([name])


def metric_loss(run, sampler, fallback):
    """Phase 5: Prometheus stopped, the api's ServiceMonitor deleted, Prometheus started
    again: the stale samples, then none. The ServiceMonitor comes back from git."""
    start = run.event("metric: Prometheus stopped")
    prometheus_replicas(0)
    ex.kubectl(
        "-n", monitoring.NAMESPACE, "wait", "--for=delete", f"pod/prometheus-{PROMETHEUS}-0",
        "--timeout=180s", check=False,
    )  # fmt: skip
    ex.kubectl("-n", NAMESPACE, "delete", "servicemonitor", SERVICE_MONITOR)
    time.sleep(15)  # the operator writes Prometheus's configuration without the api
    prometheus_replicas(1)
    wait_prometheus()
    run.event("metric: Prometheus running again without the api's ServiceMonitor")
    probes = []
    removed_since = None
    with workloads.port_forward(
        PROMETHEUS, PROMETHEUS_PORT, namespace=monitoring.NAMESPACE, target=9090
    ) as base:
        deadline = time.monotonic() + LOOKBACK + 300
        while time.monotonic() < deadline:
            now = time.time()
            try:
                age = prometheus_query(base, AGE)
                guarded = prometheus_query(base, keda_query()) is not None
            except OSError as error:
                run.event(f"metric: probe failed: {error}")
                time.sleep(SAMPLE_SECONDS)
                continue
            probes.append({"t": now, "age": age, "guarded": guarded})
            if age is None:
                removed_since = removed_since or now
                if now - removed_since >= REMOVED_HOLD:
                    break
            time.sleep(SAMPLE_SECONDS)
    run.event(f"metric: {sum(1 for p in probes if p['age'] is not None)} probes saw the stale"
              f" sample, {sum(1 for p in probes if p['age'] is None)} none")  # fmt: skip
    restore_monitoring()
    end = run.event("metric: the api's ServiceMonitor applied again")
    wait_for(
        lambda: keda.conditions(keda.scaled_object()).get("Fallback") == "False",
        300, "the fallback to end", every=SAMPLE_SECONDS,
    )  # fmt: skip
    t_back = run.event("metric: back, the fallback ended")
    facts, criteria = loss_findings(sampler.samples, probes, fallback, start, end)
    facts["fallback ended after the ServiceMonitor came back (s)"] = round(t_back - end, 1)
    return {"facts": facts, "criteria": criteria, "probes": probes}, t_back


def keda_query():
    """The billing trigger's query, as the ScaledObject on the cluster has it."""
    for trigger in keda.scaled_object()["spec"]["triggers"]:
        if trigger.get("name") == "billing":
            return trigger["metadata"]["query"]
    raise lab.LabError("the ScaledObject has no trigger named billing")


# --- the experiment ---------------------------------------------------------------------------


def cmd_billing_autoscale(restore=True):
    """The experiment from a restore of DUMP; with `restore` False from the database as it
    is (make lab-experiments' controlled start state, #790)."""
    workloads.require_cluster()
    obj = keda.scaled_object()
    if obj is None:
        raise lab.LabError("no ScaledObject for billing-worker: make lab-autoscaling")
    docs = workloads.rendered({}) + manifests.render(manifests.AUTOSCALING, lab.tool("kustomize"))
    dump = os.environ.get("DUMP") or ex.SCALE_DUMP
    if restore:
        workloads.dump_path(dump)  # refused before anything changes when it is not there
    else:
        dump = None
    expect = os.environ.get("EXPECT") or None
    spec = obj["spec"]
    fallback = spec["fallback"]["replicas"]
    run = ex.Run(NAME)
    report = {"experiment": NAME, "started": ex.iso(time.time()), "dump": dump, "environment": {}}
    sampler = Sampler(run.dir)
    phases = {}
    watch = None
    started = time.time()
    try:
        if restore:
            run.event(f"restoring {dump}")
            workloads.cmd_restore(dump)
        else:
            run.event("no restore: the database as it is (the controlled start state)")
        # after the restore: it reads the dataset, and a failed restore leaves none
        report["environment"] = ex.environment(run, docs)
        report["environment"]["load"] = "none (no k6)"
        report["environment"]["scaledobject"] = {
            k: spec.get(k)
            for k in ("minReplicaCount", "maxReplicaCount", "pollingInterval", "cooldownPeriod")
        } | {"fallback": spec.get("fallback")}
        sampler.start()
        ex.wait_for_worker(
            run, ex.worker_settled, ex.SETTLE_TIMEOUT, "the worker's first wake-up", every=15
        )
        settled = run.event("the worker has ended its first wake-up")
        before = ex.reconcile(run, "before")
        idle, idle_start = normal_phase(run, sampler)
        phases["normal operation"] = ex.phase_report(
            {}, idle, review_cooldown(sampler.samples, idle_start)
        )
        run.create_operators(0)
        latest = ex.psql("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'")[0][0]
        day = ex.run_date_to_bill(
            date.fromisoformat(latest) if latest else None, ex.business_today()
        )
        report["day"] = run.day = str(day)
        cookie = run.admin_session()
        watch = ex.RunWatch(day)
        status, _ = ex.catch_up(cookie, day)
        if status != 202:
            raise lab.LabError(f"the catch-up of {day} answered {status}")
        watch.start()  # on its own thread: the run may end during a phase below
        state = ex.wait_for_worker(
            run, lambda: ex.billing_run(day), ex.RUN_START_TIMEOUT, f"the run of {day} to start"
        )
        out, killed = scale_out_and_kill(run, day, state["members"])
        phases["scale-out from 0"] = ex.phase_report({}, out["criteria"], out["facts"])
        shrink = scale_in(run, day, sampler)
        phases["scale-in with claimed accounts"] = ex.phase_report(
            {}, shrink["criteria"], shrink["facts"]
        )
        loss, t_back = metric_loss(run, sampler, fallback)
        (run.dir / "probes.json").write_text(json.dumps(loss["probes"], indent=1))
        phases["metric missing, then stale"] = ex.phase_report({}, loss["criteria"], loss["facts"])
        final = wait_for(
            lambda: watch.final, ex.SCALE_RUN_TIMEOUT, f"the run of {day} to end", every=1
        )
        watch.close()
        t_end = watch.ended
        run.event(f"run of {day} {final['status']} at {ex.iso(t_end)}: attempt {final['attempt']},"
                  f" {final['ok']} ok, {final['failed']} failed")  # fmt: skip
        outcomes, bills = (int(v) for v in ex.psql(ex.DUPLICATES_SQL.format(run=final["id"]))[0])
        queued = int(
            ex.psql(f"SELECT count(*) FROM billing_run_queue WHERE run_id = '{final['id']}'")[0][0]
        )
        killed["criteria"]["the run continued after the takeover"] = (
            final["status"] == "completed" and final["attempt"] > state["attempt"]
        )
        phases["coordinator killed during scaling"] = ex.phase_report(
            {}, killed["criteria"], killed["facts"]
        )
        wait_for(
            lambda: (s := sampler.samples[-1:]) and "error" not in s[0] and s[0]["replicas"] == 0,
            ZERO_TIMEOUT, "the pool back at 0", every=SAMPLE_SECONDS,
        )  # fmt: skip
        t_zero = run.event("recovery: the pool is back at 0")
        run.clean_up()
        members, ok, attempt = (final[key] for key in ("members", "ok", "attempt"))
        logs = sampler.logs()
        logs["workers"] = ex.component_logs("worker")
        (run.dir / "worker-logs.txt").write_text(logs["workers"])
        found = [share for log in logs.values() for share in shares(log, day)]
        slowest = max((s[3] for s in found), default=None)
        grace = manifests.find(docs, "Deployment", POOL)["spec"]["template"]["spec"][
            "terminationGracePeriodSeconds"
        ]
        since = max(t_end, t_back)
        cooldown = spec["cooldownPeriod"]
        recovery_facts = {
            # from the request, as worker-baseline's fact of the same name
            "run took (s)": round(watch.seconds_from_request, 1),
            "run took from its start (s)": round(watch.seconds, 1),
            "status": final["status"],
            "attempt": attempt,
            "accounts ok": ok,
            "members": members,
            "accounts with two outcomes": outcomes,
            "accounts with two bills of one period": bills,
            "accounts left in the queue": queued,
            "pool at 0 after the run and the metric were done (s)": round(t_zero - since, 1),
            "cleanly observed cooldown (the metric back before the run ended)": t_back < t_end,
            "accounts per drainer": [f"{w} {n} (attempt {a})" for w, n, a, _ in found],
            "slowest account (s)": slowest,
            "grace period (s)": grace,
        }
        recovery = {
            "the run completed": final["status"] == "completed" and final["failed"] == 0,
            "every account billed, none abandoned": ok == members and queued == 0,
            "no account billed twice": outcomes == 0 and bills == 0,
            "the pool back at 0 after the cooldown": t_zero - since <= cooldown + METRIC_DELAY,
            "the grace period exceeds the slowest account plus lock_timeout": slowest is not None
            and grace > slowest + 30,
        }
        phases["recovery"] = ex.phase_report({}, recovery, recovery_facts)
    finally:
        if watch is not None:
            watch.close()
        sampler.close()
        run.clean_up()
        restore_monitoring()
        apply_from_git(manifests.AUTOSCALING, ("ScaledObject",))
    ended = time.time()
    expect_path = Path(expect) if expect else expected_digest(run.day)
    if expect_path is None:
        run.event(f"no billing-scale 1-worker report of {run.day} to compare with: EXPECT=")
    after = ex.reconcile(run, "after", run.day, expect_path)
    reconciled = ex.reconcile_criteria(before, after, expect_path is not None)
    if expect_path is None:
        reconciled["digest equals the single-process run's (no reference, EXPECT=)"] = False
    phases["reconciliation"] = ex.phase_report(
        {},
        reconciled,
        {
            "before": "passed" if before and before["passed"] else "failed",
            "after": "passed" if after and after["passed"] else "failed",
            "expected digest": str(expect_path),
        },
    )
    (run.dir / "samples.jsonl").write_text("".join(json.dumps(s) + "\n" for s in sampler.samples))
    report["phases"] = phases
    report["events"] = run.events
    report["grafana"] = grafana_link(started, ended)
    report["settled"] = ex.iso(settled)
    report["timeline"] = [
        {k: (ex.iso(v) if k == "t" else v) for k, v in s.items()} for s in timeline(sampler.samples)
    ]
    report["ended"] = ex.iso(ended)
    report["pass"] = all(p["pass"] for p in phases.values())
    report["summary"] = ex.summary(NAME, phases)
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(markdown(report))
    secrets_found = ex.leaked(run.dir, run.secrets)
    if secrets_found:
        raise lab.LabError(f"a secret was in {secrets_found}; those files were deleted")
    print(markdown(report))
    print(f"lab-experiment: report {run.dir / 'report.md'}")
    return 0 if report["pass"] else 1


def markdown(report):
    """The phases as the other experiments write them, then the Grafana link and the
    pool's timeline."""
    lines = [ex.markdown(report).rstrip("\n"), "", "## The pool", ""]
    lines.append(f"Grafana, the billing pool dashboard over the run: <{report['grafana']}>")
    lines += [
        "",
        "| Time | Replicas | Ready | HPA desired | Active | Fallback | Max | Billing due"
        " | Review due |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report["timeline"]:
        lines.append(
            f"| {s['t']} | {s['replicas']} | {s['ready']} | {s['hpa_desired']} | {s['active']}"
            f" | {s['fallback']} | {s['max']} | {s['billing_due']} | {s['review_due']} |"
        )
    return "\n".join(lines) + "\n"
