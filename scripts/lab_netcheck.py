"""lab_netcheck.py: make lab-netcheck - the lab's security baseline, proven on the cluster (#778).

Every network path in PATHS is tried with a real connection from the pod that would use
it, and the result is compared with what the NetworkPolicies (deploy/k8s/base/
networkpolicies.yaml) allow:

- from a running workload (api, worker, billing-worker, mcp, web, the database):
  `kubectl exec` into one of its pods, so the connection has that pod's own address and labels;
- from an identity with no running pod (the migration Job, another pod in bss, another
  namespace, Prometheus before #779): a short-lived probe pod with those labels and the
  bss image, deleted afterwards (also by its own deadline);
- from the ingress controller: an HTTP request through Traefik to each backend;
- from the CloudNativePG operator: its own status call to every instance, made by a
  reconcile the run asks for (an annotation, removed afterwards) and read from the
  Cluster's status.

A denied path must fail to connect. k3s's policy controller rejects such a connection
(ICMP port unreachable, seen as "refused"), which a closed port would give too, so a denial
counts only when an allowed path reaches the same port of the same target in the same run;
for the internet that is a control pod in a namespace without policies. Then the pods
themselves: no bss pod mounts a ServiceAccount token and each runs under its own account,
and a privileged pod is rejected by Pod Security Admission (a server-side dry run, so
nothing is created).

An idle lab's KEDA keeps the billing-worker pool at 0 (#784): the run holds it at one
worker or more and gives it back afterwards, also on a failure or a signal (#816).

scripts/test_lab_manifests.py evaluates the same PATHS against the rendered policies, so
the table, the manifests and the cluster agree. Decisions: docs/decisions/platform.md
(K-11). Guide: docs/lab.md, "Security".
"""

import json
import re
import signal
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field

import lab
import lab_autoscaling as keda
import lab_manifests as manifests
import lab_workloads as workloads

NAMESPACE = workloads.NAMESPACE
TIMEOUT = 3  # seconds for one connection attempt; a policy drop is a timeout
INTERNET = "1.1.1.1"  # by address, so a denied path never depends on DNS
NAME = "app.kubernetes.io/name"
COMPONENT = "app.kubernetes.io/component"
PROBE_LABEL = "bss-netcheck"  # every probe pod and namespace carries it
OTHER_NAMESPACE = "bss-netcheck"  # created for the run and deleted after it
MONITORING = "monitoring"  # Prometheus's namespace (#779)
TRACES = "traces"  # the optional traces profile's namespace (#937)
TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"  # noqa: S105 - a path, no secret

CONNECTED, TIMEOUT_, UNREACHABLE, REFUSED, UNRESOLVED, ERROR = (
    "connected",
    "timeout",
    "unreachable",
    "refused",
    "unresolved",
    "error",
)
# What a denied path may give: k3s's policy controller rejects (refused); others drop.
BLOCKED = (TIMEOUT_, UNREACHABLE, REFUSED)


def bss(component):
    return {NAME: "bss", COMPONENT: component}


@dataclass(frozen=True)
class Peer:
    """One end of a path: who it is to the NetworkPolicies, how to reach it as a target,
    and how a connection is made from it as a source.

    `run` is ("exec", workload, family), ("probe", probe name), ("ingress",) or
    ("operator",); `address` is a host name, an IP or "db-pod" (the primary's IP)."""

    title: str
    endpoint: manifests.Endpoint
    address: str | None = None
    run: tuple = ()
    url_path: str = "/"  # the ingress controller's request to this target


PEERS = {
    "ingress": Peer(
        "ingress controller (Traefik)",
        manifests.Endpoint("kube-system", {NAME: "traefik"}),
        run=("ingress",),
    ),
    "web": Peer(
        "web",
        manifests.Endpoint(NAMESPACE, bss("web")),
        address="web.bss.svc.cluster.local.",
        run=("exec", "web", "busybox"),
        url_path="/",
    ),
    "api": Peer(
        "api",
        manifests.Endpoint(NAMESPACE, bss("api")),
        address="api.bss.svc.cluster.local.",
        run=("exec", "api", "python"),
        url_path="/healthz",
    ),
    "mcp": Peer(
        "mcp",
        manifests.Endpoint(NAMESPACE, bss("mcp")),
        address="mcp.bss.svc.cluster.local.",
        run=("exec", "mcp", "python"),
        url_path="/.well-known/oauth-authorization-server",
    ),
    "worker": Peer(
        "worker",
        manifests.Endpoint(NAMESPACE, bss("worker")),
        run=("exec", "worker", "python"),
    ),
    "billing-worker": Peer(
        "billing worker (#782)",
        manifests.Endpoint(NAMESPACE, bss("billing-worker")),
        run=("exec", "billing-worker", "python"),
    ),
    "migrate": Peer(
        "migration Job",
        manifests.Endpoint(NAMESPACE, bss("migrate")),
        run=("probe", "migrate"),
    ),
    "db": Peer(
        "database",
        manifests.Endpoint(NAMESPACE, {"cnpg.io/cluster": "bss-db", "cnpg.io/podRole": "instance"}),
        address="bss-db-rw.bss.svc.cluster.local.",
        run=("exec", "db-pod", "bash"),
    ),
    "db-pod": Peer(
        "database pod",
        manifests.Endpoint(NAMESPACE, {"cnpg.io/cluster": "bss-db", "cnpg.io/podRole": "instance"}),
        address="db-pod",
    ),
    "operator": Peer(
        "CloudNativePG operator",
        manifests.Endpoint("cnpg-system", {NAME: "cloudnative-pg"}),
        run=("operator",),
    ),
    "prometheus": Peer(
        "Prometheus (#779)",
        manifests.Endpoint(MONITORING, {NAME: "prometheus"}),
        run=("probe", "prometheus"),
    ),
    "other": Peer(
        "another pod in bss",
        manifests.Endpoint(NAMESPACE, {NAME: PROBE_LABEL}),
        run=("probe", "other"),
    ),
    "outside": Peer(
        "a pod in another namespace",
        manifests.Endpoint(OTHER_NAMESPACE, {NAME: PROBE_LABEL}),
        run=("probe", "outside"),
    ),
    "dns": Peer(
        "cluster DNS",
        manifests.Endpoint("kube-system", {"k8s-app": "kube-dns"}),
        address="kubernetes.default.svc.cluster.local.",
    ),
    "kube-api": Peer(
        "Kubernetes API",
        # a private address of the cluster: the Service, and the node it leads to
        manifests.Endpoint(None, {}, ip="10.43.0.1"),
        address="kubernetes.default.svc.cluster.local.",
    ),
    "tempo": Peer(
        "Tempo (#937)",
        manifests.Endpoint(TRACES, {NAME: "tempo"}),
        address="tempo.traces.svc.cluster.local.",
    ),
    "internet": Peer("internet", manifests.Endpoint(None, {}, ip=INTERNET), address=INTERNET),
}


@dataclass(frozen=True)
class Path:
    source: str
    target: str
    port: int
    allowed: bool
    protocol: str = "TCP"
    control: bool = False  # only proves that the target answers (the internet)


PATHS = (
    # allowed
    Path("ingress", "web", 8080, True),
    Path("ingress", "api", 8080, True),
    Path("ingress", "mcp", 8080, True),
    Path("mcp", "api", 8080, True),
    Path("api", "db", 5432, True),
    Path("worker", "db", 5432, True),
    Path("billing-worker", "db", 5432, True),
    Path("migrate", "db", 5432, True),
    Path("operator", "db-pod", 8000, True),
    Path("db", "kube-api", 443, True),
    Path("prometheus", "api", 8080, True),
    Path("prometheus", "mcp", 8080, True),
    Path("prometheus", "db-pod", 9187, True),
    *(
        Path(s, "dns", 53, True, "UDP")
        for s in ("api", "worker", "billing-worker", "mcp", "web", "migrate")
    ),
    # denied
    Path("web", "db", 5432, False),
    Path("mcp", "db", 5432, False),
    Path("other", "db", 5432, False),
    Path("outside", "db", 5432, False),
    Path("web", "api", 8080, False),
    Path("worker", "api", 8080, False),
    Path("billing-worker", "api", 8080, False),
    Path("other", "api", 8080, False),
    Path("outside", "api", 8080, False),
    Path("outside", "web", 8080, False),
    Path("outside", "mcp", 8080, False),
    Path("api", "mcp", 8080, False),
    Path("prometheus", "web", 8080, False),
    *(
        Path(s, "internet", 443, False)
        for s in ("api", "worker", "billing-worker", "mcp", "web", "migrate", "db", "other")
    ),
    # the control: without policies the internet answers, so the denials above are real
    Path("outside", "internet", 443, True, control=True),
)

# Tried too while the traces profile is on (make lab-traces-on, #937).
TRACING_PATHS = (
    *(Path(s, "tempo", 4318, True) for s in ("api", "mcp", "worker", "billing-worker")),
    *(Path(s, "tempo", 4318, False) for s in ("web", "migrate", "other", "outside", "prometheus")),
)


def wanted_paths():
    """PATHS, with the tracing ones while Tempo's namespace is there."""
    on = workloads.kubectl("get", "namespace", TRACES, check=False).returncode == 0
    return PATHS + TRACING_PATHS if on else PATHS


# --- outcomes --------------------------------------------------------------------------

# Run in a bss pod: one word for one attempt (DNS when the port is 53).
PYTHON_PROBE = r"""
import socket, sys
host, port, timeout = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
try:
    if port == 53:
        socket.getaddrinfo(host, None)
    else:
        socket.create_connection((host, port), timeout=timeout).close()
    print("connected")
except socket.gaierror:
    print("unresolved")
except TimeoutError:
    print("timeout")
except ConnectionRefusedError:
    print("refused")
except OSError as error:
    print("unreachable" if error.errno in (101, 113) else f"error {error}")
"""
# bash's /dev/tcp in the database image; busybox's nc in the web image (nginx on Alpine)
BASH_PROBE = 'timeout "$2" bash -c "exec 3<>/dev/tcp/$0/$1" "$0" "$1"'
BUSYBOX_PROBE = 'timeout "$2" nc "$0" "$1" </dev/null'
DNS_PROBES = {"bash": 'getent hosts "$0"', "busybox": 'nslookup "$0"'}


def probe_command(family, host, port):
    """The command that tries host:port (or resolves host, port 53) in a pod of `family`."""
    if family == "python":
        return ["python", "-c", PYTHON_PROBE, host, str(port), str(TIMEOUT)]
    shell = "bash" if family == "bash" else "sh"
    script = DNS_PROBES[family] if port == 53 else {"bash": BASH_PROBE}.get(family, BUSYBOX_PROBE)
    return [shell, "-c", script, host, str(port), str(TIMEOUT)]


def outcome(family, returncode, output, dns=False):
    """One word for an attempt from its exit code and output."""
    output = output.strip()
    if family == "python":
        word = output.splitlines()[-1] if output else ""
        known = (CONNECTED, TIMEOUT_, UNREACHABLE, REFUSED, UNRESOLVED)
        return word if word in known else ERROR
    if returncode == 0:
        return CONNECTED
    if dns:  # getent and nslookup fail only when the name does not resolve
        return UNRESOLVED
    if returncode in (124, 143):  # coreutils' and busybox's timeout
        return TIMEOUT_
    lowered = output.lower()
    if "bad address" in lowered or "not known" in lowered or "name resolution" in lowered:
        return UNRESOLVED
    if "refused" in lowered:
        return REFUSED
    if "no route" in lowered or "unreachable" in lowered:
        return UNREACHABLE
    if family == "busybox" and returncode == 1:  # busybox nc says nothing when refused
        return REFUSED
    return ERROR


def http_outcome(status):
    """Through the ingress: any answer from the backend is a connection; Traefik's own 502,
    503 and 504 mean it could not reach the pods."""
    if status is None:
        return ERROR
    return TIMEOUT_ if status in (502, 503, 504) else CONNECTED


def verdict(path, result, reachable):
    """'pass', 'FAIL' or 'no control' for one path's outcome; `reachable` holds the
    (target, port) pairs an allowed path connected to in the same run."""
    if path.allowed:
        return "pass" if result == CONNECTED else "FAIL"
    if result not in BLOCKED:
        return "FAIL"
    return "pass" if (path.target, path.port) in reachable else "no control"


@dataclass
class Row:
    path: Path
    result: str
    detail: str = ""
    verdict: str = field(default="")


def judge(rows):
    """Set each row's verdict: a denial counts only when the same target and port answered
    an allowed path."""
    reachable = {
        (r.path.target, r.path.port) for r in rows if r.path.allowed and r.result == CONNECTED
    }
    for row in rows:
        row.verdict = verdict(row.path, row.result, reachable)
    return rows


def table(headers, lines):
    widths = [max(len(str(x)) for x in column) for column in zip(headers, *lines, strict=True)]
    rendered = [
        "  ".join(str(x).ljust(w) for x, w in zip(line, widths, strict=True)).rstrip()
        for line in (headers, ["-" * w for w in widths], *lines)
    ]
    return "\n".join(rendered)


def paths_table(rows):
    return table(
        ("From", "To", "Port", "Expected", "Result", "Verdict"),
        [
            (
                PEERS[r.path.source].title,
                PEERS[r.path.target].title,
                f"{r.path.port}/{r.path.protocol}",
                "control" if r.path.control else ("allowed" if r.path.allowed else "denied"),
                f"{r.result} {r.detail}".strip(),
                r.verdict,
            )
            for r in rows
        ],
    )


# --- the pods ----------------------------------------------------------------------------


ACCOUNTS = {
    "api": "api",
    "worker": "worker",
    "billing-worker": "billing-worker",
    "mcp": "mcp",
    "web": "web",
    "migrate": "bss-migrate",
}


def is_probe(pod):
    return f"{PROBE_LABEL}/probe" in pod["metadata"].get("labels", {})


def token_rows(pods):
    """[(check, result, verdict)] for the pods in bss: a bss pod that mounts a
    ServiceAccount token, or runs under an account that is not its workload's own, fails.
    The database pods are the operator's: their instance manager reads its Cluster through
    the Kubernetes API, so they keep a token (reported, not failed)."""
    rows = []
    for pod in pods:
        labels = pod["metadata"].get("labels", {})
        name = pod["metadata"]["name"]
        if is_probe(pod):
            continue
        if "cnpg.io/cluster" in labels:
            rows.append(
                (
                    f"pod {name}",
                    "CloudNativePG's pod: its instance manager uses the API with a token",
                    "exempt",
                )
            )
            continue
        spec = pod["spec"]
        problems = []
        expected = ACCOUNTS.get(labels.get(COMPONENT))
        if labels.get(NAME) != "bss" or expected is None:
            problems.append("not a bss workload")
        elif spec.get("serviceAccountName") != expected:
            problems.append(f"runs as {spec.get('serviceAccountName')}, not {expected}")
        projected = {
            v["name"]
            for v in spec.get("volumes", [])
            if any("serviceAccountToken" in s for s in v.get("projected", {}).get("sources", []))
        }
        mounted = [
            m["mountPath"]
            for c in spec.get("containers", []) + spec.get("initContainers", [])
            for m in c.get("volumeMounts", [])
            if m["mountPath"].startswith(TOKEN_PATH) or m["name"] in projected
        ]
        if projected or mounted:
            problems.append("mounts a ServiceAccount token")
        if problems:
            rows.append((f"pod {name}", "; ".join(problems), "FAIL"))
        else:
            rows.append((f"pod {name}", f"ServiceAccount {expected}, no token", "pass"))
    return rows


PRIVILEGED_POD = {
    "apiVersion": "v1",
    "kind": "Pod",
    "metadata": {"name": "netcheck-privileged", "namespace": NAMESPACE},
    "spec": {
        "containers": [
            {
                "name": "privileged",
                "image": "busybox",
                "securityContext": {"privileged": True},
            }
        ]
    },
}


def admission_row(returncode, stderr):
    """(check, result, verdict) of the privileged pod's server-side dry run."""
    found = re.search(r'violates PodSecurity "[^"]+"', stderr)
    if returncode and found:
        return ("privileged pod in bss", f"rejected: {found.group(0)}", "pass")
    reason = "admitted" if not returncode else stderr.strip().splitlines()[-1]
    return ("privileged pod in bss", reason, "FAIL")


# --- the cluster -------------------------------------------------------------------------


def probe_pod(name, namespace, labels, account, image):
    """A pod that only waits, restricted-compliant, to connect from with its labels; it
    removes itself after 10 minutes if the run is interrupted."""
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": f"netcheck-{name}",
            "namespace": namespace,
            "labels": {**labels, f"{PROBE_LABEL}/probe": name},
        },
        "spec": {
            "serviceAccountName": account,
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": 600,
            "terminationGracePeriodSeconds": 0,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 1000,
                "runAsGroup": 1000,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "probe",
                    "image": image,
                    "command": ["python", "-c", "import time; time.sleep(600)"],
                    "resources": {
                        "requests": {"cpu": "10m", "memory": "32Mi"},
                        "limits": {"cpu": "200m", "memory": "64Mi"},
                    },
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                }
            ],
        },
    }


PROBES = {
    # name: (namespace, labels, ServiceAccount)
    "migrate": (NAMESPACE, bss("migrate"), "bss-migrate"),
    "other": (NAMESPACE, {NAME: PROBE_LABEL}, "default"),
    "outside": (OTHER_NAMESPACE, {NAME: PROBE_LABEL}, "default"),
    "prometheus": (MONITORING, {NAME: "prometheus"}, "default"),
}


def namespace_manifest(name):
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": name, "labels": {f"{PROBE_LABEL}/created": "true"}},
    }


class Cluster:
    """The probe pods and namespaces of one run, removed again by `cleanup`."""

    def __init__(self, image):
        self.image = image
        self.created_namespaces = []
        self.pods = []

    def start_probes(self):
        for namespace in (OTHER_NAMESPACE, MONITORING):
            if workloads.kubectl("get", "namespace", namespace, check=False).returncode:
                workloads.apply([namespace_manifest(namespace)])
                self.created_namespaces.append(namespace)
        pods = []
        for name, (namespace, labels, account) in PROBES.items():
            pods.append(probe_pod(name, namespace, labels, account, self.image))
            self.pods.append((namespace, f"netcheck-{name}"))
        workloads.apply(pods)
        for namespace, pod in self.pods:
            workloads.kubectl(
                "-n", namespace, "wait", "--for=condition=Ready", f"pod/{pod}", "--timeout=180s"
            )
        self.settle()

    def settle(self, limit=60):
        """Wait until the policy controller knows the new pods: a few seconds after they
        start (the migration Job's init container, migrate.yaml), the migration probe
        reaches the database."""
        deadline = time.monotonic() + limit
        command = probe_command("python", PEERS["db"].address, 5432)
        while True:
            result = workloads.kubectl(
                "-n", NAMESPACE, "exec", "netcheck-migrate", "--", *command, check=False
            )
            if outcome("python", result.returncode, result.stdout) == CONNECTED:
                return
            if time.monotonic() > deadline:
                raise lab.LabError("the probe pods never reached the database")
            time.sleep(1)

    def cleanup(self):
        for namespace, pod in self.pods:
            workloads.kubectl(
                "-n",
                namespace,
                "delete",
                "pod",
                pod,
                "--ignore-not-found",
                "--wait=false",
                check=False,
            )
        for namespace in self.created_namespaces:
            workloads.kubectl("delete", "namespace", namespace, "--wait=false", check=False)


def install_step():
    """The step that installs bss in the lab's current mode: make lab-apply refuses on a lab
    Argo CD manages (#785)."""
    import lab_gitops  # noqa: PLC0415 - it imports lab_workloads

    return "make lab-gitops" if lab_gitops.managed() else "make lab-apply"


def database_pod(step="make lab-apply"):
    primary = workloads.kubectl(
        "-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "jsonpath={.status.currentPrimary}"
    ).stdout.strip()
    if not primary:
        raise lab.LabError(f"the database has no primary: {step}")
    ip = workloads.kubectl(
        "-n", NAMESPACE, "get", "pod", primary, "-o", "jsonpath={.status.podIP}"
    ).stdout.strip()
    return primary, ip


def ready(pod):
    conditions = pod.get("status", {}).get("conditions", [])
    return (
        pod.get("status", {}).get("phase") == "Running"
        and not pod["metadata"].get("deletionTimestamp")
        and any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)
    )


def sources(pods, primary, step="make lab-apply"):
    """{exec source: pod name}: a Ready pod of each workload (not one being replaced), and
    the database's primary. `step` is the hint when one is missing."""
    found = {"db-pod": primary}
    for pod in pods:
        component = pod["metadata"].get("labels", {}).get(COMPONENT)
        if ready(pod) and not is_probe(pod) and component in ACCOUNTS:
            found.setdefault(component, pod["metadata"]["name"])
    missing = [p.run[1] for p in PEERS.values() if p.run[:1] == ("exec",)]
    missing = [name for name in missing if name not in found]
    if missing:
        raise lab.LabError(f"no Ready pod of {', '.join(missing)}: {step}")
    return found


# --- the billing-worker pool ---------------------------------------------------------------

POOL = keda.POOL
POOL_WAIT = 300  # seconds for a held pool's first billing worker to be Ready


def pool_replicas():
    """The pool Deployment's replica count (0 when it has none)."""
    current = workloads.kubectl(
        "-n", NAMESPACE, "get", "deployment", POOL, "-o", "jsonpath={.spec.replicas}"
    ).stdout.strip()
    return int(current or 0)


def pool_plan(scaled, replicas):
    """(hold, give back) for the pool during a run: KEDA scales it to 0 when nothing is due
    (#784), the normal state of an idle lab, and the check needs one Ready billing worker.

    With KEDA (`scaled` is its ScaledObject) the pool is paused at its current count, at
    least 1, so KEDA neither stops nor adds a worker mid-run; an existing pause at 1 or more
    is left alone. Without KEDA an empty pool is scaled to 1. Each is an action tuple:
    ("pause", n), ("resume",), ("scale", n), or None for nothing to do."""
    if scaled is not None:
        before = keda.paused_at(scaled)
        if before is not None and before >= 1:
            return None, None
        hold = ("pause", max(1, replicas))
        return hold, ("resume",) if before is None else ("pause", before)
    if replicas >= 1:
        return None, None
    return ("scale", 1), ("scale", replicas)


def pool_action(action):
    if action is None:
        return
    if action[0] == "pause":
        keda.pause(action[1])
    elif action[0] == "resume":
        keda.resume()
    else:
        workloads.kubectl("-n", NAMESPACE, "scale", f"deployment/{POOL}", f"--replicas={action[1]}")


def pool_ready(limit=POOL_WAIT):
    """Wait for a Ready billing worker; KEDA applies a pause within a few seconds."""
    deadline = time.monotonic() + limit
    while True:
        if any(
            ready(p) and p["metadata"].get("labels", {}).get(COMPONENT) == POOL for p in bss_pods()
        ):
            return
        if time.monotonic() > deadline:
            raise lab.LabError(f"no billing worker became Ready within {limit} s")
        time.sleep(3)


class Interrupted(lab.LabError):
    """SIGTERM or SIGHUP during a run: raised so that the pool is given back."""


@contextmanager
def interruptible():
    """SIGTERM and SIGHUP end the block with Interrupted (Ctrl-C already raises
    KeyboardInterrupt), so its `finally` runs."""

    def stop(number, _frame):
        raise Interrupted(f"interrupted by signal {number}")

    previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


@contextmanager
def billing_pool():
    """At least one Ready billing worker while the block runs, and the pool's previous
    state afterwards (KEDA's, or its count without KEDA), even when the block fails or is
    interrupted. lab-restore holds the pool the same way (#784, #816)."""
    hold, give_back = pool_plan(keda.scaled_object(), pool_replicas())
    try:
        pool_action(hold)
        if hold is not None:
            print(f"lab-netcheck: {POOL} held at {hold[-1]} for the run", flush=True)
        pool_ready()
        yield
    finally:
        pool_action(give_back)
        if give_back is not None:
            given = "given back to KEDA" if give_back[0] != "scale" else "scaled back"
            print(f"lab-netcheck: {POOL} {given}", flush=True)


def attempt(path, database, pods):
    """(outcome, detail) of one real connection attempt for `path`."""
    source, target = PEERS[path.source], PEERS[path.target]
    kind = source.run[0]
    if kind == "ingress":
        return ingress_attempt(target)
    if kind == "operator":
        return operator_attempt()
    host = database[1] if target.address == "db-pod" else target.address
    if kind == "probe":
        namespace, pod, options, family = (
            PROBES[source.run[1]][0],
            f"netcheck-{source.run[1]}",
            [],
            "python",
        )
    else:
        namespace, pod, family = NAMESPACE, pods[source.run[1]], source.run[2]
        # the container by name: kubectl's note on a default container would join the output
        options = ["-c", "postgres" if source.run[1] == "db-pod" else source.run[1]]
    result = workloads.kubectl(
        "-n",
        namespace,
        "exec",
        pod,
        *options,
        "--",
        *probe_command(family, host, path.port),
        check=False,
    )
    output = result.stdout + result.stderr
    return outcome(family, result.returncode, output, dns=path.port == 53), ""


def ingress_attempt(target):
    """A request through Traefik to `target`'s route: Traefik connects to its pods."""
    request = urllib.request.Request(f"{workloads.HTTP_URL}{target.url_path}")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=40) as response:  # noqa: S310 - lab URL
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except OSError:
        status = None
    return http_outcome(status), f"(HTTP {status} for {target.url_path})"


def operator_status(cluster):
    """(outcome, detail) of the operator's status calls, from the Cluster's status: it stays
    healthy only while the operator reaches every instance manager on port 8000."""
    status = cluster.get("status", {})
    phase = status.get("phase", "")
    ready, instances = status.get("readyInstances", 0), status.get("instances", 0)
    if phase == "Cluster in healthy state" and instances and ready == instances:
        return CONNECTED, f"(status of {ready}/{instances} instances after a reconcile)"
    return UNREACHABLE, f"({phase or 'no phase'})"


OPERATOR_WAIT = 15  # seconds to watch the Cluster after asking for a reconcile


def operator_attempt():
    """Ask the operator to reconcile the Cluster (an annotation, removed afterwards), which
    makes it call every instance's status endpoint, and watch the result."""
    annotation = f"{PROBE_LABEL}/reconcile"
    workloads.kubectl(
        "-n",
        NAMESPACE,
        "annotate",
        "cluster",
        "bss-db",
        f"{annotation}={int(time.time())}",
        "--overwrite",
    )
    try:
        deadline = time.monotonic() + OPERATOR_WAIT
        while True:
            cluster = workloads.kubectl("-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "json")
            result = operator_status(json.loads(cluster.stdout))
            if result[0] != CONNECTED or time.monotonic() > deadline:
                return result
            time.sleep(1)
    finally:
        workloads.kubectl(
            "-n", NAMESPACE, "annotate", "cluster", "bss-db", f"{annotation}-", check=False
        )


def bss_pods():
    return json.loads(workloads.kubectl("-n", NAMESPACE, "get", "pods", "-o", "json").stdout)[
        "items"
    ]


def admission():
    result = workloads.kubectl(
        "apply", "--dry-run=server", "-f", "-", text_input=json.dumps(PRIVILEGED_POD), check=False
    )
    return admission_row(result.returncode, result.stderr)


FAILED = ("FAIL", "no control")


def cmd_netcheck():
    started = time.monotonic()
    workloads.require_cluster()
    image = workloads.built_images()[workloads.LOCAL_IMAGE]
    step = install_step()
    database = database_pod(step)
    paths = wanted_paths()
    cluster = Cluster(image)
    with interruptible(), billing_pool():
        try:
            cluster.start_probes()
            pods = bss_pods()
            execs = sources(pods, database[0], step)
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda p: attempt(p, database, execs), paths))
            rows = judge([Row(p, *r) for p, r in zip(paths, results, strict=True)])
        finally:
            cluster.cleanup()
    security = [*token_rows(pods), admission()]
    print(paths_table(rows))
    print()
    print(table(("Check", "Result", "Verdict"), security))
    failed = [r for r in rows if r.verdict in FAILED] + [s for s in security if s[2] in FAILED]
    total, elapsed = len(rows) + len(security), time.monotonic() - started
    if failed:
        print(f"\nlab-netcheck: {len(failed)} of {total} checks failed ({elapsed:.0f} s)")
        return 1
    print(f"\nlab-netcheck: all {total} checks passed ({elapsed:.0f} s)")
    return 0
