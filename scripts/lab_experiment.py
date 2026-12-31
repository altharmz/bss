"""lab_experiment.py: failure experiments and the autoscaling run on the lab (#780).

`make lab-experiment NAME=<name>` runs one experiment under k6 load on the running lab
(docs/lab.md, "Experiments"; decisions: docs/decisions/platform.md, K-14 to K-17):

- pod-kill: one api pod killed without a grace period (forced deletion);
- drain: the bss pods of one agent evicted with `kubectl drain`, which honours the
  PodDisruptionBudgets; the node is uncordoned afterwards;
- worker-baseline: the operator's catch-up of the first unbilled date, uninterrupted: the
  reference digest for worker-failover;
- worker-failover: the same catch-up with the worker that holds the billing lock killed
  in the middle of the run, so the standby takes it over;
- worker-coordinator-failover: worker-failover with the billing workers of the pool
  running (#782): the coordinator is killed, the pool keeps billing while no coordinator
  holds the lock, the standby takes the run over and closes it with the same digest;
- autoscale: k6's stress scenario (1x, 2x, 3x, 5x), with the api's autoscaler watched;
- billing-scale: no load and no phases (#782): for each count in WORKERS (default
  "1 2 4"), a restore of DUMP, the coordinator plus count - 1 billing workers, the
  operator's catch-up of the first unbilled date timed, and make reconcile, whose digest
  must equal the first count's: the throughput at 1, 2 and 4 workers;
- billing-autoscale (#784): KEDA's scaling of the pool, in scripts/lab_billing_autoscale.py;
- review-scale: no load and no phases (#783): for each count in WORKERS, a restore of
  DUMP with the worker held at 0, count - 1 billing workers Ready, then the worker: its
  first wake-up is the full prepaid review of the date, whose lifecycle and entitlement
  passes the pool helps with. The passes' times from the wake-up's log line, the accounts
  each drainer reviewed, the review digest (loadtest/review-digest.sql), which must equal
  the first count's, and make reconcile before and after;
- rollout, rollback, node-stop, db-failover and db-outage (#790): the reliability
  experiments, in the phases below, with their disruption in scripts/lab_reliability.py.

Each failure experiment runs k6's steady mix throughout (outside the cluster, K-16) at 1x,
the peak, with the api held at its autoscaler's maximum, and is judged in three phases,
each with its own criteria:

1. normal operation, before the disruption and again after it: #281's targets per
   endpoint group (p95 below 1 s, p99 below 1.5 s, errors below 0.1 %); the billing
   experiments' daily run must meet them too, but for the takeover (#806);
2. the failure window, from the disruption to its recovery (at least FAILURE_FLOOR): the
   experiment's own limit (pod-kill errors below 0.1 %, drain no failed request,
   worker-failover and worker-coordinator-failover no account billed twice);
3. recovery: the experiment's times and outcomes (a replacement Ready within 60 s, the
   pods running elsewhere, the standby holding the lock within one wake-up, the run
   completed with the uninterrupted run's digest).

`make reconcile` runs before and after each experiment; after must keep every check
that passed before, and a known finding (#797) must not grow. The report goes to
loadtest/out/lab-<name>-<time>/ (report.json, report.md, k6's CSV and log, the
reconciliations, the samples). The run's operators and MCP tokens are throwaway ones,
created in the cluster and disabled or revoked at the end; no secret is written there,
which the harness checks before it ends.
"""

# The SQL takes only dates and constants of this file, never input.
# ruff: noqa: S608

import csv
import gzip
import hashlib
import json
import os
import random
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import lab
import lab_autoscaling
import lab_manifests as manifests
import lab_workloads as workloads
import yaml

ROOT = lab.ROOT
OUT = ROOT / "loadtest" / "out"
NAMESPACE = workloads.NAMESPACE
# k6's target: the ingress host over plain HTTP (docs/lab.md, "TLS"), as the experiments
# before TLS measured it (#787); the name is given to the container, whose resolver does
# not know `.localhost`.
BASE_URL = workloads.HTTP_URL
INGRESS_HOST = "bss.lab.localhost"
GROUPS = ("read", "list", "write", "auth", "ui", "mcp", "usage-post")
# #281's targets (loadtest/run.py, docs/loadtest.md)
P95, P99, ERRORS = 1000.0, 1500.0, 0.001
PHASE_SECONDS = 300  # each normal-operation phase (PHASE_SECONDS= overrides)
WARMUP_SECONDS = 60  # after k6's setup, before the first measured phase
FAILURE_FLOOR = 60  # a failure window is never judged on fewer seconds
REPLACEMENT_LIMIT = 60  # pod-kill: the replacement Ready within this
WAKE_SECONDS = 60  # the worker's wake-up (app/worker/__main__.py)
LOCK_LIMIT = WAKE_SECONDS + 15  # one wake-up, and the time to take the lock in it
KILL_AT = 0.10  # the failovers: the share of the run done when the lock holder dies
OWNERSHIP = (1651733249, 1)  # pg_locks objid, objsubid of app/worker/db.py's key
SAMPLE_SECONDS = 15
# k6's MULT in every experiment: #281's peak, during the daily billing run too, where it is
# a requirement (#806; before it the billing experiments ran at the billing night's 0.2x)
PEAK_MULT = 1
SETTLE_TIMEOUT = 4 * 3600  # worker-*: the first wake-up after a restore
RUN_START_TIMEOUT = 600  # a catch-up's run started: within the wake-up after the request
SCALE_IN_TIMEOUT = 900  # autoscale: the wait for the api to be back at its minimum
STRESS_STEP = "4m"  # autoscale: minutes per load step of k6's stress scenario
OPERATORS = 20  # k6's operators (loadtest/k6/main.js)
SIGN_IN_GAP = 3.2  # seconds between sign-ins: 20 a minute per address (main.js)
K6_CPUS = os.environ.get("LAB_K6_CPUS", "8-9")  # k6's own cpuset (K-16)
DB_FORWARD = ("172.17.0.1", 15432)  # where make reconcile's container reaches the database
TZ = "Europe/Istanbul"  # BILLING_TZ (app/config.py)
BSS_PODS = "app.kubernetes.io/name=bss,app.kubernetes.io/component in (api,worker,web)"
DUPLICATES_SQL = """
SELECT (SELECT count(*) FROM (SELECT billing_account_id FROM billing_run_account
          WHERE run_id = '{run}' GROUP BY 1 HAVING count(*) > 1) o),
       (SELECT count(*) FROM (SELECT billing_account_id, bill_period FROM customer_bill
          WHERE billing_run_id = '{run}' GROUP BY 1, 2 HAVING count(*) > 1) b)
"""
# The reliability experiments of #790 (scripts/lab_reliability.py): the same phases,
# their disruption, preparation and undo there.
RELIABILITY = ("rollout", "rollback", "node-stop", "db-failover", "db-outage")
EXPERIMENTS = (
    "pod-kill",
    "drain",
    "worker-baseline",
    "worker-failover",
    "worker-coordinator-failover",
    "autoscale",
    *RELIABILITY,
)
# the billing experiments that kill the lock holder, and the one with the pool (#782)
FAILOVERS = ("worker-failover", "worker-coordinator-failover")
WITH_POOL = "worker-coordinator-failover"
SCALE = "billing-scale"  # not in EXPERIMENTS: no load, no phases (cmd_billing_scale)
SCALE_WORKERS = "1 2 4"
SCALE_DUMP = "seed100k-lab-settled-20261219"  # docs/lab-experiments.md
SCALE_RUN_TIMEOUT = 3 * 3600
REVIEW_SCALE = "review-scale"  # not in EXPERIMENTS either (cmd_review_scale, #783)
AUTOSCALE = "billing-autoscale"  # KEDA's scaling of the pool (lab_billing_autoscale.py, #784)
WORKER_MEMORY = "worker-memory"  # memory per worker pod and allocator variant (#683)
REVIEW_DIGEST = ROOT / "loadtest" / "review-digest.sql"
REVIEW_PASSES = ("lifecycle", "entitlements")
# The parts of the review digest the review decides. The messages of the date are reported,
# not compared: the wake-up's later prepaid-command step stops after its 60 s budget
# (COMMAND_BUDGET, #340), so how many renewals it tries, and the messages they cause,
# depend on the wall clock (measured on 20 December: 964, 1,479 and 1,225 messages with
# every other part equal).
REVIEW_OUTCOME = ("products", "attempts", "zero", "events")
WAKE_UP = re.compile(r"wake-up: Tick\(backed_off=False.*durations=(\{[^}]*\})")
REVIEWED = re.compile(
    r"(this billing worker|the coordinator) reviewed (\d+) accounts of the (\w+) pass"
)


# --- the k6 results ---------------------------------------------------------------------


@dataclass
class Requests:
    """k6's requests, from its CSV output: (time in s, group, duration in ms) and
    (time in s, group, failed); each failed request as (time in s, group, status, duration
    in ms), its HTTP status 0 when no response came (#790)."""

    durations: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    failed: list = field(default_factory=list)


def read_k6_csv(path):
    """The http_req_duration and http_req_failed rows of k6's gzipped CSV (unix_milli
    times); setup()'s own requests (group `setup`, or no group) are left out."""
    found = Requests()
    took = {}  # one request's samples share its time, group, URL and status
    with gzip.open(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            name = row["metric_name"]
            if name not in ("http_req_duration", "http_req_failed"):
                continue
            tags = dict(part.split("=", 1) for part in row["extra_tags"].split("&") if "=" in part)
            grp = tags.get("grp", "")
            if grp not in GROUPS:
                continue
            at = int(row["timestamp"]) / 1000
            value = float(row["metric_value"])
            key = (row["timestamp"], grp, row.get("url") or "", row.get("status") or "")
            if name == "http_req_duration":
                found.durations.append((at, grp, value))
                took[key] = value
            else:
                found.failures.append((at, grp, value >= 1))
                if value >= 1:
                    found.failed.append((at, grp, int(row.get("status") or 0), key))
    found.failed = [(at, grp, status, took.get(key)) for at, grp, status, key in found.failed]
    return found


def percentile(values, share):
    """The nearest-rank percentile of sorted `values` (loadtest/run.py's window_latency)."""
    return values[int(share * (len(values) - 1))] if values else None


def window_stats(requests, start, end):
    """Per group and in total: requests, failed, error rate, p95 and p99 in [start, end)."""
    durations, failures = {}, {}
    for at, grp, ms in requests.durations:
        if start <= at < end:
            durations.setdefault(grp, []).append(ms)
    for at, grp, failed in requests.failures:
        if start <= at < end:
            failures.setdefault(grp, []).append(failed)
    groups = {}
    for grp in GROUPS:
        values = sorted(durations.get(grp, []))
        flags = failures.get(grp, [])
        if not flags:
            continue
        groups[grp] = {
            "requests": len(flags),
            "failed": sum(flags),
            "error_rate": round(sum(flags) / len(flags), 5),
            "p95": round(percentile(values, 0.95), 1) if values else None,
            "p99": round(percentile(values, 0.99), 1) if values else None,
        }
    every = sorted(ms for values in durations.values() for ms in values)
    flags = [f for values in failures.values() for f in values]
    total = {
        "requests": len(flags),
        "failed": sum(flags),
        "error_rate": round(sum(flags) / len(flags), 5) if flags else None,
        "p95": round(percentile(every, 0.95), 1) if every else None,
        "p99": round(percentile(every, 0.99), 1) if every else None,
    }
    return {
        "start": iso(start),
        "end": iso(end),
        "seconds": round(end - start),
        "total": total,
        "groups": groups,
    }


def below(row, limit):
    """The share of failed requests is below `limit` (from the counts, not the rounded
    rate); never for no requests."""
    return row["requests"] > 0 and row["failed"] < limit * row["requests"]


def meets_targets(group):
    return (
        group["p95"] is not None
        and group["p95"] < P95
        and group["p99"] < P99
        and below(group, ERRORS)
    )


def normal_criteria(stats):
    """Normal operation: requests were measured, and every endpoint group met #281's
    targets (p95 < 1 s, p99 < 1.5 s, errors < 0.1 %)."""
    criteria = {"requests measured": stats["total"]["requests"] > 0}
    for grp, row in stats["groups"].items():
        criteria[f"{grp}: p95 < 1 s, p99 < 1.5 s, errors < 0.1 %"] = meets_targets(row)
    return criteria


def error_rate_below(stats, limit):
    return below(stats["total"], limit)


# --- the reconciliation -----------------------------------------------------------------


def reconcile_criteria(
    before, after, expect_digest, digest="digest equals the uninterrupted run's"
):
    """make reconcile after the experiment against before it: every check that passed
    before passes after, a check that failed before (a known finding, #797) has no more
    violations after, and with an expected digest the digest check passes (the criterion
    named `digest`)."""
    if after is None:
        return {"reconcile ran": False}
    earlier = {c["name"]: c for c in (before or {}).get("checks", [])}
    criteria = {}
    for check in after["checks"]:
        name = check["name"]
        old = earlier.get(name)
        if name == "billing_digest":
            if expect_digest:
                criteria[digest] = check["status"] == "pass"
            continue
        if old is None or old["status"] == "pass":
            criteria[f"{name} passes"] = check["status"] == "pass"
        else:
            criteria[f"{name}: no new violations (known, {old['violations']} before)"] = (
                check["violations"] <= old["violations"]
            )
    return criteria


# --- choices on the cluster ---------------------------------------------------------------


def choose_drain_node(nodes, pods):
    """The agent to drain: not a control-plane node, holding no database instance and no
    pod with a volume (mcp's local volume cannot move), and holding the most api, worker
    and web pods (an api pod first). None when no agent qualifies."""
    blocked = {p["node"] for p in pods if p["component"] in ("database", "mcp")}
    candidates = [n["name"] for n in nodes if not n["control_plane"] and n["name"] not in blocked]

    def weight(node):
        mine = [p for p in pods if p["node"] == node and p["component"] in ("api", "worker", "web")]
        return (any(p["component"] == "api" for p in mine), len(mine), node)

    ranked = sorted(candidates, key=weight, reverse=True)
    return ranked[0] if ranked and weight(ranked[0])[1] else None


def holder_pod(address, pods):
    """The worker pod whose address holds the billing lock, or None."""
    for pod in pods:
        if pod["component"] == "worker" and pod["ip"] == address:
            return pod["name"]
    return None


def run_date_to_bill(latest, today):
    """The first unbilled date after the latest daily run: the operator's catch-up of
    the gap a restored dataset leaves (docs/loadtest.md, billing-night)."""
    if latest is None:
        raise lab.LabError("no daily billing run in the database: restore a dataset first")
    day = latest + timedelta(days=1)
    if day >= today:
        raise lab.LabError(
            f"no unbilled date before today ({today}); the latest run is {latest}:"
            " make lab-restore NAME=seed100k"
        )
    return day


# --- the report ---------------------------------------------------------------------------


def iso(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")


def verdict(criteria):
    return all(value is True for value in criteria.values())


def phase_report(stats, criteria, facts=None):
    return {**stats, "facts": facts or {}, "criteria": criteria, "pass": verdict(criteria)}


def markdown(report):
    """The report as Markdown: the verdict, the environment, a table per phase."""
    lines = [
        f"# lab experiment {report['experiment']} ({report['started']})",
        "",
        f"Verdict: **{'PASS' if report['pass'] else 'FAIL'}**. {report['summary']}",
        "",
        "| Environment | |",
        "|---|---|",
    ]
    env = report["environment"]
    for key in ("revision", "images", "manifests_sha256", "dataset", "load", "k6_cpuset"):
        value = env.get(key)
        if isinstance(value, dict):
            value = ", ".join(f"{k} {v}" for k, v in value.items())
        lines.append(f"| {key} | {value} |")
    for name, phase in report["phases"].items():
        lines += ["", f"## {name}: {'pass' if phase['pass'] else 'FAIL'}", ""]
        if "start" in phase:
            total = phase["total"]
            lines.append(
                f"{phase['start']} to {phase['end']} ({phase['seconds']} s):"
                f" {total['requests']} requests, {total['failed']} failed."
            )
            lines.append("")
        if phase.get("groups"):
            lines += ["| Group | Requests | Failed | Errors | p95 ms | p99 ms |",
                      "|---|---|---|---|---|---|"]  # fmt: skip
            for grp, row in phase["groups"].items():
                lines.append(
                    f"| {grp} | {row['requests']} | {row['failed']} | {row['error_rate']:.3%} |"
                    f" {row['p95']} | {row['p99']} |"
                )
            lines.append("")
        if phase.get("facts"):
            lines += ["| Fact | Value |", "|---|---|"]
            lines += [f"| {key} | {value} |" for key, value in phase["facts"].items()]
            lines.append("")
        lines += ["| Criterion | Result |", "|---|---|"]
        lines += [
            f"| {key} | {'pass' if value is True else 'FAIL'} |"
            for key, value in phase["criteria"].items()
        ]
    if report.get("events"):
        lines += ["", "## Events", "", "| Time | Event |", "|---|---|"]
        lines += [f"| {e['t']} | {e['event']} |" for e in report["events"]]
    return "\n".join(lines) + "\n"


# --- the cluster ----------------------------------------------------------------------------


def kubectl(*args, **kwargs):
    return workloads.kubectl(*args, **kwargs)


def kube_json(*args):
    return json.loads(kubectl("-n", NAMESPACE, *args, "-o", "json").stdout)


def primary():
    name = kubectl(
        "-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "jsonpath={.status.currentPrimary}"
    ).stdout.strip()
    if not name:
        raise lab.LabError("the database has no primary: make lab-apply")
    return name


def psql(sql):
    """Rows of `sql`, run as the superuser in the database pod (as make lab-restore)."""
    out = kubectl(
        "-n", NAMESPACE, "exec", "-i", primary(), "-c", "postgres", "--",
        "psql", "-X", "-q", "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-d", "bss", "-f", "-",
        text_input=sql,
    ).stdout  # fmt: skip
    return [line.split("\t") for line in out.splitlines() if line]


def pods():
    """The bss pods: name, node, address, component (database for the instances), Ready,
    being deleted."""
    found = []
    for item in kube_json("get", "pods")["items"]:
        labels = item["metadata"].get("labels", {})
        component = labels.get("app.kubernetes.io/component")
        if "cnpg.io/cluster" in labels and "cnpg.io/jobRole" not in labels:
            component = "database"
        conditions = {c["type"]: c["status"] for c in item.get("status", {}).get("conditions", [])}
        found.append(
            {
                "name": item["metadata"]["name"],
                "node": item["spec"].get("nodeName"),
                "ip": item.get("status", {}).get("podIP"),
                "component": component,
                "ready": conditions.get("Ready") == "True",
                "deleting": "deletionTimestamp" in item["metadata"],
                "phase": item.get("status", {}).get("phase"),
            }
        )
    return found


def nodes():
    items = json.loads(kubectl("get", "nodes", "-o", "json").stdout)["items"]
    return [
        {
            "name": n["metadata"]["name"],
            "control_plane": "node-role.kubernetes.io/control-plane" in n["metadata"]["labels"],
        }
        for n in items
    ]


def deployments_ready(names=("api", "worker", "web")):
    """Every named Deployment has all its replicas updated and available."""
    for name in names:
        status = kube_json("get", "deployment", name)
        spec, st = status["spec"].get("replicas", 1), status.get("status", {})
        if st.get("availableReplicas", 0) < spec or st.get("updatedReplicas", 0) < spec:
            return False
    return True


def pool_ready():
    """The billing workers of the pool that are Ready (#782)."""
    status = kube_json("get", "deployment", "billing-worker").get("status", {})
    return int(status.get("readyReplicas", 0))


def wait_for(condition, timeout, what, every=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = condition()
        if result:
            return result
        time.sleep(every)
    raise lab.LabError(f"{what}: not within {timeout:.0f} s")


# --- the run ------------------------------------------------------------------------------


class Run:
    """One experiment's run: its directory, events, operators, tokens and k6."""

    def __init__(self, name):
        self.name = name
        self.stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        self.label = f"lab-{name}-{self.stamp}"
        self.dir = OUT / self.label
        self.dir.mkdir(parents=True)
        self.events = []
        self.users = []
        self.tokens, self.token_ids = [], []
        self.initial = secrets.token_urlsafe(24)
        self.password = secrets.token_urlsafe(24)
        self.prefix = f"lx-{self.stamp[-6:]}-{secrets.token_hex(2)}-"
        self.admin = f"{self.prefix}admin"
        self.k6 = f"lab-k6-{self.stamp.lower()}"
        self.samples = []
        self.stop_sampling = threading.Event()
        self.day = None  # the billing experiments' run date
        self.mult = PEAK_MULT
        self.secrets = [self.initial, self.password]  # never written to the run's files
        self.under_peak = {}  # the daily run's windows that must meet the targets (#806)
        self.judge = None  # a reliability experiment's judge of its failure window (#790)

    def event(self, text):
        now = time.time()
        self.events.append({"t": iso(now), "event": text})
        print(f"[{datetime.now():%H:%M:%S}] lab-experiment: {text}", flush=True)
        return now

    # --- operators and tokens ---

    def create_operators(self, operators=OPERATORS):
        """The admin and k6's operators, throwaway: created with the users CLI in an api pod,
        their first password changed through the UI's endpoints (a new user must), paced
        under the sign-in throttle. billing-scale needs the admin alone (`operators` 0)."""
        names = [(self.admin, "admin")] + [
            (f"{self.prefix}op-{i:02d}", "user") for i in range(1, operators + 1)
        ]
        for name, role in names:
            workloads.in_pod(
                "api", "python", "-m", "app.users", "create", name, "--role", role,
                text_input=self.initial + "\n",
            )  # fmt: skip
            self.users.append(name)
        for name, _ in names:
            workloads.first_password(name, self.initial, self.password)
            time.sleep(SIGN_IN_GAP)
        self.event(f"{len(names)} throwaway operators created")

    def create_tokens(self, count):
        for i in range(count):
            out = workloads.in_pod(
                "mcp", "python", "-m", "bss_mcp.tokens", "create", f"{self.prefix}{i}",
                "--scope", "read",
            )  # fmt: skip
            self.tokens.append(out.stdout.splitlines()[0].strip())
            self.secrets.append(self.tokens[-1])
            self.token_ids.append(re.search(r"id (\S+)", out.stderr).group(1))

    def clean_up(self):
        for token_id in self.token_ids:
            workloads.in_pod(
                "mcp", "python", "-m", "bss_mcp.tokens", "revoke", token_id, check=False
            )
        for name in self.users:
            workloads.in_pod("api", "python", "-m", "app.users", "disable", name, check=False)

    def admin_session(self):
        status, cookie = workloads.ui_request(
            "/internal/v1/session", {"username": self.admin, "password": self.password}
        )
        if status != 200 or not cookie:
            raise lab.LabError(f"the experiment's admin could not sign in ({status})")
        return cookie.split(";", 1)[0]

    # --- k6 ---

    def start_k6(self, scenario, extra=()):
        image = k6_image()
        env = {
            **os.environ,
            "LOADTEST_OPERATOR_PASSWORD": self.password,
            "LOADTEST_MCP_TOKENS": ",".join(self.tokens),
        }
        lab.run(k6_command(self, image, scenario, extra), env=env, capture=True)
        self.event(f"k6 {scenario} started (image {image.split('@')[0]}, cpuset {K6_CPUS})")

    def wait_k6_setup(self):
        def done():
            logs = lab.run(["docker", "logs", self.k6], capture=True, check=False)
            if "setup done" in logs.stdout + logs.stderr:
                return True
            state = lab.run(
                ["docker", "inspect", "-f", "{{.State.Running}}", self.k6], capture=True
            )
            if state.stdout.strip() != "true":
                raise lab.LabError(f"k6 ended during its setup: docker logs {self.k6}")
            return False

        wait_for(done, 300, "k6's setup", every=2)
        self.event("k6 setup done (operators signed in)")

    def stop_k6(self):
        """Stop k6 as Ctrl-C does (its summary is still written), keep its log, remove it;
        nothing when it is gone already."""
        if lab.run(["docker", "inspect", self.k6], capture=True, check=False).returncode:
            return
        lab.run(["docker", "kill", "--signal=INT", self.k6], capture=True, check=False)
        lab.run(["docker", "wait", self.k6], capture=True, check=False)
        logs = lab.run(["docker", "logs", self.k6], capture=True, check=False)
        (self.dir / "k6.log").write_text(logs.stdout + logs.stderr)
        lab.run(["docker", "rm", "-f", self.k6], capture=True, check=False)
        self.event("k6 stopped")

    def wait_k6_end(self, timeout):
        lab.run(
            ["timeout", str(int(timeout)), "docker", "wait", self.k6], capture=True, check=False
        )

    # --- samples ---

    def sample(self):
        """Every SAMPLE_SECONDS: the api autoscaler, the api pods and the database's
        client connections."""
        while not self.stop_sampling.is_set():
            try:
                hpa = kube_json("get", "hpa", "api")
                status = hpa.get("status", {})
                cpu = None
                for metric in status.get("currentMetrics") or []:
                    cpu = metric.get("resource", {}).get("current", {}).get("averageUtilization")
                connections = psql(
                    "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'"
                )
                self.samples.append(
                    {
                        "t": iso(time.time()),
                        "replicas": status.get("currentReplicas"),
                        "desired": status.get("desiredReplicas"),
                        "cpu_percent": cpu,
                        "api_ready": sum(
                            1 for p in pods() if p["component"] == "api" and p["ready"]
                        ),
                        "connections": int(connections[0][0]),
                    }
                )
            except (subprocess.CalledProcessError, lab.LabError, ValueError, KeyError) as error:
                self.samples.append({"t": iso(time.time()), "error": str(error)[:200]})
            self.stop_sampling.wait(SAMPLE_SECONDS)


def k6_image():
    """The k6 image of the load-test stack (compose.loadtest.yaml), pinned by digest."""
    compose = yaml.safe_load((ROOT / "compose.loadtest.yaml").read_text())
    return compose["services"]["lt-k6"]["image"]


def k6_command(run, image, scenario, extra=()):
    """docker run of k6 outside the cluster (K-16): its own cpuset and 2 GB, the host's
    network to reach the ingress; secrets by name only (the values are in the
    environment of the call)."""
    return [
        "docker", "run", "-d", "--name", run.k6, "--network", "host",
        "--add-host", f"{INGRESS_HOST}:127.0.0.1",
        "--cpuset-cpus", K6_CPUS, "--memory", "2g", "--memory-swap", "2g",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "-v", f"{ROOT / 'loadtest' / 'k6'}:/scripts:ro", "-v", f"{OUT}:/out",
        "-e", "LOADTEST_OPERATOR_PASSWORD", "-e", "LOADTEST_MCP_TOKENS",
        "-e", "K6_CSV_TIME_FORMAT=unix_milli",
        image, "run", "--quiet",
        "-e", f"SCENARIO={scenario}", "-e", f"RUN={run.label}", "-e", f"MULT={run.mult:g}",
        "-e", f"RUN_TAG={int(run.stamp[-6:])}", "-e", "DURATION=6h",
        "-e", f"BASE={BASE_URL}", "-e", f"MCP={BASE_URL}/mcp", "-e", "SHARED_ADDRESS=1",
        "-e", f"ADMIN_USER={run.admin}", "-e", f"OPERATOR_PREFIX={run.prefix}op-",
        *extra, "--out", f"csv=/out/{run.label}/k6.csv.gz", "/scripts/main.js",
    ]  # fmt: skip


def load_description(name, mult):
    scenario = "stress 1x, 2x, 3x, 5x" if name == "autoscale" else f"steady {mult:g}x"
    return f"k6 {scenario} (loadtest/k6/main.js) through the ingress, one client address"


def mcp_tokens(top_mult):
    """Service tokens enough to keep each under bss-mcp's 60 calls a minute (run.py)."""
    return max(1, -(-int(2.0 * top_mult * 60) // 40))


def environment(run, docs):
    """What the result depends on (portability rule 6, K-17)."""
    revision = workloads.git("rev-parse", "HEAD")
    dirty = bool(workloads.git("status", "--porcelain"))
    state = workloads.built_state()
    images = state["images"]
    for local, reference in images.items():
        manifests.set_image(docs, local, reference)
    rendered = json.dumps(docs, sort_keys=True).encode()
    dataset = psql(
        "SELECT max(run_date) FROM billing_run WHERE kind = 'daily';"
        "SELECT count(*) FROM billing_account;"
    )
    return {
        "revision": revision + ("-dirty" if dirty else ""),
        "images": {
            **{k.rsplit("/", 1)[-1]: v.rsplit("@", 1)[-1][:19] for k, v in images.items()},
            "built from": state["build"],
        },
        "manifests_sha256": hashlib.sha256(rendered).hexdigest()[:16],
        "dataset": {"latest daily run": dataset[0][0], "billing accounts": dataset[1][0]},
        "load": load_description(run.name, run.mult),
        "k6_cpuset": K6_CPUS,
        "nodes": nodes(),
        "pods": [{k: p[k] for k in ("name", "node", "component")} for p in pods()],
        "hpa": manifests.find(docs, "HorizontalPodAutoscaler", "api")["spec"],
        "budget": str(manifests.connection_budget(docs)),
    }


def reconcile(run, label, day=None, expect=None):
    """make reconcile through a port-forward of the database; the report, or None."""
    password = workloads.cluster_secret("bss-db-credentials", "password")
    run.secrets.append(password)
    host, port = DB_FORWARD
    known = set(OUT.glob("reconcile-*.json"))
    args = ["make", "--no-print-directory", "reconcile", "STACK=dev"]
    # always on the command line, as EXPECT below: make lab-bench-prepare's own DATE= (the
    # business date, #786) reaches this make through the environment and must not choose
    # the digest's run
    args.append(f"DATE={day}" if day else "DATE=")
    # always on the command line: make lab-experiment's own EXPECT= reaches this make through
    # MAKEFLAGS and the environment, and must not apply to the run before the experiment
    if expect:
        args.append(f"EXPECT={expect.relative_to(ROOT) if expect.is_relative_to(ROOT) else expect}")
    else:
        args.append("EXPECT=")
    with workloads.port_forward("bss-db-rw", port, target=5432, address=host):
        env = {k: v for k, v in os.environ.items() if k not in ("EXPECT", "DATE")}
        env["RECONCILE_URL"] = f"postgresql://bss:{password}@{host}:{port}/bss"
        result = subprocess.run(  # noqa: S603 - make with fixed arguments
            args, cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
    (run.dir / f"reconcile-{label}.txt").write_text(result.stdout + result.stderr)
    new = sorted(set(OUT.glob("reconcile-*.json")) - known)
    if not new:
        run.event(f"make reconcile ({label}) wrote no report (exit {result.returncode})")
        return None
    target = run.dir / f"reconcile-{label}.json"
    new[-1].replace(target)
    report = json.loads(target.read_text())
    run.event(f"make reconcile ({label}): {'passed' if report['passed'] else 'failed'}")
    return report


# --- the experiments ----------------------------------------------------------------------


def kill_api_pod(run):
    """pod-kill: one Ready api pod deleted with no grace period; recovery when a new api
    pod is Ready and the api is back at its count."""
    before = [p for p in pods() if p["component"] == "api" and p["ready"] and not p["deleting"]]
    victim = random.choice(before)  # noqa: S311 - not security
    names = {p["name"] for p in before}
    t0 = run.event(f"pod-kill: {victim['name']} on {victim['node']} killed (grace period 0)")
    kubectl(
        "-n", NAMESPACE, "delete", "pod", victim["name"], "--grace-period=0", "--force",
        "--wait=false",
    )  # fmt: skip

    def replaced():
        now = pods()
        fresh = [
            p for p in now if p["component"] == "api" and p["name"] not in names and p["ready"]
        ]
        ready = [p for p in now if p["component"] == "api" and p["ready"] and not p["deleting"]]
        return fresh[0] if fresh and len(ready) >= len(before) else None

    replacement = wait_for(replaced, 300, "pod-kill: a Ready replacement")
    t1 = run.event(f"pod-kill: {replacement['name']} Ready on {replacement['node']}")
    seconds = round(t1 - t0, 1)
    return (
        t0,
        t1,
        {
            "killed": victim["name"],
            "replacement": replacement["name"],
            "replacement Ready after (s)": seconds,
        },
        {"replacement Ready within 60 s": seconds <= REPLACEMENT_LIMIT},
    )


def drain_node(run):
    """drain: the api, worker and web pods of one agent evicted through the
    PodDisruptionBudgets; recovery when every one runs elsewhere and every Deployment is
    back at its count. The node is uncordoned afterwards."""
    node = choose_drain_node(nodes(), pods())
    if node is None:
        raise lab.LabError("no agent to drain: every one holds the database or mcp")
    moved = [
        p["name"]
        for p in pods()
        if p["node"] == node and p["component"] in ("api", "worker", "web")
    ]
    t0 = run.event(f"drain: {node} ({len(moved)} bss pods: {', '.join(moved)})")
    try:
        kubectl(
            "drain", node, f"--pod-selector={BSS_PODS}", "--ignore-daemonsets",
            "--delete-emptydir-data", "--timeout=600s",
        )  # fmt: skip
        drained = run.event(f"drain: {node} drained")

        def elsewhere():
            now = pods()
            left = [
                p for p in now if p["node"] == node and p["component"] in ("api", "worker", "web")
            ]
            return not left and deployments_ready()

        wait_for(elsewhere, 600, "drain: every pod running elsewhere", every=2)
        t1 = run.event("drain: every evicted pod replaced on another node")
    finally:
        kubectl("uncordon", node, check=False)
        run.event(f"drain: {node} uncordoned")
    placement = {p["name"]: p["node"] for p in pods() if p["component"] in ("api", "worker", "web")}
    return (
        t0,
        t1,
        {
            "node": node,
            "evicted": ", ".join(moved),
            "drain took (s)": round(drained - t0, 1),
            "all running elsewhere after (s)": round(t1 - t0, 1),
            "placement after": ", ".join(f"{k} {v}" for k, v in sorted(placement.items())),
        },
        {
            "every evicted pod running on another node": all(
                placement.get(n) != node for n in placement
            ),
        },
    )


def billing_run(day):
    rows = psql(
        "SELECT r.id, r.status, r.attempt, r.member_count, r.ok_count, r.failed_count,"
        " (SELECT count(*) FROM billing_run_account a WHERE a.run_id = r.id)"
        f" FROM billing_run r WHERE r.kind = 'daily' AND r.run_date = '{day}'"
    )
    if not rows:
        return None
    run_id, status, attempt, members, ok, failed, done = rows[0]
    return {
        "id": run_id,
        "status": status,
        "attempt": int(attempt),
        "members": int(members or 0),
        "ok": int(ok or 0),
        "failed": int(failed or 0),
        "done": int(done),
    }


def lock_address():
    rows = psql(
        "SELECT host(a.client_addr) FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
        f" WHERE l.locktype = 'advisory' AND l.objid = {OWNERSHIP[0]}"
        f" AND l.objsubid = {OWNERSHIP[1]} AND l.granted"
    )
    return rows[0][0] if rows else None


def settled(log):
    """A worker's log shows a whole wake-up of its own (not a back-off): after a restore,
    the first one bills nothing but renews and reviews the gap, and takes minutes, so a
    catch-up requested earlier would wait behind it."""
    return any('"msg": "wake-up: Tick(backed_off=False' in line for line in log.splitlines())


def business_today():
    """Today for the workers: the business date of measurement mode (the ConfigMap
    bss-loadtest's WORKER_FAKE_NOW, make lab-bench-prepare), else the system's date. A
    catch-up past the workers' date would never start (#824)."""
    found = kubectl(
        "-n", NAMESPACE, "get", "configmap", "bss-loadtest",
        "-o", "jsonpath={.data.WORKER_FAKE_NOW}", check=False,
    )  # fmt: skip
    pinned = (found.stdout or "").strip() if found.returncode == 0 else ""
    if pinned:
        return datetime.fromisoformat(pinned).astimezone(ZoneInfo(TZ)).date()
    return datetime.now(ZoneInfo(TZ)).date()


def keep_holder_log(run, label):
    """The lock holder's wake-ups and warnings (or every worker's, with no holder), kept in
    the run's directory when a wait on the worker times out (#824); the paths."""
    import lab_bench  # noqa: PLC0415 - it imports this module

    holder = holder_pod(lock_address(), pods())
    names = [holder] if holder else [p["name"] for p in pods() if p["component"] == "worker"]
    kept = []
    for name in names:
        log = kubectl("-n", NAMESPACE, "logs", name, "-c", "worker", check=False).stdout or ""
        kept.append(lab_bench.keep_log(run.dir, f"{label}-{name}.log", log))
    return kept


def wait_for_worker(run, condition, timeout, what, every=1.0):
    """wait_for on the worker's work; on a timeout the lock holder's log is kept and named."""
    try:
        return wait_for(condition, timeout, what, every)
    except lab.LabError as failure:
        try:
            kept = keep_holder_log(run, "timeout")
        except (lab.LabError, subprocess.SubprocessError, OSError) as reason:
            raise lab.LabError(f"{failure} (the worker's log not kept: {reason})") from None
        names = ", ".join(str(path.relative_to(ROOT)) for path in kept) or "no worker pod"
        raise lab.LabError(f"{failure}; the worker's log: {names}") from None


def worker_settled():
    holder = holder_pod(lock_address(), pods())
    if holder is None:
        return False
    # check=False: a pod just started or going away answers no logs yet, which is "not yet"
    return settled(kubectl("-n", NAMESPACE, "logs", holder, "-c", "worker", check=False).stdout)


def reviewed(log):
    """A worker's log shows the first wake-up's lifecycle review pass done (or a whole
    wake-up): the pass the billing pool helps with."""
    return settled(log) or "of the lifecycle pass" in log


def review_queue_empty():
    """No account waits for a review pass."""
    return psql("SELECT count(*) FROM review_queue")[0][0] == "0"


def billing_idle():
    """The first wake-up's review done, its queue empty and the billing pool back at 0:
    the 1x experiments measure the api without the billing work (#790). In the suite each
    starts from a fresh copy, whose first wake-up reviews the prepaid accounts with the
    pool for minutes; under it drain's first normal phase had 5 % errors and p95 2.9 s
    (the 1x peak during billing is #806). The rest of that wake-up, the day's prepaid
    commands one at a time for up to two hours, is not waited for: pod-kill met every
    target under it."""
    pool = kube_json("get", "deployment", "billing-worker").get("status", {})
    if int(pool.get("replicas") or 0):
        return False
    if (
        psql(
            "SELECT (SELECT count(*) FROM review_queue) + (SELECT count(*) FROM billing_run"
            " WHERE status = 'running')"
        )[0][0]
        != "0"
    ):
        return False
    holder = holder_pod(lock_address(), pods())
    return holder is not None and reviewed(
        kubectl("-n", NAMESPACE, "logs", holder, "-c", "worker", check=False).stdout
    )


def billing_experiment(run, kill, with_pool=False):
    """worker-baseline and the failovers: the operator's catch-up of the first unbilled
    date; with `kill`, the lock holder is killed when KILL_AT of the run is done; with
    `with_pool`, the accounts the billing workers bill while no coordinator holds the lock
    are counted (#782)."""
    latest = psql("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'")[0][0]
    day = run_date_to_bill(date.fromisoformat(latest) if latest else None, business_today())
    run.day = day
    cookie = run.admin_session()
    status, _ = catch_up(cookie, day)
    if status != 202:
        raise lab.LabError(f"the catch-up of {day} answered {status}")
    t_request = run.event(f"catch-up of {day} requested")
    state = wait_for_worker(
        run, lambda: billing_run(day), RUN_START_TIMEOUT, f"the run of {day} to start", every=2
    )
    started = run.event(f"run of {day} started: {state['members']} members")
    facts, criteria = {"run date": str(day), "members": state["members"]}, {}
    t0 = t_request
    if kill:
        wait_for(
            lambda: (s := billing_run(day)) and s["done"] >= KILL_AT * s["members"],
            3600, f"{KILL_AT:.0%} of the run", every=2,
        )  # fmt: skip
        address = lock_address()
        victim = holder_pod(address, pods())
        if victim is None:
            raise lab.LabError(f"no worker pod at the lock holder's address {address}")
        done = billing_run(day)["done"]
        t0 = run.event(f"worker-failover: {victim} (the lock holder) killed at {done} accounts")
        kubectl(
            "-n", NAMESPACE, "delete", "pod", victim, "--grace-period=0", "--force", "--wait=false"
        )
        holder = wait_for(
            lambda: (a := lock_address()) and a != address and holder_pod(a, pods()),
            600, "the standby to take the lock", every=1,
        )  # fmt: skip
        t_lock = run.event(f"worker-failover: {holder} holds the billing lock")
        if with_pool:
            gap = billing_run(day)["done"] - done
            run.event(f"worker-failover: {gap} accounts billed by the pool without a coordinator")
            facts["accounts billed while no coordinator held the lock"] = gap
            facts["billing workers"] = pool_ready()
            criteria["the billing workers kept billing while no coordinator held the lock"] = (
                gap > 0
            )
        facts.update(
            {
                "killed": victim,
                "accounts done at the kill": done,
                "new lock holder": holder,
                "lock taken after (s)": round(t_lock - t0, 1),
            }
        )
        criteria["another worker holds the lock within one wake-up"] = t_lock - t0 <= LOCK_LIMIT
    final = wait_for(
        lambda: (s := billing_run(day)) and s["status"] != "running" and s,
        6 * 3600, f"the run of {day} to end", every=5,
    )  # fmt: skip
    t1 = run.event(f"run of {day} {final['status']}: attempt {final['attempt']}, {final['ok']} ok,"
                   f" {final['failed']} failed")  # fmt: skip
    outcomes, bills = (int(v) for v in psql(DUPLICATES_SQL.format(run=final["id"]))[0])
    facts.update(
        {
            "run took (s)": round(t1 - t_request, 1),
            "status": final["status"],
            "attempt": final["attempt"],
            "accounts ok": final["ok"],
            "accounts failed": final["failed"],
            "accounts with two outcomes": outcomes,
            "accounts with two bills of one period": bills,
        }
    )
    criteria["the run completed"] = final["status"] == "completed" and final["failed"] == 0
    run.under_peak = daily_run_windows(started, t1, (t0, t_lock) if kill else None)
    window = {"no account billed twice": outcomes == 0 and bills == 0}
    if kill:
        criteria["the run was taken over"] = final["attempt"] > state["attempt"]
    return t0, t1, facts, criteria, window


def daily_run_windows(started, ended, takeover=None):
    """The parts of the daily run that must meet the targets under the 1x peak (#806): all
    of it, or, with the lock holder killed (`takeover`: the kill, the new holder), what is
    before the kill and after the takeover."""
    if takeover is None:
        return {"daily run": (started, ended)}
    killed, held = takeover
    return {
        "daily run (before the kill)": (started, killed),
        "daily run (after the takeover)": (held, ended),
    }


def catch_up(cookie, day):
    request = urllib.request.Request(  # noqa: S310 - the lab's fixed http URL
        f"{workloads.HTTP_URL}/internal/v1/billingRun/catchUp",
        data=json.dumps({"upTo": str(day)}).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "X-Bss-Request": "1", "Cookie": cookie},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def latest_baseline(day):
    """The reconciliation after the newest worker-baseline of `day`, or None."""
    for path in sorted(OUT.glob("lab-worker-baseline-*/reconcile-after.json"), reverse=True):
        report = json.loads(path.read_text())
        if (report.get("digest") or {}).get("date") == str(day):
            return path
    return None


# --- one experiment -----------------------------------------------------------------------


def failure_experiment(run, phase_seconds):
    """The three phases around one disruption under k6's steady load."""
    run.wait_k6_setup()
    time.sleep(WARMUP_SECONDS)
    before_start = time.time()
    time.sleep(phase_seconds)
    before_end = run.event("normal operation measured (before)")
    if run.name == "pod-kill":
        t0, t1, facts, criteria = kill_api_pod(run)
        window = {}
    elif run.name == "drain":
        t0, t1, facts, criteria = drain_node(run)
        window = {}
    elif run.name in RELIABILITY:
        import lab_reliability  # noqa: PLC0415 - it imports this module

        outcome = lab_reliability.EXPERIMENTS[run.name].disrupt(run)
        t0, t1, facts, criteria = outcome.t0, outcome.t1, outcome.facts, outcome.criteria
        window, run.judge = outcome.window, outcome.judge
    else:
        t0, t1, facts, criteria, window = billing_experiment(
            run, run.name in FAILOVERS, with_pool=run.name == WITH_POOL
        )
    failure_end = max(t1, t0 + FAILURE_FLOOR)
    time.sleep(max(0.0, failure_end - time.time()))
    after_start = time.time()
    time.sleep(phase_seconds)
    after_end = run.event("normal operation measured (after)")
    return (
        {
            "before": (before_start, before_end),
            "failure": (t0, failure_end),
            "after": (after_start, after_end),
        },
        facts,
        criteria,
        window,
    )


# The 1x experiments run with the api held at its autoscaler's maximum, the size the peak
# needs: from 2 pods, the autoscaler took about 80 s after k6's start to scale out and the
# in-flight bound answered 503s in the first normal phase meanwhile (#790). A plain scale
# does not hold: the autoscaler, remembering 5 idle minutes, took it back to 3. So its
# minimum is raised to its maximum for the run (Argo CD's sync held) and put back after.
# The billing experiments too (#806): their daily run is measured under the same peak.
BILLING = ("worker-baseline", *FAILOVERS)
AT_PEAK = ("pod-kill", "drain", *BILLING, *RELIABILITY)


def hpa_minimum(count):
    patch = json.dumps({"spec": {"minReplicas": count}})
    kubectl("-n", NAMESPACE, "patch", "hpa", "api", "--type=merge", "-p", patch)


def api_at_peak(run):
    """The api held at its autoscaler's maximum, every pod Ready; returns the minimum to
    put back."""
    spec = kube_json("get", "hpa", "api")["spec"]
    least, most = spec["minReplicas"], spec["maxReplicas"]
    hpa_minimum(most)
    wait_for(
        lambda: (
            kube_json("get", "deployment", "api").get("status", {}).get("readyReplicas") == most
        ),
        600,
        f"the api at {most} Ready pods",
        every=5,
    )
    run.event(f"api held at its autoscaler's maximum, {most} pods (the 1x peak's size)")
    return least


def at_minimum():
    """The api's autoscaler is at its minimum."""
    hpa = kube_json("get", "hpa", "api")
    return hpa.get("status", {}).get("currentReplicas") == hpa["spec"]["minReplicas"]


def autoscale_experiment(run):
    """k6's stress scenario, then the wait for the api to scale back in."""
    run.wait_k6_setup()
    start = time.time()
    steps = 4
    minutes = int(STRESS_STEP.rstrip("m"))
    run.wait_k6_end(steps * (minutes + 0.5) * 60 + 600)
    end = run.event("k6 stress ended")
    hpa = kube_json("get", "hpa", "api")["spec"]
    try:
        wait_for(at_minimum, SCALE_IN_TIMEOUT, "the api to scale back in", every=SAMPLE_SECONDS)
        run.event(f"api back at {hpa['minReplicas']} replicas")
    except lab.LabError as error:
        run.event(str(error))
    return start, end, hpa


def autoscale_report(samples, hpa, budget_limit):
    replicas = [s["replicas"] for s in samples if s.get("replicas") is not None]
    connections = [s["connections"] for s in samples if s.get("connections") is not None]
    facts = {
        "replicas min..max": f"{hpa['minReplicas']}..{hpa['maxReplicas']}",
        "most replicas seen": max(replicas, default=None),
        "replicas at the end": replicas[-1] if replicas else None,
        "most client connections": max(connections, default=None),
        "connection limit": budget_limit,
    }
    criteria = {
        "scaled out above the minimum": bool(replicas) and max(replicas) > hpa["minReplicas"],
        "never above the maximum": bool(replicas) and max(replicas) <= hpa["maxReplicas"],
        "back at the minimum": bool(replicas) and replicas[-1] == hpa["minReplicas"],
        "connections within the budget": bool(connections) and max(connections) <= budget_limit,
    }
    return facts, criteria


def leaked(directory, values):
    """Files of the run that hold one of `values`; deleted."""
    found = []
    for path in directory.iterdir():
        if not path.is_file():
            continue
        if path.suffix == ".gz":
            with gzip.open(path, "rt", errors="ignore") as stream:
                text = stream.read()
        else:
            text = path.read_text(errors="ignore")
        if any(value and value in text for value in values):
            found.append(path.name)
            path.unlink()
    return found


def strip_setup_data(path):
    """k6's summary holds setup()'s data, the operators' session cookies: drop it."""
    if path.exists():
        summary = json.loads(path.read_text())
        summary.pop("setup_data", None)
        path.write_text(json.dumps(summary, indent=1))


def scale_counts(text, most):
    """The worker counts of billing-scale: "1 2 4" -> [1, 2, 4], each from 1 to `most` (the
    coordinator plus pool_max_replicas billing workers)."""
    try:
        counts = [int(part) for part in text.split()]
    except ValueError:
        counts = []
    if not counts or any(n < 1 or n > most for n in counts):
        raise lab.LabError(f"WORKERS= counts from 1 to {most}, such as {SCALE_WORKERS!r}")
    return counts


def scale_pool(count):
    """The billing-worker Deployment at `count` replicas, all Ready: KEDA holds it there
    when it scales the pool (#784), otherwise it is scaled."""
    if not lab_autoscaling.pause(count):
        kubectl("-n", NAMESPACE, "scale", "deployment/billing-worker", f"--replicas={count}")
    wait_for(
        lambda: deployments_ready(("billing-worker",)) and pool_ready() == count,
        600, f"{count} billing workers Ready", every=2,
    )  # fmt: skip


def release_pool(count):
    """After a measurement: the pool back to KEDA, or without KEDA at `count`."""
    if not lab_autoscaling.resume():
        kubectl("-n", NAMESPACE, "scale", "deployment/billing-worker", f"--replicas={count}")


class RunWatch:
    """The daily run of `day` timed on the harness's clock, never by `billing_run`'s
    started_at and finished_at: the worker writes those on its own clock, which measurement
    mode pins (K-17), so their difference is 0 there (#880). Create it when the catch-up is
    requested, then call `observe` until it returns the ended run (`wait`), or follow the
    run on a thread (`start`, `close`) while the experiment does something else."""

    def __init__(self, day, every=2.0):
        self.day = day
        self.every = every
        self.requested = time.time()
        self.started = self.ended = None
        self.final = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._follow, daemon=True)

    def observe(self):
        """Read the run once: its last state when it has ended, else None."""
        state = billing_run(self.day)
        now = time.time()
        if state is None:
            return None
        self.started = self.started or now
        if state["status"] == "running":  # also a run started again after it had ended
            self.ended = self.final = None
        elif self.ended is None:
            self.ended, self.final = now, state
        return self.final

    def wait(self, timeout):
        return wait_for(self.observe, timeout, f"the run of {self.day} to end", self.every)

    @property
    def seconds(self):
        """From the run's first sight to its end, within `every` seconds."""
        return self.ended - self.started

    @property
    def seconds_from_request(self):
        """From the request to the end: with the wait for the worker's next wake-up."""
        return self.ended - self.requested

    def _follow(self):
        while not self.stop.is_set():
            try:
                self.observe()
            except Exception as error:  # noqa: BLE001 - read again: the run goes on
                print(f"lab-experiment: reading the run failed: {error}", flush=True)
            self.stop.wait(self.every)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.ident is not None:  # started
            self.thread.join(timeout=60)


def scale_markdown(report):
    lines = [
        f"# lab billing-scale ({report['started']})",
        "",
        f"Verdict: **{'PASS' if report['pass'] else 'FAIL'}**. {report['summary']}",
        "",
        f"Dump `{report['dump']}`, run date {report['day']}, revision"
        f" {report['environment'].get('revision')}.",
        "",
        "| Workers | Billing workers | Run (s) | Accounts | Accounts/s | Speed-up | Attempt"
        " | Reconcile | Digest |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in report["runs"]:
        lines.append(
            f"| {row['workers']} | {row['workers'] - 1} | {row['seconds']} | {row['members']} |"
            f" {row['per_second']} | {row['speedup']} | {row['attempt']} |"
            f" {'pass' if row['reconciled'] else 'FAIL'} |"
            f" {'equal' if row['digest_equal'] else 'DIFFERENT'} |"
        )
    return "\n".join(lines) + "\n"


def cmd_billing_scale():
    """billing-scale (#782): the same run of the same restored dataset at each worker
    count; the throughput, and the digest equal to the first count's."""
    workloads.require_cluster()
    docs = workloads.rendered({})
    counts = scale_counts(
        os.environ.get("WORKERS") or SCALE_WORKERS, manifests.pool_max_replicas(docs) + 1
    )
    dump = os.environ.get("DUMP") or SCALE_DUMP
    workloads.dump_path(dump)  # refused before anything changes when it is not there
    run = Run(SCALE)
    report = {"experiment": SCALE, "started": iso(time.time()), "dump": dump, "runs": []}
    report["environment"] = environment(run, docs)
    expect = None
    try:
        for count in counts:
            run.event(f"{count} workers: restoring {dump}")
            workloads.cmd_restore(dump)
            scale_pool(count - 1)
            run.event(f"{count} workers: the coordinator and {count - 1} billing workers Ready")
            wait_for(worker_settled, SETTLE_TIMEOUT, "the worker's first wake-up", every=15)
            before = reconcile(run, f"workers-{count}-before")
            run.users, run.token_ids = [], []
            run.create_operators(0)
            latest = psql("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'")[0][0]
            today = datetime.now(ZoneInfo(TZ)).date()
            day = run_date_to_bill(date.fromisoformat(latest) if latest else None, today)
            report["day"] = run.day = str(day)
            cookie = run.admin_session()
            watch = RunWatch(day)
            status, _ = catch_up(cookie, day)
            if status != 202:
                raise lab.LabError(f"the catch-up of {day} answered {status}")
            run.event(f"{count} workers: catch-up of {day} requested")
            final = watch.wait(SCALE_RUN_TIMEOUT)
            seconds, members = watch.seconds, final["members"]
            run.event(f"{count} workers: run of {day} {final['status']} in {seconds:.0f} s")
            run.clean_up()
            after = reconcile(run, f"workers-{count}", day, expect)
            criteria = reconcile_criteria(before, after, expect is not None)
            digest = criteria.pop("digest equals the uninterrupted run's", expect is None)
            if expect is None:
                expect = run.dir / f"reconcile-workers-{count}.json"
            first = report["runs"][0]["seconds"] if report["runs"] else seconds
            report["runs"].append(
                {
                    "workers": count,
                    "status": final["status"],
                    "attempt": final["attempt"],
                    "seconds": round(seconds, 1),
                    "seconds_from_request": round(watch.seconds_from_request, 1),
                    "members": members,
                    "ok": final["ok"],
                    "per_second": round(members / seconds, 1) if seconds else None,
                    "speedup": round(first / seconds, 2) if seconds else None,
                    # as the experiments judge it: what passed before passes, a known
                    # finding (#797) grows no more
                    "reconciled": all(criteria.values()),
                    "digest_equal": digest is True,
                }
            )
    finally:
        run.clean_up()
        release_pool(1)
    report["ended"] = iso(time.time())
    report["events"] = run.events
    report["pass"] = all(
        r["status"] == "completed" and r["reconciled"] and r["digest_equal"] for r in report["runs"]
    )
    report["summary"] = (
        "every run completed, reconciled, with the first run's digest."
        if report["pass"]
        else "a run did not complete, reconcile or match the first run's digest."
    )
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(scale_markdown(report))
    secrets_found = leaked(run.dir, run.secrets)
    if secrets_found:
        raise lab.LabError(f"a secret was in {secrets_found}; those files were deleted")
    print(scale_markdown(report))
    print(f"lab-experiment: report {run.dir / 'report.md'}")
    return 0 if report["pass"] else 1


def wake_up_durations(log):
    """The step durations of the first whole wake-up in a worker's log (#704), or None."""
    for line in log.splitlines():
        found = WAKE_UP.search(line)
        if found:
            return {
                name: float(seconds)
                for name, seconds in re.findall(r"'(\w+)': ([0-9.]+)", found.group(1))
            }
    return None


def reviewed_counts(log):
    """The accounts per pass each drainer logged in `log`: {(who, pass): accounts}."""
    counts = {}
    for who, n, name in REVIEWED.findall(log):
        key = ("pool" if who == "this billing worker" else "coordinator", name)
        counts[key] = counts.get(key, 0) + int(n)
    return counts


def review_digest(day):
    """The review digest of the business date `day` (loadtest/review-digest.sql)."""
    sql = REVIEW_DIGEST.read_text().replace(":'day'", f"'{day}'").replace(":'tz'", f"'{TZ}'")
    return {name: [int(count), md5] for name, count, md5 in psql(sql)}


def component_logs(component):
    """The logs of every pod of a component, joined."""
    return "\n".join(
        kubectl("-n", NAMESPACE, "logs", p["name"], "--all-containers", check=False).stdout
        for p in pods()
        if p["component"] == component
    )


def review_result(run, label):
    """The full review the worker's first whole wake-up did: its business date, the step
    durations, the review passes' seconds, the accounts each drainer reviewed and the review
    digest. The workers' logs are kept as worker-logs-<label>.txt."""
    holder = holder_pod(lock_address(), pods())
    durations = wake_up_durations(kubectl("-n", NAMESPACE, "logs", holder, "-c", "worker").stdout)
    if durations is None:
        raise lab.LabError(f"no wake-up line with durations in {holder}'s log")
    (day,) = psql("SELECT swept_on FROM account_review_sweep")[0]
    logs = component_logs("worker") + "\n" + component_logs("billing-worker")
    (run.dir / f"worker-logs-{label}.txt").write_text(logs)
    shares = reviewed_counts(logs)
    return {
        "day": day,
        "durations": durations,
        "review": round(sum(durations.get(name, 0.0) for name in REVIEW_PASSES), 1),
        "accounts": {
            name: {who: shares.get((who, name), 0) for who in ("coordinator", "pool")}
            for name in REVIEW_PASSES
        },
        "digest": review_digest(day),
    }


def review_markdown(report):
    lines = [
        f"# lab review-scale ({report['started']})",
        "",
        f"Verdict: **{'PASS' if report['pass'] else 'FAIL'}**. {report['summary']}",
        "",
        f"Dump `{report['dump']}`, business date {report.get('day')}, revision"
        f" {report['environment'].get('revision')}.",
        "",
        "| Workers | Billing workers | Lifecycle (s) | Entitlements (s) | Review (s) | Speed-up"
        " | Accounts (coordinator / pool) | Wake-up (s) | Messages | Reconcile | Digest |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in report["runs"]:
        accounts = " ".join(
            f"{name} {row['accounts'][name]['coordinator']} / {row['accounts'][name]['pool']}"
            for name in REVIEW_PASSES
        )
        lines.append(
            f"| {row['workers']} | {row['workers'] - 1} | {row['lifecycle']} |"
            f" {row['entitlements']} | {row['review']} | {row['speedup']} | {accounts} |"
            f" {row['wake_up']} | {row.get('messages')} |"
            f" {'pass' if row['reconciled'] else 'FAIL'} |"
            f" {'equal' if row['digest_equal'] else 'DIFFERENT'} |"
        )
    return "\n".join(lines) + "\n"


def cmd_review_scale():
    """review-scale (#783): the full prepaid review of the same restored dataset at each
    worker count; the passes' times, and the digest equal to the first count's."""
    workloads.require_cluster()
    docs = workloads.rendered({})
    counts = scale_counts(
        os.environ.get("WORKERS") or SCALE_WORKERS, manifests.pool_max_replicas(docs) + 1
    )
    dump = os.environ.get("DUMP") or SCALE_DUMP
    workloads.dump_path(dump)  # refused before anything changes when it is not there
    run = Run(REVIEW_SCALE)
    report = {"experiment": REVIEW_SCALE, "started": iso(time.time()), "dump": dump, "runs": []}
    report["environment"] = environment(run, docs)
    worker_replicas = manifests.find(docs, "Deployment", "worker")["spec"]["replicas"]
    first_digest = None
    try:
        for count in counts:
            run.event(f"{count} workers: restoring {dump}, the worker held at 0")
            workloads.cmd_restore(dump, held=("worker",))
            scale_pool(count - 1)
            before = reconcile(run, f"workers-{count}-before")
            run.event(f"{count} workers: {count - 1} billing workers Ready; starting the worker")
            kubectl("-n", NAMESPACE, "scale", "deployment/worker", f"--replicas={worker_replicas}")
            wait_for(worker_settled, SETTLE_TIMEOUT, "the worker's first wake-up", every=15)
            found = review_result(run, str(count))
            report["day"] = run.day = found["day"]
            durations, digest, seconds = found["durations"], found["digest"], found["review"]
            run.event(
                f"{count} workers: lifecycle {durations.get('lifecycle')} s, entitlements"
                f" {durations.get('entitlements')} s, wake-up {sum(durations.values()):.0f} s"
            )
            after = reconcile(run, f"workers-{count}")
            criteria = reconcile_criteria(before, after, False)
            if first_digest is None:
                first_digest = digest
            first = report["runs"][0]["review"] if report["runs"] else seconds
            report["runs"].append(
                {
                    "workers": count,
                    "lifecycle": durations.get("lifecycle"),
                    "entitlements": durations.get("entitlements"),
                    "review": seconds,
                    "speedup": round(first / seconds, 2) if seconds else None,
                    "wake_up": round(sum(durations.values()), 1),
                    "durations": durations,
                    "accounts": found["accounts"],
                    "digest": digest,
                    "reconciled": all(criteria.values()),
                    "digest_equal": all(
                        digest.get(part) == first_digest.get(part) for part in REVIEW_OUTCOME
                    ),
                    "messages": digest.get("messages", [None])[0],
                }
            )
    finally:
        run.clean_up()
        kubectl("-n", NAMESPACE, "scale", "deployment/worker", f"--replicas={worker_replicas}")
        release_pool(1)
    report["ended"] = iso(time.time())
    report["events"] = run.events
    report["pass"] = all(r["reconciled"] and r["digest_equal"] for r in report["runs"])
    report["summary"] = (
        "every review reconciled, with the first review's digest."
        if report["pass"]
        else "a review did not reconcile or match the first review's digest."
    )
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(review_markdown(report))
    secrets_found = leaked(run.dir, run.secrets)
    if secrets_found:
        raise lab.LabError(f"a secret was in {secrets_found}; those files were deleted")
    print(review_markdown(report))
    print(f"lab-experiment: report {run.dir / 'report.md'}")
    return 0 if report["pass"] else 1


def cmd_experiment(name):
    if name == SCALE:
        return cmd_billing_scale()
    if name == REVIEW_SCALE:
        return cmd_review_scale()
    if name == AUTOSCALE:
        import lab_billing_autoscale  # noqa: PLC0415 - it imports this module

        return lab_billing_autoscale.cmd_billing_autoscale()
    if name == WORKER_MEMORY:
        import lab_worker_memory  # noqa: PLC0415 - it imports this module

        return lab_worker_memory.cmd_worker_memory()
    if name not in EXPERIMENTS:
        raise lab.LabError(
            "NAME= one of"
            f" {', '.join((*EXPERIMENTS, SCALE, REVIEW_SCALE, AUTOSCALE, WORKER_MEMORY))}"
        )
    workloads.require_cluster()
    phase_seconds = int(os.environ.get("PHASE_SECONDS") or PHASE_SECONDS)
    expect = os.environ.get("EXPECT") or None
    docs = workloads.rendered({})
    budget = manifests.connection_budget(docs)
    if not deployments_ready(("api", "worker", "web", "mcp")):
        raise lab.LabError("the workloads are not all available: make lab-apply")
    if (
        name == WITH_POOL
        and lab_autoscaling.scaled_object() is None
        and (not deployments_ready(("billing-worker",)) or pool_ready() < 1)
    ):
        raise lab.LabError(
            "no billing worker is Ready and KEDA does not scale the pool:"
            " kubectl scale deployment/billing-worker --replicas=1"
        )
    reliability = least = None
    if name in AT_PEAK:
        import lab_reliability  # noqa: PLC0415 - it imports this module

        reliability = lab_reliability.EXPERIMENTS.get(name)
    run = Run(name)
    report = {"experiment": name, "started": iso(time.time())}
    report["environment"] = environment(run, docs)
    (run.dir / "data.json").write_text(psql((ROOT / "loadtest" / "k6-data.sql").read_text())[0][0])
    sampler = threading.Thread(target=run.sample, daemon=True)
    try:
        if name.startswith("worker-"):
            wait_for_worker(
                run, worker_settled, SETTLE_TIMEOUT, "the worker's first wake-up", every=15
            )
            run.event("the billing worker has ended a wake-up (settled after the restore)")
        elif name in AT_PEAK:
            wait_for_worker(
                run, billing_idle, SETTLE_TIMEOUT, "the billing work after the restore", every=15
            )
            run.event("the first wake-up's review done and the billing pool idle")
        before = reconcile(run, "before")
        if name in AT_PEAK:
            # what they change (the autoscaler, the Cluster, a policy, an Application) Argo
            # CD would heal
            lab_reliability.hold_sync()
            lab_reliability.ignore_minimum(True)
            least = api_at_peak(run)
        if reliability and reliability.prepare:
            reliability.prepare(run)
        run.create_operators()
        run.create_tokens(mcp_tokens(5 if name == "autoscale" else 1))
        sampler.start()
        if name == "autoscale":
            wait_for(at_minimum, SCALE_IN_TIMEOUT, "the api at its minimum", every=SAMPLE_SECONDS)
            run.event("api at its minimum")
            run.start_k6("stress", ["-e", f"STEP={STRESS_STEP}"])
            start, end, hpa = autoscale_experiment(run)
            run.stop_k6()
        else:
            run.start_k6("steady")
            windows, facts, criteria, window_criteria = failure_experiment(run, phase_seconds)
            run.stop_k6()
    finally:
        run.stop_sampling.set()
        run.stop_k6()
        try:
            if reliability and reliability.undo:
                reliability.undo(run)
        finally:
            if name in AT_PEAK:
                lab_reliability.ignore_minimum(False)
            if least is not None:
                hpa_minimum(least)
                run.event(f"the api's autoscaler minimum back at {least}")
            run.clean_up()
    (run.dir / "samples.jsonl").write_text("".join(json.dumps(s) + "\n" for s in run.samples))
    strip_setup_data(run.dir / "k6-summary.json")
    expect_path = None
    digest_label = "digest equals the uninterrupted run's"
    if name in FAILOVERS:
        expect_path = Path(expect) if expect else latest_baseline(run.day)
        if expect_path is None:
            run.event(f"no worker-baseline of {run.day} to compare with: EXPECT=")
    elif reliability and reliability.digest_unchanged and before:
        # the database experiments: the digest of the latest daily run as before (#790)
        expect_path, digest_label = run.dir / "reconcile-before.json", "digest unchanged"
        run.day = (before.get("digest") or {}).get("date")
    after = reconcile(run, "after", run.day, expect_path)
    requests = read_k6_csv(run.dir / "k6.csv.gz")
    phases = {}
    if name == "autoscale":
        stats = window_stats(requests, start, end)
        facts, criteria = autoscale_report(run.samples, hpa, budget.limit)
        phases["stress"] = phase_report(stats, {}, {"steps": "1x, 2x, 3x, 5x", "step": STRESS_STEP})
        phases["stress"]["pass"] = True  # a ceiling to find, not a verdict (loadtest/run.py)
        phases["autoscaling"] = phase_report({}, criteria, facts)
    else:
        failure_stats = window_stats(requests, *windows["failure"])
        if name == "pod-kill":
            window_criteria = {"errors below 0.1 %": error_rate_below(failure_stats, ERRORS)}
        elif name == "drain":
            window_criteria = {
                "no failed request": failure_stats["total"]["requests"] > 0
                and failure_stats["total"]["failed"] == 0
            }
        window_facts = {}
        if run.judge is not None:
            judged, window_facts = run.judge(failure_stats, requests)
            window_criteria = {**window_criteria, **judged}
        before_stats = window_stats(requests, *windows["before"])
        after_stats = window_stats(requests, *windows["after"])
        phases["normal (before)"] = phase_report(before_stats, normal_criteria(before_stats))
        for label, window in run.under_peak.items():
            stats = window_stats(requests, *window)
            phases[label] = phase_report(stats, normal_criteria(stats))
        phases["failure window"] = phase_report(failure_stats, window_criteria, window_facts)
        phases["recovery"] = phase_report({}, criteria, facts)
        phases["normal (after)"] = phase_report(after_stats, normal_criteria(after_stats))
    reconciled = reconcile_criteria(before, after, expect_path is not None, digest_label)
    phases["reconciliation"] = phase_report(
        {},
        reconciled,
        {
            "before": "passed" if before and before["passed"] else "failed",
            "after": "passed" if after and after["passed"] else "failed",
            **({"expected digest": str(expect_path)} if expect_path else {}),
        },
    )
    report["phases"] = phases
    report["events"] = run.events
    report["samples"] = run.samples
    report["ended"] = iso(time.time())
    report["pass"] = all(p["pass"] for p in phases.values())
    report["summary"] = summary(name, phases)
    (run.dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    (run.dir / "report.md").write_text(markdown(report))
    secrets_found = leaked(run.dir, run.secrets)
    if secrets_found:
        raise lab.LabError(f"a secret was in {secrets_found}; those files were deleted")
    print(markdown(report))
    print(f"lab-experiment: report {run.dir / 'report.md'}")
    return 0 if report["pass"] else 1


def summary(name, phases):
    failed = [f"{phase}: {key}" for phase, p in phases.items()
              for key, value in p["criteria"].items() if value is not True]  # fmt: skip
    if not failed:
        return f"{name}: every criterion of every phase passed."
    return f"{name}: failed {'; '.join(failed)}."
