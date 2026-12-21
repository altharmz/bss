"""lab_logs.py: the lab's optional logs profile, Loki and Alloy (K-13, #788).

Usage: lab_logs.py on | off | check

- on (make lab-logs-on; make lab-gitops and make lab-up with LOGS=1): sets the root
  Application's `logs` value, which adds the Application logs (Loki and Alloy from their
  pinned charts with deploy/k8s/logs, in the namespace `logs`) and Grafana's Loki data
  source (deploy/k8s/logs/grafana-values.yaml), and waits until every Application is
  Synced and Healthy. It first checks that each chart repository's index gives the pinned
  version the SHA-256 pinned here (Argo CD fetches the charts itself, K-14).
- off (make lab-logs-off): clears the value; Argo CD prunes the Application logs, and its
  finalizer deletes what it created (Loki's volume goes with its StatefulSet). Then the
  namespace `logs` is deleted and the target checks that nothing of the profile is left:
  no Application, no namespace, no pod, no cluster-wide role.
- check (make lab-logs-check): one request to the api through the ingress, its request id
  read from the response's X-Request-Id, then the log lines of that id found through
  Grafana's Loki data source - the path a person takes in Explore; and the profile's
  memory (kubectl top) within MEMORY_BUDGET.

The profile exists only on a lab Argo CD manages: there is no imperative install.

Decisions: docs/decisions/platform.md (K-13). Guide: docs/lab.md ("Logs (optional)").
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import lab
import lab_manifests as manifests

NAMESPACE = "logs"
APP = "logs"  # the Argo CD Application (deploy/argocd/apps/templates/logs.yaml)
LOGS = manifests.K8S / "logs"
LOKI_VALUES = LOGS / "loki-values.yaml"
ALLOY_VALUES = LOGS / "alloy-values.yaml"
GRAFANA_VALUES = LOGS / "grafana-values.yaml"  # kube-prometheus-stack's, with the profile on
LOKI_REPOSITORY = "https://grafana-community.github.io/helm-charts"
ALLOY_REPOSITORY = "https://grafana.github.io/helm-charts"
LOKI_RELEASE = "loki"
ALLOY_RELEASE = "alloy"
DATASOURCE = "loki"  # the uid of Grafana's Loki data source (grafana-values.yaml)
# The issue's budget for the profile's steady memory, in bytes (700 MB).
MEMORY_BUDGET = 700_000_000
# The cluster-wide objects the profile creates (Alloy's role and its binding).
CLUSTER_OBJECTS = (("clusterrole", ALLOY_RELEASE), ("clusterrolebinding", ALLOY_RELEASE))
REMOVE_TIMEOUT = 300
FIND_TIMEOUT = 120  # Alloy tails through the API and pushes about every second
# make lab-logs-check's request: open, served by the api, logged at INFO with its id.
PROBE_PATH = "/billing-status"
REQUEST_ID_HEADER = "X-Request-Id"
ON = ("1", "true", "yes", "on")
OFF = ("0", "false", "no", "off")

# Loki 3.7.11. The community chart: Grafana's own repository's loki chart is now the one
# of Grafana Enterprise Logs.
LOKI_CHART = lab.Tool(
    "loki-chart",
    "22.6.0",
    "https://github.com/grafana-community/helm-charts/releases/download/loki-22.6.0/"
    "loki-22.6.0.tgz",
    "8a744e0717b891bfaa93a39c33ccb4e9d201575da2f6ae166b308c7036330f03",
)
# Alloy v1.23.0.
ALLOY_CHART = lab.Tool(
    "alloy-chart",
    "1.17.0",
    "https://github.com/grafana/helm-charts/releases/download/alloy-1.17.0/alloy-1.17.0.tgz",
    "e2af4b49a3daac2ef6710c3ee77ea05bee785aa994964b808648a16a90c0147b",
)


def kubectl(*args, check=True):
    return lab.kubectl(*args, check=check)


def wanted(environ=os.environ):
    """LOGS= of make lab-gitops and lab-up: True (1, true, yes, on), False (0, false, no,
    off) or None (unset: keep what the lab has)."""
    value = (environ.get("LOGS") or "").strip().lower()
    if not value:
        return None
    if value in ON:
        return True
    if value in OFF:
        return False
    raise lab.LabError(f"LOGS={value!r}: use LOGS=1 (on) or LOGS=0 (off)")


def root_patch(on):
    """The root Application's merge patch: the logs profile on or off. A merge patch keeps
    the other values (the revision, the digests, the loadtest component)."""
    return {"spec": {"source": {"helm": {"valuesObject": {"logs": bool(on)}}}}}


def enabled(root):
    """Whether the root Application has the profile on."""
    values = (root or {}).get("spec", {}).get("source", {}).get("helm", {}).get("valuesObject", {})
    return bool(values.get("logs"))


def gitops():
    import lab_gitops  # noqa: PLC0415 - it imports this module

    return lab_gitops


def require_gitops(target):
    """The root Application: the profile is an Argo CD Application, nothing else."""
    root = gitops().application(gitops().ROOT_APP)
    if root is None:
        raise lab.LabError(
            f"{target}: the logs profile is an Argo CD Application and Argo CD does not manage"
            " this lab; make lab-gitops LOGS=1 installs both"
        )
    if not gitops().automated(root):
        raise lab.LabError(
            f"{target}: Argo CD's automated sync is paused (measurement mode or a running"
            " experiment): end it first (make lab-bench-release)"
        )
    return root


def patch_root(on):
    g = gitops()
    kubectl(
        "-n", g.NAMESPACE, "patch", "applications.argoproj.io", g.ROOT_APP, "--type", "merge",
        "-p", json.dumps(root_patch(on)),
    )  # fmt: skip


# --- on --------------------------------------------------------------------------------------


def turn_on(who):
    """The profile on, once the charts' index entries are the pinned ones; returns when
    every Application is Synced and Healthy."""
    g = gitops()
    started = time.monotonic()
    root = require_gitops(f"make {who}")
    g.verify_charts(g.LOGS_PLATFORM, who=who)
    if enabled(root):
        print(f"{who}: the logs profile is already on")
    patch_root(True)
    print(f"{who}: the root Application's logs value set: Loki and Alloy into {NAMESPACE}")
    g.wait_settled()
    print(f"{who}: the logs profile is on after {time.monotonic() - started:.0f} s")
    print(f"{who}: in Grafana ({grafana_url()}), Explore with the data source Loki, e.g.")
    print('  {namespace="bss"} | request_id="<the X-Request-Id of a response>"')
    print(f"{who}: make lab-logs-check proves it; make lab-logs-off removes it")


def grafana_url():
    import lab_monitoring  # noqa: PLC0415 - only for its constant

    return lab_monitoring.GRAFANA_URL


def cmd_on():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    turn_on("lab-logs-on")
    return 0


# --- off -------------------------------------------------------------------------------------


def leftovers():
    """What of the profile is still on the lab: the Application, the namespace (and so any
    pod or volume claim in it), the cluster-wide role and binding, a volume of Loki's."""
    g = gitops()
    found = []
    if g.application(APP) is not None:
        found.append(f"the Application {APP}")
    if kubectl("get", "namespace", NAMESPACE, check=False).returncode == 0:
        pods = kubectl("-n", NAMESPACE, "get", "pods", "-o", "name", check=False).stdout.split()
        found.append(f"the namespace {NAMESPACE} ({len(pods)} pods)")
    for kind, name in CLUSTER_OBJECTS:
        if kubectl("get", kind, name, check=False).returncode == 0:
            found.append(f"{kind} {name}")
    volumes = kubectl("get", "persistentvolumes", "-o", "json", check=False).stdout
    for volume in json.loads(volumes or "{}").get("items", []):
        claim = volume.get("spec", {}).get("claimRef", {})
        if claim.get("namespace") == NAMESPACE:
            found.append(f"the volume {volume['metadata']['name']} of {claim.get('name')}")
    return found


def wait_gone(what, test, timeout=REMOVE_TIMEOUT, every=3.0):
    deadline = time.monotonic() + timeout
    while test():
        if time.monotonic() > deadline:
            raise lab.LabError(f"{what} is still there after {timeout} s")
        time.sleep(every)


def cmd_off():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    g = gitops()
    started = time.monotonic()
    root = require_gitops("make lab-logs-off")
    if enabled(root):
        patch_root(False)
        print("lab-logs-off: the root Application's logs value cleared")
        g.wait_settled()
    wait_gone(f"the Application {APP}", lambda: g.application(APP) is not None)
    print(f"lab-logs-off: the Application {APP} and everything it created are deleted")
    kubectl("delete", "namespace", NAMESPACE, "--ignore-not-found", f"--timeout={REMOVE_TIMEOUT}s")
    wait_gone("the logs profile", lambda: bool(leftovers()), timeout=60)
    print(
        f"lab-logs-off: nothing of the logs profile is left (no Application, namespace, pod,"
        f" volume or cluster role) after {time.monotonic() - started:.0f} s"
    )
    return 0


# --- check -----------------------------------------------------------------------------------


def request_id(url, opener):
    """GET `url` and the response's request id (the api's X-Request-Id), whatever its
    status (/billing-status answers 503 while the daily run is overdue)."""
    request = urllib.request.Request(url, headers={"User-Agent": lab.USER_AGENT})  # noqa: S310
    try:
        with opener(request, 30) as response:
            rid = response.headers.get(REQUEST_ID_HEADER)
    except urllib.error.HTTPError as error:  # any status: the api logs every request
        rid = error.headers.get(REQUEST_ID_HEADER)
        error.close()
    if not rid:
        raise lab.LabError(f"{url}: no {REQUEST_ID_HEADER} in the response")
    return rid


def query(rid):
    """The LogQL that finds a request's lines: bss's namespace, the request id that Alloy
    keeps as structured metadata."""
    return f'{{namespace="bss"}} | request_id="{rid}"'


def ds_query(rid, window_ms, now_ms):
    """Grafana's /api/ds/query body for the lines of `rid` in the last `window_ms`."""
    return {
        "queries": [
            {
                "refId": "A",
                "datasource": {"type": "loki", "uid": DATASOURCE},
                "expr": query(rid),
                "queryType": "range",
                "maxLines": 100,
            }
        ],
        "from": str(now_ms - window_ms),
        "to": str(now_ms),
    }


def lines(answer):
    """(labels, line) of each log line in a /api/ds/query answer (Loki's data frames)."""
    found = []
    for result in answer.get("results", {}).values():
        if result.get("error"):
            raise lab.LabError(f"Grafana's Loki query failed: {result['error']}")
        for frame in result.get("frames", []):
            fields = frame.get("schema", {}).get("fields", [])
            values = frame.get("data", {}).get("values", [])
            names = [f.get("name") for f in fields]
            if "Line" not in names:
                continue
            column = values[names.index("Line")]
            labels = values[names.index("labels")] if "labels" in names else [{}] * len(column)
            found += list(zip(labels, column, strict=False))
    return found


def grafana_password():
    """Grafana's admin password from its Secret in the cluster (K-12); never printed."""
    import lab_monitoring  # noqa: PLC0415 - only for its constants

    result = kubectl(
        "-n", lab_monitoring.NAMESPACE, "get", "secret", lab_monitoring.GRAFANA_SECRET,
        "-o", "jsonpath={.data.admin-password}",
    )  # fmt: skip
    return base64.b64decode(result.stdout.strip()).decode()


def grafana_post(path, body, password, opener):
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    request = urllib.request.Request(  # noqa: S310 - the lab's Grafana over HTTPS
        f"{grafana_url()}{path}",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
            "User-Agent": lab.USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener(request, 30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:300]
        raise lab.LabError(f"Grafana {path}: HTTP {error.code} {detail}") from None


def find(rid, password, opener, timeout=FIND_TIMEOUT, every=3.0, clock=time):
    """The log lines of `rid` through Grafana, polled until Alloy has delivered them."""
    deadline = clock.monotonic() + timeout
    while True:
        now_ms = int(clock.time() * 1000)
        answer = grafana_post("/api/ds/query", ds_query(rid, 900_000, now_ms), password, opener)
        found = lines(answer)
        if found:
            return found
        if clock.monotonic() > deadline:
            raise lab.LabError(f"no log line of the request {rid} in Loki after {timeout} s")
        clock.sleep(every)


def memory():
    """The profile's memory, the sum of `kubectl top pods` in its namespace."""
    import lab_monitoring  # noqa: PLC0415 - only for its parser

    top = kubectl("-n", NAMESPACE, "top", "pods", "--no-headers", check=False)
    if top.returncode:
        raise lab.LabError(f"kubectl top pods -n {NAMESPACE}: {top.stderr.strip()}")
    print(top.stdout, end="")
    return lab_monitoring.memory_bytes(top.stdout)


def cmd_check():
    import lab_tls  # noqa: PLC0415 - it imports this module
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    g = gitops()
    app = g.application(APP)
    if app is None:
        raise lab.LabError("the logs profile is off: make lab-logs-on")
    sync, health, _, message = g.state(app)
    if (sync, health) != ("Synced", "Healthy"):
        raise lab.LabError(f"the Application {APP} is {sync} and {health}: {message}")
    print(f"lab-logs-check: the Application {APP} is Synced and Healthy")
    url = f"{lab_tls.url()}{PROBE_PATH}"
    rid = request_id(url, lab_tls.urlopen)
    print(f"lab-logs-check: GET {url} answered with {REQUEST_ID_HEADER}: {rid}")
    started = time.monotonic()
    found = find(rid, grafana_password(), lab_tls.urlopen)
    print(
        f"lab-logs-check: {len(found)} line(s) found through Grafana's Loki data source"
        f" after {time.monotonic() - started:.1f} s: {query(rid)}"
    )
    for labels, line in found:
        where = "/".join(str(labels.get(k, "?")) for k in ("namespace", "pod", "container"))
        print(f"  {where}: {line}")
    used = memory()
    print(
        f"lab-logs-check: the profile's memory {used / 1e6:.0f} MB"
        f" (budget {MEMORY_BUDGET / 1e6:.0f} MB, kubectl top)"
    )
    if used > MEMORY_BUDGET:
        print(f"lab-logs-check: {used / 1e6:.0f} MB is over the budget", file=sys.stderr)
        raise lab.LabError("the profile is over its memory budget")
    print("lab-logs-check: a request id from an API response finds its log lines in Grafana")
    return 0


def after_up():
    """make lab-up LOGS=1: the profile on when Argo CD manages the lab; on a fresh cluster
    make lab-gitops LOGS=1 (the same variable on its command line) installs it."""
    if wanted() is not True:
        return
    if gitops().application(gitops().ROOT_APP) is None:
        print(
            "lab-up: LOGS=1: Argo CD does not manage this lab yet; make lab-gitops LOGS=1"
            " installs the logs profile with it"
        )
        return
    turn_on("lab-up")
