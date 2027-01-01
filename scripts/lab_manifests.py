"""lab_manifests.py: render the Kustomize manifests and check the rules they must keep (#775).

Used by `make lab-apply` (which renders the `local` overlay) and by
scripts/test_lab_manifests.py, which checks every rule below on the rendered output:

- `overlay_violations`: the `local` overlay patches only sizing, replicas, placement,
  storage and PostgreSQL parameters, and names the lab registry for its two images (K-04,
  portability rule 3).
- `component_violations`: the only components are `loadtest` and `tracing`, which add nothing but
  APP_ENV=test to the api and the workers and WORKER_FAKE_NOW (from the ConfigMap
  bss-loadtest) to the workers (K-04, K-17, #786).
- `connection_budget`: the workloads can never open more connections than PostgreSQL's
  `max_connections` allows (portability rule 5), the api at its autoscaler's maximum,
  which `api_max_replicas` derives from the same budget (#780), and the billing workers
  at their count, which may not exceed `pool_max_replicas`, what is left (#782); from
  #784 at their ScaledObject's maximum (deploy/k8s/autoscaling, rendered beside the
  overlay).
- `network_allows`: whether the rendered NetworkPolicies allow a connection, evaluated
  as Kubernetes does (both ends must allow it; K-11, #778). make lab-netcheck tries the
  same paths on the cluster.

Decisions: docs/decisions/platform.md. Guide: docs/lab.md.
"""

import ipaddress
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
K8S = ROOT / "deploy" / "k8s"
BASE = K8S / "base"
LOCAL = K8S / "overlays" / "local"
AUTOSCALING = K8S / "autoscaling"  # KEDA's ScaledObject for the billing workers (#784)
TLS = K8S / "tls"  # the in-cluster CA and the lab hosts' certificates (#787)
COMPONENTS = K8S / "components"
LOADTEST = COMPONENTS / "loadtest"  # the measurement configuration (K-04, K-17, #786)
IMAGE = "bss"  # the image name in the base; an overlay names its registry
WEB_IMAGE = "bss-web"  # the admin UI's image (docker/web, #776)
IMAGES = (IMAGE, WEB_IMAGE)


def render(directory, kustomize):
    """The documents `kustomize build <directory>` renders, as dicts."""
    result = subprocess.run(  # noqa: S603 - the pinned kustomize and a repository path
        [kustomize, "build", str(directory)], check=True, capture_output=True, text=True
    )
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def render_with(directory, components, kustomize):
    """The documents of `directory` with Kustomize `components` applied on top (a component
    cannot be built by itself), through a kustomization in a temporary directory."""
    with tempfile.TemporaryDirectory(prefix="bss-lab-render-") as temporary:
        root = Path(temporary)
        (root / "kustomization.yaml").write_text(
            yaml.safe_dump(
                {
                    "apiVersion": "kustomize.config.k8s.io/v1beta1",
                    "kind": "Kustomization",
                    "resources": [os.path.relpath(directory, root)],
                    "components": [os.path.relpath(c, root) for c in components],
                }
            )
        )
        return render(root, kustomize)


def find(docs, kind, name):
    for doc in docs:
        if doc["kind"] == kind and doc["metadata"]["name"] == name:
            return doc
    raise KeyError(f"{kind}/{name} is not in the manifests")


def pod_specs(docs):
    """(kind/name, pod spec) of every workload that runs pods."""
    for doc in docs:
        if doc["kind"] in ("Deployment", "StatefulSet", "DaemonSet", "Job"):
            yield f"{doc['kind']}/{doc['metadata']['name']}", doc["spec"]["template"]["spec"]


def set_image(docs, image, reference):
    """Point every container running `image` at `reference` (the digest `make lab-build`
    pushed), in place; raises when no container runs it."""
    count = 0
    for _, spec in pod_specs(docs):
        for container in spec.get("initContainers", []) + spec["containers"]:
            if container["image"] == image:
                container["image"] = reference
                count += 1
    if not count:
        raise ValueError(f"no workload runs the image {image}")
    return docs


# --- the overlay rule (K-04) ---------------------------------------------------------

# What a sizing overlay may change: (target kind, JSON-pointer pattern of the patched path).
SIZING_PATHS = (
    ("Deployment", r"/spec/replicas"),
    ("StatefulSet", r"/spec/replicas"),
    ("HorizontalPodAutoscaler", r"/spec/(minReplicas|maxReplicas)"),
    ("Deployment", r"/spec/template/spec/containers/\d+/resources(/.*)?"),
    (
        "Deployment",
        r"/spec/template/spec/(nodeSelector|affinity|tolerations"
        r"|topologySpreadConstraints)(/.*)?",
    ),
    ("Job", r"/spec/template/spec/containers/\d+/resources(/.*)?"),
    ("Cluster", r"/spec/instances"),
    ("Cluster", r"/spec/resources(/.*)?"),
    ("Cluster", r"/spec/storage/(size|storageClass)"),
    ("Cluster", r"/spec/postgresql/parameters(/.*)?"),
    ("Cluster", r"/spec/affinity(/.*)?"),
    ("PersistentVolumeClaim", r"/spec/storageClassName"),
    ("PersistentVolumeClaim", r"/spec/resources/requests/storage"),
)
OVERLAY_KEYS = {"apiVersion", "kind", "resources", "images", "patches", "replicas"}


def patch_allowed(kind, path):
    return any(kind == k and re.fullmatch(p, path) for k, p in SIZING_PATHS)


def overlay_violations(kustomization):
    """Every way a parsed overlay kustomization.yaml breaks the sizing-only rule (K-04);
    empty when it keeps it."""
    found = [
        f"{key}: not allowed in a sizing overlay" for key in kustomization.keys() - OVERLAY_KEYS
    ]
    if kustomization.get("resources") != ["../../base"]:
        found.append("resources: must be exactly the base (../../base)")
    for image in kustomization.get("images", []):
        if set(image) != {"name", "newName"} or image["name"] not in IMAGES:
            found.append(
                f"images: only a registry for {' or '.join(IMAGES)} (newName), never a tag or"
                " digest"
            )
    for entry in kustomization.get("patches", []):
        kind = entry.get("target", {}).get("kind")
        try:
            operations = yaml.safe_load(entry.get("patch", ""))
        except yaml.YAMLError:
            operations = None
        if "path" in entry or not isinstance(operations, list):
            found.append(f"patches: {kind}: only inline JSON patches (op/path/value lists)")
            continue
        for operation in operations:
            path = operation.get("path", "")
            if operation.get("op") not in ("add", "replace") or not patch_allowed(kind, path):
                found.append(f"patches: {kind} {operation.get('op')} {path}: not sizing")
    return found


# --- the loadtest component (K-04, K-17, #786) -----------------------------------------

# The env entries the loadtest component may add, per Deployment: the test environment
# (compose.loadtest.yaml's APP_ENV) and, for the processes that bill, the pinned clock,
# whose value make lab-bench-prepare writes to the ConfigMap bss-loadtest in the cluster.
TEST_ENV = {"name": "APP_ENV", "value": "test"}
FAKE_NOW_ENV = {
    "name": "WORKER_FAKE_NOW",
    "valueFrom": {"configMapKeyRef": {"name": "bss-loadtest", "key": "WORKER_FAKE_NOW"}},
}
LOADTEST_ENV = {
    "api": (TEST_ENV,),
    "worker": (TEST_ENV, FAKE_NOW_ENV),
    "billing-worker": (TEST_ENV, FAKE_NOW_ENV),
}
ENV_PATH = "/spec/template/spec/containers/0/env/-"
COMPONENT_KEYS = {"apiVersion", "kind", "patches"}
# The tracing component (K-13, #937): the collector's address and the share of traced
# requests for the four roles that make spans, and the NetworkPolicy of the path to it.
TRACING = COMPONENTS / "tracing"
TRACING_ENVS = (
    {"name": "BSS_TRACING_URL", "value": "http://tempo.traces.svc.cluster.local:4318/v1/traces"},
    {"name": "BSS_TRACING_SAMPLE", "value": "0.1"},
)
TRACING_ENV = dict.fromkeys(("api", "worker", "billing-worker", "mcp"), TRACING_ENVS)
# component -> (its env entries per Deployment, its resources, what they are)
COMPONENT_RULES = {
    LOADTEST.name: (LOADTEST_ENV, None, "the test environment or the pinned clock"),
    TRACING.name: (TRACING_ENV, ["networkpolicy.yaml"], "the tracing settings"),
}


def component_violations(name, kustomization):
    """Every way a parsed component kustomization.yaml breaks the rule (K-04): only the
    components of COMPONENT_RULES exist, and they only add their own env entries and
    resources; empty when it keeps it."""
    if name not in COMPONENT_RULES:
        allowed = " or ".join(COMPONENT_RULES)
        return [f"components/{name}: the only component allowed is {allowed} (K-04)"]
    entries, resources, what = COMPONENT_RULES[name]
    keys = COMPONENT_KEYS | ({"resources"} if resources else set())
    found = [f"{key}: not allowed in the {name} component" for key in kustomization.keys() - keys]
    if resources and kustomization.get("resources") != resources:
        found.append(f"resources: must be exactly {', '.join(resources)}")
    if kustomization.get("kind") != "Component":
        found.append("kind: must be Component")
    for entry in kustomization.get("patches", []):
        target = entry.get("target", {})
        deployment = target.get("name")
        try:
            operations = yaml.safe_load(entry.get("patch", ""))
        except yaml.YAMLError:
            operations = None
        if (
            set(target) != {"kind", "name"}
            or target.get("kind") != "Deployment"
            or deployment not in entries
        ):
            found.append(f"patches: {target}: only the Deployments {', '.join(entries)}")
            continue
        if "path" in entry or not isinstance(operations, list):
            found.append(f"patches: {deployment}: only inline JSON patches (op/path/value lists)")
            continue
        for operation in operations:
            allowed = (
                operation.get("op") == "add"
                and operation.get("path") == ENV_PATH
                and operation.get("value") in entries[deployment]
            )
            if not allowed:
                found.append(
                    f"patches: {deployment} {operation.get('op')} {operation.get('path')}"
                    f" {operation.get('value')}: not {what}"
                )
    return found


def components_violations(components=COMPONENTS):
    """component_violations for every component under deploy/k8s/components."""
    found = []
    for directory in sorted(p for p in components.glob("*") if p.is_dir()):
        path = directory / "kustomization.yaml"
        if not path.is_file():
            found.append(f"components/{directory.name}: no kustomization.yaml")
            continue
        found += component_violations(directory.name, yaml.safe_load(path.read_text()) or {})
    return found


# --- the connection budget (portability rule 5) --------------------------------------

# Connections outside the workloads' own: the migration Job, a restore or dump, a psql or
# reconciliation session, and CloudNativePG's instance manager and metrics exporter.
MIGRATION = 1
TOOLS = 3
OPERATOR = 5
PER_WORKER_POD = 2  # a worker or billing-worker pod: its connection and the log-level poller
API_MIN_REPLICAS = 2  # the HPA's floor: one api pod lost never stops the API (#780)
# The slowest account a drainer logged in make lab-experiment NAME=billing-autoscale (#784),
# in seconds (1.551 s in the slowest of three runs, docs/lab-experiments.md): the billing
# worker's grace period must exceed it plus lock_timeout (K-15).
POOL_SLOWEST_ACCOUNT = 1.6


def surge(deployment, docs=None):
    """The pods a Deployment runs above its count while a rollout or a replacement is under
    way: maxSurge (25 % by default, rounded up, as Kubernetes does), none for Recreate.
    A deleted or evicted pod holds its connections through its grace period while its
    replacement opens new ones, so the budget counts the same one extra pod."""
    strategy = deployment["spec"].get("strategy", {})
    if strategy.get("type") == "Recreate":
        return 0
    value = strategy.get("rollingUpdate", {}).get("maxSurge", "25%")
    if isinstance(value, int):
        return value
    return -(-most(deployment, docs) * int(value.rstrip("%")) // 100)


def autoscaler(docs, name):
    """The HorizontalPodAutoscaler that scales the Deployment `name`, or None."""
    for doc in docs:
        target = doc.get("spec", {}).get("scaleTargetRef", {})
        if doc["kind"] == "HorizontalPodAutoscaler" and target == {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "name": name,
        }:
            return doc
    return None


def scaled_object(docs, name):
    """The KEDA ScaledObject that scales the Deployment `name`, or None (#784)."""
    for doc in docs:
        target = doc.get("spec", {}).get("scaleTargetRef", {})
        if (
            doc["kind"] == "ScaledObject"
            and target.get("name") == name
            and target.get("kind", "Deployment") == "Deployment"
        ):
            return doc
    return None


def most(deployment, docs=None):
    """The most replicas a Deployment runs: its autoscaler's maximum (an HPA's, or a KEDA
    ScaledObject's), else its count (1 when git gives none, as Kubernetes creates it)."""
    name = deployment["metadata"]["name"]
    hpa = autoscaler(docs or [], name)
    if hpa is not None:
        return hpa["spec"]["maxReplicas"]
    keda = scaled_object(docs or [], name)
    if keda is not None:
        return keda["spec"].get("maxReplicaCount", 100)  # KEDA's default maximum
    return deployment["spec"].get("replicas", 1)


@dataclass(frozen=True)
class Budget:
    api: int  # (api maximum + surge) x processes x (pool + the log-level poller)
    worker: int  # (worker replicas + surge) x (its connection + its poller)
    pool: int  # (billing-worker replicas + surge) x (its connection + its poller), #782
    other: int
    limit: int  # max_connections - superuser_reserved_connections

    @property
    def total(self):
        return self.api + self.worker + self.pool + self.other

    def __str__(self):
        return (
            f"api {self.api} + worker {self.worker} + billing workers {self.pool} + migration,"
            f" tools and operator {self.other} = {self.total} of {self.limit}"
        )


def per_api_pod(docs):
    """The connections one api pod can open: each process's pool and its poller."""
    config = find(docs, "ConfigMap", "bss-config")["data"]
    return int(config["WEB_CONCURRENCY"]) * (int(config["DB_POOL_SIZE"]) + 1)


def connection_budget(docs):
    """The connections the rendered workloads can open at their most (the api at its
    autoscaler's maximum, every Deployment with its rollout's extra pod), against what
    PostgreSQL allows."""
    parameters = find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
    api = find(docs, "Deployment", "api")
    worker = find(docs, "Deployment", "worker")
    pool = find(docs, "Deployment", "billing-worker")
    reserved = int(parameters.get("superuser_reserved_connections", 3))
    return Budget(
        api=(most(api, docs) + surge(api, docs)) * per_api_pod(docs),
        worker=(most(worker, docs) + surge(worker, docs)) * PER_WORKER_POD,
        pool=(most(pool, docs) + surge(pool, docs)) * PER_WORKER_POD,
        other=MIGRATION + TOOLS + OPERATOR,
        limit=int(parameters["max_connections"]) - reserved,
    )


def api_max_replicas(docs):
    """The api autoscaler's maximum that max_connections allows: what is left after the
    worker and the other users, in whole api pods, less the rollout's extra pod. The
    billing workers come after the api (pool_max_replicas)."""
    budget = connection_budget(docs)
    api = find(docs, "Deployment", "api")
    room = budget.limit - budget.worker - budget.other
    return room // per_api_pod(docs) - surge(api, docs)


def pool_max_replicas(docs):
    """The most billing workers max_connections allows (#782): what is left after the api
    at its maximum, the worker and the other users, in whole billing-worker pods, less the
    rollout's extra pod (counted at that maximum). The ScaledObject's maximum (#784) is
    this number, and a test fails when it differs."""
    budget = connection_budget(docs)
    room = budget.limit - budget.api - budget.worker - budget.other
    pods = room // PER_WORKER_POD
    return max((m for m in range(pods + 1) if m + pool_surge(m) <= pods), default=0)


def pool_surge(replicas):
    """The billing-worker rollout's extra pods at `replicas`: the default 25 %, rounded up."""
    return -(-replicas * 25 // 100)


# --- the database's memory (#914) -----------------------------------------------------

# Measured when the kernel killed PostgreSQL at 3 GiB (103 connections under an API
# overload at 100k): 1,168 MiB shared at shared_buffers 1GB; 17 MiB private a connection
# (90th percentile) and 2 MiB of page tables.
SHARED_MEMORY_FACTOR = 1.15
CONNECTION_MEMORY = 19 * 2**20
# PostgreSQL's own processes, the instance manager and the kernel's share of the container
DATABASE_OVERHEAD = 256 * 2**20


def database_memory_needed(docs):
    """The bytes bss-db holds at its most: its shared memory, every connection that
    max_connections allows, one maintenance operation and the fixed rest. The page cache
    comes on top; the kernel takes it back before it kills."""
    parameters = find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
    return (
        setting_bytes(parameters["shared_buffers"]) * SHARED_MEMORY_FACTOR
        + int(parameters["max_connections"]) * CONNECTION_MEMORY
        + setting_bytes(parameters["maintenance_work_mem"])
        + DATABASE_OVERHEAD
    )


def setting_bytes(value):
    """A PostgreSQL memory setting with its unit as bytes; its units are powers of 1024."""
    units = {"kB": 2**10, "MB": 2**20, "GB": 2**30}
    return int(value[:-2]) * units[value[-2:]]


# --- the namespace's quota (#780) ----------------------------------------------------

# What runs in the namespace besides the Deployments at their most: the database at two
# instances (the failover experiment, K-06) plus the operator's join or initdb Job pod,
# the migration Job, and make lab-netcheck's probe pods (scripts/lab_netcheck.py).
DATABASE_INSTANCES = 2
TOOL_POD = {
    "requests": {"cpu": "10m", "memory": "32Mi"},
    "limits": {"cpu": "200m", "memory": "64Mi"},
}
TOOL_PODS = 2
QUOTA_KEYS = ("requests.cpu", "requests.memory", "limits.cpu", "limits.memory")


def quantity(value):
    """A CPU or memory quantity as a number: cores, or bytes."""
    text = str(value)
    units = {
        "m": 1e-3,
        "Ki": 2**10,
        "Mi": 2**20,
        "Gi": 2**30,
        "Ti": 2**40,
        "k": 1e3,
        "M": 1e6,
        "G": 1e9,
    }
    for suffix, factor in sorted(units.items(), key=lambda item: -len(item[0])):
        if text.endswith(suffix):
            return float(text[: -len(suffix)]) * factor
    return float(text)


def pod_resources(spec):
    """{"requests.cpu": ..., ...} of one pod as the quota counts it: the sum of its
    containers, or its largest init container when that is more."""
    found = {}
    for key in QUOTA_KEYS:
        kind, resource = key.split(".")
        main = sum(
            quantity(c.get("resources", {}).get(kind, {}).get(resource, 0))
            for c in spec["containers"]
        )
        init = max(
            (
                quantity(c.get("resources", {}).get(kind, {}).get(resource, 0))
                for c in spec.get("initContainers", [])
            ),
            default=0,
        )
        found[key] = max(main, init)
    return found


def quota_needed(docs):
    """What the namespace holds at its most, per ResourceQuota key (and `pods`)."""
    total = dict.fromkeys(QUOTA_KEYS, 0.0)
    pods = 0

    def add(resources, count):
        nonlocal pods
        for key in QUOTA_KEYS:
            total[key] += resources[key] * count
        pods += count

    for doc in docs:
        if doc["kind"] == "Deployment":
            count = most(doc, docs) + surge(doc, docs)
            if doc["metadata"]["name"] == "billing-worker":  # scaled up to its maximum (#782)
                most_pool = pool_max_replicas(docs)
                count = max(count, most_pool + pool_surge(most_pool))
            add(pod_resources(doc["spec"]["template"]["spec"]), count)
        elif doc["kind"] == "Job":
            add(pod_resources(doc["spec"]["template"]["spec"]), 1)
        elif doc["kind"] == "Cluster":
            database = {"containers": [{"resources": doc["spec"]["resources"]}]}
            add(pod_resources(database), DATABASE_INSTANCES + 1)
    add(pod_resources({"containers": [{"resources": TOOL_POD}]}), TOOL_PODS)
    return {**total, "pods": pods}


# --- the NetworkPolicies (K-11) ------------------------------------------------------


@dataclass(frozen=True)
class Endpoint:
    """One end of a connection as NetworkPolicies see it: a pod's namespace and labels, or
    an address outside every pod (`ip`)."""

    namespace: str | None
    labels: dict
    ip: str | None = None


def selects(selector, labels):
    """Whether a label selector (matchLabels and matchExpressions) matches `labels`."""
    if any(labels.get(k) != v for k, v in selector.get("matchLabels", {}).items()):
        return False
    for expression in selector.get("matchExpressions", []):
        key, operator, values = expression["key"], expression["operator"], expression.get("values")
        present = key in labels
        if (
            (operator == "In" and labels.get(key) not in values)
            or (operator == "NotIn" and present and labels[key] in values)
            or (operator == "Exists" and not present)
            or (operator == "DoesNotExist" and present)
        ):
            return False
    return True


def peer_matches(peer, namespace, endpoint):
    """Whether one `from`/`to` entry of a policy in `namespace` matches `endpoint`."""
    if "ipBlock" in peer:
        if endpoint.ip is None:
            return False
        address = ipaddress.ip_address(endpoint.ip)
        block = peer["ipBlock"]
        return address in ipaddress.ip_network(block["cidr"]) and not any(
            address in ipaddress.ip_network(e) for e in block.get("except", [])
        )
    if endpoint.ip is not None:
        return False
    if "namespaceSelector" in peer:
        names = {"kubernetes.io/metadata.name": endpoint.namespace}
        if not selects(peer["namespaceSelector"], names):
            return False
    elif endpoint.namespace != namespace:
        return False
    return selects(peer.get("podSelector", {}), endpoint.labels)


def port_matches(ports, port, protocol):
    if not ports:
        return True
    for entry in ports:
        if entry.get("protocol", "TCP") != protocol:
            continue
        low = entry.get("port")
        if low is None or low == port or (entry.get("endPort") and low <= port <= entry["endPort"]):
            return True
    return False


def policy_types(policy):
    spec = policy["spec"]
    return spec.get("policyTypes") or ["Ingress", *(["Egress"] if "egress" in spec else [])]


def direction_allows(policies, kind, subject, other, port, protocol):
    """Whether the policies that select `subject` let it send (Egress) to or receive
    (Ingress) from `other`; a pod no policy of that kind selects is not restricted."""
    if subject.ip is not None:
        return True
    selecting = [
        p
        for p in policies
        if p["metadata"].get("namespace") == subject.namespace
        and kind in policy_types(p)
        and selects(p["spec"]["podSelector"], subject.labels)
    ]
    if not selecting:
        return True
    peers_key, rules_key = ("to", "egress") if kind == "Egress" else ("from", "ingress")
    for policy in selecting:
        namespace = policy["metadata"]["namespace"]
        for rule in policy["spec"].get(rules_key, []):
            peers = rule.get(peers_key)
            if (peers is None or any(peer_matches(p, namespace, other) for p in peers)) and (
                port_matches(rule.get("ports"), port, protocol)
            ):
                return True
    return False


def network_allows(docs, source, target, port, protocol="TCP"):
    """Whether the rendered NetworkPolicies let `source` open `port` on `target`: the
    source's egress and the target's ingress must both allow it."""
    policies = [d for d in docs if d["kind"] == "NetworkPolicy"]
    return direction_allows(
        policies, "Egress", source, target, port, protocol
    ) and direction_allows(policies, "Ingress", target, source, port, protocol)
