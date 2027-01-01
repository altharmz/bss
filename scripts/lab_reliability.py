"""lab_reliability.py: the reliability experiments of the lab (#790).

`make lab-experiment NAME=<name>` runs them with the harness of scripts/lab_experiment.py:
k6's steady mix at 1x from outside the cluster (K-16), the normal phases before and after,
the failure window, the recovery and make reconcile before and after (docs/lab.md,
"Experiments"; decisions: docs/decisions/platform.md, K-06, K-07, K-14, K-16). This module
holds what each one does to the lab and how its failure window and recovery are judged:

- rollout: a new release of the bss image (the deployed image with one label more, pushed
  to the lab registry) synced by Argo CD; the api rolls with maxSurge 1 and
  maxUnavailable 0. No failed request, and every bss pod on the new digest at the end;
- rollback: a release whose api fails readiness (the deployed image with
  BSS_HEALTH_DRILL=unhealthy, the production rollback drill's switch), synced by Argo CD;
  when its first api pod is not Ready RELEASE_READY seconds after it was created, the
  harness sends the rollback Argo CD's own rollback sends (a sync of the previous history
  entry's revision and source). Its pods never Ready and never an endpoint, no failed
  request, the times of the detection and the recovery recorded;
- node-stop: the Docker container of one agent stopped. The errors only from requests in
  flight on it or sent to its pods before Kubernetes took them out of the endpoints, its
  pods replaced on the other agents with no step of ours;
- db-failover: CloudNativePG with a second instance; the primary is deleted with no grace
  period and the replica promoted. The api answers 503 (unready or from a request), no
  liveness restart, Ready within 30 s of the new primary, the billing digest unchanged;
- db-outage: the database's NetworkPolicy stops admitting the workloads and every app
  session is terminated, so pooled connections break too; for OUTAGE_SECONDS no app
  session may be in pg_stat_activity. Every api pod unready, 503s only, no liveness
  restart, the workers alive, the api Ready within 30 s after the cut ends and the worker
  holding the billing lock again; then make reconcile.

The mcp group of k6's mix is reported apart from the criteria of the failure windows: mcp
is one pod with its SQLite volume (Recreate, deploy/k8s/base/mcp.yaml), so a release
replaces it with a gap, and it reaches the database only through the api.

Each experiment leaves the lab as it found it (`undo`): the release of git back and synced,
the node started, the second instance removed, the NetworkPolicy as before.
"""

# The SQL takes only constants of this file, never input.
# ruff: noqa: S608

import json
import subprocess
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import lab
import lab_experiment as ex
import lab_gitops as gitops
import lab_workloads as workloads

NAMESPACE = workloads.NAMESPACE
APP = "bss"  # the Argo CD Application of the workloads (K-14)
# the Deployments that run the bss image; the migration Job runs it too, once per sync
BSS_IMAGE_COMPONENTS = ("api", "worker", "billing-worker", "mcp")
APART = ("mcp",)  # k6's groups judged apart from the failure windows (module docstring)
RELEASE_READY = 90  # rollback: a release's api pod not Ready after this is a failed release
RECOVERY_LIMIT = 180  # rollback: the release of git back, every api pod Ready, after this
API_READY_LIMIT = 30  # the db experiments: every api pod Ready again within this
OUTAGE_SECONDS = 120  # db-outage: how long the database stays cut off
# node-stop: the least its failure window lasts. A client's keep-alive connection through
# the stopped node (k3d's load balancer) hangs until k6 gives up after 60 s, and it is found
# when the client next uses it: the last such request ended 187 s after the stop. With the
# pods replaced after 88 s (#825; 395 s before) they fell into the normal phase after.
HUNG_CONNECTIONS = 240
# node-stop: how long after the endpoints changed Traefik may still send a request to a pod of
# the stopped node, whose answer is then its own 502 or 504. It applies changes at most every
# 2 s (its providersThrottleDuration) and then needs a moment: 2.2 s at most in 40 changes
# measured on the lab (#930).
INGRESS_LAG = 3.0
UNREACHED = (502, 504)
NODE_LIMIT = 900  # node-stop: the wait for every pod of the stopped node to be replaced
REPLICA_TIMEOUT = 1800  # db-failover: the second instance's base backup of the dataset
WATCH_SECONDS = 1.0
APP_SESSIONS_SQL = (
    "SELECT count(*) FROM pg_stat_activity"
    " WHERE backend_type = 'client backend' AND usename = 'bss'"
)
TERMINATE_SQL = (
    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
    " WHERE backend_type = 'client backend' AND usename = 'bss'"
)
# The workloads that may reach the database (deploy/k8s/base/networkpolicies.yaml, bss-db)
APP_COMPONENTS = {"api", "worker", "billing-worker", "migrate"}
# The lab runs one replica of each of these cluster services; a stopped node must not hold
# one (node-stop moves them first): Traefik, the only ingress, and CoreDNS.
SINGLETONS = ("app.kubernetes.io/name=traefik", "k8s-app=kube-dns")
MOVE_LIMIT = 180  # s for their replacements, whose image the other node may have to pull
DRILL = {"BSS_HEALTH_DRILL": "unhealthy"}  # app/config.py: /healthz answers 503


@dataclass
class Outcome:
    """What a disruption did: its start and end, the recovery's facts and criteria, the
    failure window's own criteria, and `judge(failure_stats, requests)` for those that need
    k6's requests."""

    t0: float
    t1: float
    facts: dict
    criteria: dict
    window: dict = field(default_factory=dict)
    judge: object = None


@dataclass(frozen=True)
class Experiment:
    disrupt: object
    prepare: object = None  # before k6 starts, unmeasured
    undo: object = None  # after k6 stopped, also when the experiment failed
    digest_unchanged: bool = False  # make reconcile after compares the digest with before


# --- watching ---------------------------------------------------------------------------------


class Watch:
    """`probe()` every `every` seconds in a thread while the block runs: [(time, value)];
    a probe that fails records None."""

    def __init__(self, probe, every=WATCH_SECONDS):
        self.probe, self.every = probe, every
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stop.is_set():
            try:
                value = self.probe()
            except (subprocess.CalledProcessError, lab.LabError, ValueError, KeyError):
                value = None
            self.samples.append((time.time(), value))
            self.stop.wait(self.every)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=60)

    def values(self, since=None, until=None):
        return [
            v
            for t, v in self.samples
            if v is not None and (since is None or t >= since) and (until is None or t <= until)
        ]


def bss_pods():
    """The pods of the bss Deployments: name, component, node, Ready, being deleted,
    restarts and the digest each container runs."""
    found = []
    for item in ex.kube_json("get", "pods")["items"]:
        labels = item["metadata"].get("labels", {})
        component = labels.get("app.kubernetes.io/component")
        if component not in ("api", "worker", "billing-worker", "mcp", "web"):
            continue
        status = item.get("status", {})
        conditions = {c["type"]: c["status"] for c in status.get("conditions", [])}
        containers = status.get("containerStatuses") or []
        found.append(
            {
                "name": item["metadata"]["name"],
                "component": component,
                "node": item["spec"].get("nodeName"),
                "ready": conditions.get("Ready") == "True",
                "deleting": "deletionTimestamp" in item["metadata"],
                "restarts": sum(c.get("restartCount", 0) for c in containers),
                "digests": sorted({digest_of(c.get("imageID", "")) for c in containers} - {""}),
                "created": item["metadata"].get("creationTimestamp"),
            }
        )
    return found


def digest_of(reference):
    """The sha256 digest in an image reference or imageID, or ""."""
    _, _, digest = reference.rpartition("@")
    return digest if digest.startswith("sha256:") else ""


def ready_endpoints(service="api"):
    """{pod name: ready} of the Service's EndpointSlices."""
    listed = ex.kube_json("get", "endpointslices", "-l", f"kubernetes.io/service-name={service}")
    found = {}
    for item in listed["items"]:
        for endpoint in item.get("endpoints") or []:
            name = (endpoint.get("targetRef") or {}).get("name")
            if name:
                found[name] = bool((endpoint.get("conditions") or {}).get("ready"))
    return found


def restarts(pods, components=("api",)):
    return {p["name"]: p["restarts"] for p in pods if p["component"] in components}


def restarted(before, after):
    """The pods of `before` that are still there and restarted since: {name: restarts}."""
    return {name: n - before[name] for name, n in after.items() if n > before.get(name, n)}


def api_ready(pods):
    """(Ready api pods, api pods not being deleted)."""
    api = [p for p in pods if p["component"] == "api" and not p["deleting"]]
    return sum(p["ready"] for p in api), len(api)


def all_api_ready(pods):
    ready, total = api_ready(pods)
    return total > 0 and ready == total and ex.deployments_ready(("api",))


# --- judging the failure window ----------------------------------------------------------------


def judged_groups(stats):
    """The failure window's groups but those judged apart (mcp)."""
    return {grp: row for grp, row in stats["groups"].items() if grp not in APART}


def no_failed_request(stats):
    """Requests were made in the window, and none of the judged groups failed one."""
    groups = judged_groups(stats)
    return {
        "no failed request (mcp apart)": sum(r["requests"] for r in groups.values()) > 0
        and sum(r["failed"] for r in groups.values()) == 0
    }


def apart_facts(stats):
    return {
        f"{grp} (judged apart): requests, failed": f"{row['requests']}, {row['failed']}"
        for grp, row in stats["groups"].items()
        if grp in APART
    }


def release_judge(stats, requests, start, end):
    """rollout and rollback: no failed request (mcp apart); the failures by status."""
    failed = failed_in(requests, start, end, set(ex.GROUPS) - set(APART))
    return no_failed_request(stats), {
        "failed requests by status": status_counts(failed) or "none",
        **apart_facts(stats),
    }


def failed_in(requests, start, end, groups=None):
    """The failed requests that ended in [start, end): (time, group, status, ms)."""
    return [
        f for f in requests.failed if start <= f[0] < end and (groups is None or f[1] in groups)
    ]


def status_counts(failed):
    return dict(sorted(Counter(str(status) for _, _, status, _ in failed).items()))


def only_503(requests, start, end):
    """Every failed request of the judged groups in the window was answered 503 (an unready
    api behind Traefik, or the api's own answer); never another status or no answer."""
    failed = failed_in(requests, start, end, set(ex.GROUPS) - set(APART))
    return (
        {"every failed request answered 503 (mcp apart)": all(f[2] == 503 for f in failed)},
        {"failed requests by status": status_counts(failed) or "none"},
    )


def started_before(failed, moment):
    """The failed requests that started after `moment` (end time less the duration)."""
    late = []
    for at, grp, status, ms in failed:
        began = at - (ms or 0) / 1000
        if began > moment:
            late.append((at, grp, status, ms))
    return late


# --- the release (rollout and rollback) --------------------------------------------------------


def push_release(reference, tag, env=None):
    """A new release of the deployed bss image: FROM it, with a version label (and `env`),
    built and pushed to the lab registry; its reference by digest as the overlay names it.
    The content is the deployed image's, so only the digest changes (and with `env` the
    behaviour)."""
    digest = digest_of(reference)
    if not digest:
        raise lab.LabError(f"the deployed bss image is not by digest: {reference}")
    lines = [
        f"FROM {workloads.PUSH_REGISTRY}/bss@{digest}",
        f'LABEL org.opencontainers.image.version="{tag}"',
        *(f"ENV {key}={value}" for key, value in (env or {}).items()),
    ]
    target = f"{workloads.PUSH_REGISTRY}/bss:{tag}"
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / "Dockerfile").write_text("\n".join(lines) + "\n")
        lab.run(["docker", "build", "--quiet", "-t", target, directory], capture=True)
    lab.run(["docker", "push", "--quiet", target], capture=True)
    listed = lab.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", target], capture=True
    ).stdout
    pushed = workloads.repo_digest(json.loads(listed), f"{workloads.PUSH_REGISTRY}/bss")
    return f"{workloads.LOCAL_IMAGE}@{pushed}"


def with_bss_image(images, reference):
    """The Application's kustomize images with the bss image replaced by `reference`."""
    prefix = f"{workloads.LOCAL_IMAGE}@"
    if not any(i.startswith(prefix) for i in images):
        raise lab.LabError(f"the Application {APP} names no {workloads.LOCAL_IMAGE} image")
    return [reference if i.startswith(prefix) else i for i in images]


def app_images():
    app = gitops.application(APP)
    if app is None:
        raise lab.LabError("the rollout and rollback experiments need Argo CD: make lab-gitops")
    return app["spec"]["source"].get("kustomize", {}).get("images", [])


def set_images(images):
    patch = {"spec": {"source": {"kustomize": {"images": images}}}}
    gitops.kubectl(
        "-n", gitops.NAMESPACE, "patch", "applications.argoproj.io", APP, "--type", "merge",
        "-p", json.dumps(patch),
    )  # fmt: skip


def sync_operation(revision, options, source=None):
    """The operation a sync sets on an Application, as Argo CD's API sets it: the revision,
    the Application's sync options (RespectIgnoreDifferences keeps the replica counts the
    autoscalers own, K-14), and with `source` a rollback to a history entry's source.

    Without the options a sync applied the api without `replicas` over a last-applied
    configuration that had them (make lab-restore's floor) and the api fell from 5 pods to
    1 in the middle of the first rollout (#790)."""
    sync = {"revision": revision, "syncStrategy": {"hook": {}}, "syncOptions": list(options)}
    if source is not None:
        sync["source"] = source
    return {"operation": {"initiatedBy": {"username": "lab-experiment"}, "sync": sync}}


def start_sync(source=None, revision=None):
    """Start a sync of the Application (paused: nothing else syncs it); its start time."""
    app = gitops.application(APP)
    revision = revision or app["status"]["sync"]["revision"]
    options = app["spec"].get("syncPolicy", {}).get("syncOptions") or []
    started = time.time()
    gitops.kubectl(
        "-n", gitops.NAMESPACE, "patch", "applications.argoproj.io", APP, "--type", "merge",
        "-p", json.dumps(sync_operation(revision, options, source)),
    )  # fmt: skip
    return started


def sync_phase(app, since):
    """The phase of the Application's operation started at or after `since`, or None."""
    state = app.get("status", {}).get("operationState") or {}
    begun = state.get("startedAt")
    if not begun or datetime.fromisoformat(begun.replace("Z", "+00:00")).timestamp() < since - 1:
        return None
    return state.get("phase")


def wait_sync(since, timeout=600):
    phase = ex.wait_for(
        lambda: (p := sync_phase(gitops.application(APP), since)) not in (None, "Running") and p,
        timeout, "Argo CD's sync", every=2,
    )  # fmt: skip
    return phase


def on_release(pods, digest, components=BSS_IMAGE_COMPONENTS):
    """Every pod of the bss image runs `digest` and is Ready, and none is left over."""
    mine = [p for p in pods if p["component"] in components]
    return bool(mine) and all(
        p["digests"] == [digest] and p["ready"] and not p["deleting"] for p in mine
    )


def released(digest):
    return on_release(bss_pods(), digest) and ex.deployments_ready(
        tuple(c for c in BSS_IMAGE_COMPONENTS if c != "billing-worker") + ("web",)
    )


def hold_sync(timeout=300):
    """Automated sync off for every Application, and no operation running. A pause made
    right after a resume (one experiment after another) raced the root's sync, which still
    ran and gave the Applications their automated sync back: Argo CD synced the broken
    release again 30 s after the rollback (#790). So: wait for the running operations, pause
    again whatever got its automated sync back, until nothing runs and nothing is
    automated."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        apps = gitops.applications()
        running = [n for n, a in apps.items() if gitops.state(a)[2] == "Running"]
        automated = [n for n, a in apps.items() if gitops.automated(a)]
        if not running and not automated:
            return
        if automated and not running:
            gitops.pause()
        time.sleep(5)
    raise lab.LabError("Argo CD's automated sync could not be held off: an operation still runs")


HELD_MINIMUM = {
    "group": "autoscaling",
    "kind": "HorizontalPodAutoscaler",
    "name": "api",
    "jsonPointers": ["/spec/minReplicas"],
}


def ignore_minimum(ignored):
    """Let the syncs of the Application leave the api autoscaler's minimum alone (it
    syncs with RespectIgnoreDifferences), or with False take it from git again. An
    experiment raises that minimum to hold the api at the 1x peak's size; the sync that
    rolled a release out put git's 2 back, and the api fell from 5 pods to 4 in the middle
    of the rollout (#825)."""
    app = gitops.application(APP)
    if app is None:
        return
    before = app["spec"].get("ignoreDifferences") or []
    after = [d for d in before if d != HELD_MINIMUM] + ([HELD_MINIMUM] if ignored else [])
    if after == before:
        return
    gitops.kubectl(
        "-n", gitops.NAMESPACE, "patch", "applications.argoproj.io", APP, "--type", "merge",
        "-p", json.dumps({"spec": {"ignoreDifferences": after}}),
    )  # fmt: skip


class Release:
    """The release of git (the Application's images when the experiment starts) and the way
    back to it."""

    def __init__(self):
        self.images = app_images()
        self.reference = next(i for i in self.images if i.startswith(f"{workloads.LOCAL_IMAGE}@"))
        self.digest = digest_of(self.reference)

    def restore(self, run):
        """The Application's images as they were, synced when the pods run another digest."""
        if app_images() != self.images:
            set_images(self.images)
        if not released(self.digest):
            since = start_sync()
            wait_sync(since)
            ex.wait_for(lambda: released(self.digest), 900, "the release of git back", every=3)
            run.event(f"the release of git ({self.digest[:19]}) is back")


def rollout_prepare(run):
    run.release = Release()
    run.new_release = push_release(run.release.reference, f"rollout-{run.stamp.lower()}")
    run.event(f"rollout: new release {digest_of(run.new_release)[:19]} pushed")


def rollout(run):
    new = digest_of(run.new_release)
    set_images(with_bss_image(run.release.images, run.new_release))
    t0 = start_sync()
    run.event(f"rollout: Argo CD syncs the release {new[:19]}")
    phase = wait_sync(t0)
    synced = run.event(f"rollout: sync {phase}")
    ex.wait_for(lambda: released(new), 900, "rollout: every pod on the new digest", every=2)
    t1 = run.event("rollout: every bss pod Ready on the new digest")
    pods = [p for p in bss_pods() if p["component"] in BSS_IMAGE_COMPONENTS]
    return Outcome(
        t0,
        t1,
        {
            "release": new,
            "sync": phase,
            "sync took (s)": round(synced - t0, 1),
            "every pod on the new digest after (s)": round(t1 - t0, 1),
            "pods": ", ".join(sorted(p["name"] for p in pods)),
        },
        {
            "the sync succeeded": phase == "Succeeded",
            "every bss pod on the new digest": on_release(pods, new),
        },
        judge=lambda stats, requests: release_judge(stats, requests, t0, t1),
    )


def rollout_undo(run):
    if getattr(run, "release", None) is not None:
        run.release.restore(run)


def history_entry(app):
    """The Application's latest history entry (the release deployed now)."""
    history = app.get("status", {}).get("history") or []
    if not history:
        raise lab.LabError(f"the Application {APP} has no history to roll back to")
    return history[-1]


def rollback_prepare(run):
    run.release = Release()
    run.new_release = push_release(run.release.reference, f"broken-{run.stamp.lower()}", env=DRILL)
    run.event(
        f"rollback: broken release {digest_of(run.new_release)[:19]} pushed (fails readiness)"
    )


def broken_pods(pods, digest):
    return [p for p in pods if p["component"] == "api" and digest in p["digests"]]


def rollback_state(digest):
    """One sample: the broken release's api pods, Ready or not, and an endpoint or not."""
    pods = bss_pods()
    endpoints = ready_endpoints()
    broken = broken_pods(pods, digest)
    return {
        "broken": [p["name"] for p in broken],
        "ready": [p["name"] for p in broken if p["ready"]],
        "endpoint": [p["name"] for p in broken if endpoints.get(p["name"])],
        "api_ready": api_ready(pods),
    }


def failed_release(digest, limit=RELEASE_READY, now=None):
    """The broken release's first api pod, when it is not Ready `limit` seconds after it
    was created: (name, created), else None."""
    now = now or time.time()
    for pod in broken_pods(bss_pods(), digest):
        created = datetime.fromisoformat(pod["created"].replace("Z", "+00:00")).timestamp()
        if not pod["ready"] and now - created >= limit:
            return pod["name"], created
    return None


def first_probe_failure(pod):
    """When the kubelet first reported a failed probe of `pod` (its events), or None."""
    listed = ex.kube_json(
        "get", "events", "--field-selector", f"involvedObject.name={pod},reason=Unhealthy"
    )
    times = [
        datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        for e in listed["items"]
        if (stamp := e.get("firstTimestamp") or e.get("eventTime"))
    ]
    return min(times) if times else None


def rollback(run):
    broken = digest_of(run.new_release)
    good = run.release.digest
    entry = history_entry(gitops.application(APP))
    with Watch(lambda: rollback_state(broken)) as watch:
        set_images(with_bss_image(run.release.images, run.new_release))
        t0 = start_sync()
        run.event(f"rollback: Argo CD syncs the broken release {broken[:19]}")
        phase = wait_sync(t0)
        run.event(f"rollback: sync {phase}")
        pod, created = ex.wait_for(
            lambda: failed_release(broken), 900, "rollback: the release judged failed", every=2
        )
        detected = run.event(
            f"rollback: {pod} not Ready {RELEASE_READY} s after it was created: the release failed"
        )
        asked = start_sync(source=entry["source"], revision=entry["revision"])
        run.event(f"rollback: Argo CD rolls back to history entry {entry['id']}")
        rolled = wait_sync(asked)
        ex.wait_for(
            lambda: released(good) and not broken_pods(bss_pods(), broken),
            900, "rollback: the release of git back", every=2,
        )  # fmt: skip
        t1 = run.event("rollback: every bss pod Ready on the release of git again")
    samples = watch.values()
    names = sorted({n for s in samples for n in s["broken"]})
    probe = first_probe_failure(pod)
    return Outcome(
        t0,
        t1,
        {
            "broken release": broken,
            "its api pods": ", ".join(names) or "none",
            "first failed probe after the sync (s)": round(probe - t0, 1) if probe else None,
            "its first api pod created after the sync (s)": round(created - t0, 1),
            "detected after the sync (s)": round(detected - t0, 1),
            "rollback": f"history entry {entry['id']} ({entry['revision'][:12]}), {rolled}",
            "recovered after the rollback (s)": round(t1 - asked, 1),
            "samples": len(samples),
        },
        {
            "the broken release's api pod was created": bool(names),
            "the rollback succeeded": rolled == "Succeeded",
            f"the release of git back within {RECOVERY_LIMIT} s of the rollback": t1 - asked
            <= RECOVERY_LIMIT,
        },
        window={
            "no pod of the broken release was ever Ready": bool(samples)
            and not any(s["ready"] for s in samples),
            "no pod of the broken release was ever a ready endpoint": bool(samples)
            and not any(s["endpoint"] for s in samples),
        },
        judge=lambda stats, requests: release_judge(stats, requests, t0, t1),
    )


# --- node-stop ---------------------------------------------------------------------------------


def all_pods():
    """Every pod of the cluster: namespace, name, node, labels, whether it mounts a volume
    claim, is Ready and is being deleted."""
    items = json.loads(ex.kubectl("get", "pods", "-A", "-o", "json").stdout)["items"]
    return [
        {
            "namespace": i["metadata"]["namespace"],
            "name": i["metadata"]["name"],
            "node": i["spec"].get("nodeName"),
            "labels": i["metadata"].get("labels", {}),
            "claims": any("persistentVolumeClaim" in v for v in i["spec"].get("volumes") or []),
            "ready": any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in i.get("status", {}).get("conditions") or []
            ),
            "deleting": "deletionTimestamp" in i["metadata"],
        }
        for i in items
    ]


def component(pod):
    if pod["namespace"] != NAMESPACE:
        return None
    if "cnpg.io/cluster" in pod["labels"]:
        return "database"
    return pod["labels"].get("app.kubernetes.io/component")


def choose_stop_node(nodes, pods):
    """The agent to stop: no control-plane node, none with a bss pod on a volume claim (its
    volume is local to the node, so the pod could not move: the database, mcp), one with
    no other such pod first (Prometheus would stop with it, back with the node), then the
    one holding the most api, worker and web pods (an api pod first). None when no agent
    qualifies. With three agents, the database, mcp and Prometheus can hold one each (the
    database's primary moves with db-failover)."""
    blocked = {p["node"] for p in pods if p["claims"] and p["namespace"] == NAMESPACE}
    candidates = [n["name"] for n in nodes if not n["control_plane"] and n["name"] not in blocked]

    def weight(node):
        mine = [p for p in pods if p["node"] == node and component(p) in ("api", "worker", "web")]
        return (not stuck_on(pods, node), any(component(p) == "api" for p in mine), len(mine), node)

    ranked = sorted(candidates, key=weight, reverse=True)
    return ranked[0] if ranked and weight(ranked[0])[2] else None


def stuck_on(pods, node):
    """The pods on `node` with a volume claim: they stop with it and come back with it."""
    return sorted(
        f"{p['namespace']}/{p['name']}" for p in pods if p["node"] == node and p["claims"]
    )


def singletons_on(pods, node):
    """The lab's one-replica cluster services (SINGLETONS) on `node`."""
    found = []
    for pod in pods:
        if pod["node"] != node or pod["namespace"] != "kube-system" or pod["deleting"]:
            continue
        for selector in SINGLETONS:
            key, value = selector.split("=")
            if pod["labels"].get(key) == value:
                found.append((pod["name"], selector))
    return found


def singletons_moved(pods, node, moving):
    """Each pod of `moving` gone, and a Ready replacement of it on another node."""
    gone = {name for name, _ in moving}
    if any(p["namespace"] == "kube-system" and p["name"] in gone for p in pods):
        return False
    for _, selector in moving:
        key, value = selector.split("=")
        if not any(
            p["namespace"] == "kube-system" and p["labels"].get(key) == value
            and p["node"] != node and p["ready"] and not p["deleting"]
            for p in pods
        ):  # fmt: skip
            return False
    return True


def move_singletons(run, node):
    """Traefik and CoreDNS off `node` before it is stopped: the node cordoned, their pods
    deleted, their replacements Ready on another node, the node uncordoned. The lab runs one
    of each; the experiment is about bss's pods (docs/decisions/platform.md, K-16).
    Not `kubectl wait -l`: it also waits for the deleted pod to be Ready, and fails or
    passes on it by the order of the pod names (#929)."""
    moving = singletons_on(all_pods(), node)
    if not moving:
        return
    ex.kubectl("cordon", node)
    try:
        for name, _ in moving:
            ex.kubectl("-n", "kube-system", "delete", "pod", name, "--wait=false")
        ex.wait_for(
            lambda: singletons_moved(all_pods(), node, moving),
            MOVE_LIMIT, f"node-stop: {', '.join(n for n, _ in moving)} moved off {node}", every=2,
        )  # fmt: skip
    finally:
        ex.kubectl("uncordon", node, check=False)
    run.event(f"node-stop: {', '.join(n for n, _ in moving)} moved off {node} first")


def container_of(node):
    """k3d names a node's Docker container as the node."""
    return node


def node_stop_prepare(run):
    node = choose_stop_node(ex.nodes(), all_pods())
    if node is None:
        raise lab.LabError("no agent to stop: each holds a pod with a volume claim, or no bss pod")
    move_singletons(run, node)
    run.node = node
    run.stuck = stuck_on(all_pods(), node)
    if run.stuck:
        run.event(f"node-stop: {', '.join(run.stuck)} stops with {node} (its volume is there)")


def node_ready(name):
    listed = json.loads(ex.kubectl("get", "node", name, "-o", "json").stdout)
    conditions = {c["type"]: c["status"] for c in listed["status"].get("conditions", [])}
    return conditions.get("Ready") == "True"


def node_state(node, served):
    """The node's Ready condition, and which of its pods (by Service) are ready endpoints."""
    found = []
    for service, names in served.items():
        endpoints = ready_endpoints(service)
        found += [name for name in names if endpoints.get(name)]
    return {"ready": node_ready(node), "endpoints": found}


def replaced_elsewhere(node, components=("api", "worker", "web")):
    """Every Deployment back at its count with Ready pods on other nodes."""
    pods = ex.pods()
    for name in components:
        status = ex.kube_json("get", "deployment", name)
        wanted = status["spec"].get("replicas", 1)
        ready = [
            p for p in pods
            if p["component"] == name and p["ready"] and not p["deleting"] and p["node"] != node
        ]  # fmt: skip
        if len(ready) < wanted:
            return False
    return True


def first_time(samples, test, since):
    for at, value in samples:
        if at >= since and value is not None and test(value):
            return at
    return None


def node_stop_judge(requests, t0, t1, out):
    """Errors only from requests in flight on the stopped node: every failed request (mcp
    apart) started before its pods left the endpoints (`out`) and the ingress followed
    (INGRESS_LAG, for its own 502 and 504 only, #930), or got no answer at all. A
    request with no answer that started later went over a keep-alive connection through
    the stopped node: the k3d load balancer spreads connections over every node, and one
    through a stopped node hangs until k6 gives up."""
    failed = failed_in(requests, t0, t1, set(ex.GROUPS) - set(APART))
    late = started_before(failed, out if out is not None else t0)
    answered = [f for f in late if f[2] != 0]
    after = started_before(answered, (out if out is not None else t0) + INGRESS_LAG)
    refused = [f for f in answered if f in after or f[2] not in UNREACHED]
    return (
        {
            "errors only from requests in flight on the node or sent to it before its pods"
            " left the endpoints and the ingress followed": out is not None and not refused,
        },
        {
            "failed requests by status": status_counts(failed) or "none",
            "failed requests started after the pods left the endpoints": len(late),
            "of them, no answer (a connection through the stopped node)": len(late) - len(answered),
            f"of them, 502 or 504 within {INGRESS_LAG:g} s, before the ingress followed": len(
                answered
            )
            - len(refused),
            "of them, answered otherwise or later": status_counts(refused) or "none",
        },
    )


def node_stop_end(t0, replaced):
    """When node-stop's failure window ends: the pods replaced and no hung connection left.
    Every second of it is judged, so an answered error after the replacement still fails."""
    return max(replaced, t0 + HUNG_CONNECTIONS)


def node_stop(run):
    node = run.node
    mine = [
        p for p in ex.pods() if p["node"] == node and p["component"] in ("api", "worker", "web")
    ]
    served = {c: [p["name"] for p in mine if p["component"] == c] for c in ("api", "web")}
    with Watch(lambda: node_state(node, served), every=2) as watch:
        t0 = run.event(f"node-stop: {node} stopped ({', '.join(p['name'] for p in mine)})")
        lab.run(["docker", "stop", container_of(node)], capture=True)
        run.stopped = node
        ex.wait_for(
            lambda: replaced_elsewhere(node), NODE_LIMIT, "node-stop: every pod replaced", every=3
        )
        replaced = run.event(f"node-stop: every pod of {node} replaced on another node")
        t1 = node_stop_end(t0, replaced)
        time.sleep(max(0.0, t1 - time.time()))
    not_ready = first_time(watch.samples, lambda v: not v["ready"], t0)
    out = first_time(watch.samples, lambda v: not v["endpoints"], t0)
    # the pods of the stopped node stay listed, being deleted, until it is back
    placement = {
        p["name"]: p["node"]
        for p in ex.pods()
        if p["component"] in ("api", "worker", "web") and not p["deleting"]
    }

    def judge(stats, requests):
        criteria, facts = node_stop_judge(requests, t0, t1, out)
        return criteria, {**facts, **apart_facts(stats)}

    return Outcome(
        t0,
        t1,
        {
            "node": node,
            "its bss pods": ", ".join(p["name"] for p in mine),
            "stopped with it, back with it (a volume on the node)": ", ".join(
                getattr(run, "stuck", None) or []
            )
            or "none",
            "node NotReady after (s)": round(not_ready - t0, 1) if not_ready else None,
            "its api and web pods out of the endpoints after (s)": round(out - t0, 1)
            if out
            else None,
            "every pod replaced after (s)": round(replaced - t0, 1),
            "placement after": ", ".join(f"{k} {v}" for k, v in sorted(placement.items())),
        },
        {
            "every pod of the node replaced on another node, with no step of ours": all(
                v != node for v in placement.values()
            ),
        },
        judge=judge,
    )


def node_stop_undo(run):
    node = getattr(run, "stopped", None)
    if node is None:
        return
    lab.run(["docker", "start", container_of(node)], capture=True)
    ex.wait_for(lambda: node_ready(node), 600, f"node-stop: {node} Ready again", every=5)
    run.event(f"node-stop: {node} started and Ready again")


# --- db-failover --------------------------------------------------------------------------------


def cluster_status():
    return ex.kube_json("get", "cluster", "bss-db").get("status", {})


def set_instances(count):
    ex.kubectl(
        "-n", NAMESPACE, "patch", "cluster", "bss-db", "--type", "merge",
        "-p", json.dumps({"spec": {"instances": count}}),
    )  # fmt: skip


def instances_ready(count):
    status = cluster_status()
    return status.get("instances") == count and status.get("readyInstances") == count


def db_failover_prepare(run):
    run.instances = ex.kube_json("get", "cluster", "bss-db")["spec"]["instances"]
    if run.instances < 2:
        set_instances(2)
        run.event("db-failover: a second database instance requested")
    ex.wait_for(lambda: instances_ready(2), REPLICA_TIMEOUT, "two database instances", every=10)
    run.event(f"db-failover: two instances Ready, the primary {ex.primary()}")


def db_state():
    pods = bss_pods()
    status = cluster_status()
    return {"api": api_ready(pods), "primary": status.get("currentPrimary")}


def new_primary_ready(old):
    status = cluster_status()
    current = status.get("currentPrimary")
    if not current or current == old or status.get("targetPrimary") != current:
        return None
    return current if instance_ready(current) else None


def instance_ready(name):
    for pod in ex.pods():
        if pod["name"] == name:
            return pod["ready"] and not pod["deleting"]
    return False


def api_back_after(samples, since):
    """From the samples after `since`: whether an api pod was unready, and the first time
    after the last such sample at which every api pod was Ready (None when not seen)."""
    later = [(at, v) for at, v in samples if at >= since and v]
    bad = [at for at, v in later if v["api"][0] < v["api"][1] or v["api"][1] == 0]
    if not bad:
        return False, None
    back = [at for at, v in later if at > bad[-1] and 0 < v["api"][0] == v["api"][1]]
    return True, back[0] if back else None


def db_failover(run):
    every = ("api", "worker", "billing-worker")
    before = restarts(bss_pods(), every)
    old = ex.primary()
    with Watch(db_state) as watch:
        t0 = run.event(f"db-failover: the primary {old} deleted (grace period 0)")
        ex.kubectl(
            "-n", NAMESPACE, "delete", "pod", old, "--grace-period=0", "--force", "--wait=false"
        )
        new = ex.wait_for(
            lambda: new_primary_ready(old), 600, "db-failover: a new primary", every=1
        )
        promoted = run.event(f"db-failover: {new} is the primary and Ready")
        # the api's readiness needs up to 3 probes 10 s apart to fail, so it may turn
        # unready after the promotion: watched for the limit and a probe period more
        time.sleep(API_READY_LIMIT + 15)
        ex.wait_for(lambda: all_api_ready(bss_pods()), 300, "db-failover: the api Ready", every=1)
        time.sleep(2 * WATCH_SECONDS)
        t1 = run.event("db-failover: every api pod Ready")
    unready, back = api_back_after(watch.samples, t0)
    ready_after = max(0.0, back - promoted) if unready and back else 0.0
    changed = restarted(before, restarts(bss_pods(), every))
    return Outcome(
        t0,
        t1,
        {
            "old primary": old,
            "new primary": new,
            "new primary Ready after (s)": round(promoted - t0, 1),
            "an api pod unready": unready,
            "api Ready after the new primary (s)": round(ready_after, 1),
            "restarts": changed or "none",
        },
        {
            "a replica promoted": bool(new) and new != old,
            f"the api Ready within {API_READY_LIMIT} s of the new primary": not unready
            or (back is not None and ready_after <= API_READY_LIMIT),
            "no liveness restart": not changed,
        },
        judge=lambda stats, requests: merge(only_503(requests, t0, t1), ({}, apart_facts(stats))),
    )


def merge(*pairs):
    criteria, facts = {}, {}
    for c, f in pairs:
        criteria.update(c)
        facts.update(f)
    return criteria, facts


def db_failover_undo(run):
    previous = getattr(run, "instances", None)
    if previous is None or previous >= 2:
        return
    set_instances(previous)
    ex.wait_for(lambda: instances_ready(previous), 600, "back to one database instance", every=5)
    run.event(f"db-failover: back to {previous} instance, the primary {ex.primary()}")


# --- db-outage ----------------------------------------------------------------------------------


def app_rule(rule):
    """Whether a NetworkPolicy ingress rule admits the workloads to PostgreSQL."""
    ports = {p.get("port") for p in rule.get("ports") or []}
    peers = {
        (f.get("podSelector") or {}).get("matchLabels", {}).get("app.kubernetes.io/component")
        for f in rule.get("from") or []
    }
    return 5432 in ports and bool(peers & APP_COMPONENTS)


def cut_spec(spec):
    """The database's policy with the rules that admit the workloads removed."""
    kept = [rule for rule in spec.get("ingress") or [] if not app_rule(rule)]
    if len(kept) == len(spec.get("ingress") or []):
        raise lab.LabError("the policy bss-db has no rule that admits the workloads")
    return {**spec, "ingress": kept}


def set_policy(spec):
    ex.kubectl(
        "-n", NAMESPACE, "patch", "networkpolicy", "bss-db", "--type", "merge",
        "-p", json.dumps({"spec": spec}),
    )  # fmt: skip


def database_reachable():
    """Whether an api pod can open a connection to the database's port."""
    probe = "import socket\nsocket.create_connection(('bss-db-rw', 5432), timeout=2).close()\n"
    return workloads.in_pod("api", "python", "-c", probe, check=False).returncode == 0


def outage_state():
    return {"sessions": int(ex.psql(APP_SESSIONS_SQL)[0][0]), "api": api_ready(bss_pods())}


def db_outage_prepare(run):
    run.policy = ex.kube_json("get", "networkpolicy", "bss-db")["spec"]


def db_outage(run, seconds=None):
    seconds = seconds or OUTAGE_SECONDS
    every = ("api", "worker", "billing-worker")
    before = restarts(bss_pods(), every)
    workers = {p["name"] for p in bss_pods() if p["component"] in ("worker", "billing-worker")}
    t0 = run.event("db-outage: the database's NetworkPolicy no longer admits the workloads")
    set_policy(cut_spec(run.policy))
    run.cut = True
    ex.wait_for(lambda: not database_reachable(), 120, "db-outage: the port closed", every=2)
    closed = run.event("db-outage: an api pod can no longer connect")
    (terminated,) = ex.psql(TERMINATE_SQL)[0]
    cut = run.event(f"db-outage: {terminated} app sessions terminated")
    with Watch(outage_state, every=2) as watch:
        time.sleep(seconds)
    samples = watch.values()
    set_policy(run.policy)
    run.cut = False
    ended = run.event(f"db-outage: the policy restored after {seconds} s")
    try:
        ex.wait_for(lambda: all_api_ready(bss_pods()), 300, "db-outage: the api Ready", every=1)
    except lab.LabError as error:
        run.event(str(error))
    api_back = time.time()
    try:
        ex.wait_for(ex.lock_address, 2 * ex.LOCK_LIMIT, "db-outage: the billing lock", every=2)
        lock = time.time()
    except lab.LabError as error:
        run.event(str(error))
        lock = None
    t1 = run.event("db-outage: recovered")
    after = bss_pods()
    changed = restarted(before, restarts(after, every))
    alive = workers <= {p["name"] for p in after}
    sessions = [s["sessions"] for s in samples]
    return Outcome(
        t0,
        t1,
        {
            "port closed after (s)": round(closed - t0, 1),
            "app sessions terminated": int(terminated),
            "cut (s)": seconds,
            "samples during the cut": len(samples),
            "most app sessions during the cut": max(sessions, default=None),
            "every api pod unready after the cut began (s)": next(
                (round(at - cut, 1) for at, v in watch.samples if v and v["api"][0] == 0), None
            ),
            "api Ready after the cut ended (s)": round(api_back - ended, 1),
            "the billing lock held again after the cut ended (s)": round(lock - ended, 1)
            if lock
            else None,
            "restarts": changed or "none",
        },
        {
            f"the api Ready within {API_READY_LIMIT} s after the cut": api_back - ended
            <= API_READY_LIMIT,
            "the worker holds the billing lock again": lock is not None,
            "no liveness restart, the workers retried without crashing": not changed and alive,
        },
        window={
            "no app session in pg_stat_activity during the cut": bool(samples)
            and not any(sessions),
            "every api pod unready during the cut": any(s["api"][0] == 0 for s in samples),
        },
        judge=lambda stats, requests: merge(only_503(requests, t0, t1), ({}, apart_facts(stats))),
    )


def db_outage_undo(run):
    if getattr(run, "cut", False):
        set_policy(run.policy)
        run.cut = False
        run.event("db-outage: the policy restored")


EXPERIMENTS = {
    "rollout": Experiment(rollout, prepare=rollout_prepare, undo=rollout_undo),
    "rollback": Experiment(rollback, prepare=rollback_prepare, undo=rollout_undo),
    "node-stop": Experiment(node_stop, prepare=node_stop_prepare, undo=node_stop_undo),
    "db-failover": Experiment(
        db_failover, prepare=db_failover_prepare, undo=db_failover_undo, digest_unchanged=True
    ),
    "db-outage": Experiment(
        db_outage, prepare=db_outage_prepare, undo=db_outage_undo, digest_unchanged=True
    ),
}
