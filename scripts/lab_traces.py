"""lab_traces.py: the lab's optional traces profile, Tempo (K-13, #937).

Usage: lab_traces.py on | off | check

- on (make lab-traces-on [SAMPLE=<share>]; make lab-gitops and make lab-up with TRACES=1):
  sets the root Application's `traces` value, which adds the Application traces (Tempo from
  its pinned chart with deploy/k8s/traces, in the namespace `traces`), Grafana's Tempo data
  source, and the component deploy/k8s/components/tracing to the Applications bss (the
  collector's address) and bss-database (the path to it), and waits until every Application
  is Synced and Healthy. SAMPLE is the share of the requests traced, 0 to 1; unset keeps
  the component's.
- off (make lab-traces-off): clears both values; Argo CD prunes the Application traces and
  rolls bss back to pods without the address. Then the namespace goes, and the target checks
  that nothing of the profile is left, in bss neither.
- check (make lab-traces-check): MCP calls with a throwaway read token until one of them was
  sampled, then its trace through Grafana's Tempo data source: the tool call, the API request
  inside it and a SQL statement inside that; the spans Tempo refused since it started, since
  a trace may then lack some (#948); and the profile's memory (kubectl top) within
  MEMORY_BUDGET.

The profile exists only on a lab Argo CD manages, and bss's image must be one with
app/tracing.py (make lab-build after #935).

Decisions: docs/decisions/platform.md (K-13). Guide: docs/lab.md ("Traces (optional)").
"""

import base64
import json
import os
import re
import secrets
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import lab
import lab_logs
import lab_manifests as manifests

NAMESPACE = "traces"
APP = "traces"  # the Argo CD Application (deploy/argocd/apps/templates/traces.yaml)
TRACES = manifests.K8S / "traces"
TEMPO_VALUES = TRACES / "tempo-values.yaml"
GRAFANA_VALUES = TRACES / "grafana-values.yaml"  # kube-prometheus-stack's, with the profile on
POLICY = TRACES / "policy"
TEMPO_REPOSITORY = "https://grafana-community.github.io/helm-charts"
TEMPO_RELEASE = "tempo"
DATASOURCE = "tempo"  # the uid of Grafana's Tempo data source (grafana-values.yaml)
# The approved budget for the profile's steady memory, in bytes (#937).
MEMORY_BUDGET = 300_000_000
REMOVE_TIMEOUT = 300
TEMPO_PORT = 8485  # lab-traces-check's port-forward to Tempo, for its own counters
# make lab-traces-check: at 10 % sampling 50 calls leave no trace once in 200 runs; a token
# may make 60 calls a minute. Spans leave bss every 5 s.
CALLS, CALL_GAP = 50, 1.1
EXPORT_WAIT = 6.0
FIND_TIMEOUT = 60
TOOL = "list_customers"

# Tempo 3.1.2. The community chart: Grafana's own repository's tempo chart is deprecated.
TEMPO_CHART = lab.Tool(
    "tempo-chart",
    "3.2.2",
    "https://github.com/grafana-community/helm-charts/releases/download/tempo-3.2.2/"
    "tempo-3.2.2.tgz",
    "88ee1ed73b6b660b65ea22ad30085b139988ae96c75d03892d053b8c9dc6c0e7",
)


def kubectl(*args, check=True):
    return lab.kubectl(*args, check=check)


def wanted(environ=os.environ):
    """TRACES= of make lab-gitops and lab-up: True, False or None (unset: keep what the lab
    has), as LOGS=."""
    value = (environ.get("TRACES") or "").strip().lower()
    if not value:
        return None
    if value in lab_logs.ON:
        return True
    if value in lab_logs.OFF:
        return False
    raise lab.LabError(f"TRACES={value!r}: use TRACES=1 (on) or TRACES=0 (off)")


def sample(environ=os.environ):
    """SAMPLE=: the share of the requests traced as the chart's value, "" when unset."""
    value = (environ.get("SAMPLE") or "").strip()
    if value and not (re.fullmatch(r"[01]|0?\.[0-9]{1,4}|1\.0", value)):
        raise lab.LabError(f"SAMPLE={value!r}: a share from 0 to 1, such as 0.1 or 1")
    return value


def root_patch(on, share=""):
    """The root Application's merge patch: the profile on or off, and its share."""
    values = {"traces": bool(on), "tracesSample": share if on else ""}
    return {"spec": {"source": {"helm": {"valuesObject": values}}}}


def setting(root):
    """(on, share) as the root Application has them."""
    values = (root or {}).get("spec", {}).get("source", {}).get("helm", {}).get("valuesObject", {})
    return bool(values.get("traces")), str(values.get("tracesSample") or "")


def share(root):
    """The share of the requests traced as a number; 0 with the profile off."""
    on, given = setting(root)
    default = next(e["value"] for e in manifests.TRACING_ENVS if e["name"] == "BSS_TRACING_SAMPLE")
    return float(given or default) if on else 0.0


def patch_root(on, share=""):
    g = lab_logs.gitops()
    kubectl(
        "-n", g.NAMESPACE, "patch", "applications.argoproj.io", g.ROOT_APP, "--type", "merge",
        "-p", json.dumps(root_patch(on, share)),
    )  # fmt: skip


def require_gitops(target):
    """The root Application, and Argo CD's sync on: the profile is an Application."""
    g = lab_logs.gitops()
    root = g.application(g.ROOT_APP)
    if root is None:
        raise lab.LabError(
            f"{target}: the traces profile is an Argo CD Application and Argo CD does not manage"
            " this lab; make lab-gitops TRACES=1 installs both"
        )
    if not g.automated(root):
        raise lab.LabError(
            f"{target}: Argo CD's automated sync is paused (measurement mode or a running"
            " experiment): end it first (make lab-bench-release)"
        )
    return root


# --- on --------------------------------------------------------------------------------------


def turn_on(who):
    g = lab_logs.gitops()
    started = time.monotonic()
    share = sample()
    root = require_gitops(f"make {who}")
    g.verify_charts(g.TRACES_PLATFORM, who=who)
    if setting(root)[0]:
        print(f"{who}: the traces profile is already on")
    patch_root(True, share)
    print(
        f"{who}: the root Application's traces value set: Tempo into {NAMESPACE}, bss sends"
        f" the spans of {f'a share of {share}' if share else 'the default share (0.1)'}"
    )
    g.wait_settled()
    print(f"{who}: the traces profile is on after {time.monotonic() - started:.0f} s")
    print(f"{who}: in Grafana ({lab_logs.grafana_url()}), Explore with the data source Tempo, e.g.")
    print('  { span.bss.request_id = "<the X-Request-Id of a response>" }')
    print(f"{who}: make lab-traces-check proves it; make lab-traces-off removes it")


def cmd_on():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    turn_on("lab-traces-on")
    return 0


# --- off -------------------------------------------------------------------------------------


def senders(listed):
    """The Deployments of bss whose pods have a collector's address (`kubectl get -o json`)."""
    return sorted(
        d["metadata"]["name"]
        for d in listed.get("items", [])
        if any(
            e["name"] == "BSS_TRACING_URL" and e.get("value")
            for c in d["spec"]["template"]["spec"]["containers"]
            for e in c.get("env", [])
        )
    )


def leftovers():
    """What of the profile is still on the lab: the Application, the namespace, a volume of
    Tempo's, and in bss the network path or a workload that still sends spans."""
    found = []
    if lab_logs.gitops().application(APP) is not None:
        found.append(f"the Application {APP}")
    if kubectl("get", "namespace", NAMESPACE, check=False).returncode == 0:
        found.append(f"the namespace {NAMESPACE}")
    volumes = kubectl("get", "persistentvolumes", "-o", "json", check=False).stdout
    for volume in json.loads(volumes or "{}").get("items", []):
        if volume.get("spec", {}).get("claimRef", {}).get("namespace") == NAMESPACE:
            found.append(f"the volume {volume['metadata']['name']}")
    policy = kubectl("-n", "bss", "get", "networkpolicy", "tracing", check=False)
    if policy.returncode == 0:
        found.append("the NetworkPolicy tracing in bss")
    listed = kubectl("-n", "bss", "get", "deployments", "-o", "json", check=False).stdout
    found += [f"bss/{name} still sends spans" for name in senders(json.loads(listed or "{}"))]
    return found


def cmd_off():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    g = lab_logs.gitops()
    started = time.monotonic()
    root = require_gitops("make lab-traces-off")
    if setting(root)[0]:
        patch_root(False)
        print("lab-traces-off: the root Application's traces value cleared")
        g.wait_settled()
    lab_logs.wait_gone(f"the Application {APP}", lambda: g.application(APP) is not None)
    kubectl("delete", "namespace", NAMESPACE, "--ignore-not-found", f"--timeout={REMOVE_TIMEOUT}s")
    lab_logs.wait_gone("the traces profile", lambda: bool(leftovers()), timeout=120)
    print(
        "lab-traces-off: nothing of the traces profile is left (no Application, namespace or"
        f" volume, and no pod of bss sends spans) after {time.monotonic() - started:.0f} s"
    )
    return 0


# --- check -----------------------------------------------------------------------------------


def grafana_get(path, password, opener):
    """GET through Grafana's proxy of the Tempo data source; None for a 404."""
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    request = urllib.request.Request(  # noqa: S310 - the lab's Grafana over HTTPS
        f"{lab_logs.grafana_url()}/api/datasources/proxy/uid/{DATASOURCE}{path}",
        headers={
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
            "User-Agent": lab.USER_AGENT,
        },
    )
    try:
        with opener(request, 30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:300]
        if error.code == 404:
            return None
        raise lab.LabError(f"Grafana's Tempo {path}: HTTP {error.code} {detail}") from None


def search_path(started, now):
    """Tempo's search for the check's tool calls since `started` (Unix seconds)."""
    query = f'{{ name = "tool {TOOL}" }}'
    return "/api/search?" + urllib.parse.urlencode(
        {"q": query, "start": int(started) - 1, "end": int(now) + 2, "limit": 5}
    )


def attributes(entries):
    """An OTLP attribute list as a dict."""
    return {a["key"]: next(iter(a.get("value", {}).values()), None) for a in entries}


def spans(answer):
    """The spans of a trace answer (OTLP JSON): dicts with service, name, id, parent and
    attributes."""
    trace = (answer or {}).get("trace", answer or {})
    found = []
    for resource in trace.get("resourceSpans", trace.get("batches", [])):
        service = attributes(resource.get("resource", {}).get("attributes", [])).get("service.name")
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                found.append(
                    {
                        "service": service,
                        "name": span.get("name", ""),
                        "id": span.get("spanId"),
                        "parent": span.get("parentSpanId") or None,
                        "attributes": attributes(span.get("attributes", [])),
                        "ms": (
                            int(span.get("endTimeUnixNano", 0))
                            - int(span.get("startTimeUnixNano", 0))
                        )
                        / 1e6,
                    }
                )
    return found


def chain(found):
    """(the tool call, the API request inside it, a SQL statement inside that), or None."""
    for tool in (s for s in found if s["service"] == "bss-mcp" and not s["parent"]):
        for request in (s for s in found if s["parent"] == tool["id"]):
            for sql in (s for s in found if s["parent"] == request["id"]):
                if request["service"] == "bss-api" and "db.query.text" in sql["attributes"]:
                    return tool, request, sql
    return None


def call_tool(url, token, number, opener):
    """One tools/call over HTTP; its status."""
    body = {
        "jsonrpc": "2.0",
        "id": number,
        "method": "tools/call",
        "params": {"name": TOOL, "arguments": {"limit": 1}},
    }
    request = urllib.request.Request(  # noqa: S310 - the lab's ingress over HTTPS
        f"{url}/mcp",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": lab.USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener(request, 30) as response:
            return response.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code


def find(call, get, clock=time):
    """Calls until one was sampled and its whole chain is in Tempo: (calls made, its spans,
    chain). The three parts come from two processes, each with its own 5 s batch."""
    started = clock.time()
    for number in range(1, CALLS + 1):
        status = call(number)
        if status != 200:
            raise lab.LabError(f"the MCP call {TOOL} answered {status}")
        clock.sleep(CALL_GAP)
        if number % 10 and number != CALLS:
            continue
        clock.sleep(EXPORT_WAIT)
        deadline = clock.monotonic() + FIND_TIMEOUT
        while True:
            hits = (get(search_path(started, clock.time())) or {}).get("traces") or []
            for hit in hits:
                found = spans(get(f"/api/v2/traces/{hit['traceID']}"))
                parts = chain(found)
                if parts:
                    return number, found, parts
            if not hits or clock.monotonic() > deadline:
                break  # none sampled yet: call again
            clock.sleep(3.0)
    raise lab.LabError(f"no whole trace of {CALLS} MCP calls in Tempo")


def refused(metrics):
    """{reason: spans} Tempo refused since it started, from its /metrics text."""
    found = {}
    for line in metrics.splitlines():
        match = re.match(r'tempo_discarded_spans_total\{.*?reason="([^"]+)".*?\} (\S+)', line)
        if match:
            found[match[1]] = found.get(match[1], 0) + int(float(match[2]))
    return {reason: count for reason, count in sorted(found.items()) if count}


def refused_spans():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    with workloads.port_forward("tempo", TEMPO_PORT, NAMESPACE, target=3200) as base:
        with urllib.request.urlopen(f"{base}/metrics", timeout=30) as response:  # noqa: S310 - a local port-forward
            return refused(response.read().decode())


def memory():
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
    g = lab_logs.gitops()
    app = g.application(APP)
    if app is None:
        raise lab.LabError("the traces profile is off: make lab-traces-on")
    sync, health, _, message = g.state(app)
    if (sync, health) != ("Synced", "Healthy"):
        raise lab.LabError(f"the Application {APP} is {sync} and {health}: {message}")
    print(f"lab-traces-check: the Application {APP} is Synced and Healthy")
    made = workloads.in_pod(
        "mcp", "python", "-m", "bss_mcp.tokens", "create",
        f"traces-check-{secrets.token_hex(3)}", "--scope", "read",
    )  # fmt: skip
    token = made.stdout.splitlines()[0].strip()  # never printed
    token_id = re.search(r"id (\S+)", made.stderr).group(1)
    password = lab_logs.grafana_password()
    try:
        calls, found, (tool, request, sql) = find(
            lambda number: call_tool(lab_tls.url(), token, number, lab_tls.urlopen),
            lambda path: grafana_get(path, password, lab_tls.urlopen),
        )
    finally:
        workloads.in_pod("mcp", "python", "-m", "bss_mcp.tokens", "revoke", token_id, check=False)
    print(f"lab-traces-check: one of {calls} MCP calls was sampled; its trace, {len(found)} spans:")
    print(f"  {tool['service']}: {tool['name']}")
    print(f"    {request['service']}: {request['name']}")
    print(f"      {sql['name']}: {sql['attributes']['db.query.text'][:100]}")
    lost = refused_spans()
    print(
        "lab-traces-check: spans Tempo refused since it started: "
        + (
            ", ".join(f"{count} ({reason})" for reason, count in lost.items())
            + "; traces of that time may lack some"
            if lost
            else "none"
        )
    )
    used = memory()
    print(
        f"lab-traces-check: the profile's memory {used / 1e6:.0f} MB"
        f" (budget {MEMORY_BUDGET / 1e6:.0f} MB, kubectl top)"
    )
    if used > MEMORY_BUDGET:
        print(f"lab-traces-check: {used / 1e6:.0f} MB is over the budget", file=sys.stderr)
        raise lab.LabError("the profile is over its memory budget")
    print("lab-traces-check: an MCP call's trace reaches down to its SQL in Grafana")
    return 0


# --- where the time of the requests went (make lab-bench-api, #938) --------------------------

SLICES = 6  # a search returns the newest traces: a window is asked for in parts
REQUESTS = '{ resource.service.name = "bss-api" && kind = server }'


def breakdown(found):
    """Per API request of a trace: its route, its milliseconds, and how many of them it
    waited for a pooled connection, ran SQL, and did anything else (Python, and waiting for
    a CPU or the interpreter). A request runs its statements one after the other."""
    rows = []
    for request in (
        s for s in found if s["service"] == "bss-api" and "http.route" in s["attributes"]
    ):
        inside = [s for s in found if s["parent"] == request["id"]]
        wait = sum(s["ms"] for s in inside if s["name"] == "db.pool.wait")
        sql = [s["ms"] for s in inside if "db.query.text" in s["attributes"]]
        rows.append(
            {
                "route": request["name"],
                "total": request["ms"],
                "wait": wait,
                "sql": sum(sql),
                "statements": len(sql),
                "other": max(0.0, request["ms"] - wait - sum(sql)),
            }
        )
    return rows


def time_shares(rows):
    """Over the requests: their median and p95, each part's mean and its share of the time."""
    if not rows:
        return None
    totals = sorted(r["total"] for r in rows)
    whole = sum(totals) or 1.0
    return {
        "requests": len(rows),
        "p50": round(statistics.median(totals), 1),
        "p95": round(totals[int(0.95 * (len(totals) - 1))], 1),
        "statements": round(statistics.mean(r["statements"] for r in rows), 1),
        "statement_ms": round(
            sum(r["sql"] for r in rows) / (sum(r["statements"] for r in rows) or 1), 2
        ),
        **{
            part: {
                "mean_ms": round(statistics.mean(r[part] for r in rows), 1),
                "share": round(sum(r[part] for r in rows) / whole, 3),
            }
            for part in ("wait", "sql", "other")
        },
    }


def requests_between(start, end, get, limit=300):
    """The breakdown of up to `limit` traced requests spread over [start, end]."""
    rows, seen, length = [], set(), (end - start) / SLICES
    for i in range(SLICES):
        query = {
            "q": REQUESTS,
            "start": int(start + i * length),
            "end": int(start + (i + 1) * length),
            "limit": limit // SLICES,
        }
        answer = get("/api/search?" + urllib.parse.urlencode(query)) or {}
        for hit in answer.get("traces") or []:
            if hit["traceID"] not in seen:
                seen.add(hit["traceID"])
                rows += breakdown(spans(get(f"/api/v2/traces/{hit['traceID']}")))
    return rows


def after_up():
    """make lab-up TRACES=1: the profile on when Argo CD manages the lab; on a fresh cluster
    make lab-gitops TRACES=1 installs it."""
    if wanted() is not True:
        return
    g = lab_logs.gitops()
    if g.application(g.ROOT_APP) is None:
        print(
            "lab-up: TRACES=1: Argo CD does not manage this lab yet; make lab-gitops TRACES=1"
            " installs the traces profile with it"
        )
        return
    turn_on("lab-up")
