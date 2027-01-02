"""lab_bench.py: measurement mode on the lab (K-17, #786).

Usage: lab_bench.py prepare | release
  (make lab-bench-prepare DATASET=10k|100k DATE=YYYY-MM-DD [DUMP=] [REVISION=<commit>]
   [FRESH=1] [SETTLED=1]; make lab-bench-release [DROP_TEMPLATES=1])

- prepare: on a lab Argo CD manages (make lab-gitops), one controlled run's start:
  1. the business date: the ConfigMap bss-loadtest (WORKER_FAKE_NOW, the daily run's time
     plus one minute on DATE in the billing time zone, as make loadtest-billing-run pins
     it) is written in the cluster;
  2. the pin: the root Application at a commit SHA (REVISION=, else the one Argo CD has
     synced), with the loadtest component on (APP_ENV=test, WORKER_FAKE_NOW, K-04); once
     every Application is Synced and Healthy, automated sync is paused for all of them;
  3. the manifests' hash: the pinned commit's deploy/ (git archive) rendered as Argo CD
     renders it, with the deployed digests;
  4. the run database: the workloads with a database session stopped (KEDA held at 0), the
     template bench_<dataset> restored from the dataset's dump and frozen the first time
     (or again with FRESH=1, or when the dump changed), then the database bss dropped and
     created from it (CREATE DATABASE ... TEMPLATE ... STRATEGY FILE_COPY, timed) and
     migrated by the pinned commit's migration Job; with SETTLED=1 (#824) from the
     settled template bench_<dataset>_<date> instead: a copy of the dataset's template
     on which the workers, on DATE, ran until a wake-up found nothing left to do (the
     first wake-up on the day after the dump renews every prepaid account, about two hours
     at 100k), then frozen; kept while the dataset's template, DATE and the bss image are
     the same;
  5. the start state: the rows of every table (loadtest/bench-state.sql) and make
     reconcile's checks and billing digest, before any workload starts;
  6. the workloads started again at their counts (KEDA given the pool back), the worker's
     clock checked in a pod, and the run manifest written to
     loadtest/out/bench-lab-<dataset>-<time>/manifest.json (loadtest/bench.py's format).
  A second prepare repeats the copy from the same template: the start state is the same.
- release: the root Application back at the revision it followed before the first prepare
  (master by default), the loadtest component off, automated sync on; the ConfigMap
  removed once every Application is back. The templates stay for the next prepare
  (DROP_TEMPLATES=1 drops them); the database stays the copy, on the system clock.

Decisions: docs/decisions/platform.md (K-17). Guide: docs/lab.md ("Measurement mode").
"""

# The SQL takes only validated names and parsed dates.
# ruff: noqa: S608

import ast
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import lab
import lab_autoscaling
import lab_gitops as gitops
import lab_manifests as manifests
import lab_traces
import lab_workloads as workloads

sys.path.insert(0, str(lab.ROOT))
from loadtest import bench  # noqa: E402 - the repository root on the path first

NAMESPACE = workloads.NAMESPACE
CONFIGMAP = "bss-loadtest"  # the business date (deploy/k8s/components/loadtest)
STATE = lab.DATA_HOME / "bss" / "lab" / "bench.json"  # the pin in place, for release
SHA = re.compile(r"[0-9a-f]{40}")
DATABASE = "bss"  # the run database the workloads use (deploy/k8s/base/database.yaml)
OWNER = "bss"
COMPONENT = "../../k8s/components/loadtest"  # as the Application bss names it
K3D_NODES = "k3d-bss-lab-"  # the node containers' name prefix
SETTLE_TIMEOUT = 4 * 3600  # SETTLED=1: the first wake-ups of a copy on the business date
SETTLE_POLL = 60  # a settle reads the lock holder's whole log (a line per prepaid command)
QUIET_SECONDS = 30.0  # a settled wake-up's per-account review passes, together
REVIEW_PASSES = ("lifecycle", "entitlements", "notifications")  # the passes the marks drive
WAKE_UP = re.compile(r"wake-up: Tick\((?P<tick>.*)\)$")


def kubectl(*args, check=True, text_input=None):
    return workloads.kubectl(*args, check=check, text_input=text_input)


# --- the pin ---------------------------------------------------------------------------------


def pinned_revision(environ, root):
    """The commit to pin: REVISION= (a full commit SHA), else the one the root Application
    has synced."""
    wanted = (environ.get("REVISION") or "").strip()
    if wanted:
        if not SHA.fullmatch(wanted):
            raise lab.LabError(f"REVISION={wanted!r}: a measurement pins a full commit SHA")
        return wanted
    synced = root.get("status", {}).get("sync", {}).get("revision", "")
    if not SHA.fullmatch(synced or ""):
        raise lab.LabError("the root Application has synced no commit yet: make lab-gitops")
    return synced


def pin_patch(revision, loadtest=True):
    """The root Application's merge patch: every Application at `revision`, the loadtest
    component on or off, automated sync on (so the children take the change)."""
    return {
        "spec": {
            "source": {
                "targetRevision": revision,
                "helm": {"valuesObject": {"revision": revision, "loadtest": loadtest}},
            },
            "syncPolicy": {"automated": dict(gitops.AUTOMATED)},
        }
    }


def patch_root(patch):
    kubectl(
        "-n", gitops.NAMESPACE, "patch", "applications.argoproj.io", gitops.ROOT_APP,
        "--type", "merge", "-p", json.dumps(patch),
    )  # fmt: skip


def pin_findings(apps, revision):
    """What is wrong with the pin once the Applications settled: bss not at the commit, or
    without the loadtest component."""
    found = []
    for name in ("bss", "bss-database"):
        synced = apps.get(name, {}).get("status", {}).get("sync", {}).get("revision")
        if synced != revision:
            found.append(f"{name} synced {synced}, not {revision}")
    source = apps.get("bss", {}).get("spec", {}).get("source", {})
    if COMPONENT not in source.get("kustomize", {}).get("components", []):
        found.append("bss has no loadtest component")
    return found


def configmap(fake_now):
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": CONFIGMAP,
            "namespace": NAMESPACE,
            "labels": {
                "app.kubernetes.io/part-of": "bss",
                "app.kubernetes.io/component": "loadtest",
            },
        },
        "data": {bench.CLOCK: fake_now},
    }


def ensure_commit(revision):
    """The pinned commit in the local clone (fetched from origin when missing): its deploy/
    is rendered for the hash."""
    probe = ["git", "-C", str(lab.ROOT), "cat-file", "-e", f"{revision}^{{commit}}"]
    if subprocess.run(probe, capture_output=True, check=False).returncode:  # noqa: S603
        workloads.git("fetch", "--quiet", "origin")
        if subprocess.run(probe, capture_output=True, check=False).returncode:  # noqa: S603
            raise lab.LabError(f"commit {revision} is not in this clone or on origin")


def git_archive(revision):
    """deploy/ of the commit `revision`, as a tar archive."""
    return subprocess.run(  # noqa: S603 - git with fixed arguments
        ["git", "-C", str(lab.ROOT), "archive", "--format=tar", revision, "deploy"],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout


def pinned_docs(revision, images, kustomize, tracing=None):
    """The pinned commit's manifests as the Applications render them: the `local` overlay
    with the loadtest component, the monitoring and autoscaling kustomizations, the images
    by digest; with the tracing component when `tracing` is its share (#938)."""
    archive = git_archive(revision)
    with tempfile.TemporaryDirectory(prefix="bss-lab-bench-") as temporary:
        root = Path(temporary)
        (root / "deploy.tar").write_bytes(archive)
        with tarfile.open(root / "deploy.tar") as tar:
            tar.extractall(root, filter="data")
        k8s = root / "deploy" / "k8s"
        components = [k8s / "components" / "loadtest"]
        if tracing:
            components.append(k8s / "components" / "tracing")
        docs = manifests.render_with(k8s / "overlays" / "local", components, kustomize)
        for name in ("monitoring", "autoscaling"):
            docs += manifests.render(k8s / name, kustomize)
    for local, reference in images.items():
        manifests.set_image(docs, local, reference)
    return docs


def manifests_sha256(docs):
    ordered = sorted(
        docs, key=lambda d: (d["kind"], d["metadata"].get("namespace", ""), d["metadata"]["name"])
    )
    return bench.canonical_sha256(ordered)


# --- the database ------------------------------------------------------------------------------


def primary():
    name = kubectl(
        "-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "jsonpath={.status.currentPrimary}"
    ).stdout.strip()
    if not name:
        raise lab.LabError("the database has no primary: make lab-gitops")
    return name


def psql(pod, sql, database="postgres"):
    """psql as postgres in the primary: rows split on tabs."""
    out = kubectl(
        "-n", NAMESPACE, "exec", "-i", pod, "-c", "postgres", "--",
        "psql", "-X", "-q", "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-d", database, "-f", "-",
        text_input=sql,
    ).stdout  # fmt: skip
    return [line.split("\t") for line in out.splitlines() if line]


def replica_counts():
    """{Deployment: replicas} of the workloads with a database session."""
    listed = json.loads(
        kubectl(
            "-n", NAMESPACE, "get", "deployment", "-l", workloads.DATABASE_USERS, "-o", "json"
        ).stdout
    )
    return {d["metadata"]["name"]: d["spec"].get("replicas", 1) for d in listed["items"]}


def stop_database_users():
    """Every workload with a database session at 0 (KEDA holds the pool there); their
    counts before, and whether KEDA scales the pool."""
    counts = replica_counts()
    keda = lab_autoscaling.pause(0)
    kubectl("-n", NAMESPACE, "scale", "deployment", "-l", workloads.DATABASE_USERS, "--replicas=0")
    kubectl(
        "-n", NAMESPACE, "wait", "--for=delete", "pod", "-l", workloads.DATABASE_USERS,
        "--timeout=180s", check=False,
    )  # fmt: skip
    return counts, keda


def start_database_users(counts, keda):
    """The workloads back at their counts; KEDA gets the pool back."""
    for name, count in sorted(counts.items()):
        if name == lab_autoscaling.POOL and keda:
            continue
        kubectl("-n", NAMESPACE, "scale", f"deployment/{name}", f"--replicas={count}")
    if keda:
        lab_autoscaling.resume()
    for name, count in sorted(counts.items()):
        if count and not (name == lab_autoscaling.POOL and keda):
            kubectl("-n", NAMESPACE, "rollout", "status", f"deployment/{name}", "--timeout=600s")


def restore_into_database(pod, dump_path):
    with dump_path.open("rb") as stream:
        kubectl_binary = [lab.tool("kubectl"), "--kubeconfig", str(lab.KUBECONFIG)]
        subprocess.run(  # noqa: S603 - the lab's kubectl and fixed arguments
            [*kubectl_binary, "-n", NAMESPACE, "exec", "-i", pod, "-c", "postgres", "--",
             "bash", "-c", workloads.RESTORE_SCRIPT],
            stdin=stream, check=True,
        )  # fmt: skip


def ensure_template(pod, dataset, dump, dump_path, dump_sha, jobs, fresh):
    """The dataset's template, frozen from this dump: kept when it is, else restored into
    bss from the dump, migrated and frozen."""
    template = bench.template_name(dataset)
    rows = psql(pod, bench.TEMPLATE_SQL.format(name=template))
    comment = rows[0][0] if rows and rows[0] else ""
    if rows and not fresh and bench.template_usable(comment, dump, dump_sha):
        print(f"lab-bench-prepare: template {template} (frozen from {dump}) kept")
        return bench.parse_comment(comment)
    if rows:
        print(f"lab-bench-prepare: template {template} dropped (another dump, or FRESH=1)")
        psql(pod, bench.drop_template_sql(template))
    print(f"lab-bench-prepare: restoring {dump_path.name} into {DATABASE} for the template")
    started = time.monotonic()
    restore_into_database(pod, dump_path)
    workloads.migrate(jobs)
    restore = round(time.monotonic() - started, 1)
    identity = bench.template_identity(
        dataset, dump, dump_sha, datetime.now(UTC).isoformat(timespec="seconds"), restore
    )
    psql(pod, bench.freeze_sql(DATABASE, template, json.dumps(identity)))
    print(f"lab-bench-prepare: {DATABASE} frozen as template {template} (restored in {restore} s)")
    return identity


# --- the settled template (SETTLED=1, #824) ------------------------------------------------


def settled_template_name(dataset, day):
    """The template of a dataset settled on the business date `day`."""
    return f"{bench.template_name(dataset)}_{day:%Y%m%d}"


def settled_usable(comment, base, day, image):
    """Whether an existing settled template was settled from this very dataset template,
    on `day`, by the bss image `image`."""
    found = bench.parse_comment(comment) or {}
    settled = found.get("settled") or {}
    return (
        bool(settled)
        and all(found.get(key) == base.get(key) for key in ("dump", "dump_sha256", "frozen_at"))
        and settled.get("date") == day.isoformat()
        and settled.get("image") == image
    )


def _list(tick, name):
    found = re.search(rf"\b{name}=\[(.*?)\](?:, \w+=|$)", tick)
    return found.group(1) if found else None


def wake_ups(log):
    """The whole wake-ups (not a back-off) in a worker's log, oldest first: the time, the
    step durations, the accounts the per-account passes reviewed (None: the date's full
    review) and whether it was quiet: no date billed, no request, no renewal or prepaid
    command, not a full review, and its review passes under QUIET_SECONDS together. Not the
    whole wake-up: the other steps' time does not say the date's work is left (until #880
    the dunning pass took about 33 s of every wake-up at 100k, settled or not, #824)."""
    found = []
    for line in log.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        match = WAKE_UP.match(str(entry.get("msg", "")) if isinstance(entry, dict) else "")
        if not match or "backed_off=False" not in match["tick"]:
            continue
        tick = match["tick"]
        reviewed = re.search(r"\breviewed=(None|\d+)", tick)
        durations = re.search(r"\bdurations=(\{[^}]*\})", tick)
        try:
            steps = ast.literal_eval(durations.group(1)) if durations else {}
        except (ValueError, SyntaxError):
            steps = {}
        seconds = round(sum(steps.values()), 3)
        full = reviewed is None or reviewed.group(1) == "None"
        idle = all(
            _list(tick, name) == "" for name in ("billed", "requests", "prepaid_renewals",
                                                 "prepaid_commands")
        )  # fmt: skip
        found.append(
            {
                "ts": entry.get("ts"),
                "seconds": seconds,
                "reviewed": None if full else int(reviewed.group(1)),
                "durations": steps,
                "quiet": idle
                and not full
                and sum(steps.get(name, 0.0) for name in REVIEW_PASSES) < QUIET_SECONDS,
            }
        )
    return found


def keep_log(directory, name, log):
    """The wake-up lines and warnings of a worker's log, kept in the run's directory (the
    whole log has a line per prepaid command)."""
    kept = [
        line
        for line in log.splitlines()
        if '"msg": "wake-up: ' in line or '"level": "WARNING"' in line or '"level": "ERROR"' in line
    ]
    path = directory / name
    path.write_text("\n".join(kept) + ("\n" if kept else ""))
    return path


def settle(directory, timeout=SETTLE_TIMEOUT):
    """Wait until the worker that holds the billing lock logs a quiet wake-up with the
    review queue empty: the copy has settled on the business date. Its wake-ups, and the
    seconds it took; the lock holder's log is kept either way."""
    import lab_experiment as ex  # noqa: PLC0415 - heavy, and only for the lock holder

    started = time.monotonic()
    holder, log = None, ""
    while True:
        holder = ex.holder_pod(ex.lock_address(), ex.pods()) or holder
        if holder:
            log = (
                kubectl("-n", NAMESPACE, "logs", holder, "-c", "worker", check=False).stdout or log
            )
        found = wake_ups(log)
        if (
            found
            and found[-1]["quiet"]
            and ex.psql("SELECT count(*) FROM review_queue")[0][0] == "0"
        ):
            keep_log(directory, "settle-worker.log", log)
            return found, round(time.monotonic() - started, 1)
        if time.monotonic() - started > timeout:
            path = keep_log(directory, "settle-worker.log", log)
            raise lab.LabError(
                f"the copy did not settle within {timeout} s: {len(found)} whole wake-ups;"
                f" the lock holder's log in {path}"
            )
        time.sleep(SETTLE_POLL)


def ensure_settled(pod, dataset, day, base, image, revision, jobs, fresh, users, directory):
    """The dataset's template settled on `day`: kept when it was settled from this template
    on `day` by `image`, else the template copied into bss, migrated, the workloads started
    on the date until the copy settles, stopped again, and bss frozen as the settled
    template. Its identity and name."""
    name = settled_template_name(dataset, day)
    rows = psql(pod, bench.TEMPLATE_SQL.format(name=name))
    comment = rows[0][0] if rows and rows[0] else ""
    if rows and not fresh and settled_usable(comment, base, day, image):
        print(f"lab-bench-prepare: template {name} (settled on {day}) kept")
        return bench.parse_comment(comment), name
    if rows:
        print(f"lab-bench-prepare: template {name} dropped (another template, date or image)")
        psql(pod, bench.drop_template_sql(name))
    template = bench.template_name(dataset)
    psql(pod, bench.copy_sql(DATABASE, template, OWNER))
    workloads.migrate(jobs)
    print(f"lab-bench-prepare: settling a copy of {template} on {day} (the workers on the date)")
    start_database_users(*users)
    try:
        found, seconds = settle(directory)
    finally:
        stop_database_users()
    identity = {
        **base,
        "settled": {
            "date": day.isoformat(),
            "image": image,
            "revision": revision,
            "seconds": seconds,
            "wake_ups": found,
        },
    }
    psql(pod, bench.freeze_sql(DATABASE, name, json.dumps(identity)))
    print(
        f"lab-bench-prepare: {DATABASE} frozen as template {name} (settled in {seconds} s,"
        f" {len(found)} whole wake-ups)"
    )
    return identity, name


# --- the facts ---------------------------------------------------------------------------------


class Recorder:
    """What lab_experiment.reconcile writes to and reports through."""

    def __init__(self, directory):
        self.dir = directory
        self.secrets = []

    def event(self, message):
        print(f"lab-bench-prepare: {message}", flush=True)
        return time.time()


def pushed_reference(reference):
    """The image as make lab-build pushed it from the workstation (localhost:5050/...)."""
    return reference.replace(workloads.LOCAL_IMAGE.rsplit("/", 1)[0], workloads.PUSH_REGISTRY, 1)


def image_id(reference):
    """The local image id of a pushed reference, or None."""
    found = subprocess.run(  # noqa: S603 - docker with fixed arguments
        ["docker", "image", "inspect", "--format", "{{.Id}}", pushed_reference(reference)],  # noqa: S607
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    return found.stdout.strip() or None


def images_record(images):
    built = {}
    try:
        built = workloads.built_state()
    except lab.LabError:
        pass
    record = {}
    for local, reference in sorted(images.items()):
        name = "bss" if local == workloads.LOCAL_IMAGE else "web"
        record[name] = {
            "reference": reference,
            "digest": reference.rsplit("@", 1)[-1],
            "id": image_id(reference),
            "content": bench.image_content(pushed_reference(reference)),
        }
        if built.get("images", {}).get(local) == reference:
            record[name]["built_from"] = built.get("revision", "") + (
                "-dirty" if built.get("dirty") else ""
            )
    return record


STARTING_TIMEOUT = 300  # containers still being created when the workloads start again


def running_digests(images):
    """The bss pods whose containers run another image than the deployed digests, and
    those whose containers have no image yet (being created: KEDA scales the billing pool
    up for the first wake-up's review as the workloads start, #790)."""
    wanted = {reference.rsplit("@", 1)[-1] for reference in images.values()}
    listed = json.loads(
        kubectl(
            "-n", NAMESPACE, "get", "pods", "-l", "app.kubernetes.io/name=bss", "-o", "json"
        ).stdout
    )
    found, starting = [], []
    for pod in listed["items"]:
        for status in pod.get("status", {}).get("containerStatuses", []):
            if "bss" not in status.get("image", ""):
                continue
            digest = status.get("imageID", "").rsplit("@", 1)[-1]
            if not digest:
                starting.append(pod["metadata"]["name"])
            elif digest not in wanted:
                found.append(f"{pod['metadata']['name']}: {digest}")
    return found, starting


def wrong_digests(images, timeout=STARTING_TIMEOUT):
    """running_digests' wrong ones once no container is still being created (or, after
    `timeout`, those still being created too)."""
    deadline = time.monotonic() + timeout
    while True:
        found, starting = running_digests(images)
        if not starting:
            return found
        if time.monotonic() > deadline:
            return found + [f"{name}: no image after {timeout} s" for name in starting]
        time.sleep(5)


def lab_resources():
    nodes = json.loads(kubectl("get", "nodes", "-o", "json").stdout)["items"]
    containers = subprocess.run(  # noqa: S603 - docker with fixed arguments
        ["docker", "ps", "--filter", f"name={K3D_NODES}", "--format", "{{.Names}}"],  # noqa: S607
        capture_output=True, text=True, check=False,
    ).stdout.split()  # fmt: skip
    limits = {}
    if containers:
        for item in json.loads(
            subprocess.run(  # noqa: S603 - docker with fixed arguments
                ["docker", "inspect", *containers],  # noqa: S607
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        ):
            host = item.get("HostConfig", {})
            limits[item["Name"].lstrip("/")] = {
                "cpuset": host.get("CpusetCpus", ""),
                "nano_cpus": host.get("NanoCpus", 0),
                "memory": host.get("Memory", 0),
            }
    import lab_experiment  # noqa: PLC0415 - heavy, and only for its k6 settings

    return (
        {
            "nodes": [
                {
                    "name": n["metadata"]["name"],
                    "kubelet": n["status"]["nodeInfo"]["kubeletVersion"],
                    "allocatable": {k: n["status"]["allocatable"][k] for k in ("cpu", "memory")},
                }
                for n in nodes
            ],
            "node_containers": limits,
            "k6_cpuset": lab_experiment.K6_CPUS,
        },
        lab_experiment.k6_image(),
        nodes,
    )


def lab_tools(pod, nodes):
    server = psql(pod, "SHOW server_version;")[0][0]
    return {
        **{t.name: t.version for t in lab.TOOLS},
        "k3s": sorted({n["status"]["nodeInfo"]["kubeletVersion"] for n in nodes}),
        "argo-cd": gitops.APP_VERSION,
        **{p.chart: p.tool.version for p in gitops.PLATFORM},
        "cloudnative-pg operator": workloads.CNPG_IMAGE,
        "postgresql": server,
    }


def copy_run_database(
    pod, dataset, day, dump, dump_path, dump_sha, images, revision, jobs, fresh, settled, users,
    directory,
):  # fmt: skip
    """With the workloads stopped: the template (settled with `settled`), the run database
    copied from it and migrated, the start state measured. The template's identity and
    name, the copy's seconds (alone and with the drop), the rows per table, the start."""
    identity = ensure_template(pod, dataset, dump, dump_path, dump_sha, jobs, fresh)
    template = bench.template_name(dataset)
    if settled:
        identity, template = ensure_settled(
            pod, dataset, day, identity, images[workloads.LOCAL_IMAGE], revision, jobs, fresh,
            users, directory,
        )  # fmt: skip
    copy_started = time.monotonic()
    seconds = bench.copy_seconds(psql(pod, bench.copy_sql(DATABASE, template, OWNER)))
    total = round(time.monotonic() - copy_started, 2)
    print(
        f"lab-bench-prepare: {DATABASE} copied from {template} in {seconds} s"
        f" ({total} s with the drop)"
    )
    workloads.migrate(jobs)
    tables = bench.table_rows(psql(pod, bench.STATE_SQL.read_text(), database=DATABASE))
    import lab_experiment  # noqa: PLC0415 - heavy, and only for its reconciliation

    day_of_digest = bench.digest_day(psql(pod, bench.DIGEST_DAY_SQL, database=DATABASE))
    reconcile = lab_experiment.reconcile(Recorder(directory), "start", day_of_digest)
    if reconcile is None:
        raise lab.LabError(f"make reconcile wrote no report (see {directory})")
    start = bench.start_state(tables, reconcile)
    return identity, template, seconds, total, tables, start


# --- the commands --------------------------------------------------------------------------------


def saved_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None


def cmd_prepare(held=()):
    """`held`: Deployments left at 0 replicas, for a benchmark that starts them itself (#862)."""
    environ = os.environ
    try:
        day = bench.business_date(environ.get("DATE"))
        dataset = (environ.get("DATASET") or "").strip()
        dump = bench.dataset_dump(dataset, (environ.get("DUMP") or "").strip() or None)
    except ValueError as error:
        raise lab.LabError(str(error)) from None
    dump_path = workloads.dump_path(dump)
    fresh = bool((environ.get("FRESH") or "").strip())
    settled = bool((environ.get("SETTLED") or "").strip())
    started = time.monotonic()
    workloads.require_cluster()
    root = gitops.application(gitops.ROOT_APP)
    if root is None:
        raise lab.LabError("measurement mode pins Argo CD's revision: make lab-gitops first")
    revision = pinned_revision(environ, root)
    ensure_commit(revision)
    images = gitops.deployed_images()
    clock = bench.business(day)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    directory = bench.OUT / f"bench-lab-{dataset}-{stamp}"
    directory.mkdir(parents=True)
    dump_sha = bench.file_sha256(dump_path)

    state = saved_state() or {"previous": root["spec"]["source"]["targetRevision"]}
    workloads.apply([configmap(clock[bench.CLOCK])])
    print(f"lab-bench-prepare: business date {day} (the workers' clock {clock[bench.CLOCK]})")
    patch_root(pin_patch(revision))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({**state, "revision": revision}, indent=2) + "\n")
    print(f"lab-bench-prepare: Argo CD pinned to {revision} with the loadtest component")
    apps = gitops.wait_settled()
    found = pin_findings(apps, revision)
    if found:
        raise lab.LabError("the pin did not take: " + "; ".join(found))
    gitops.pause()
    print(
        "lab-bench-prepare: automated sync paused for every Application (until lab-bench-release)"
    )

    tracing = lab_traces.share(root)
    docs = pinned_docs(revision, images, lab.tool("kustomize"), tracing)
    _, jobs, _ = workloads.phases(docs)
    configuration = {
        "sha256": manifests_sha256(docs),
        "overlay": "local",
        "components": ["loadtest", *(["tracing"] if tracing else [])],
        **({"tracing_sample": tracing} if tracing else {}),
        "kustomizations": ["overlays/local", "monitoring", "autoscaling"],
    }
    pod = primary()
    counts, keda = stop_database_users()
    print(f"lab-bench-prepare: {', '.join(f'{n} {c}' for n, c in sorted(counts.items()))} stopped")
    try:
        identity, template, seconds, total, tables, start = copy_run_database(
            pod, dataset, day, dump, dump_path, dump_sha, images, revision, jobs, fresh, settled,
            (counts, keda), directory,
        )  # fmt: skip
    except BaseException:
        # a failed or stopped prepare must not leave the api and the workers at 0 (#824)
        print("lab-bench-prepare: stopped; the workloads started again at their counts")
        start_database_users(counts, keda)
        raise
    start_database_users({n: 0 if n in held else c for n, c in counts.items()}, keda)
    shown = clock[bench.CLOCK]
    if "worker" not in held:  # no pod to ask otherwise
        shown = workloads.in_pod("worker", "printenv", bench.CLOCK, check=False).stdout.strip()
    if shown != clock[bench.CLOCK]:
        raise lab.LabError(
            f"the worker runs with {bench.CLOCK}={shown!r}, not {clock[bench.CLOCK]}"
        )
    wrong = wrong_digests(images)
    if wrong:
        raise lab.LabError("pods run other images than the deployed digests: " + ", ".join(wrong))
    resources, k6, nodes = lab_resources()
    doc = bench.manifest(
        platform="lab",
        revision=revision,
        images=images_record(images),
        configuration=configuration,
        dataset={
            "name": dataset,
            "dump": dump,
            "dump_sha256": dump_sha,
            "template": template,
            "frozen": identity,
        },
        business=clock,
        copy={"seconds": seconds, "with_drop_seconds": total, "strategy": "FILE_COPY"},
        start=start,
        host=bench.host_facts(),
        resources=resources,
        tools={**lab_tools(pod, nodes), "k6": k6},
    )
    path = directory / "manifest.json"
    path.write_text(json.dumps(doc, indent=2) + "\n")
    STATE.write_text(
        json.dumps({**state, "revision": revision, "manifest": str(path)}, indent=2) + "\n"
    )
    rows = sum(tables.values())
    print(
        f"lab-bench-prepare: start state {start['sha256'][:16]}"
        f" ({rows} rows in {len(tables)} tables)"
    )
    print(f"lab-bench-prepare: run manifest {path.relative_to(lab.ROOT)}")
    print(
        f"lab-bench-prepare: ready after {time.monotonic() - started:.0f} s;"
        " make lab-bench-release ends it"
    )
    return 0


def cmd_release():
    workloads.require_cluster()
    if gitops.application(gitops.ROOT_APP) is None:
        raise lab.LabError("Argo CD does not manage this lab: nothing to release")
    state = saved_state() or {}
    previous = state.get("previous") or gitops.DEFAULT_REVISION
    patch_root(pin_patch(previous, loadtest=False))
    print(f"lab-bench-release: Argo CD back at {previous}, the loadtest component off, sync on")
    if lab_autoscaling.resume():
        # a prepare that failed or was stopped after stopping the workloads leaves KEDA
        # paused, and Argo CD reports the paused ScaledObject Suspended, never Healthy (#824)
        print("lab-bench-release: the billing-worker pool given back to KEDA")
    gitops.wait_settled()
    kubectl("-n", NAMESPACE, "delete", "configmap", CONFIGMAP, "--ignore-not-found")
    if (os.environ.get("DROP_TEMPLATES") or "").strip():
        pod = primary()
        for (name,) in psql(pod, "SELECT datname FROM pg_database WHERE datname LIKE 'bench\\_%';"):
            psql(pod, bench.drop_template_sql(name))
            print(f"lab-bench-release: template {name} dropped")
    STATE.unlink(missing_ok=True)
    print("lab-bench-release: measurement mode ended; the workers run on the system clock")
    return 0
