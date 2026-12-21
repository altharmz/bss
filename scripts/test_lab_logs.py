"""The optional logs profile on the lab (#788, K-13): the Application logs in the rendered
app-of-apps only while the root's `logs` value is on (and Grafana's Loki data source with
it), the Loki and Alloy charts rendered with the lab's values (one pod each, images by
digest, the restricted profile, 3 days of retention, bss's JSON parsed with the request id
as structured metadata, the NetworkPolicy, the memory budget), and make lab-logs-on, -off
and -check against a fake cluster and Grafana. No cluster; the rendered cases need helm
(make lab-tools, or one on PATH) and fetch the pinned charts into the lab-tools cache.
"""

import base64
import json
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_checks as checks  # noqa: E402
import lab_gitops as gitops  # noqa: E402
import lab_logs as logs  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent
BSS = f"{workloads.LOCAL_IMAGE}@sha256:{'a' * 64}"
WEB = f"{workloads.LOCAL_WEB_IMAGE}@sha256:{'b' * 64}"
UNITS = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3}
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob")


def apps(on):
    """The app-of-apps rendered with the logs profile on or off: {name: Application}."""
    args = gitops.apps_template(lab.tool("helm"), images={"bss": BSS, "web": WEB}, logs=on)
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == "Application"}, docs


def chart(tool, values, release):
    """The pinned chart rendered offline with the lab's values, as the Application does."""
    with tempfile.TemporaryDirectory(prefix="bss-test-logs-") as directory:
        path = Path(directory) / f"{tool.name}.tgz"
        path.write_bytes(lab.fetch(tool, lab.DOWNLOADS))
        result = subprocess.run(  # noqa: S603 - the pinned helm and a verified chart
            [
                lab.tool("helm"),
                "template",
                release,
                str(path),
                "--namespace",
                logs.NAMESPACE,
                "--values",
                str(values),
            ],  # fmt: skip
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode:
        raise AssertionError(result.stderr)
    return [d for d in yaml.safe_load_all(result.stdout) if d]


def find(docs, kind, name=None):
    found = [d for d in docs if d["kind"] == kind and name in (None, d["metadata"]["name"])]
    if len(found) != 1:
        raise AssertionError(f"{kind}/{name}: {len(found)} found")
    return found[0]


def pod_spec(doc):
    return doc["spec"]["template"]["spec"]


def quantity(value):
    value = str(value)
    unit = value[-2:]
    return int(value[:-2]) * UNITS[unit] if unit in UNITS else int(value)


def restricted_findings(name, spec):
    """What the restricted Pod Security profile would reject in a pod spec."""
    found = []
    pod = spec.get("securityContext", {})
    if spec.get("hostNetwork") or spec.get("hostPID") or spec.get("hostIPC"):
        found.append(f"{name}: a host namespace")
    for volume in spec.get("volumes", []):
        if "hostPath" in volume:
            found.append(f"{name}: hostPath volume {volume['name']}")
    for container in spec.get("initContainers", []) + spec["containers"]:
        ctx = container.get("securityContext", {})
        where = f"{name}/{container['name']}"
        if not (ctx.get("runAsNonRoot") or pod.get("runAsNonRoot")):
            found.append(f"{where}: may run as root")
        if ctx.get("allowPrivilegeEscalation") is not False:
            found.append(f"{where}: privilege escalation allowed")
        if ctx.get("capabilities", {}).get("drop") != ["ALL"]:
            found.append(f"{where}: capabilities not all dropped")
        seccomp = ctx.get("seccompProfile") or pod.get("seccompProfile") or {}
        if seccomp.get("type") not in ("RuntimeDefault", "Localhost"):
            found.append(f"{where}: no seccomp profile")
        if ctx.get("privileged"):
            found.append(f"{where}: privileged")
    return found


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.off, cls.off_docs = apps(False)
        cls.on, cls.on_docs = apps(True)

    def test_off_by_default_nothing_of_the_profile_is_rendered(self):
        self.assertIs(yaml.safe_load((gitops.APPS / "values.yaml").read_text())["logs"], False)
        self.assertNotIn(logs.APP, self.off)
        text = json.dumps(self.off)
        for word in ("loki", "alloy", "deploy/k8s/logs"):
            self.assertNotIn(word, text)

    def test_on_adds_the_application_logs_and_grafanas_data_source_alone(self):
        self.assertEqual(set(self.on) - set(self.off), {logs.APP})
        stack = self.on["kube-prometheus-stack"]["spec"]["sources"][0]["helm"]["valueFiles"]
        self.assertEqual(
            stack,
            [
                "$values/deploy/k8s/monitoring/stack-values.yaml",
                f"$values/{logs.GRAFANA_VALUES.relative_to(ROOT).as_posix()}",
            ],
        )
        for name, app in self.off.items():
            if name != "kube-prometheus-stack":
                self.assertEqual(self.on[name], app, name)
        # the project is the same either way: it allows the two chart repositories always
        self.assertEqual(
            find(self.on_docs, "AppProject", gitops.PROJECT),
            find(self.off_docs, "AppProject", gitops.PROJECT),
        )

    def test_the_two_pinned_charts_with_the_lab_values_into_logs(self):
        app = self.on[logs.APP]
        loki, alloy, values = app["spec"]["sources"]
        for source, platform in zip((loki, alloy), gitops.LOGS_PLATFORM, strict=True):
            with self.subTest(platform.chart):
                self.assertEqual(source["repoURL"], platform.repository)
                self.assertEqual(source["chart"], platform.chart)
                self.assertEqual(source["targetRevision"], platform.tool.version)
                self.assertEqual(source["helm"]["releaseName"], platform.release)
                relative = platform.values.relative_to(ROOT).as_posix()
                self.assertEqual(source["helm"]["valueFiles"], [f"$values/{relative}"])
                self.assertTrue(platform.values.is_file())
                project = find(self.on_docs, "AppProject", gitops.PROJECT)["spec"]
                self.assertIn(platform.repository, project["sourceRepos"])
        self.assertEqual(
            values, {"repoURL": gitops.REPOSITORY, "targetRevision": "master", "ref": "values"}
        )
        self.assertEqual(gitops.LOGS_PLATFORM[0].tool, logs.LOKI_CHART)
        self.assertEqual(gitops.LOGS_PLATFORM[1].tool, logs.ALLOY_CHART)
        spec = app["spec"]
        self.assertEqual(spec["destination"]["namespace"], logs.NAMESPACE)
        self.assertEqual(spec["project"], gitops.PROJECT)
        self.assertEqual(spec["syncPolicy"]["automated"], gitops.AUTOMATED)
        self.assertIn("CreateNamespace=true", spec["syncPolicy"]["syncOptions"])
        self.assertIn("ServerSideApply=true", spec["syncPolicy"]["syncOptions"])

    def test_pruning_the_application_deletes_what_it_created(self):
        """Turning the profile off prunes the Application; without Argo CD's finalizer its
        Loki, Alloy and cluster role would stay and keep running."""
        self.assertEqual(
            self.on[logs.APP]["metadata"]["finalizers"], ["resources-finalizer.argocd.argoproj.io"]
        )

    def test_the_namespace_is_restricted(self):
        labels = self.on[logs.APP]["spec"]["syncPolicy"]["managedNamespaceMetadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            self.assertEqual(labels[f"pod-security.kubernetes.io/{mode}"], "restricted")

    def test_the_chart_index_check_covers_both_charts(self):
        self.assertEqual({p.app for p in gitops.LOGS_PLATFORM}, {logs.APP})
        for tool in (logs.LOKI_CHART, logs.ALLOY_CHART):
            self.assertIn(tool, checks.CHARTS)
            self.assertTrue(tool.url.startswith("https://"))
            self.assertRegex(tool.sha256, r"^[0-9a-f]{64}$")
            self.assertIn(tool.version, tool.url)


class LokiChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = chart(logs.LOKI_CHART, logs.LOKI_VALUES, logs.LOKI_RELEASE)
        cls.loki = find(cls.docs, "StatefulSet", "loki")
        cls.config = yaml.safe_load(find(cls.docs, "ConfigMap", "loki")["data"]["config.yaml"])

    def test_one_pod_a_single_binary_and_nothing_else(self):
        workloads_ = [d for d in self.docs if d["kind"] in WORKLOADS]
        self.assertEqual(
            [(d["kind"], d["metadata"]["name"]) for d in workloads_], [("StatefulSet", "loki")]
        )
        self.assertEqual(self.loki["spec"]["replicas"], 1)
        self.assertEqual(pod_spec(self.loki)["containers"][0]["args"][-1], "-target=all")
        # Loki serves the push and query API where Alloy and Grafana look for it
        service = find(self.docs, "Service", "loki")
        self.assertIn(3100, [p["port"] for p in service["spec"]["ports"]])

    def test_every_image_by_digest(self):
        images = monitoring.chart_images(yaml.safe_dump_all(self.docs))
        self.assertTrue(images)
        self.assertEqual(monitoring.unpinned(images), [])

    def test_three_days_kept_on_a_volume_that_goes_with_it(self):
        self.assertEqual(self.config["limits_config"]["retention_period"], "72h")
        self.assertTrue(self.config["compactor"]["retention_enabled"])
        self.assertTrue(self.config["limits_config"]["allow_structured_metadata"])
        self.assertEqual(self.config["schema_config"]["configs"][-1]["schema"], "v13")
        self.assertEqual(
            self.loki["spec"]["persistentVolumeClaimRetentionPolicy"],
            {"whenDeleted": "Delete", "whenScaled": "Delete"},
        )

    def test_one_tenant_no_reports_and_no_token(self):
        self.assertFalse(self.config["auth_enabled"])
        self.assertFalse(self.config["analytics"]["reporting_enabled"])
        self.assertFalse(pod_spec(self.loki)["automountServiceAccountToken"])
        self.assertFalse(find(self.docs, "ServiceAccount")["automountServiceAccountToken"])
        self.assertFalse([d for d in self.docs if d["kind"] in ("ClusterRole", "Role", "Secret")])

    def test_the_restricted_profile_admits_it(self):
        self.assertEqual(restricted_findings("loki", pod_spec(self.loki)), [])

    def test_only_alloy_and_grafana_reach_it(self):
        policies = {d["metadata"]["name"]: d for d in self.docs if d["kind"] == "NetworkPolicy"}
        deny = policies["default-deny-ingress"]["spec"]
        self.assertEqual(deny, {"podSelector": {}, "policyTypes": ["Ingress"]})
        spec = policies["loki"]["spec"]
        labels = self.loki["spec"]["template"]["metadata"]["labels"]
        for key, value in spec["podSelector"]["matchLabels"].items():
            self.assertEqual(labels[key], value)
        (rule,) = spec["ingress"]
        self.assertEqual(rule["ports"], [{"port": 3100, "protocol": "TCP"}])
        alloy, grafana = rule["from"]
        self.assertEqual(
            alloy, {"podSelector": {"matchLabels": {"app.kubernetes.io/name": "alloy"}}}
        )
        self.assertEqual(
            grafana["namespaceSelector"]["matchLabels"],
            {"kubernetes.io/metadata.name": monitoring.NAMESPACE},
        )
        self.assertEqual(
            grafana["podSelector"]["matchLabels"], {"app.kubernetes.io/name": "grafana"}
        )
        for policy in policies.values():
            self.assertEqual(policy["metadata"]["namespace"], logs.NAMESPACE)


class AlloyChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = chart(logs.ALLOY_CHART, logs.ALLOY_VALUES, logs.ALLOY_RELEASE)
        cls.alloy = find(cls.docs, "Deployment", "alloy")
        cls.config = find(cls.docs, "ConfigMap", "alloy")["data"]["config.alloy"]

    def test_one_pod_not_one_per_node(self):
        kinds = [(d["kind"], d["metadata"]["name"]) for d in self.docs if d["kind"] in WORKLOADS]
        self.assertEqual(kinds, [("Deployment", "alloy")])
        self.assertEqual(self.alloy["spec"]["replicas"], 1)
        names = [c["name"] for c in pod_spec(self.alloy)["containers"]]
        self.assertEqual(names, ["alloy"])  # no config-reloader sidecar
        self.assertFalse(
            [d for d in self.docs if d["kind"] in ("Service", "CustomResourceDefinition")]
        )

    def test_every_image_by_digest(self):
        images = monitoring.chart_images(yaml.safe_dump_all(self.docs))
        self.assertTrue(images)
        self.assertEqual(monitoring.unpinned(images), [])

    def test_the_restricted_profile_admits_it_without_a_host_path(self):
        self.assertEqual(restricted_findings("alloy", pod_spec(self.alloy)), [])

    def test_it_may_only_list_pods_and_read_their_logs(self):
        role = find(self.docs, "ClusterRole", "alloy")
        rules = sorted(
            (tuple(r.get("apiGroups", [])), tuple(r["resources"]), tuple(sorted(r["verbs"])))
            for r in role["rules"]
        )
        self.assertEqual(
            rules,
            [(("",), ("pods",), ("get", "list", "watch")), (("",), ("pods/log",), ("get",))],
        )
        binding = find(self.docs, "ClusterRoleBinding", "alloy")
        self.assertEqual(
            binding["subjects"],
            [{"kind": "ServiceAccount", "name": "alloy", "namespace": logs.NAMESPACE}],
        )
        self.assertFalse([d for d in self.docs if d["kind"] == "Secret"])

    def test_the_pods_logs_through_the_api_to_loki(self):
        self.assertIn("loki.source.kubernetes", self.config)
        self.assertNotIn("local.file_match", self.config)  # nothing read from the nodes
        url = re.search(r'url\s*=\s*"([^"]+)"', self.config).group(1)
        self.assertEqual(
            url, f"http://{logs.LOKI_RELEASE}.{logs.NAMESPACE}.svc:3100/loki/api/v1/push"
        )
        self.assertIn("--disable-reporting", pod_spec(self.alloy)["containers"][0]["args"])

    def test_bss_json_parsed_with_the_request_id_as_structured_metadata(self):
        """The request id has a value per request: as a label it would make a stream per
        request, so it is structured metadata, which `| request_id="..."` filters on."""

        def block(name):
            match = re.search(name + r"\s*\{(.*?)\n\s*\}\n", self.config, re.S)
            self.assertIsNotNone(match, name)
            return match.group(1)

        self.assertIn('selector = "{namespace=\\"bss\\"}"', self.config)
        expressions = block(r"stage\.json")
        for field in ("level", "process", "logger", "request_id", "ts"):
            self.assertRegex(expressions, rf"\b{field}\s*=")
        labels = block(r"stage\.labels")
        self.assertNotIn("request_id", labels)
        self.assertRegex(labels, r"\blevel\s*=")
        self.assertRegex(block(r"stage\.structured_metadata"), r"\brequest_id\s*=")
        self.assertIn('source = "ts"', self.config)
        # the field names are the ones bss writes (app/logsetup.py's JsonFormatter)
        source = (ROOT / "app" / "logsetup.py").read_text()
        for field in ("ts", "level", "logger", "process", "request_id"):
            self.assertIn(f'"{field}"', source)


class GrafanaDataSourceTests(unittest.TestCase):
    def test_prometheus_as_stack_values_has_it_and_loki_added(self):
        def sources(path):
            values = yaml.safe_load(path.read_text())
            return values["grafana"]["datasources"]["datasources.yaml"]["datasources"]

        stack = sources(monitoring.VALUES)
        with_logs = sources(logs.GRAFANA_VALUES)
        self.assertEqual(with_logs[: len(stack)], stack)
        (loki,) = with_logs[len(stack) :]
        self.assertEqual(loki["type"], "loki")
        self.assertEqual(loki["uid"], logs.DATASOURCE)
        self.assertEqual(loki["url"], f"http://{logs.LOKI_RELEASE}.{logs.NAMESPACE}:3100/")
        self.assertNotIn("isDefault", loki)


class MemoryBudgetTests(unittest.TestCase):
    def test_the_requests_fit_the_budget_and_every_container_has_a_limit(self):
        requested = 0
        for tool, values, release in (
            (logs.LOKI_CHART, logs.LOKI_VALUES, logs.LOKI_RELEASE),
            (logs.ALLOY_CHART, logs.ALLOY_VALUES, logs.ALLOY_RELEASE),
        ):
            for doc in chart(tool, values, release):
                if doc["kind"] not in WORKLOADS:
                    continue
                replicas = doc["spec"].get("replicas", 1)
                for container in pod_spec(doc)["containers"]:
                    resources = container.get("resources", {})
                    self.assertIn("memory", resources.get("limits", {}), container["name"])
                    requested += replicas * quantity(resources["requests"]["memory"])
        self.assertLessEqual(requested, logs.MEMORY_BUDGET)
        self.assertEqual(logs.MEMORY_BUDGET, 700_000_000)


# --- the targets against a fake cluster ------------------------------------------------------


class Response:
    """An urlopen response: its body and headers."""

    def __init__(self, body=b"{}", headers=None):
        self.body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return self.body


class SwitchTests(unittest.TestCase):
    def test_logs_takes_one_and_zero_and_refuses_anything_else(self):
        self.assertIsNone(logs.wanted({}))
        self.assertIsNone(logs.wanted({"LOGS": " "}))
        for value in ("1", "true", "YES", "on"):
            self.assertTrue(logs.wanted({"LOGS": value}), value)
        for value in ("0", "false", "no", "Off"):
            self.assertIs(logs.wanted({"LOGS": value}), False, value)
        with self.assertRaises(lab.LabError):
            logs.wanted({"LOGS": "maybe"})

    def test_the_patch_changes_only_the_logs_value(self):
        self.assertEqual(
            logs.root_patch(True), {"spec": {"source": {"helm": {"valuesObject": {"logs": True}}}}}
        )
        self.assertFalse(logs.root_patch(False)["spec"]["source"]["helm"]["valuesObject"]["logs"])

    def test_the_root_carries_the_profile_and_a_rerun_keeps_it(self):
        images = {workloads.LOCAL_IMAGE: BSS, workloads.LOCAL_WEB_IMAGE: WEB}
        for on in (True, False):
            root = gitops.root_application("master", images, on)
            self.assertIs(root["spec"]["source"]["helm"]["valuesObject"]["logs"], on)
            self.assertIs(logs.enabled(root), on)
        self.assertFalse(
            gitops.root_application("master", images)["spec"]["source"]["helm"]["valuesObject"][
                "logs"
            ]
        )
        self.assertFalse(logs.enabled(None))

    def install(self, environ, current):
        """cmd_install with everything but the root's values faked: the root it applies and
        the charts it checks."""
        applied, verified = [], []
        images = {workloads.LOCAL_IMAGE: BSS, workloads.LOCAL_WEB_IMAGE: WEB}
        with (
            patch.dict("os.environ", environ, clear=False),
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "built_images", return_value=images),
            patch.object(workloads, "require_secrets"),
            patch.object(gitops, "imperative_installs", return_value=[]),
            patch.object(gitops, "verify_charts", side_effect=verified.append),
            patch.object(gitops, "kubectl"),
            patch.object(gitops, "helm"),
            patch.object(gitops, "chart_file"),
            patch.object(gitops, "grafana_secret"),
            patch.object(gitops, "application", return_value=current),
            patch.object(workloads, "apply", side_effect=lambda items, **_: applied.extend(items)),
            patch.object(gitops, "wait_settled"),
            patch.object(gitops, "repository_secrets", return_value=[]),
            patch("builtins.print"),
        ):
            gitops.cmd_install()
        return logs.enabled(applied[0]), verified[0]

    def test_lab_gitops_logs_on_off_and_unset(self):
        on_root = gitops.root_application(
            "master", {workloads.LOCAL_IMAGE: BSS, workloads.LOCAL_WEB_IMAGE: WEB}, True
        )
        self.assertEqual(
            self.install({"LOGS": "1"}, None), (True, gitops.PLATFORM + gitops.LOGS_PLATFORM)
        )
        self.assertEqual(self.install({"LOGS": "0"}, on_root), (False, gitops.PLATFORM))
        self.assertEqual(
            self.install({"LOGS": ""}, on_root), (True, gitops.PLATFORM + gitops.LOGS_PLATFORM)
        )
        self.assertEqual(self.install({"LOGS": ""}, None), (False, gitops.PLATFORM))


class FakeLab:
    """The root Application and the Application logs as `kubectl` would answer."""

    def __init__(self, automated=True, on=False):
        self.root = {
            "metadata": {"name": gitops.ROOT_APP},
            "spec": {
                "source": {"helm": {"valuesObject": {"revision": "master", "logs": on}}},
                "syncPolicy": {"automated": gitops.AUTOMATED if automated else None},
            },
        }
        self.patches = []

    def application(self, name):
        return self.root if name == gitops.ROOT_APP else None

    def kubectl(self, *args, check=True):
        if "patch" in args:
            patch_ = json.loads(args[args.index("-p") + 1])
            self.patches.append(patch_)
            values = patch_["spec"]["source"]["helm"]["valuesObject"]
            self.root["spec"]["source"]["helm"]["valuesObject"].update(values)
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class TargetTests(unittest.TestCase):
    def run_with(self, fake, function, verified=None):
        with (
            patch.object(gitops, "application", side_effect=fake.application),
            patch.object(logs, "kubectl", side_effect=fake.kubectl),
            patch.object(
                gitops,
                "verify_charts",
                side_effect=(verified if verified is not None else []).append,
            ),
            patch.object(gitops, "wait_settled"),
            patch.object(logs, "leftovers", return_value=[]),
            patch("builtins.print"),
        ):
            return function()

    def test_on_checks_the_charts_then_sets_the_value_and_keeps_the_others(self):
        fake, verified = FakeLab(), []
        self.run_with(fake, lambda: logs.turn_on("lab-logs-on"), verified)
        self.assertEqual(verified, [gitops.LOGS_PLATFORM])
        self.assertEqual(fake.patches, [logs.root_patch(True)])
        self.assertEqual(
            fake.root["spec"]["source"]["helm"]["valuesObject"],
            {"revision": "master", "logs": True},
        )

    def test_on_and_off_refuse_a_lab_without_argo_cd_or_with_sync_paused(self):
        none = SimpleNamespace(application=lambda name: None, kubectl=FakeLab().kubectl)
        with self.assertRaisesRegex(lab.LabError, "make lab-gitops LOGS=1"):
            self.run_with(none, lambda: logs.turn_on("lab-logs-on"))
        paused = FakeLab(automated=False)
        with self.assertRaisesRegex(lab.LabError, "paused"):
            self.run_with(paused, lambda: logs.turn_on("lab-logs-on"))
        self.assertEqual(paused.patches, [])

    def test_lab_up_logs_turns_it_on_where_argo_cd_manages_the_lab(self):
        for environ, managed, turned in (
            ({"LOGS": "1"}, True, True),
            ({"LOGS": "1"}, False, False),  # make lab-gitops LOGS=1 does it then
            ({"LOGS": "0"}, True, False),
            ({}, True, False),
        ):
            root = FakeLab().root if managed else None
            with (
                patch.dict("os.environ", environ, clear=True),
                patch.object(gitops, "application", return_value=root),
                patch.object(logs, "turn_on") as turn_on,
                patch("builtins.print") as printed,
            ):
                logs.after_up()
            self.assertEqual(turn_on.called, turned, environ)
            if environ and not managed:
                self.assertIn("make lab-gitops LOGS=1", printed.call_args[0][0])

    def test_off_clears_the_value_and_removes_the_namespace(self):
        fake = FakeLab(on=True)
        calls = []

        def kubectl(*args, check=True):
            calls.append(args)
            return fake.kubectl(*args, check=check)

        with (
            patch.object(workloads, "require_cluster"),
            patch.object(gitops, "application", side_effect=fake.application),
            patch.object(logs, "kubectl", side_effect=kubectl),
            patch.object(gitops, "wait_settled"),
            patch.object(logs, "leftovers", return_value=[]),
            patch("builtins.print"),
        ):
            logs.cmd_off()
        self.assertEqual(fake.patches, [logs.root_patch(False)])
        self.assertIn("namespace", next(a for a in calls if "delete" in a))

    def test_off_fails_while_anything_is_left(self):
        with (
            patch.object(logs, "leftovers", return_value=["the namespace logs (1 pods)"]),
            patch("time.sleep"),
            self.assertRaisesRegex(lab.LabError, "still there"),
        ):
            logs.wait_gone("the logs profile", lambda: bool(logs.leftovers()), timeout=0)

    def test_leftovers_names_each_kind_of_remnant(self):
        def kubectl(*args, check=True):
            if args[:2] == ("get", "persistentvolumes"):
                volume = {
                    "metadata": {"name": "pvc-1"},
                    "spec": {"claimRef": {"namespace": "logs", "name": "storage-loki-0"}},
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": [volume]}))
            if "pods" in args:
                return SimpleNamespace(returncode=0, stdout="pod/loki-0\npod/alloy-x\n")
            return SimpleNamespace(returncode=0, stdout="")

        with (
            patch.object(logs, "kubectl", side_effect=kubectl),
            patch.object(gitops, "application", return_value={"metadata": {}}),
        ):
            found = logs.leftovers()
        self.assertEqual(
            found,
            [
                "the Application logs",
                "the namespace logs (2 pods)",
                "clusterrole alloy",
                "clusterrolebinding alloy",
                "the volume pvc-1 of storage-loki-0",
            ],
        )


def frames(*rows):
    """A /api/ds/query answer of Loki's data frames: (labels, line) rows."""
    return {
        "results": {
            "A": {
                "frames": [
                    {
                        "schema": {
                            "fields": [{"name": "labels"}, {"name": "Time"}, {"name": "Line"}]
                        },
                        "data": {
                            "values": [
                                [labels for labels, _ in rows],
                                [0 for _ in rows],
                                [line for _, line in rows],
                            ]
                        },
                    }
                ]
            }
        }
    }


class CheckTests(unittest.TestCase):
    RID = "599f23b61ba24d3194ad9e200f535022"

    def test_the_request_id_is_read_whatever_the_status(self):
        def ok(request, timeout):
            return Response(headers={"X-Request-Id": self.RID})

        def unavailable(request, timeout):
            headers = Message()
            headers["X-Request-Id"] = self.RID
            raise urllib.error.HTTPError(request.full_url, 503, "x", headers, BytesIO(b""))

        def missing(request, timeout):
            return Response(headers={})

        for opener in (ok, unavailable):
            self.assertEqual(logs.request_id("https://bss.lab.localhost:8443/x", opener), self.RID)
        with self.assertRaisesRegex(lab.LabError, "no X-Request-Id"):
            logs.request_id("https://bss.lab.localhost:8443/x", missing)

    def test_the_query_filters_bss_on_the_structured_metadata(self):
        body = logs.ds_query(self.RID, 900_000, 1_000_000_000)
        (query,) = body["queries"]
        self.assertEqual(query["expr"], f'{{namespace="bss"}} | request_id="{self.RID}"')
        self.assertEqual(query["datasource"], {"type": "loki", "uid": logs.DATASOURCE})
        self.assertEqual((body["from"], body["to"]), ("999100000", "1000000000"))

    def test_lines_are_read_from_the_frames_and_an_error_fails(self):
        labels = {"namespace": "bss", "pod": "api-1", "container": "api"}
        self.assertEqual(
            logs.lines(frames((labels, '{"msg": "GET /x 200"}'))),
            [(labels, '{"msg": "GET /x 200"}')],
        )
        self.assertEqual(logs.lines({"results": {"A": {"frames": []}}}), [])
        with self.assertRaisesRegex(lab.LabError, "query failed"):
            logs.lines({"results": {"A": {"error": "parse error"}}})

    def test_find_polls_until_alloy_delivered_and_gives_up_in_time(self):
        answers = [frames(), frames(({"pod": "api-1"}, "line"))]
        sent = []

        def opener(request, timeout):
            sent.append(request)
            return Response(json.dumps(answers.pop(0)).encode())

        clock = SimpleNamespace(monotonic=lambda: 0.0, time=lambda: 1000.0, sleep=lambda s: None)
        found = logs.find(self.RID, "pw", opener, clock=clock)
        self.assertEqual(found, [({"pod": "api-1"}, "line")])
        self.assertEqual(len(sent), 2)
        request = sent[0]
        self.assertTrue(request.full_url.endswith("/api/ds/query"))
        self.assertEqual(
            request.get_header("Authorization"), "Basic " + base64.b64encode(b"admin:pw").decode()
        )
        ticks = iter(range(0, 1000, 50))
        late = SimpleNamespace(
            monotonic=lambda: float(next(ticks)), time=lambda: 1000.0, sleep=lambda s: None
        )

        def empty(request, timeout):
            return Response(json.dumps(frames()).encode())

        with self.assertRaisesRegex(lab.LabError, "no log line"):
            logs.find(self.RID, "pw", empty, timeout=100, clock=late)

    def test_a_profile_over_its_memory_budget_fails_the_check(self):
        app = {"status": {"sync": {"status": "Synced"}, "health": {"status": "Healthy"}}}
        for used, fails in ((650_000_000, False), (750_000_000, True)):
            with (
                patch.object(workloads, "require_cluster"),
                patch.object(gitops, "application", return_value=app),
                patch.object(logs, "request_id", return_value=self.RID),
                patch.object(logs, "grafana_password", return_value="pw"),
                patch.object(logs, "find", return_value=[({}, "line")]),
                patch.object(logs, "memory", return_value=used),
                patch("builtins.print"),
            ):
                if fails:
                    with self.assertRaisesRegex(lab.LabError, "memory budget"):
                        logs.cmd_check()
                else:
                    self.assertEqual(logs.cmd_check(), 0)

    def test_the_check_needs_the_profile_on(self):
        with (
            patch.object(workloads, "require_cluster"),
            patch.object(gitops, "application", return_value=None),
            self.assertRaisesRegex(lab.LabError, "make lab-logs-on"),
        ):
            logs.cmd_check()


if __name__ == "__main__":
    unittest.main()
