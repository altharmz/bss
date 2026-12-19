"""lab_manifests.py: render the Kustomize manifests and check the rules they must keep (#775).

Used by `make lab-apply` (which renders the `local` overlay) and by
scripts/test_lab_manifests.py, which checks every rule below on the rendered output:

- `overlay_violations`: the `local` overlay patches only sizing, replicas, placement,
  storage and PostgreSQL parameters, and names the lab registry for its two images (K-04,
  portability rule 3).
- `connection_budget`: the workloads can never open more connections than PostgreSQL's
  `max_connections` allows (portability rule 5).
- `network_allows`: whether the rendered NetworkPolicies allow a connection, evaluated
  as Kubernetes does (both ends must allow it; K-11, #778). make lab-netcheck tries the
  same paths on the cluster.

Decisions: docs/decisions/platform.md. Guide: docs/lab.md.
"""

import ipaddress
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
K8S = ROOT / "deploy" / "k8s"
BASE = K8S / "base"
LOCAL = K8S / "overlays" / "local"
IMAGE = "bss"  # the image name in the base; an overlay names its registry
WEB_IMAGE = "bss-web"  # the admin UI's image (docker/web, #776)
IMAGES = (IMAGE, WEB_IMAGE)


def render(directory, kustomize):
    """The documents `kustomize build <directory>` renders, as dicts."""
    result = subprocess.run(  # noqa: S603 - the pinned kustomize and a repository path
        [kustomize, "build", str(directory)], check=True, capture_output=True, text=True
    )
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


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


# --- the connection budget (portability rule 5) --------------------------------------

# Connections outside the workloads' own: the migration Job, a restore or dump, a psql or
# reconciliation session, and CloudNativePG's instance manager and metrics exporter.
MIGRATION = 1
TOOLS = 3
OPERATOR = 5


@dataclass(frozen=True)
class Budget:
    api: int  # api replicas x processes x (pool + the log-level poller)
    worker: int  # worker replicas x (its connection + its poller)
    other: int
    limit: int  # max_connections - superuser_reserved_connections

    @property
    def total(self):
        return self.api + self.worker + self.other

    def __str__(self):
        return (
            f"api {self.api} + worker {self.worker} + migration, tools and operator "
            f"{self.other} = {self.total} of {self.limit}"
        )


def connection_budget(docs):
    """The connections the rendered workloads can open, against what PostgreSQL allows."""
    config = find(docs, "ConfigMap", "bss-config")["data"]
    parameters = find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
    api = find(docs, "Deployment", "api")["spec"].get("replicas", 1)
    workers = find(docs, "Deployment", "worker")["spec"].get("replicas", 1)
    processes = int(config["WEB_CONCURRENCY"])
    pool = int(config["DB_POOL_SIZE"])
    reserved = int(parameters.get("superuser_reserved_connections", 3))
    return Budget(
        api=api * processes * (pool + 1),
        worker=workers * 2,
        other=MIGRATION + TOOLS + OPERATOR,
        limit=int(parameters["max_connections"]) - reserved,
    )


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
