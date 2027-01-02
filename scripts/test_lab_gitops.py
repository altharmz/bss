"""GitOps on the lab (#785, K-14): the rendered app-of-apps (sources, waves, the image
override, the ignored replica counts, no credential), the bss Applications as an exact split
of the manifests (the migration a PreSync hook in an Application after the database), Argo
CD's values (no Dex, notifications or repository; images by digest), the root Application,
the chart index check, and the pause make lab-restore and lab-experiment use. No cluster;
the rendered cases need kustomize and helm (make lab-tools, or ones on PATH).
"""

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_autoscaling as keda  # noqa: E402
import lab_gitops as gitops  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402
import lab_tls as tls  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
BSS = f"{workloads.LOCAL_IMAGE}@sha256:{'a' * 64}"
WEB = f"{workloads.LOCAL_WEB_IMAGE}@sha256:{'b' * 64}"


def rendered(directory):
    return manifests.render(directory, lab.tool("kustomize"))


def helm(*args):
    return subprocess.run(  # noqa: S603 - the pinned helm and repository paths
        [lab.tool("helm"), *args], capture_output=True, text=True, check=False
    )


def apps(images=None, revision=None, loadtest=None, traces=None):
    """The app-of-apps rendered: {(kind, name): doc}."""
    args = gitops.apps_template(lab.tool("helm"), images=images or {"bss": BSS, "web": WEB})
    if revision:
        args += ["--set", f"revision={revision}"]
    if loadtest is not None:
        args += ["--set", f"loadtest={str(loadtest).lower()}"]
    if traces is not None:
        args += ["--set", f"traces={str(traces).lower()}"]
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    return {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(result.stdout) if d}


def rendered_as_argo_cd(names, docs):
    """{name: documents} of the Applications `names` of the app-of-apps `docs`: their
    components added to their own kustomization.yaml, as Argo CD's `kustomize edit add
    component` does, so the file's own patches run after them."""
    parts = {}
    with tempfile.TemporaryDirectory(prefix="bss-lab-argo-") as temporary:
        shutil.copytree(ROOT / "deploy", Path(temporary) / "deploy")
        for name in names:
            source = docs["Application", name]["spec"]["source"]
            path = Path(temporary) / source["path"] / "kustomization.yaml"
            file = yaml.safe_load(path.read_text())
            file["components"] = source.get("kustomize", {}).get("components", [])
            path.write_text(yaml.safe_dump(file))
            parts[name] = rendered(path.parent)
    return parts


def sources(app):
    spec = app["spec"]
    return spec.get("sources") or [spec["source"]]


class AppOfAppsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = apps()
        cls.apps = {name: d for (kind, name), d in cls.docs.items() if kind == "Application"}
        cls.local = rendered(manifests.LOCAL)

    def test_the_platform_then_the_database_then_bss_then_what_reads_it(self):
        waves = {
            name: int(app["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"])
            for name, app in self.apps.items()
        }
        self.assertEqual(
            waves,
            {
                "cloudnative-pg": 0, "kube-prometheus-stack": 0, "keda": 0, "cert-manager": 0,
                "bss-database": 1, "bss": 2, "bss-tls": 2, "bss-monitoring": 3,
                "bss-autoscaling": 3,
            },
        )  # fmt: skip
        project = self.docs[("AppProject", gitops.PROJECT)]
        self.assertLess(int(project["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"]), 0)

    def test_the_waves_wait_for_each_application_to_be_healthy(self):
        """Argo CD has no health check for Applications by default: without this one the
        root would start bss before the database it needs is Healthy."""
        values = yaml.safe_load(gitops.VALUES.read_text())
        script = values["configs"]["cm"]["resource.customizations.health.argoproj.io_Application"]
        self.assertIn("obj.status.health.status", script)

    def test_every_source_is_the_public_repository_or_a_pinned_chart_read_anonymously(self):
        project = self.docs[("AppProject", gitops.PROJECT)]["spec"]
        platforms = gitops.PLATFORM + gitops.LOGS_PLATFORM  # the logs profile's too (#788)
        allowed = {gitops.REPOSITORY, *(p.repository for p in platforms)}
        self.assertEqual(set(project["sourceRepos"]), allowed)
        for name, app in self.apps.items():
            self.assertEqual(app["spec"]["project"], gitops.PROJECT, name)
            self.assertEqual(app["spec"]["destination"]["server"], gitops.CLUSTER, name)
            for source in sources(app):
                self.assertIn(source["repoURL"], allowed, name)
                self.assertTrue(source["repoURL"].startswith("https://"), name)
        self.assertTrue(gitops.REPOSITORY.startswith("https://github.com/"))

    def test_every_application_reads_the_one_revision(self):
        docs = apps(revision="0123456789abcdef0123456789abcdef01234567")
        for (kind, name), app in docs.items():
            if kind != "Application":
                continue
            for source in sources(app):
                if source["repoURL"] == gitops.REPOSITORY:
                    self.assertEqual(
                        source["targetRevision"], "0123456789abcdef0123456789abcdef01234567", name
                    )

    def test_the_platform_charts_are_the_pinned_versions_with_the_lab_values(self):
        for platform in gitops.PLATFORM:
            with self.subTest(platform.app):
                app = self.apps[platform.app]
                chart, values = sources(app)
                self.assertEqual(chart["repoURL"], platform.repository)
                self.assertEqual(chart["chart"], platform.chart)
                self.assertEqual(chart["targetRevision"], platform.tool.version)
                self.assertEqual(chart["helm"]["releaseName"], platform.release)
                relative = platform.values.relative_to(ROOT).as_posix()
                self.assertEqual(chart["helm"]["valueFiles"], [f"$values/{relative}"])
                self.assertEqual(
                    values,
                    {"repoURL": gitops.REPOSITORY, "targetRevision": "master", "ref": "values"},
                )
                self.assertEqual(app["spec"]["destination"]["namespace"], platform.namespace)
                self.assertIn("ServerSideApply=true", app["spec"]["syncPolicy"]["syncOptions"])
        self.assertEqual(gitops.PLATFORM[1].tool, monitoring.CHART)
        self.assertEqual(gitops.PLATFORM[2].tool, keda.CHART)
        self.assertEqual(gitops.PLATFORM[3].tool, tls.CHART)

    def test_the_platform_namespaces_get_the_labels_of_their_namespace_files(self):
        for app, directory, name in (
            ("kube-prometheus-stack", monitoring.MONITORING, "monitoring"),
            ("keda", manifests.AUTOSCALING, "keda"),
            ("cert-manager", manifests.TLS, "cert-manager"),
        ):
            namespace = manifests.find(rendered(directory), "Namespace", name)
            labels = {
                k: v
                for k, v in namespace["metadata"]["labels"].items()
                if k.startswith("pod-security.kubernetes.io/")
            }
            managed = self.apps[app]["spec"]["syncPolicy"]["managedNamespaceMetadata"]["labels"]
            self.assertEqual(managed, labels, app)

    def test_bss_gets_the_images_by_digest_through_its_override(self):
        source = self.apps["bss"]["spec"]["source"]
        self.assertEqual(source["kustomize"]["images"], [BSS, WEB])
        self.assertEqual(source["path"], "deploy/argocd/bss")

    def test_measurement_mode_adds_the_loadtest_component_to_bss_alone(self):
        """K-17 (#786): the root's `loadtest` value, set by make lab-bench-prepare, adds the
        component to the Application bss; nothing else changes, and it is off by default."""
        measured = {n: d for (k, n), d in apps(loadtest=True).items() if k == "Application"}
        for name, app in self.apps.items():
            self.assertNotIn("components", json.dumps(app["spec"]), name)
        component = "../../k8s/components/loadtest"
        source = measured["bss"]["spec"]["source"]
        self.assertEqual(source["kustomize"]["components"], [component])
        self.assertTrue((ROOT / source["path"] / component / "kustomization.yaml").is_file())
        del source["kustomize"]["components"]
        self.assertEqual(measured, self.apps)
        self.assertEqual(
            {n: d for (k, n), d in apps(loadtest=False).items() if k == "Application"}, self.apps
        )

    def test_the_component_patches_only_objects_of_bss(self):
        """Argo CD applies the component to the Application bss's kustomization: everything
        it changes is there, and the render is bss's part with the env added."""
        part = rendered(ROOT / "deploy" / "argocd" / "bss")
        measured = manifests.render_with(
            ROOT / "deploy" / "argocd" / "bss", [manifests.LOADTEST], lab.tool("kustomize")
        )
        self.assertEqual(
            [(d["kind"], d["metadata"]["name"]) for d in measured],
            [(d["kind"], d["metadata"]["name"]) for d in part],
        )
        for name, entries in manifests.LOADTEST_ENV.items():
            env = manifests.find(measured, "Deployment", name)["spec"]["template"]["spec"]
            self.assertEqual(env["containers"][0]["env"][-len(entries) :], list(entries), name)

    def test_without_a_digest_the_render_fails(self):
        for images in (
            {"bss": "", "web": WEB},
            {"bss": f"{workloads.LOCAL_IMAGE}:latest", "web": WEB},
        ):
            args = gitops.apps_template(lab.tool("helm"), images=images)
            result = helm(*args[1:])
            self.assertNotEqual(result.returncode, 0, images)
            self.assertIn("must be an image by digest", result.stderr)

    def test_the_scaled_workloads_replica_counts_are_ignored_and_not_in_git(self):
        spec = self.apps["bss"]["spec"]
        ignored = {
            d["name"]
            for d in spec["ignoreDifferences"]
            if d["kind"] == "Deployment" and d["jsonPointers"] == ["/spec/replicas"]
        }
        without = {
            d["metadata"]["name"]
            for d in self.local
            if d["kind"] == "Deployment" and "replicas" not in d["spec"]
        }
        self.assertEqual(ignored, set(gitops.SCALED))
        self.assertEqual(without, set(gitops.SCALED))
        self.assertIn("RespectIgnoreDifferences=true", spec["syncPolicy"]["syncOptions"])
        for name in gitops.SCALED:
            self.assertNotIn(
                "replicas",
                manifests.find(rendered(ROOT / "deploy" / "argocd" / "bss"), "Deployment", name)[
                    "spec"
                ],
            )

    def test_every_application_syncs_and_heals_itself_with_retries(self):
        for name, app in self.apps.items():
            policy = app["spec"]["syncPolicy"]
            self.assertEqual(policy["automated"], {"prune": True, "selfHeal": True}, name)
            self.assertGreater(policy["retry"]["limit"], 0, name)

    def test_no_secret_no_credential_and_no_write_back(self):
        kinds = {kind for kind, _ in self.docs}
        self.assertEqual(kinds, {"Application", "AppProject"})
        text = json.dumps(list(self.docs.values()))
        for word in ("image-updater", "write-back", "password", "sshPrivateKey", "token"):
            self.assertNotIn(word, text)


class SplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parts = {name: rendered(ROOT / "deploy" / "argocd" / name) for name in gitops.SPLIT}
        cls.wholes = {
            "overlays/local": rendered(manifests.LOCAL),
            "monitoring": rendered(monitoring.MONITORING),
            "autoscaling": rendered(manifests.AUTOSCALING),
            "tls": rendered(manifests.TLS),
        }

    def test_the_applications_hold_every_object_exactly_once(self):
        self.assertEqual(gitops.split_findings(self.parts, self.wholes), [])

    def test_a_component_s_objects_are_in_the_applications_exactly_once(self):
        """Each Application deletes the other's kinds, a component's too: tracing's
        NetworkPolicy was in neither while only bss had the component (#937)."""
        for name in ("loadtest", "tracing"):
            docs = apps(loadtest=name == "loadtest", traces=name == "tracing")
            parts = rendered_as_argo_cd(("bss-database", "bss"), docs)
            whole = manifests.render_with(
                manifests.LOCAL, [manifests.COMPONENTS / name], lab.tool("kustomize")
            )
            wholes = {"overlays/local": whole}
            self.assertEqual(
                gitops.split_findings({**self.parts, **parts}, {**self.wholes, **wholes}), [], name
            )

    def test_the_migration_is_a_presync_hook_after_the_database(self):
        job = manifests.find(self.parts["bss"], "Job", "bss-migrate")
        annotations = job["metadata"]["annotations"]
        self.assertEqual(annotations["argocd.argoproj.io/hook"], "PreSync")
        self.assertEqual(annotations["argocd.argoproj.io/hook-delete-policy"], "BeforeHookCreation")
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        # what the migration needs is applied by the earlier Application
        database = {(d["kind"], d["metadata"]["name"]) for d in self.parts["bss-database"]}
        for needed in (
            ("Cluster", "bss-db"),
            ("ConfigMap", "bss-config"),
            ("ServiceAccount", "bss-migrate"),
            ("NetworkPolicy", "bss-migrate"),
            ("NetworkPolicy", "bss-db"),
        ):
            self.assertIn(needed, database)
        self.assertFalse([d for d in self.parts["bss"] if d["kind"] in ("Cluster", "Namespace")])

    def test_nothing_in_bss_database_waits_for_a_workload(self):
        """Health that needs a running workload (an autoscaler's target, a budget's pods, a
        claimed volume) would hold the wave before bss forever."""
        kinds = {d["kind"] for d in self.parts["bss-database"]}
        self.assertFalse(
            kinds
            & {
                "Deployment",
                "Job",
                "HorizontalPodAutoscaler",
                "PodDisruptionBudget",
                "PersistentVolumeClaim",
            }
        )

    def test_the_namespace_and_the_database_are_never_pruned_or_deleted(self):
        for kind, name in (("Namespace", "bss"), ("Cluster", "bss-db")):
            doc = manifests.find(self.parts["bss-database"], kind, name)
            self.assertEqual(
                doc["metadata"]["annotations"][gitops.SYNC_OPTIONS], "Prune=false,Delete=false"
            )

    def test_a_missing_doubled_or_changed_object_is_found(self):
        parts = copy.deepcopy(self.parts)
        parts["bss"] = [d for d in parts["bss"] if d["kind"] != "Ingress"]
        parts["bss-database"].append(manifests.find(self.parts["bss"], "Job", "bss-migrate"))
        changed = manifests.find(parts["bss-autoscaling"], "ScaledObject", "billing-worker")
        changed["spec"]["maxReplicaCount"] = 9
        found = "\n".join(gitops.split_findings(parts, self.wholes))
        self.assertIn("overlays/local: Ingress/bss/bss-web is in no Application", found)
        self.assertIn("Job/bss/bss-migrate: in both bss and bss-database", found)
        self.assertIn(
            "bss-autoscaling: ScaledObject/bss/billing-worker differs from autoscaling", found
        )


class ArgoCdValuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values = yaml.safe_load(gitops.VALUES.read_text())
        with tempfile.TemporaryDirectory(prefix="bss-test-argocd-") as directory:
            path = gitops.chart_file(directory)
            result = helm(
                "template", gitops.RELEASE, str(path),
                "--namespace", gitops.NAMESPACE, "--values", str(gitops.VALUES),
            )  # fmt: skip
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.docs = [d for d in yaml.safe_load_all(result.stdout) if d]

    def test_no_dex_no_notifications_no_applicationsets_running(self):
        names = {(d["kind"], d["metadata"]["name"]): d for d in self.docs}
        self.assertFalse([n for _, n in names if "dex" in n or "notifications" in n])
        self.assertEqual(
            names[("Deployment", "argocd-applicationset-controller")]["spec"]["replicas"], 0
        )

    def test_nothing_that_writes_to_git_runs(self):
        self.assertFalse(self.values["commitServer"]["enabled"])
        names = [d["metadata"]["name"] for d in self.docs]
        self.assertFalse([n for n in names if "commit-server" in n or "image-updater" in n])

    def test_no_repository_credential_or_secret_data(self):
        for key in ("repositories", "credentialTemplates", "clusterCredentials"):
            self.assertEqual(self.values["configs"][key], {}, key)
        for doc in self.docs:
            if doc["kind"] == "Secret":
                self.assertNotIn(gitops.SECRET_TYPE, doc["metadata"].get("labels", {}))
                self.assertFalse(doc.get("data") or doc.get("stringData"), doc["metadata"]["name"])

    def test_every_image_by_digest_at_the_chart_version(self):
        images = monitoring.chart_images(yaml.safe_dump_all(self.docs))
        self.assertTrue(images)
        self.assertEqual(monitoring.unpinned(images), [])
        self.assertTrue(self.values["global"]["image"]["tag"].startswith(f"{gitops.APP_VERSION}@"))

    def test_the_namespace_enforces_restricted(self):
        labels = yaml.safe_load(gitops.NAMESPACE_FILE.read_text())["metadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            self.assertEqual(labels[f"pod-security.kubernetes.io/{mode}"], "restricted")

    def test_the_cloudnative_pg_chart_runs_the_lab_apply_operator(self):
        values = yaml.safe_load(gitops.CNPG_VALUES.read_text())
        self.assertEqual(
            values["image"]["tag"], f"{workloads.CNPG.version}@{workloads.CNPG_DIGEST}"
        )
        self.assertEqual(values["fullnameOverride"], "cnpg-controller-manager")

    def test_every_chart_and_crd_is_pinned_by_sha256_over_https(self):
        for tool in (gitops.CHART, gitops.CNPG_CHART, *gitops.CRDS):
            self.assertTrue(tool.url.startswith("https://"), tool.url)
            self.assertRegex(tool.sha256, r"^[0-9a-f]{64}$")


class RootApplicationTests(unittest.TestCase):
    def test_the_root_reads_the_app_of_apps_at_the_revision_with_the_digests(self):
        images = {workloads.LOCAL_IMAGE: BSS, workloads.LOCAL_WEB_IMAGE: WEB}
        root = gitops.root_application("issue-785-branch", images)
        source = root["spec"]["source"]
        self.assertEqual(source["repoURL"], gitops.REPOSITORY)
        self.assertEqual(source["targetRevision"], "issue-785-branch")
        self.assertEqual(source["path"], gitops.APPS_PATH)
        self.assertTrue((ROOT / gitops.APPS_PATH / "Chart.yaml").is_file())
        self.assertEqual(
            source["helm"]["valuesObject"],
            {
                "revision": "issue-785-branch",
                "images": {"bss": BSS, "web": WEB},
                "logs": False,
                "traces": False,
                "tracesSample": "",
            },
        )
        self.assertEqual(root["spec"]["syncPolicy"]["automated"], gitops.AUTOMATED)

    def test_the_revision_defaults_to_master_and_refuses_odd_names(self):
        self.assertEqual(gitops.revision({}), "master")
        self.assertEqual(gitops.revision({"REVISION": " abc123 "}), "abc123")
        self.assertEqual(gitops.revision({"REVISION": "issue-785/x"}), "issue-785/x")
        for bad in ("-rf", "a b", "a..b", "$(x)"):
            with self.assertRaises(lab.LabError, msg=bad):
                gitops.revision({"REVISION": bad})

    def test_settled_needs_every_rendered_application_synced_and_healthy(self):
        def app(
            name, sync="Synced", health="Healthy", phase="Succeeded", resources=(), compared=None
        ):
            source = {"repoURL": gitops.REPOSITORY, "targetRevision": "abc"}
            return {
                "metadata": {"name": name},
                "spec": {"source": source},
                "status": {
                    "sync": {"status": sync, "comparedTo": {"source": compared or source}},
                    "health": {"status": health},
                    "operationState": {"phase": phase},
                    "resources": [{"kind": "Application", "name": r} for r in resources],
                },
            }

        root = app("lab", resources=("bss", "keda"))
        self.assertTrue(gitops.settled({"lab": root, "bss": app("bss"), "keda": app("keda")}))
        self.assertFalse(gitops.settled({"lab": root, "bss": app("bss")}))
        self.assertFalse(
            gitops.settled(
                {"lab": root, "bss": app("bss"), "keda": app("keda", health="Progressing")}
            )
        )
        self.assertFalse(
            gitops.settled({"lab": root, "bss": app("bss", phase="Running"), "keda": app("keda")})
        )
        self.assertFalse(gitops.settled({"lab": app("lab"), "bss": app("bss")}))
        # new digests or a new revision that Argo CD has not compared yet
        earlier = {"repoURL": gitops.REPOSITORY, "targetRevision": "older"}
        self.assertFalse(
            gitops.settled({"lab": root, "bss": app("bss", compared=earlier), "keda": app("keda")})
        )
        # a multi-source Application: Argo CD records an empty `source` beside its sources
        chart = app("keda")
        chart["spec"] = {"sources": [earlier]}
        chart["status"]["sync"]["comparedTo"] = {"source": {"repoURL": ""}, "sources": [earlier]}
        self.assertTrue(gitops.settled({"lab": root, "bss": app("bss"), "keda": chart}))
        self.assertFalse(gitops.settled({}))


class GivenUpSyncTests(unittest.TestCase):
    """#927: Argo CD never repeats an automated sync of a commit that used up its retries."""

    def root(self, phase="Failed", sync="OutOfSync"):
        root = gitops.root_application(
            "master", {workloads.LOCAL_IMAGE: BSS, workloads.LOCAL_WEB_IMAGE: WEB}
        )
        source = copy.deepcopy(root["spec"]["source"])
        root["status"] = {
            "sync": {"status": sync, "revision": "c1", "comparedTo": {"source": source}},
            "health": {"status": "Healthy"},
            "operationState": {
                "phase": phase,
                "message": "one or more synchronization tasks are not healthy (retried 5 times).",
                "operation": {"sync": {"revision": "c1", "source": copy.deepcopy(source)}},
            },
            "resources": [{"kind": "Application", "name": "keda"}],
        }
        return root

    def test_a_failed_sync_of_the_wanted_commit_and_values_is_given_up(self):
        self.assertTrue(gitops.given_up(self.root()))
        self.assertTrue(gitops.given_up(self.root(phase="Error")))

    def test_what_argo_cd_does_by_itself_or_a_hand_holds_is_left_alone(self):
        def changed(change):
            root = self.root()
            change(root)
            return root

        for name, root in {
            "running": self.root(phase="Running"),
            "succeeded": self.root(phase="Succeeded"),
            "already synced": self.root(sync="Synced"),
            "a start already asked for": changed(lambda r: r.update(operation={"sync": {}})),
            "automated sync paused": changed(lambda r: r["spec"]["syncPolicy"].pop("automated")),
            "a new commit": changed(lambda r: r["status"]["sync"].update(revision="c2")),
            "values not compared yet": changed(
                lambda r: r["spec"]["source"]["helm"]["valuesObject"].update(logs=True)
            ),
            "new values, compared": changed(
                lambda r: (
                    r["spec"]["source"]["helm"]["valuesObject"].update(logs=True),
                    r["status"]["sync"].update(comparedTo={"source": r["spec"]["source"]}),
                )
            ),
            "never synced": changed(lambda r: r["status"].pop("operationState")),
            "just created": {"metadata": {"name": "lab"}, "spec": self.root()["spec"]},
        }.items():
            with self.subTest(name):
                self.assertFalse(gitops.given_up(root))

    def wait(self, *polls):
        """wait_settled over the given states of the cluster: the patches it made."""
        calls = []
        states = iter(polls)
        with (
            patch.object(gitops, "applications", side_effect=lambda: next(states)),
            patch.object(gitops, "kubectl", side_effect=lambda *a, **_: calls.append(a)),
            patch.object(gitops.time, "sleep"),
            patch("builtins.print"),
        ):
            gitops.wait_settled()
        return [(c[c.index("patch") + 2], json.loads(c[-1])) for c in calls]

    def child(self, **state):
        app = self.root(**state)
        app["metadata"]["name"] = "keda"
        return app

    def test_the_wait_starts_the_roots_sync_again_and_goes_on(self):
        ready = self.child(phase="Succeeded", sync="Synced")
        running = self.root(phase="Running")
        patches = self.wait(
            {"lab": self.root(), "keda": ready},
            {"lab": running, "keda": ready},
            {"lab": self.root(), "keda": ready},  # it failed once more
            {"lab": self.root(phase="Succeeded", sync="Synced"), "keda": ready},
        )
        self.assertEqual([name for name, _ in patches], ["lab", "lab"])
        operation = patches[0][1]["operation"]
        self.assertEqual(operation["sync"], {"revision": "c1", "prune": True})
        self.assertEqual(operation["retry"], gitops.RETRY)

    def test_a_failed_sync_of_another_application_is_never_repeated(self):
        """bss's sync runs the migration: a failed one is a finding (K-08)."""
        done = self.root(phase="Succeeded", sync="Synced")
        patches = self.wait(
            {"lab": done, "keda": self.child()},
            {"lab": done, "keda": self.child(phase="Succeeded", sync="Synced")},
        )
        self.assertEqual(patches, [])


class CommitTests(unittest.TestCase):
    """#949: a moved branch leaves every Application Synced and Healthy at the old commit."""

    OLD, NEW = "a" * 40, "b" * 40

    def app(self, name, commit, resources=(), chart=False):
        ours = {"repoURL": gitops.REPOSITORY, "targetRevision": "issue-1"}
        other = {"repoURL": "https://charts.example", "targetRevision": "1.2.3"}
        spec = {"sources": [other, ours]} if chart else {"source": ours}
        sync = {"revisions": ["1.2.3", commit]} if chart else {"revision": commit}
        return {
            "metadata": {"name": name},
            "spec": spec,
            "status": {
                "sync": {"status": "Synced", "comparedTo": copy.deepcopy(spec), **sync},
                "health": {"status": "Healthy"},
                "operationState": {"phase": "Succeeded"},
                "resources": [{"kind": "Application", "name": r} for r in resources],
            },
        }

    def lab(self, root, bss, keda):
        return {
            "lab": self.app("lab", root, resources=("bss", "keda")),
            "bss": self.app("bss", bss),
            "keda": self.app("keda", keda, chart=True),
        }

    def wait(self, polls, heads):
        """wait_settled for NEW: the Applications each refresh named, and the polls left."""
        calls, states, remote = [], iter(polls), iter(heads)
        with (
            patch.object(gitops, "applications", side_effect=lambda: next(states)),
            patch.object(
                gitops, "list_refs", side_effect=lambda r: {f"refs/heads/{r}": next(remote)}
            ),
            patch.object(gitops, "kubectl", side_effect=lambda *a, **_: calls.append(a)),
            patch.object(gitops.time, "sleep"),
            patch("builtins.print"),
        ):
            gitops.wait_settled(rev="issue-1", commit=self.NEW)
        for call in calls:
            self.assertIn("argocd.argoproj.io/refresh=normal", call)
        return [[a for a in call if a in ("lab", "bss", "keda")] for call in calls], list(states)

    def test_a_moved_branch_under_the_same_name_is_refreshed_and_waited_for(self):
        old, new = self.OLD, self.NEW
        refreshed, left = self.wait(
            [self.lab(old, old, old), self.lab(new, new, old), self.lab(new, new, new)],
            [new] * 3,
        )
        self.assertEqual(refreshed, [["bss", "keda", "lab"], ["keda"]])
        self.assertEqual(left, [])

    def test_a_lab_at_the_commit_needs_no_refresh(self):
        self.assertEqual(self.wait([self.lab(*[self.NEW] * 3)], [self.NEW]), ([], []))

    def test_a_branch_that_moves_during_the_wait_is_an_error(self):
        for at in (self.OLD, self.NEW, "c" * 40):
            with self.subTest(at), self.assertRaisesRegex(lab.LabError, "moved from b+ to c+"):
                self.wait([self.lab(at, at, at)], ["c" * 40])

    def test_an_application_without_a_commit_yet_is_behind_and_a_chart_alone_never_is(self):
        apps = self.lab(self.NEW, "", self.NEW)
        self.assertEqual(gitops.behind(apps, self.NEW), ["bss"])
        apps["keda"]["status"]["sync"].pop("revisions")
        self.assertEqual(gitops.behind(apps, self.NEW), ["bss", "keda"])
        apps["bss"]["spec"] = {"source": {"repoURL": "https://charts.example"}}
        apps["keda"]["spec"]["sources"].pop()
        self.assertEqual(gitops.behind(apps, self.NEW), [])
        self.assertEqual(gitops.behind(self.lab(*[self.NEW] * 3), self.NEW[:12]), [])

    def test_the_revision_is_resolved_on_the_remote(self):
        def remote(stdout="", returncode=0, stderr=""):
            result = SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)
            return patch.object(gitops.subprocess, "run", return_value=result)

        with remote(f"{self.NEW}\trefs/heads/issue-1\n{self.OLD}\trefs/tags/issue-1\n") as run:
            self.assertEqual(gitops.remote_commit("issue-1"), self.NEW)
            self.assertIn(gitops.REPOSITORY, run.call_args.args[0])
            self.assertEqual(gitops.remote_commit(self.OLD), self.OLD)  # a commit: no question
            self.assertEqual(run.call_count, 1)
        # an annotated tag's own object is not the commit
        with remote(f"{self.OLD}\trefs/tags/v1\n{self.NEW}\trefs/tags/v1^{{}}\n"):
            self.assertEqual(gitops.remote_commit("v1"), self.NEW)
        with remote():
            self.assertEqual(gitops.remote_commit("abc1234"), "abc1234")
            with self.assertRaisesRegex(lab.LabError, "no branch, tag or commit"):
                gitops.remote_commit("issue-2")
        with remote(returncode=128, stderr="fatal: unable to access"):
            with self.assertRaisesRegex(lab.LabError, "not readable: fatal: unable"):
                gitops.remote_commit("master")
        slow = gitops.subprocess.TimeoutExpired("git", 60)
        with patch.object(gitops.subprocess, "run", side_effect=slow):
            with self.assertRaisesRegex(lab.LabError, "did not answer"):
                gitops.remote_commit("master")


class IndexTests(unittest.TestCase):
    platform = gitops.PLATFORM[2]  # keda

    def index(self, **entry):
        tool = self.platform.tool
        default = {"version": tool.version, "digest": tool.sha256, "urls": [tool.url]}
        return {"entries": {"keda": [{**default, **entry}]}}

    def test_the_pinned_archive_passes(self):
        self.assertEqual(gitops.index_findings(self.index(), self.platform), [])
        relative = self.index(urls=[self.platform.tool.url.rsplit("/", 1)[1]])
        self.assertEqual(gitops.index_findings(relative, self.platform), [])

    def test_another_digest_url_or_a_missing_version_is_refused(self):
        self.assertIn(
            "not the pinned SHA-256",
            gitops.index_findings(self.index(digest="0" * 64), self.platform)[0],
        )
        self.assertIn(
            "not the pinned",
            gitops.index_findings(self.index(urls=["https://x/y.tgz"]), self.platform)[0],
        )
        self.assertIn(
            "not in the repository's index",
            gitops.index_findings(self.index(version="0.0.1"), self.platform)[0],
        )

    def test_verify_charts_reads_each_repository_once(self):
        def index(repository):
            platform = next(p for p in gitops.PLATFORM if p.repository == repository)
            tool = platform.tool
            return {
                "entries": {
                    platform.chart: [
                        {"version": tool.version, "digest": tool.sha256, "urls": [tool.url]}
                    ]
                }
            }

        with patch("builtins.print"):
            gitops.verify_charts(fetch=index)

        def broken(repository):
            raise OSError("unreachable")

        with self.assertRaisesRegex(lab.LabError, "index not readable"):
            gitops.verify_charts(fetch=broken)


class PauseTests(unittest.TestCase):
    """make lab-restore and lab-experiment pause automated sync and give it back."""

    def fake(self, root_automated=True, managed=True):
        calls = []
        children = {
            name: {
                "metadata": {"name": name},
                "spec": {"syncPolicy": {"automated": gitops.AUTOMATED}},
            }
            for name in ("bss", "keda")
        }
        root = {
            "metadata": {"name": "lab"},
            "spec": {"syncPolicy": {"automated": gitops.AUTOMATED if root_automated else None}},
        }

        def kubectl(*args, **_):
            calls.append(args)
            if args[2:4] == ("get", "applications.argoproj.io"):
                if not managed:
                    return SimpleNamespace(returncode=1, stdout="", stderr="")
                if len(args) > 4 and args[4] == "lab":
                    return SimpleNamespace(returncode=0, stdout=json.dumps(root), stderr="")
                items = [root, *children.values()]
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": items}), stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return calls, kubectl

    @staticmethod
    def patches(calls):
        return [
            (c[4], json.loads(c[-1])["spec"]["syncPolicy"]["automated"])
            for c in calls
            if "patch" in c
        ]

    def test_the_root_then_every_application_paused_and_the_root_resumed(self):
        calls, kubectl = self.fake()
        with (
            patch.object(gitops.workloads, "kubectl", side_effect=kubectl),
            patch("builtins.print"),
        ):
            with gitops.paused("lab-restore") as active:
                self.assertTrue(active)
                self.assertEqual(
                    self.patches(calls), [("lab", None), ("bss", None), ("keda", None)]
                )
        self.assertEqual(self.patches(calls)[-1], ("lab", gitops.AUTOMATED))

    def test_resumed_after_a_failure_too(self):
        calls, kubectl = self.fake()
        with (
            patch.object(gitops.workloads, "kubectl", side_effect=kubectl),
            patch("builtins.print"),
        ):
            with self.assertRaises(RuntimeError), gitops.paused("lab-experiment"):
                raise RuntimeError("the experiment failed")
        self.assertEqual(self.patches(calls)[-1], ("lab", gitops.AUTOMATED))

    def test_an_existing_pause_or_no_argo_cd_is_left_alone(self):
        for fake in (self.fake(root_automated=False), self.fake(managed=False)):
            calls, kubectl = fake
            with patch.object(gitops.workloads, "kubectl", side_effect=kubectl):
                with gitops.paused("lab-restore") as active:
                    self.assertFalse(active)
            self.assertEqual(self.patches(calls), [])

    def test_lab_apply_monitoring_and_autoscaling_refuse_a_gitops_lab(self):
        calls, kubectl = self.fake()
        with patch.object(gitops.workloads, "kubectl", side_effect=kubectl):
            with self.assertRaisesRegex(lab.LabError, "Argo CD manages this lab"):
                gitops.refuse_when_managed("make lab-apply")
        calls, kubectl = self.fake(managed=False)
        with patch.object(gitops.workloads, "kubectl", side_effect=kubectl):
            gitops.refuse_when_managed("make lab-apply")
            self.assertIsNone(gitops.deployed_images())

    def test_restore_and_experiment_run_paused(self):
        import lab as lab_module  # noqa: PLC0415

        for name in ("restore", "experiment"):
            self.assertEqual(lab_module.COMMANDS[name].__qualname__, "gitops_paused.<locals>.run")
        self.assertIn("lab-gitops:", (ROOT / "mk" / "lab.mk").read_text())


if __name__ == "__main__":
    unittest.main()
