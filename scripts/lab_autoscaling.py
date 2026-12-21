"""lab_autoscaling.py: KEDA scales the billing-worker pool on the lab (K-15, #784).

Usage: lab_autoscaling.py install

- install (make lab-autoscaling): KEDA from the pinned chart (verified by its SHA-256) with
  deploy/k8s/autoscaling/keda-values.yaml into the namespace `keda`, then the
  kustomization deploy/k8s/autoscaling: the ScaledObject that scales the `billing-worker`
  Deployment from 0 to `pool_max_replicas` on bss_billing_accounts_due and
  bss_review_accounts_due, read from Prometheus (make lab-monitoring first). It waits
  until KEDA serves the external metrics API and the ScaledObject is Ready.

The helpers below are used by make lab-restore and make lab-experiment: a ScaledObject is
paused at a fixed count with KEDA's `autoscaling.keda.sh/paused-replicas` annotation
(a restore holds the pool at 0; billing-scale and review-scale hold it at their count)
and resumed by removing it, so nothing fights KEDA over the Deployment's replicas.

Decisions: docs/decisions/platform.md (K-15). Guide: docs/lab.md ("Autoscaling").
"""

import json
import tempfile
import time
from pathlib import Path

import lab
import lab_manifests as manifests
import lab_workloads as workloads

NAMESPACE = "keda"
RELEASE = "keda"
AUTOSCALING = manifests.AUTOSCALING
VALUES = AUTOSCALING / "keda-values.yaml"
POOL = "billing-worker"  # the ScaledObject and the Deployment it scales
PAUSED = "autoscaling.keda.sh/paused-replicas"
EXTERNAL_METRICS = "v1beta1.external.metrics.k8s.io"
PROMETHEUS = ("monitoring", "prometheus", "kps-prometheus")  # make lab-monitoring's

CHART = lab.Tool(
    "keda-chart",
    "2.21.2",
    "https://kedacore.github.io/charts/keda-2.21.2.tgz",
    "29e054e2e65804f60c2dc988c0f0f3963217f36785051d558ef7933b806cb622",
)
# The CRDs of the same release as a plain manifest, for make lab-check's schemas: the
# chart's copies are Helm templates.
CRDS = lab.Tool(
    "keda-crds",
    "2.21.2",
    "https://github.com/kedacore/keda/releases/download/v2.21.2/keda-2.21.2-crds.yaml",
    "a4da97cdcb2ed132de343221aea13e505f0e5151e063840b0eca775cd4e17cfb",
)


def kubectl(*args, check=True):
    return workloads.kubectl(*args, check=check)


def chart_file(directory):
    """The verified chart, written to `directory` for helm."""
    path = Path(directory) / f"keda-{CHART.version}.tgz"
    path.write_bytes(lab.fetch(CHART, lab.DOWNLOADS))
    return path


def helm(*args):
    return lab.run([lab.tool("helm"), "--kubeconfig", str(lab.KUBECONFIG), *args])


# --- the ScaledObject on the cluster -------------------------------------------------------


def scaled_object():
    """The pool's ScaledObject as the cluster has it, or None (KEDA or it not installed)."""
    result = kubectl(
        "-n", workloads.NAMESPACE, "get", "scaledobjects.keda.sh", POOL, "-o", "json", check=False
    )
    if result.returncode or not result.stdout.strip():
        return None
    return json.loads(result.stdout)


def conditions(obj):
    """{type: status} of a ScaledObject's conditions (Ready, Active, Fallback, Paused)."""
    return {c["type"]: c["status"] for c in (obj or {}).get("status", {}).get("conditions", [])}


def paused_at(obj):
    """The count a ScaledObject is paused at, or None."""
    value = (obj or {}).get("metadata", {}).get("annotations", {}).get(PAUSED)
    return int(value) if value is not None else None


def pause(count):
    """Hold the pool at `count` billing workers: KEDA scales the Deployment to it and stops
    scaling. False when no ScaledObject manages the pool."""
    if scaled_object() is None:
        return False
    kubectl(
        "-n", workloads.NAMESPACE, "annotate", "--overwrite", f"scaledobject/{POOL}",
        f"{PAUSED}={count}",
    )  # fmt: skip
    return True


def resume():
    """Give the pool back to KEDA. False when no ScaledObject manages it."""
    if scaled_object() is None:
        return False
    kubectl("-n", workloads.NAMESPACE, "annotate", f"scaledobject/{POOL}", f"{PAUSED}-")
    return True


# --- install -------------------------------------------------------------------------------


def wait_until(condition, timeout, what, every=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(every)
    raise lab.LabError(f"{what}: not within {timeout} s")


def external_metrics_available():
    result = kubectl(
        "get", "apiservice", EXTERNAL_METRICS,
        "-o", "jsonpath={.status.conditions[?(@.type=='Available')].status}", check=False,
    )  # fmt: skip
    return result.returncode == 0 and result.stdout.strip() == "True"


def cmd_install():
    started = time.monotonic()
    workloads.require_cluster()
    workloads.refuse_when_managed("make lab-autoscaling")
    if not workloads.exists("deployment", POOL):
        raise lab.LabError("bss is not installed: run make lab-secrets and make lab-apply")
    namespace, kind, name = PROMETHEUS
    if kubectl("-n", namespace, "get", kind, name, check=False).returncode:
        raise lab.LabError("no Prometheus for the triggers: run make lab-monitoring first")
    docs = manifests.render(AUTOSCALING, lab.tool("kustomize"))
    workloads.apply([d for d in docs if d["kind"] == "Namespace"])
    print(f"lab-autoscaling: KEDA chart {CHART.version}")
    with tempfile.TemporaryDirectory(prefix="bss-lab-keda-") as directory:
        helm(
            "upgrade", "--install", RELEASE, str(chart_file(directory)),
            "--namespace", NAMESPACE, "--values", str(VALUES),
            "--wait", "--timeout", "10m", "--hide-notes",
        )  # fmt: skip
    wait_until(external_metrics_available, 300, f"apiservice/{EXTERNAL_METRICS} Available")
    workloads.apply([d for d in docs if d["kind"] != "Namespace"], attempts=12)
    wait_until(
        lambda: conditions(scaled_object()).get("Ready") == "True",
        300, f"scaledobject/{POOL} Ready",
    )  # fmt: skip
    obj = scaled_object()
    spec = obj["spec"]
    print(
        f"lab-autoscaling: {POOL} scaled by KEDA from {spec['minReplicaCount']} to"
        f" {spec['maxReplicaCount']} (conditions {conditions(obj)}),"
        f" Ready after {time.monotonic() - started:.0f} s"
    )
    print(
        f"  kubectl --kubeconfig {lab.KUBECONFIG} -n {workloads.NAMESPACE}"
        f" get scaledobject/{POOL} hpa/keda-hpa-{POOL} deployment/{POOL}"
    )
    return 0
