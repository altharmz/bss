"""lab_checks.py: the lab's manifest and secret checks, without a cluster (#777).

Usage: lab_checks.py check | schemas | scan-commit COMMIT

`check` (make lab-check; the commit hook runs it when deploy/, a compose file, mk/lab.mk
or a lab script changes) runs, in order, and reports every failure:

- render: `kustomize build` of every overlay under deploy/k8s/overlays, and of the
  `local` overlay with each component under deploy/k8s/components (the `loadtest`
  component, K-04);
- kubeconform: every rendered object against its schema, strict (no unknown field), from
  the schemas `make lab-tools` installs: Kubernetes v1.37.4 (the lab's k3s) and the CRDs
  in use (CloudNativePG, Traefik, the monitoring stack's, KEDA's, cert-manager's),
  generated from their pinned, SHA-256-verified manifests. An object without a pinned schema fails;
- kube-linter: the rendered objects, their images pinned by a digest as `make lab-apply`
  deploys them, with the reviewed config deploy/kube-linter.yaml;
- secrets: no file under deploy/ holds a Secret with data, a sealed secret or a private
  key, and no render contains a Secret;
- overlay rule: every overlay is sizing-only (lab_manifests.overlay_violations, K-04), and
  the only component is `loadtest`, which adds only the test environment and the pinned
  clock (lab_manifests.component_violations, #786);
- compose drift: every setting compose.prod.yaml gives the app, the worker or mcp reaches
  the same lab workload (its ConfigMap, env or Secret keys) or is in DRIFT_ALLOWED with a
  reason;
- lab targets: every target in mk/lab.mk is in the `lab` group of make help, none in ops.

The tools run with an unreachable proxy, so a check that tried the network would fail
instead of passing on what it fetched: everything comes from `make lab-tools`.

`schemas` installs the schemas (`make lab-tools` runs it). `scan-commit` is the pre-push
scan of the deploy/ files a commit adds or changes: it prints `file: reason` per finding,
never a value.

Decisions: docs/decisions/platform.md (K-04, K-12). Guide: docs/lab.md ("Checks").
"""

import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import lab
import lab_autoscaling
import lab_gitops
import lab_logs
import lab_manifests as manifests
import lab_monitoring
import lab_tls
import lab_traces
import lab_workloads
import yaml

ROOT = lab.ROOT
DEPLOY = ROOT / "deploy"
K8S = DEPLOY / "k8s"
LINTER_CONFIG = DEPLOY / "kube-linter.yaml"
COMPOSE_PROD = ROOT / "compose.prod.yaml"
LAB_MK = ROOT / "mk" / "lab.mk"
SCHEMAS = lab.DATA_HOME / "bss" / "lab" / "schemas"
# What `make lab-apply` puts in place of the image names (K-05); the linter sees the same.
PLACEHOLDER_DIGEST = "sha256:" + "0" * 64
# Any HTTP(S) request of a tool fails at once: the checks need no network.
OFFLINE = "http://127.0.0.1:9"

# --- schemas ---------------------------------------------------------------------------

# The Kubernetes schemas of the kinds in use, for the lab's version (kubectl and k3s,
# K-03), from yannh/kubernetes-json-schema at a fixed commit, each pinned by SHA-256. A new
# kind fails kubeconform until its schema is pinned here.
KUBERNETES = "v1.37.4"
SCHEMA_COMMIT = "d1c4696e4196b30341bd6831f1eaead0585ce936"
CORE_SCHEMAS = {
    "configmap-v1": "fed751af12c2873a7db2b4cd1294c2959497fda8520f1fc8e5d21adf967ad72e",
    "deployment-apps-v1": "0b64451c0b8c36ea06dfebf952718810ae24a07779fb0ed2a6b03f1cc8735a54",
    "horizontalpodautoscaler-autoscaling-v2": (
        "932a0ed880648021d4ed951b65d2818980d6ecbf39663daa81951c5b974a38a2"
    ),
    "ingress-networking-v1": "4e0f63ad84c2bf22565e489d1f4b885ddaa9f6bf7cff1ddd562553760afe4d79",
    "job-batch-v1": "1dbe7c98d227ab2614d85d4e70c2d04872239bb91c4ed30abc2cfadccef40e4b",
    "limitrange-v1": "de9bfabf9ea0bff36b71e5e686d3ecce5246b098061f39a70549f82f8f03acd7",
    "namespace-v1": "324fae677b98d1a6d54340db0c334d053e8ffbafceb3f73326e41de2610d5843",
    "networkpolicy-networking-v1": (
        "f6324cc464f62228b0418f438d167208e4f86c7e3677ba30f608e79a8b26ba79"
    ),
    "persistentvolumeclaim-v1": "71ef77ba30d96ec6d07bcfd8af9884ab83f4d877484579cad7f517804216bc1c",
    "poddisruptionbudget-policy-v1": (
        "0f7e20f2683a2c5a1b890a14f8837d41c70dd0237eb44ba1f4204ae9c2138f4d"
    ),
    "resourcequota-v1": "9546ed313e622ea84a0ab1ec7ef7e683f05acfbfe97beb746f0b5be6407691df",
    "service-v1": "8bf019854daed511e7c174896a898173fa65d88ec5937c687a37303d4cc9351b",
    "serviceaccount-v1": "8193d6c3561475c6d3d5c44e1faedb1df53905373d904bc17015694326d659cf",
}
# The CRDs in use: CloudNativePG's from the release manifest lab-apply installs, Traefik's
# Middleware from the chart k3s v1.37.4 bundles (traefik-crd 42.4.1), and the monitoring
# ones (ServiceMonitor, PodMonitor, PrometheusRule) from the kube-prometheus-stack chart
# make lab-monitoring installs (#779), KEDA's ScaledObject from the release manifest of
# the chart make lab-autoscaling installs (#784), Argo CD's Application and AppProject
# from the release of the chart make lab-gitops installs (#785), and cert-manager's
# Certificate and ClusterIssuer from the release of the chart make lab-tls installs (#787).
TRAEFIK_CRDS = lab.Tool(
    "traefik-middleware-crd",
    "42.4.1",
    "https://raw.githubusercontent.com/traefik/traefik-helm-chart/v42.4.1/traefik/crds/"
    "traefik.io_middlewares.yaml",
    "74e5a59b03ab51915e22f7c7476e08612e0b58400193704cc9d0baa3c5fa286e",
)
CRD_SOURCES = (
    lab_workloads.CNPG,
    TRAEFIK_CRDS,
    lab_monitoring.CHART,
    lab_autoscaling.CRDS,
    *lab_gitops.CRDS,
    lab_tls.CRDS,
)
# The charts make lab-check renders offline (their images pinned by digest): fetched and
# verified by make lab-tools with the schemas. The monitoring chart is a CRD source too.
# Argo CD's chart and the CloudNativePG chart its Application installs (#785),
# cert-manager's (#787), Loki's and Alloy's of the logs profile (#788) and
# Tempo's of the traces profile (#937).
CHARTS = (
    lab_monitoring.CHART,
    lab_autoscaling.CHART,
    lab_gitops.CHART,
    lab_gitops.CNPG_CHART,
    lab_tls.CHART,
    lab_logs.LOKI_CHART,
    lab_logs.ALLOY_CHART,
    lab_traces.TEMPO_CHART,
)
CONVERTER = 1  # the version of crd_schemas: a change installs the schemas again


def core_tools():
    return [
        lab.Tool(
            f"schema-{name}",
            KUBERNETES,
            "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/"
            f"{SCHEMA_COMMIT}/{KUBERNETES}-standalone-strict/{name}.json",
            digest,
        )
        for name, digest in sorted(CORE_SCHEMAS.items())
    ]


def pins():
    """Names every pinned input of the installed schemas: a change means install again."""
    sources = [(t.url, t.sha256) for t in [*core_tools(), *CRD_SOURCES, *CHARTS]]
    return hashlib.sha256(json.dumps([CONVERTER, sources]).encode()).hexdigest()


def schema_name(kind, api_version):
    """kubeconform's file name for a kind: `{{ .ResourceKind }}{{ .KindSuffix }}.json`."""
    group, _, version = api_version.rpartition("/")
    suffix = f"-{group.split('.')[0]}-{version}" if group else f"-{version}"
    return f"{kind.lower()}{suffix.lower()}.json"


def strict(node):
    """An OpenAPI v3 schema of a CRD as a strict JSON schema, in place: an object with
    `properties` allows no other key (unless it preserves unknown fields), and `nullable`
    becomes a null type."""
    if isinstance(node, list):
        for item in node:
            strict(item)
        return node
    if not isinstance(node, dict):
        return node
    if (
        "properties" in node
        and "additionalProperties" not in node
        and not node.get("x-kubernetes-preserve-unknown-fields")
    ):
        node["additionalProperties"] = False
    if node.pop("nullable", False) and isinstance(node.get("type"), str):
        node["type"] = [node["type"], "null"]
    for key in ("properties", "patternProperties", "definitions"):
        for child in node.get(key, {}).values():
            strict(child)
    for key in ("items", "additionalProperties", "not", "allOf", "anyOf", "oneOf"):
        if key in node:
            strict(node[key])
    return node


class CrdLoader(yaml.SafeLoader):
    """SafeLoader without YAML 1.1's `=` value tag: a CRD's enum may list "=" unquoted
    (the monitoring chart's do), which is a plain string to Kubernetes."""


CrdLoader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] != "tag:yaml.org,2002:value"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def crd_schemas(text):
    """(file name, strict JSON schema) of every served version of every CRD in `text`."""
    for doc in yaml.load_all(text, Loader=CrdLoader):  # noqa: S506 - a SafeLoader
        if not isinstance(doc, dict) or doc.get("kind") != "CustomResourceDefinition":
            continue
        spec = doc["spec"]
        for version in spec["versions"]:
            schema = version.get("schema", {}).get("openAPIV3Schema")
            if schema is not None:
                name = schema_name(spec["names"]["kind"], f"{spec['group']}/{version['name']}")
                yield name, strict(copy.deepcopy(schema))


def crd_texts(source, data):
    """The YAML texts holding the CRDs of a verified source: the manifest itself, or for
    the monitoring chart the files of its CRD directory."""
    if source != lab_monitoring.CHART:
        return [data.decode()]
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        return [
            archive.extractfile(member).read().decode()
            for member in sorted(archive.getmembers(), key=lambda m: m.name)
            if member.isfile()
            and member.name.startswith(lab_monitoring.CHART_CRDS)
            and member.name.endswith(".yaml")
        ]


def install_schemas(
    target=SCHEMAS, downloads=lab.DOWNLOADS, core=None, crds=CRD_SOURCES, charts=CHARTS
):
    """Verify every pinned source (`core`: the Kubernetes schema downloads, `crds`: the
    manifests with CRDs, `charts`: the charts make lab-check renders, only cached), then
    replace `target` with the schemas: a bad checksum installs none and leaves the
    installed ones as they were."""
    core = core_tools() if core is None else core
    files = {f"{t.name.removeprefix('schema-')}.json": lab.fetch(t, downloads) for t in core}
    for source in crds:
        for text in crd_texts(source, lab.fetch(source, downloads)):
            for name, schema in crd_schemas(text):
                files[name] = json.dumps(schema, indent=1).encode()
    for chart in charts:
        lab.fetch(chart, downloads)  # cached for make lab-check's offline helm template
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=target.parent, prefix=".schemas."))
    for name, content in files.items():
        (staging / name).write_bytes(content)
    (staging / "PINS").write_text(pins() + "\n")
    if target.exists():
        shutil.rmtree(target)
    os.replace(staging, target)
    print(f"lab-tools: {len(files)} schemas (Kubernetes {KUBERNETES} and the CRDs) -> {target}")
    return target


def schema_dir(target=SCHEMAS):
    try:
        installed = (target / "PINS").read_text().strip()
    except OSError:
        raise lab.LabError(f"no schemas in {target}: run make lab-tools") from None
    if installed != pins():
        raise lab.LabError(f"the schemas in {target} are out of date: run make lab-tools")
    return target


# --- the checks ------------------------------------------------------------------------


class Failed(Exception):
    """A check found problems; the message lists them."""


def offline_env():
    proxies = {key: OFFLINE for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
    return {**os.environ, **proxies, "NO_PROXY": "", "no_proxy": ""}


def tool_run(args, stdin=None):
    return subprocess.run(  # noqa: S603 - the pinned lab tools and repository paths
        args, input=stdin, capture_output=True, text=True, check=False, env=offline_env()
    )


def targets(k8s=K8S):
    """(name, directory to build, component or None): every overlay, the `local` overlay
    with each component, the monitoring kustomization (#779), the autoscaling one (#784)
    and the TLS one (#787)."""
    overlays = sorted(
        p for p in (k8s / "overlays").glob("*") if (p / "kustomization.yaml").is_file()
    )
    found = [(f"overlays/{p.name}", p, None) for p in overlays]
    for name in ("monitoring", "autoscaling", "tls", "traces/policy"):
        if (k8s / name / "kustomization.yaml").is_file():
            found.append((name, k8s / name, None))
    for component in sorted((k8s / "components").glob("*")):
        if (component / "kustomization.yaml").is_file():
            found.append(
                (
                    f"overlays/local+components/{component.name}",
                    k8s / "overlays" / "local",
                    component,
                )
            )
    return found


def build(directory, component, kustomize):
    """The rendered YAML of `directory` (with `component`), or Failed with kustomize's error."""
    with tempfile.TemporaryDirectory() as temporary:
        root = directory
        if component is not None:
            root = Path(temporary)
            (root / "kustomization.yaml").write_text(
                yaml.safe_dump(
                    {
                        "apiVersion": "kustomize.config.k8s.io/v1beta1",
                        "kind": "Kustomization",
                        "resources": [os.path.relpath(directory, root)],
                        "components": [os.path.relpath(component, root)],
                    }
                )
            )
        result = tool_run([kustomize, "build", str(root)])
    if result.returncode:
        raise Failed(result.stderr.strip() or f"kustomize exited {result.returncode}")
    return result.stdout


def pinned(text):
    """The rendered objects with the bss images pinned by a digest, as lab-apply deploys
    them."""
    docs = [doc for doc in yaml.safe_load_all(text) if doc]
    for image in manifests.IMAGES:
        for _, spec in manifests.pod_specs(docs):
            for container in spec.get("initContainers", []) + spec["containers"]:
                name = container["image"]
                if name.rsplit("/", 1)[-1] == image and "@" not in name:
                    container["image"] = f"{name}@{PLACEHOLDER_DIGEST}"
    return docs


def kubeconform(text, schemas, binary):
    location = f"{schemas}/{{{{ .ResourceKind }}}}{{{{ .KindSuffix }}}}.json"
    result = tool_run(
        [binary, "-strict", "-summary", "-output", "text", "-schema-location", location, "-"],
        stdin=text,
    )
    if result.returncode:
        raise Failed((result.stdout + result.stderr).strip())
    return result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""


def kube_linter(docs, binary, config=LINTER_CONFIG):
    with tempfile.TemporaryDirectory() as temporary:
        rendered = Path(temporary) / "rendered.yaml"
        rendered.write_text(yaml.safe_dump_all(docs))
        result = tool_run([binary, "lint", "--config", str(config), str(rendered)])
    if result.returncode:
        output = (result.stdout + result.stderr).replace(str(rendered), "rendered")
        raise Failed(output.strip())


PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")


def secret_findings(name, text):
    """The reasons `text` (a file named `name`) may not be committed under deploy/: a
    private key, or a Secret (or sealed secret) with data. Never the value itself."""
    found = []
    if PRIVATE_KEY.search(text):
        found.append(f"{name}: holds private-key material")
    if not name.endswith((".yaml", ".yml")):
        return found
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return found  # kustomize fails on it, by name
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        kind = doc.get("kind")
        data = {key for key in ("data", "stringData", "binaryData") if doc.get(key)}
        if kind == "Secret" and data:
            found.append(
                f"{name}: a Secret with {' and '.join(sorted(data))}"
                " (K-12: lab secrets are generated in the cluster)"
            )
        elif kind == "SealedSecret" or (kind != "ConfigMap" and doc.get("stringData")):
            found.append(f"{name}: a {kind} with secret data (K-12)")
    return found


def scan_deploy(deploy=DEPLOY):
    found = []
    for path in sorted(p for p in deploy.rglob("*") if p.is_file()):
        found += secret_findings(
            str(path.relative_to(deploy.parent)), path.read_text(errors="replace")
        )
    return found


def rendered_secrets(docs):
    return [
        f"the render holds Secret/{doc['metadata']['name']}"
        for doc in docs
        if doc["kind"] == "Secret"
    ]


def cached(tool, downloads=lab.DOWNLOADS):
    """A verified download make lab-tools left in the cache; never fetched here."""
    path = downloads / f"{tool.name}-{tool.version}-{tool.sha256[:12]}"
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != tool.sha256:
        raise Failed(f"{tool.name} {tool.version} is not in {downloads}: run make lab-tools")
    return path


# chart_images' results by (chart, release, values text): a chart renders in seconds, and
# the fixtures of the tests check the same values many times.
_CHART_RESULTS = {}


def chart_images(values, helm, downloads=lab.DOWNLOADS, chart=None, release=None):
    """`helm template` of a pinned chart (the monitoring chart unless `chart`, a lab.Tool,
    and `release`, (name, namespace), say otherwise) with `values`, offline: every image it
    runs must be pinned by digest (public-repository rules). The image count."""
    chart = chart or lab_monitoring.CHART
    name, namespace = release or (lab_monitoring.RELEASE, lab_monitoring.NAMESPACE)
    key = (chart.sha256, str(downloads), name, namespace, Path(values).read_text())
    if key not in _CHART_RESULTS:
        try:
            _CHART_RESULTS[key] = (
                True,
                _chart_images(values, helm, downloads, chart, name, namespace),
            )
        except Failed as error:
            _CHART_RESULTS[key] = (False, str(error))
    passed, result = _CHART_RESULTS[key]
    if not passed:
        raise Failed(result)
    return result


def _chart_images(values, helm, downloads, chart, name, namespace):
    path = cached(chart, downloads)
    result = tool_run(
        [helm, "template", name, str(path), "--namespace", namespace, "--values", str(values)]
    )
    if result.returncode:
        raise Failed(result.stderr.strip() or f"helm exited {result.returncode}")
    images = lab_monitoring.chart_images(result.stdout)
    if not images:
        raise Failed("the chart renders no image")
    found = lab_monitoring.unpinned(images)
    if found:
        raise Failed("\n".join(f"{image}: not pinned by digest" for image in found))
    return f"{len(set(images))} images"


def overlay_findings(k8s=K8S):
    found = []
    for overlay in sorted((k8s / "overlays").glob("*/kustomization.yaml")):
        name = overlay.parent.name
        found += [
            f"overlays/{name}: {v}"
            for v in manifests.overlay_violations(yaml.safe_load(overlay.read_text()))
        ]
    if (k8s / "components").is_dir():
        found += manifests.components_violations(k8s / "components")
    return found


# The compose services and the lab workload that plays each role.
ROLES = {"app": "api", "worker": "worker", "mcp": "mcp"}
# Settings of compose.prod.yaml the lab does not set, each with the reason.
DRIFT_ALLOWED = {
    ("app", "BSS_SELFCARE_SECRET"): "self-care is a separate project with no lab deployment",
    ("app", "BSS_SELFCARE_BINDING"): "self-care is a separate project with no lab deployment",
    ("app", "BSS_MAX_IN_FLIGHT"): "empty in production, which means DB_POOL_SIZE: the default",
    ("app", "BSS_HEALTH_DRILL"): "the production rollback drill of scripts/deploy.sh only",
    ("mcp", "MCP_PUBLIC_ALIAS"): "production's second public hostname; the lab has one host",
}


def workload_settings(docs, name):
    """Every environment variable the workload's main container gets: its env, and the
    keys of the ConfigMaps it loads."""
    container = manifests.find(docs, "Deployment", name)["spec"]["template"]["spec"]["containers"][
        0
    ]
    names = {entry["name"] for entry in container.get("env", [])}
    for source in container.get("envFrom", []):
        if "configMapRef" in source:
            names |= set(manifests.find(docs, "ConfigMap", source["configMapRef"]["name"])["data"])
    return names


def drift_findings(compose_text, docs, allowed=None):
    allowed = DRIFT_ALLOWED if allowed is None else allowed
    services = yaml.safe_load(compose_text)["services"]
    found = []
    for service, spec in services.items():
        settings = set(spec.get("environment") or {})
        if not settings:
            continue
        if service not in ROLES:
            found.append(
                f"compose service {service}: no lab workload plays it"
                f" (ROLES in {Path(__file__).name})"
            )
            continue
        lab_settings = workload_settings(docs, ROLES[service])
        for setting in sorted(settings - lab_settings):
            if (service, setting) not in allowed:
                found.append(
                    f"{service}: {setting} is in compose.prod.yaml but not in"
                    f" Deployment/{ROLES[service]}"
                    " - add it to the lab or to DRIFT_ALLOWED with a reason"
                )
    for service, setting in sorted(allowed):
        spec = services.get(service) or {}
        if setting not in (spec.get("environment") or {}):
            found.append(f"DRIFT_ALLOWED: {service} {setting} is no longer in compose.prod.yaml")
        elif service in ROLES and setting in workload_settings(docs, ROLES[service]):
            found.append(f"DRIFT_ALLOWED: {service} {setting} is in the lab now; remove it")
    return found


# make help's grammar: `target: ... ## [group] description`.
DOCUMENTED = re.compile(r"^([A-Za-z0-9_-]+):.*?## (.*)$", re.M)
GROUP = re.compile(r"^\[([a-z]+)\] ")


def lab_target_findings(text):
    """mk/lab.mk: every documented target in the lab group of make help, none in ops or any
    other (the make help tests check the same through make help itself)."""
    found = []
    entries = DOCUMENTED.findall(text)
    for target, description in entries:
        group = GROUP.match(description)
        if group is None:
            found.append(f"mk/lab.mk: {target} has no group tag")
        elif group.group(1) != "lab":
            found.append(f"mk/lab.mk: {target} is in the {group.group(1)} group, not lab")
    if not entries:
        found.append("mk/lab.mk: no documented target")
    return found


def run_checks(
    k8s=K8S,
    deploy=DEPLOY,
    schemas=None,
    compose=COMPOSE_PROD,
    lab_mk=LAB_MK,
    linter_config=LINTER_CONFIG,
    report=print,
):
    """Every check; returns the failures as (check, message). `report` gets one line per
    passed check."""
    failures = []

    def step(name, function, show=False):
        """Run one check; `show`: its result is a summary worth printing."""
        started = time.monotonic()
        try:
            result = function()
        except Failed as error:
            failures.append((name, str(error)))
            return None
        summary = f" ({result})" if show and result else ""
        report(f"lab-check: {name}: ok{summary} [{time.monotonic() - started:.1f} s]")
        return result

    def listed(found):
        if found:
            raise Failed("\n".join(found))

    kustomize, kubeconform_bin, linter = (
        lab.tool(t) for t in ("kustomize", "kubeconform", "kube-linter")
    )
    schema_path = schemas or schema_dir()
    renders = {}
    found = targets(k8s)
    if not found:
        failures.append(("render", f"no overlay under {k8s}"))
    for name, directory, component in found:
        text = step(f"render {name}", lambda d=directory, c=component: build(d, c, kustomize))
        if text is not None:
            renders[name] = text
    for name, text in renders.items():
        docs = pinned(text)
        step(
            f"kubeconform {name}",
            lambda t=text: kubeconform(t, schema_path, kubeconform_bin),
            show=True,
        )
        step(f"kube-linter {name}", lambda d=docs: kube_linter(d, linter, linter_config))
        step(f"no Secret in {name}", lambda d=docs: listed(rendered_secrets(d)))
    step("secrets under deploy/", lambda: listed(scan_deploy(deploy)))
    step("overlay rule (K-04)", lambda: listed(overlay_findings(k8s)))
    local = renders.get("overlays/local")
    if local is not None:
        step("compose drift", lambda: listed(drift_findings(compose.read_text(), pinned(local))))
    step("lab targets not in ops", lambda: listed(lab_target_findings(lab_mk.read_text())))
    monitoring = k8s / "monitoring"
    if (monitoring / "kustomization.yaml").is_file():
        step(
            "monitoring files generated",
            lambda: listed(
                [
                    f"{name}: out of date - run make lab-monitoring-generate"
                    for name in lab_monitoring.stale(monitoring)
                ]
            ),
        )
        step(
            "monitoring chart images by digest",
            lambda: chart_images(monitoring / "stack-values.yaml", lab.tool("helm")),
            show=True,
        )
    autoscaling = k8s / "autoscaling"
    if (autoscaling / "keda-values.yaml").is_file():
        step(
            "KEDA chart images by digest",
            lambda: chart_images(
                autoscaling / "keda-values.yaml",
                lab.tool("helm"),
                chart=lab_autoscaling.CHART,
                release=(lab_autoscaling.RELEASE, lab_autoscaling.NAMESPACE),
            ),
            show=True,
        )
    tls = k8s / "tls"
    if (tls / "cert-manager-values.yaml").is_file():
        step(
            "cert-manager chart images by digest",
            lambda: chart_images(
                tls / "cert-manager-values.yaml",
                lab.tool("helm"),
                chart=lab_tls.CHART,
                release=(lab_tls.RELEASE, lab_tls.NAMESPACE),
            ),
            show=True,
        )
    logs = k8s / "logs"
    for name, chart, values, release in (
        (
            "Loki",
            lab_logs.LOKI_CHART,
            logs / "loki-values.yaml",
            (lab_logs.LOKI_RELEASE, lab_logs.NAMESPACE),
        ),
        (
            "Alloy",
            lab_logs.ALLOY_CHART,
            logs / "alloy-values.yaml",
            (lab_logs.ALLOY_RELEASE, lab_logs.NAMESPACE),
        ),
        (
            "Tempo",
            lab_traces.TEMPO_CHART,
            k8s / "traces" / "tempo-values.yaml",
            (lab_traces.TEMPO_RELEASE, lab_traces.NAMESPACE),
        ),
    ):
        if values.is_file():
            step(
                f"{name} chart images by digest",
                lambda c=chart, v=values, r=release: chart_images(
                    v, lab.tool("helm"), chart=c, release=r
                ),
                show=True,
            )
    argocd = deploy / "argocd"
    if (argocd / "apps" / "Chart.yaml").is_file():
        gitops_checks(
            step, listed, argocd, renders, failures, schema_path, kustomize, kubeconform_bin
        )
    return failures


def gitops_checks(step, listed, argocd, renders, failures, schemas, kustomize, kubeconform_bin):
    """deploy/argocd (#785): the app-of-apps (with the optional profiles off and on, #788, #937) and
    Argo CD's namespace against their schemas, no Secret, the bss Applications an exact split
    of the renders above, and the two charts by digest. The split is checked only when its
    sources passed: a broken base fails once, by name, above."""
    helm = lab.tool("helm")

    def apps(profiles=False):
        share = "0.5" if profiles else ""
        result = tool_run(
            lab_gitops.apps_template(
                helm, argocd / "apps", logs=profiles, traces=profiles, sample=share
            )
        )
        if result.returncode:
            raise Failed(result.stderr.strip() or f"helm exited {result.returncode}")
        return result.stdout + "---\n" + (argocd / "namespace.yaml").read_text()

    profiles = step("render the Argo CD app-of-apps with the profiles", lambda: apps(True))
    if profiles is not None:
        step(
            "kubeconform the Argo CD app-of-apps with the profiles",
            lambda: kubeconform(profiles, schemas, kubeconform_bin),
            show=True,
        )
    text = step("render the Argo CD app-of-apps", apps)
    if text is not None:
        step(
            "kubeconform the Argo CD app-of-apps",
            lambda: kubeconform(text, schemas, kubeconform_bin),
            show=True,
        )
        docs = [d for d in yaml.safe_load_all(text) if d]
        step("no Secret in the Argo CD app-of-apps", lambda: listed(rendered_secrets(docs)))
    sources = set(lab_gitops.SPLIT.values())
    failed = {name for name, _ in failures}
    if sources <= set(renders) and not any(
        name.endswith(f" {s}") for s in sources for name in failed
    ):

        def split():
            parts = {
                name: [d for d in yaml.safe_load_all(build(argocd / name, None, kustomize)) if d]
                for name in lab_gitops.SPLIT
            }
            wholes = {s: [d for d in yaml.safe_load_all(renders[s]) if d] for s in sources}
            listed(lab_gitops.split_findings(parts, wholes))
            return ", ".join(f"{name} {len(docs)}" for name, docs in parts.items())

        step("Argo CD Applications split the manifests", split, show=True)
    for name, chart, values, release in (
        ("Argo CD", lab_gitops.CHART, argocd / "argocd-values.yaml", lab_gitops.RELEASE),
        ("CloudNativePG", lab_gitops.CNPG_CHART, argocd / "cloudnative-pg-values.yaml", "cnpg"),
    ):
        namespace = lab_gitops.NAMESPACE if chart is lab_gitops.CHART else "cnpg-system"
        step(
            f"{name} chart images by digest",
            lambda c=chart, v=values, r=release, n=namespace: chart_images(
                v, helm, chart=c, release=(r, n)
            ),
            show=True,
        )


def cmd_check():
    started = time.monotonic()
    failures = run_checks()
    for name, message in failures:
        print(f"lab-check: {name}: FAILED", file=sys.stderr)
        print("\n".join(f"  {line}" for line in message.splitlines()), file=sys.stderr)
    elapsed = time.monotonic() - started
    if failures:
        raise lab.LabError(f"{len(failures)} check(s) failed ({elapsed:.1f} s)")
    print(f"lab-check: every check passed in {elapsed:.1f} s")
    return 0


def git(*args, binary=False):
    return subprocess.run(  # noqa: S603 - fixed program, fixed arguments
        ["git", *args],  # noqa: S607
        capture_output=True,
        text=not binary,
        check=True,
    ).stdout


def scan_commit(commit):
    """secret_findings for every deploy/ file `commit` adds or changes."""
    changed = git(
        "diff-tree",
        "--no-commit-id",
        "--name-only",
        "-r",
        "--root",
        "-m",
        "--first-parent",
        "--diff-filter=ACMR",
        "-z",
        commit,
        "--",
        "deploy/",
    ).split("\0")
    found = []
    for path in sorted({p for p in changed if p}):
        text = git("cat-file", "blob", f"{commit}:{path}", binary=True).decode(errors="replace")
        found += secret_findings(path, text)
    return found


def main(argv):
    try:
        if argv == ["check"]:
            return cmd_check()
        if argv == ["schemas"]:
            install_schemas()
            return 0
        if len(argv) == 2 and argv[0] == "scan-commit":
            for finding in scan_commit(argv[1]):
                print(finding)
            return 0
    except lab.LabError as error:
        print(f"lab-check: {error}", file=sys.stderr)
        return 1
    print("usage: lab_checks.py check | schemas | scan-commit COMMIT", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.modules.setdefault("lab_checks", sys.modules[__name__])
    sys.exit(main(sys.argv[1:]))
