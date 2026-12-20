"""KEDA's scaling of the billing-worker pool on the lab (#784, K-15): the rendered
ScaledObject against the connection budget (its bounds, the fallback, the triggers, no
`replicas` for the pool in git), the grace period against the slowest account measured,
KEDA's values, and the pause and resume helpers make lab-restore and the experiments use.
No cluster; the rendered cases need kustomize (make lab-tools, or one on PATH).
"""

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_autoscaling as keda  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402

ROOT = SCRIPTS.parent
METRICS = (ROOT / "app" / "metrics.py").read_text()
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def rendered(directory):
    return manifests.render(directory, lab.tool("kustomize"))


class ScaledObjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scaled = rendered(manifests.AUTOSCALING)
        cls.base = rendered(manifests.BASE)
        cls.local = rendered(manifests.LOCAL)
        cls.keda = manifests.find(cls.scaled, "ScaledObject", "billing-worker")
        cls.spec = cls.keda["spec"]

    def test_it_scales_the_billing_worker_deployment_in_bss(self):
        self.assertEqual(self.keda["metadata"]["namespace"], "bss")
        self.assertEqual(
            self.spec["scaleTargetRef"],
            {"apiVersion": "apps/v1", "kind": "Deployment", "name": "billing-worker"},
        )
        pool = manifests.find(self.local, "Deployment", "billing-worker")
        self.assertIs(manifests.scaled_object(self.scaled, "billing-worker"), self.keda)
        self.assertIsNone(manifests.scaled_object(self.scaled, "api"))
        self.assertEqual(manifests.most(pool, self.local + self.scaled), 4)

    def test_from_zero_to_the_maximum_max_connections_allows(self):
        """The maximum is pool_max_replicas, derived from max_connections (#782), not
        chosen: with it the budget holds, one more breaks it."""
        self.assertEqual(self.spec["minReplicaCount"], 0)
        for docs in (self.base, self.local):
            self.assertEqual(self.spec["maxReplicaCount"], manifests.pool_max_replicas(docs))
            budget = manifests.connection_budget(docs + self.scaled)
            self.assertLessEqual(budget.total, budget.limit, str(budget))
            # (4 billing workers + their rollout's 1) x (their connection + the poller)
            self.assertEqual(budget.pool, 10)
        more = json.loads(json.dumps(self.local + self.scaled))
        manifests.find(more, "ScaledObject", "billing-worker")["spec"]["maxReplicaCount"] += 1
        budget = manifests.connection_budget(more)
        self.assertGreater(budget.total, budget.limit, str(budget))

    def test_the_quota_holds_the_pool_at_its_maximum(self):
        needed = manifests.quota_needed(self.local + self.scaled)
        quota = manifests.find(self.local, "ResourceQuota", "bss-quota")["spec"]["hard"]
        for key, value in needed.items():
            self.assertLessEqual(value, manifests.quantity(quota[key]), key)

    def test_no_replicas_for_the_pool_in_git(self):
        """KEDA owns the count (K-14): neither the base nor an overlay names it."""
        for docs in (self.base, self.local):
            pool = manifests.find(docs, "Deployment", "billing-worker")
            self.assertNotIn("replicas", pool["spec"])
        for overlay in (manifests.K8S / "overlays").glob("*/kustomization.yaml"):
            self.assertNotIn("billing-worker", overlay.read_text(), overlay)
        self.assertFalse(
            [d for d in self.local + self.scaled if d["kind"] == "HorizontalPodAutoscaler"
             and d["spec"]["scaleTargetRef"]["name"] == "billing-worker"],
            "KEDA makes the pool's HPA; a second one would fight it",
        )  # fmt: skip

    def test_the_fallback_holds_a_pool_and_never_shrinks_one(self):
        fallback = self.spec["fallback"]
        self.assertGreaterEqual(fallback["failureThreshold"], 1)
        self.assertGreaterEqual(fallback["replicas"], 1)
        self.assertLessEqual(fallback["replicas"], self.spec["maxReplicaCount"])
        self.assertEqual(fallback["behavior"], "currentReplicasIfHigher")
        # KEDA applies a fallback only to AverageValue metrics
        for trigger in self.spec["triggers"]:
            self.assertEqual(trigger["metricType"], "AverageValue", trigger["name"])

    def test_five_minutes_before_scaling_in_or_to_zero(self):
        self.assertEqual(self.spec["cooldownPeriod"], 300)
        behavior = self.spec["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]
        self.assertEqual(behavior["scaleDown"]["stabilizationWindowSeconds"], 300)

    def test_one_trigger_per_queue_through_the_lab_prometheus(self):
        triggers = {t["name"]: t for t in self.spec["triggers"]}
        self.assertEqual(sorted(triggers), ["billing", "review"])
        address = f"http://{monitoring.RELEASE}-prometheus.{monitoring.NAMESPACE}.svc:9090"
        for name, metric in (
            ("billing", "bss_billing_accounts_due"),
            ("review", "bss_review_accounts_due"),
        ):
            with self.subTest(name):
                trigger = triggers[name]
                self.assertEqual(trigger["type"], "prometheus")
                metadata = trigger["metadata"]
                self.assertEqual(metadata["serverAddress"], address)
                self.assertIn(f'"{metric}"', METRICS)  # a series the app exports
                series = f'{metric}{{job="bss-app"}}'  # the api's job (monitors.yaml)
                self.assertTrue(metadata["query"].startswith(f"max({series})"))
                self.assertGreater(int(metadata["threshold"]), 0)
                self.assertEqual(metadata["activationThreshold"], "0")

    def test_a_missing_or_stale_metric_is_an_error_never_a_zero(self):
        """An empty result fails the scaler (so the fallback applies) instead of counting
        as 0, and a sample older than three 30 s scrapes is no result."""
        for trigger in self.spec["triggers"]:
            metadata = trigger["metadata"]
            self.assertEqual(metadata["ignoreNullValues"], "false")
            metric = re.match(r"max\((\w+)\{", metadata["query"]).group(1)
            self.assertIn(
                f' and on() (time() - max(timestamp({metric}{{job="bss-app"}})) < 90)',
                metadata["query"],
            )


class GracePeriodTests(unittest.TestCase):
    def test_the_grace_period_exceeds_the_slowest_account_and_a_lock_wait(self):
        """K-15: a billing worker told to stop finishes the account in hand; the longest it
        can take is a wait for the account's lock (lock_timeout) and the slowest account
        measured on the lab (POOL_SLOWEST_ACCOUNT)."""
        local = rendered(manifests.LOCAL)
        pool = manifests.find(local, "Deployment", "billing-worker")["spec"]["template"]["spec"]
        lock_timeout = int(re.search(r'LOCK_TIMEOUT = "(\d+)s"', (
            ROOT / "app" / "worker" / "db.py").read_text()).group(1))  # fmt: skip
        self.assertGreater(
            pool["terminationGracePeriodSeconds"],
            manifests.POOL_SLOWEST_ACCOUNT + lock_timeout,
        )


class ValuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values = yaml.safe_load(keda.VALUES.read_text())
        cls.namespace = manifests.find(rendered(manifests.AUTOSCALING), "Namespace", "keda")

    def test_every_image_is_pinned_by_digest_at_the_chart_version(self):
        for name, image in self.values["image"].items():
            if isinstance(image, dict):
                with self.subTest(name):
                    self.assertTrue(image["tag"].startswith(f"{keda.CHART.version}@"))
                    self.assertRegex(image["tag"], DIGEST)

    def test_trimmed_to_bss_and_two_pods(self):
        self.assertEqual(self.values["watchNamespace"], "bss")
        self.assertFalse(self.values["webhooks"]["enabled"])
        self.assertEqual(self.values["operator"]["replicaCount"], 1)
        self.assertEqual(self.values["metricsServer"]["replicaCount"], 1)
        for part in ("operator", "metricServer"):
            self.assertIn("memory", self.values["resources"][part]["limits"], part)

    def test_the_namespace_enforces_restricted(self):
        labels = self.namespace["metadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            self.assertEqual(labels[f"pod-security.kubernetes.io/{mode}"], "restricted")

    def test_the_chart_and_its_crds_are_pinned_by_sha256(self):
        for tool in (keda.CHART, keda.CRDS):
            self.assertEqual(tool.version, "2.21.2")
            self.assertTrue(tool.url.startswith("https://"))
            self.assertRegex(tool.sha256, r"^[0-9a-f]{64}$")


class PauseTests(unittest.TestCase):
    """make lab-restore and billing-scale hold the pool with KEDA's paused-replicas."""

    def calls(self, found):
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            if "get" in args:
                out = json.dumps({"metadata": {"name": "billing-worker"}}) if found else ""
                return SimpleNamespace(returncode=0 if found else 1, stdout=out, stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return calls, kubectl

    def test_pause_and_resume_annotate_the_scaled_object(self):
        calls, kubectl = self.calls(found=True)
        with patch.object(keda.workloads, "kubectl", side_effect=kubectl):
            self.assertTrue(keda.pause(3))
            self.assertTrue(keda.resume())
        annotations = [c for c in calls if "annotate" in c]
        self.assertEqual(
            annotations,
            [
                ("-n", "bss", "annotate", "--overwrite", "scaledobject/billing-worker",
                 "autoscaling.keda.sh/paused-replicas=3"),
                ("-n", "bss", "annotate", "scaledobject/billing-worker",
                 "autoscaling.keda.sh/paused-replicas-"),
            ],
        )  # fmt: skip

    def test_without_keda_nothing_is_annotated(self):
        calls, kubectl = self.calls(found=False)
        with patch.object(keda.workloads, "kubectl", side_effect=kubectl):
            self.assertFalse(keda.pause(0))
            self.assertFalse(keda.resume())
        self.assertFalse([c for c in calls if "annotate" in c])

    def test_conditions_and_the_paused_count_are_read_from_the_object(self):
        obj = {
            "metadata": {"annotations": {keda.PAUSED: "2"}},
            "status": {
                "conditions": [
                    {"type": "Ready", "status": "True"},
                    {"type": "Fallback", "status": "False"},
                ]
            },
        }
        self.assertEqual(keda.conditions(obj), {"Ready": "True", "Fallback": "False"})
        self.assertEqual(keda.paused_at(obj), 2)
        self.assertIsNone(keda.paused_at({"metadata": {}}))
        self.assertEqual(keda.conditions(None), {})


if __name__ == "__main__":
    unittest.main()
