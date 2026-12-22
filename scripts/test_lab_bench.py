"""Measurement mode on the lab (scripts/lab_bench.py, K-17, #786): the revision pinned, the
loadtest component on and off, the pinned commit's manifests and their hash, the workloads
stopped and started at their counts. No cluster: kubectl and git are replaced.

The run manifest's format and the comparison are tests/ops/test_bench.py's.
"""

import io
import json
import sys
import tarfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_bench  # noqa: E402
import lab_gitops as gitops  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent
SHA = "0123456789abcdef0123456789abcdef01234567"
IMAGES = {
    workloads.LOCAL_IMAGE: f"{workloads.LOCAL_IMAGE}@sha256:{'a' * 64}",
    workloads.LOCAL_WEB_IMAGE: f"{workloads.LOCAL_WEB_IMAGE}@sha256:{'b' * 64}",
}


def deploy_archive():
    """deploy/ of this checkout as `git archive` would give it."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        tar.add(ROOT / "deploy", arcname="deploy")
    return stream.getvalue()


class PinTests(unittest.TestCase):
    def test_the_revision_is_a_full_commit_given_or_the_one_argo_cd_synced(self):
        root = {"status": {"sync": {"revision": SHA}}}
        self.assertEqual(lab_bench.pinned_revision({}, root), SHA)
        self.assertEqual(lab_bench.pinned_revision({"REVISION": "f" * 40}, root), "f" * 40)
        for wanted in ("master", SHA[:12], "../x"):
            with self.subTest(wanted), self.assertRaisesRegex(lab.LabError, "full commit SHA"):
                lab_bench.pinned_revision({"REVISION": wanted}, root)
        with self.assertRaisesRegex(lab.LabError, "synced no commit"):
            lab_bench.pinned_revision({}, {"status": {}})

    def test_the_pin_sets_every_application_s_revision_and_the_component(self):
        self.assertEqual(
            lab_bench.pin_patch(SHA),
            {
                "spec": {
                    "source": {
                        "targetRevision": SHA,
                        "helm": {"valuesObject": {"revision": SHA, "loadtest": True}},
                    },
                    "syncPolicy": {"automated": gitops.AUTOMATED},
                }
            },
        )
        released = lab_bench.pin_patch("master", loadtest=False)["spec"]["source"]
        self.assertEqual(
            released["helm"]["valuesObject"], {"revision": "master", "loadtest": False}
        )

    def test_the_pin_is_checked_on_what_argo_cd_synced(self):
        def app(revision, components=None):
            source = {"kustomize": {"components": components}} if components else {}
            return {"spec": {"source": source}, "status": {"sync": {"revision": revision}}}

        good = {"bss": app(SHA, [lab_bench.COMPONENT]), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(good, SHA), [])
        stale = {"bss": app("f" * 40, [lab_bench.COMPONENT]), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(stale, SHA), [f"bss synced {'f' * 40}, not {SHA}"])
        plain = {"bss": app(SHA), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(plain, SHA), ["bss has no loadtest component"])

    def test_the_business_date_is_the_configmap_the_component_reads(self):
        doc = lab_bench.configmap("2026-12-21T00:31:00+03:00")
        reference = manifests.FAKE_NOW_ENV["valueFrom"]["configMapKeyRef"]
        self.assertEqual(doc["metadata"]["name"], reference["name"])
        self.assertEqual(doc["data"], {reference["key"]: "2026-12-21T00:31:00+03:00"})
        self.assertEqual(doc["metadata"]["namespace"], workloads.NAMESPACE)


class ManifestHashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(lab_bench, "git_archive", return_value=deploy_archive()) as git:
            cls.docs = lab_bench.pinned_docs(SHA, IMAGES, lab.tool("kustomize"))
        cls.archived = git.call_args.args

    def test_the_pinned_commit_s_deploy_is_rendered_with_the_component_and_the_digests(self):
        self.assertEqual(self.archived, (SHA,))
        worker = manifests.find(self.docs, "Deployment", "worker")["spec"]["template"]["spec"]
        self.assertIn(manifests.FAKE_NOW_ENV, worker["containers"][0]["env"])
        self.assertEqual(worker["containers"][0]["image"], IMAGES[workloads.LOCAL_IMAGE])
        kinds = {d["kind"] for d in self.docs}
        self.assertTrue({"ScaledObject", "ServiceMonitor", "Cluster", "Job"} <= kinds, kinds)

    def test_the_hash_ignores_the_order_and_sees_every_change(self):
        digest = lab_bench.manifests_sha256(self.docs)
        self.assertEqual(lab_bench.manifests_sha256(list(reversed(self.docs))), digest)
        changed = json.loads(json.dumps(self.docs))
        manifests.find(changed, "ConfigMap", "bss-config")["data"]["DB_POOL_SIZE"] = "11"
        self.assertNotEqual(lab_bench.manifests_sha256(changed), digest)


class WorkloadTests(unittest.TestCase):
    def fake(self, counts):
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            if "get" in args and "deployment" in args:
                items = [
                    {"metadata": {"name": n}, "spec": {"replicas": c}} for n, c in counts.items()
                ]
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": items}), stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return calls, kubectl

    def test_stopped_with_their_counts_and_started_at_them_keda_given_the_pool_back(self):
        counts = {"api": 3, "worker": 2, "billing-worker": 1}
        calls, kubectl = self.fake(counts)
        with (
            patch.object(lab_bench.workloads, "kubectl", side_effect=kubectl),
            patch.object(lab_bench.lab_autoscaling, "pause", return_value=True) as pause,
            patch.object(lab_bench.lab_autoscaling, "resume") as resume,
        ):
            found, keda = lab_bench.stop_database_users()
            self.assertEqual((found, keda), (counts, True))
            pause.assert_called_once_with(0)
            self.assertIn("--replicas=0", calls[1])
            calls.clear()
            lab_bench.start_database_users(found, keda)
        resume.assert_called_once_with()
        scaled = [c for c in calls if "scale" in c]
        self.assertEqual(
            [c[3] for c in scaled], ["deployment/api", "deployment/worker"]
        )  # the pool is KEDA's
        self.assertEqual([c[-1] for c in scaled], ["--replicas=3", "--replicas=2"])

    def test_without_keda_the_pool_gets_its_count_back(self):
        calls, kubectl = self.fake({})
        with (
            patch.object(lab_bench.workloads, "kubectl", side_effect=kubectl),
            patch.object(lab_bench.lab_autoscaling, "resume") as resume,
        ):
            lab_bench.start_database_users({"billing-worker": 2, "worker": 0}, False)
        resume.assert_not_called()
        scaled = [(c[3], c[-1]) for c in calls if "scale" in c]
        self.assertEqual(
            scaled,
            [("deployment/billing-worker", "--replicas=2"), ("deployment/worker", "--replicas=0")],
        )
        waited = [c[4] for c in calls if "rollout" in c]
        self.assertEqual(waited, ["deployment/billing-worker"])


class CommandTests(unittest.TestCase):
    def test_prepare_and_release_are_lab_targets_outside_the_sync_pause(self):
        for name in ("bench-prepare", "bench-release"):
            self.assertEqual(lab.COMMANDS[name].__qualname__, "bench.<locals>.command")
        text = (ROOT / "mk" / "lab.mk").read_text()
        self.assertIn("lab-bench-prepare: ## [lab]", text)
        self.assertIn("lab-bench-release: ## [lab]", text)

    def test_prepare_refuses_a_lab_argo_cd_does_not_manage(self):
        environ = {"DATASET": "10k", "DATE": "2026-12-21"}
        with (
            patch.dict(lab_bench.os.environ, environ),
            patch.object(lab_bench.workloads, "dump_path", return_value=Path("/x.dump")),
            patch.object(lab_bench.workloads, "require_cluster"),
            patch.object(lab_bench.gitops, "application", return_value=None),
            self.assertRaisesRegex(lab.LabError, "make lab-gitops first"),
        ):
            lab_bench.cmd_prepare()

    def test_prepare_refuses_a_bad_dataset_or_date_before_touching_the_lab(self):
        for environ in (
            {"DATASET": "1m", "DATE": "2026-12-21"},
            {"DATASET": "10k", "DATE": "yesterday"},
        ):
            with (
                self.subTest(environ),
                patch.dict(lab_bench.os.environ, environ),
                patch.object(lab_bench.workloads, "require_cluster") as cluster,
                self.assertRaises(lab.LabError),
            ):
                lab_bench.cmd_prepare()
            cluster.assert_not_called()


class DigestTests(unittest.TestCase):
    IMAGES = {"bss": "k3d-bss-lab-registry:5000/bss@sha256:good"}

    @staticmethod
    def listed(*containers):
        items = [
            {
                "metadata": {"name": name},
                "status": {
                    "containerStatuses": [
                        {"image": "k3d-bss-lab-registry:5000/bss@sha256:good", "imageID": image}
                    ]
                },
            }
            for name, image in containers
        ]
        return SimpleNamespace(stdout=json.dumps({"items": items}))

    def test_a_container_still_being_created_is_waited_for(self):
        """#790: the prepare failed on billing workers KEDA was starting (no imageID yet)."""
        answers = iter(
            [
                self.listed(("api-a", "registry@sha256:good"), ("billing-worker-b", "")),
                self.listed(
                    ("api-a", "registry@sha256:good"), ("billing-worker-b", "x@sha256:good")
                ),
            ]
        )
        with (
            patch.object(lab_bench, "kubectl", side_effect=lambda *a, **k: next(answers)),
            patch.object(lab_bench.time, "sleep"),
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), [])

    def test_another_digest_is_wrong(self):
        with patch.object(
            lab_bench, "kubectl", return_value=self.listed(("api-a", "x@sha256:old"))
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), ["api-a: sha256:old"])

    def test_a_container_that_never_gets_an_image_is_reported(self):
        with (
            patch.object(lab_bench, "kubectl", return_value=self.listed(("w-a", ""))),
            patch.object(lab_bench.time, "sleep"),
            patch.object(lab_bench.time, "monotonic", side_effect=[0, 400]),
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), ["w-a: no image after 300 s"])


if __name__ == "__main__":
    unittest.main()
