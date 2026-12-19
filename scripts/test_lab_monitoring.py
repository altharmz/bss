"""The lab's monitoring (#779): the PrometheusRule generated from ops/monitoring/alerts.yml,
the rendered monitors and dashboard ConfigMap, the chart's values, and the result handling
of make lab-monitoring-check. No cluster; the rendered cases need kustomize (make
lab-tools, or one on PATH).
"""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402

ROOT = SCRIPTS.parent
ALERTS = ROOT / "ops" / "monitoring" / "alerts.yml"
SCRAPE = ROOT / "ops" / "monitoring" / "prometheus-scrape.example.yml"


def kustomize():
    try:
        return lab.tool("kustomize")
    except lab.LabError:
        return None


needs_kustomize = unittest.skipUnless(kustomize(), "needs kustomize (make lab-tools)")


class GeneratedTests(unittest.TestCase):
    def test_the_prometheus_rule_equals_the_rules_of_alerts_yml(self):
        committed = yaml.safe_load(monitoring.RULES.read_text())
        self.assertEqual(committed["kind"], "PrometheusRule")
        self.assertEqual(committed["apiVersion"], "monitoring.coreos.com/v1")
        self.assertEqual(committed["metadata"]["namespace"], "monitoring")
        self.assertEqual(committed["spec"]["groups"], yaml.safe_load(ALERTS.read_text())["groups"])

    def test_every_generated_file_is_current(self):
        self.assertEqual(monitoring.stale(), [], "run make lab-monitoring-generate")

    def test_a_changed_alert_makes_the_rule_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            alerts = Path(directory) / "alerts.yml"
            alerts.write_text(ALERTS.read_text().replace("for: 5m", "for: 6m", 1))
            files = monitoring.generated(alerts=alerts)
            self.assertEqual(monitoring.stale(files=files), ["deploy/k8s/monitoring/rules.yaml"])

    def test_a_hand_edit_of_a_dashboard_is_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            for name, content in monitoring.generated().items():
                (target / name).parent.mkdir(parents=True, exist_ok=True)
                (target / name).write_text(content)
            self.assertEqual(monitoring.stale(target), [])
            path = target / "dashboards" / "bss-api.json"
            path.write_text(path.read_text().replace("Requests per pod", "Requests"))
            self.assertEqual(
                monitoring.stale(target), ["deploy/k8s/monitoring/dashboards/bss-api.json"]
            )

    def test_the_overview_is_the_ops_dashboard_on_the_lab_data_source(self):
        ops = json.loads((ROOT / "ops" / "monitoring" / "grafana-dashboard.json").read_text())
        lab_copy = json.loads(monitoring.generated()["dashboards/bss-overview.json"])
        self.assertNotIn("__inputs", lab_copy)
        self.assertNotIn("${DS_", json.dumps(lab_copy))
        self.assertEqual(
            [p["targets"][0]["expr"] for p in lab_copy["panels"]],
            [p["targets"][0]["expr"] for p in ops["panels"]],
        )
        self.assertEqual(lab_copy["uid"], ops["uid"])


class DashboardTests(unittest.TestCase):
    def dashboards(self):
        return {
            name: json.loads(content)
            for name, content in monitoring.generated().items()
            if name.startswith("dashboards/")
        }

    def test_the_issue_s_dashboards_exist_with_unique_uids(self):
        dashboards = self.dashboards()
        self.assertEqual(
            {name.removeprefix("dashboards/") for name in dashboards},
            {
                *("bss-overview.json", "bss-api.json", "bss-billing.json"),
                *("bss-ingestion.json", "bss-memory.json", "bss-postgresql.json"),
            },
        )
        uids = [d["uid"] for d in dashboards.values()]
        self.assertEqual(len(uids), len(set(uids)))

    def test_every_panel_queries_the_provisioned_prometheus(self):
        values = yaml.safe_load(monitoring.VALUES.read_text())
        source = values["grafana"]["datasources"]["datasources.yaml"]["datasources"][0]
        self.assertEqual(source["uid"], monitoring.DATASOURCE["uid"])
        for name, content in self.dashboards().items():
            for item in content["panels"]:
                with self.subTest(dashboard=name, panel=item["title"]):
                    self.assertEqual(item["datasource"]["uid"], source["uid"])
                    self.assertTrue(item["targets"])
                    for target in item["targets"]:
                        self.assertEqual(target["datasource"]["uid"], source["uid"])
                        self.assertTrue(target["expr"].strip())

    def test_every_bss_series_is_one_the_app_or_mcp_defines(self):
        # tests/ops/test_monitoring_kit.py checks the ops files against the live registries;
        # these dashboards are not in the test container, so their names are checked
        # against the names the two metrics modules define
        defined = set()
        for module in ("app/metrics.py", "bss_mcp/metrics.py"):
            defined |= set(re.findall(r'"(bss_[a-z0-9_]+)"', (ROOT / module).read_text()))
        suffixes = ("", "_total", "_bucket", "_count", "_sum")
        for name, content in self.dashboards().items():
            for series in set(re.findall(r"\bbss_[a-z0-9_]+", json.dumps(content))):
                with self.subTest(dashboard=name, series=series):
                    self.assertTrue(
                        any(
                            series.removesuffix(s) in defined
                            for s in suffixes
                            if series.endswith(s)
                        ),
                        f"{series} is not defined in app/metrics.py or bss_mcp/metrics.py",
                    )

    def test_panels_do_not_overlap(self):
        for name, content in self.dashboards().items():
            cells = set()
            for item in content["panels"]:
                grid = item["gridPos"]
                area = {
                    (x, y)
                    for x in range(grid["x"], grid["x"] + grid["w"])
                    for y in range(grid["y"], grid["y"] + grid["h"])
                }
                with self.subTest(dashboard=name, panel=item["title"]):
                    self.assertFalse(cells & area)
                cells |= area


@needs_kustomize
class RenderedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = manifests.render(monitoring.MONITORING, kustomize())
        cls.local = manifests.render(manifests.LOCAL, kustomize())

    def find(self, kind, name):
        return manifests.find(self.docs, kind, name)

    def test_the_render_holds_the_monitors_the_rule_and_the_dashboards(self):
        self.assertEqual(
            sorted((d["kind"], d["metadata"]["name"]) for d in self.docs),
            [
                ("ConfigMap", "bss-dashboards"),
                ("Namespace", "monitoring"),
                ("PodMonitor", "bss-db"),
                ("PrometheusRule", "bss-alerts"),
                ("ServiceMonitor", "api"),
                ("ServiceMonitor", "mcp"),
            ],
        )

    def test_the_rendered_rule_is_the_generated_one(self):
        self.assertEqual(
            self.find("PrometheusRule", "bss-alerts")["spec"],
            monitoring.prometheus_rule(ALERTS.read_text())["spec"],
        )

    def test_the_service_monitors_scrape_with_the_token_under_the_ops_job_names(self):
        # the jobs the alert rules and the ops scrape example name
        jobs = {job["job_name"] for job in yaml.safe_load(SCRAPE.read_text())["scrape_configs"]}
        alerts = ALERTS.read_text()
        for name, job in (("api", "bss-app"), ("mcp", "bss-mcp")):
            with self.subTest(name):
                monitor = self.find("ServiceMonitor", name)
                self.assertEqual(monitor["metadata"]["namespace"], "bss")
                self.assertIn(job, jobs)
                self.assertIn(f'job="{job}"', alerts)
                (endpoint,) = monitor["spec"]["endpoints"]
                self.assertEqual(endpoint["path"], "/metrics")
                self.assertEqual(
                    endpoint["authorization"],
                    {
                        "type": "Bearer",
                        "credentials": {"name": "bss-app-secrets", "key": "BSS_METRICS_TOKEN"},
                    },
                )
                self.assertIn({"targetLabel": "job", "replacement": job}, endpoint["relabelings"])
                # the monitor selects the workload's Service and names one of its ports
                service = manifests.find(self.local, "Service", name)
                selector = monitor["spec"]["selector"]["matchLabels"]
                self.assertLessEqual(selector.items(), service["metadata"]["labels"].items())
                self.assertIn(endpoint["port"], {p["name"] for p in service["spec"]["ports"]})
                # the workload gets the same token as its BSS_METRICS_TOKEN
                container = manifests.find(self.local, "Deployment", name)["spec"]["template"][
                    "spec"
                ]["containers"][0]
                env = {e["name"]: e for e in container["env"]}
                self.assertEqual(
                    env["BSS_METRICS_TOKEN"]["valueFrom"]["secretKeyRef"],
                    {"name": "bss-app-secrets", "key": "BSS_METRICS_TOKEN"},
                )

    def test_the_pod_monitor_scrapes_the_database_instances(self):
        monitor = self.find("PodMonitor", "bss-db")
        self.assertEqual(monitor["metadata"]["namespace"], "bss")
        cluster = manifests.find(self.local, "Cluster", "bss-db")
        self.assertEqual(
            monitor["spec"]["selector"]["matchLabels"],
            {"cnpg.io/cluster": cluster["metadata"]["name"]},
        )
        (endpoint,) = monitor["spec"]["podMetricsEndpoints"]
        self.assertEqual(endpoint["port"], "metrics")  # CloudNativePG's exporter, 9187

    def test_the_policies_let_prometheus_reach_what_the_monitors_scrape(self):
        prometheus = manifests.Endpoint(
            monitoring.NAMESPACE, {"app.kubernetes.io/name": "prometheus"}
        )
        for component, port in (("api", 8080), ("mcp", 8080)):
            target = manifests.Endpoint(
                "bss", {"app.kubernetes.io/name": "bss", "app.kubernetes.io/component": component}
            )
            with self.subTest(component):
                self.assertTrue(manifests.network_allows(self.local, prometheus, target, port))
        database = manifests.Endpoint("bss", {"cnpg.io/cluster": "bss-db"})
        self.assertTrue(manifests.network_allows(self.local, prometheus, database, 9187))

    def test_the_dashboards_configmap_is_picked_up_by_grafana_s_sidecar(self):
        values = yaml.safe_load(monitoring.VALUES.read_text())["grafana"]["sidecar"]["dashboards"]
        config = self.find("ConfigMap", "bss-dashboards")
        self.assertEqual(config["metadata"]["namespace"], monitoring.NAMESPACE)
        self.assertEqual(config["metadata"]["labels"][values["label"]], values["labelValue"])
        self.assertEqual(config["metadata"]["annotations"][values["folderAnnotation"]], "bss")
        expected = {
            name.removeprefix("dashboards/"): content
            for name, content in monitoring.generated().items()
            if name.startswith("dashboards/")
        }
        self.assertEqual(config["data"], expected)

    def test_the_monitoring_namespace_is_privileged_for_the_node_exporters_only_there(self):
        labels = self.find("Namespace", "monitoring")["metadata"]["labels"]
        self.assertEqual(labels["pod-security.kubernetes.io/enforce"], "privileged")
        bss = manifests.find(self.local, "Namespace", "bss")["metadata"]["labels"]
        self.assertEqual(bss["pod-security.kubernetes.io/enforce"], "restricted")


class ValuesTests(unittest.TestCase):
    def setUp(self):
        self.values = yaml.safe_load(monitoring.VALUES.read_text())

    def test_the_stack_is_trimmed_to_the_issue_s_parts(self):
        self.assertEqual(self.values["fullnameOverride"], monitoring.RELEASE)
        self.assertFalse(self.values["alertmanager"]["enabled"])
        for part in ("kubeControllerManager", "kubeScheduler", "kubeProxy", "kubeEtcd"):
            self.assertFalse(self.values[part]["enabled"], part)
        spec = self.values["prometheus"]["prometheusSpec"]
        self.assertEqual(spec["retention"], "3d")
        for key in (
            "serviceMonitorSelectorNilUsesHelmValues",
            "podMonitorSelectorNilUsesHelmValues",
            "ruleSelectorNilUsesHelmValues",
        ):
            self.assertIs(spec[key], False, key)

    def test_no_default_rule_fires_only_because_alertmanager_is_off(self):
        # without Alertmanager this chart rule fires for as long as the lab runs
        disabled = self.values["defaultRules"].get("disabled", {})
        self.assertIs(disabled.get("PrometheusNotConnectedToAlertmanagers"), True)

    def test_grafana_s_password_comes_from_the_generated_secret_and_the_lab_host(self):
        grafana = self.values["grafana"]
        self.assertEqual(grafana["admin"]["existingSecret"], monitoring.GRAFANA_SECRET)
        self.assertNotIn("adminPassword", grafana)
        self.assertEqual(grafana["ingress"]["hosts"], ["grafana.lab.localhost"])
        self.assertIn("grafana.lab.localhost", monitoring.GRAFANA_URL)
        self.assertTrue(grafana["grafana.ini"]["plugins"]["preinstall_disabled"])

    def test_every_container_has_a_memory_limit_within_the_budget(self):
        limits = [
            self.values["prometheusOperator"]["resources"],
            self.values["prometheus"]["prometheusSpec"]["resources"],
            self.values["grafana"]["resources"],
            self.values["grafana"]["sidecar"]["resources"],
            self.values["kube-state-metrics"]["resources"],
        ]
        for resources in limits:
            self.assertIn("memory", resources["limits"])
        self.assertIn("memory", self.values["prometheus-node-exporter"]["resources"]["limits"])

    def test_the_generated_grafana_secret_is_random_and_never_in_git(self):
        first, second = monitoring.grafana_secret(), monitoring.grafana_secret()
        self.assertEqual(first["metadata"]["name"], monitoring.GRAFANA_SECRET)
        self.assertNotEqual(
            first["stringData"]["admin-password"], second["stringData"]["admin-password"]
        )
        self.assertGreaterEqual(len(first["stringData"]["admin-password"]), 32)
        for path in monitoring.MONITORING.rglob("*"):
            if path.is_file():
                self.assertNotIn("admin-password:", path.read_text(), path)


class ChartImageTests(unittest.TestCase):
    RENDER = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: operator}
spec:
  template:
    spec:
      containers:
        - name: operator
          image: quay.io/op:v1@sha256:%(d)s
          args: ["--prometheus-config-reloader=quay.io/reloader:v1%(reloader)s"]
---
apiVersion: monitoring.coreos.com/v1
kind: Prometheus
metadata: {name: kps}
spec:
  image: quay.io/prometheus:v3@sha256:%(d)s
"""

    def render(self, reloader):
        return self.RENDER % {"d": "a" * 64, "reloader": reloader}

    def test_every_image_including_the_reloader_is_found(self):
        images = monitoring.chart_images(self.render(f"@sha256:{'a' * 64}"))
        self.assertEqual(len(images), 3)
        self.assertEqual(monitoring.unpinned(images), [])

    def test_an_image_by_tag_is_reported(self):
        images = monitoring.chart_images(self.render(""))
        self.assertEqual(monitoring.unpinned(images), ["quay.io/reloader:v1"])


class CheckTests(unittest.TestCase):
    def target(self, job, health="up", error=""):
        return {
            "labels": {"job": job, "instance": f"{job}:1"},
            "health": health,
            "lastError": error,
        }

    def test_every_target_up_with_the_bss_jobs_passes(self):
        targets = [self.target(job) for job in (*monitoring.BSS_JOBS, "kubelet")]
        self.assertEqual(monitoring.target_findings(targets), [])

    def test_a_down_target_and_a_missing_job_are_reported(self):
        targets = [self.target("bss-app"), self.target("bss-mcp", "down", "connection refused")]
        self.assertEqual(
            monitoring.target_findings(targets),
            ["no target for job bss-db", "bss-mcp bss-mcp:1: connection refused"],
        )

    def test_the_loaded_rules_must_be_exactly_alerts_yml(self):
        names = [
            r["alert"] for g in yaml.safe_load(ALERTS.read_text())["groups"] for r in g["rules"]
        ]
        loaded = [
            {"name": "bss", "rules": [{"name": n, "type": "alerting"} for n in names]},
            {"name": "other", "rules": [{"name": "Watchdog", "type": "alerting"}]},
        ]
        self.assertEqual(monitoring.rule_findings(loaded, ALERTS.read_text()), [])
        loaded[0]["rules"] = loaded[0]["rules"][1:] + [{"name": "Extra", "type": "alerting"}]
        self.assertEqual(
            monitoring.rule_findings(loaded, ALERTS.read_text()),
            [f"alert {names[0]} is not loaded", "alert Extra is loaded but not in alerts.yml"],
        )

    def test_kubectl_top_memory_is_summed(self):
        top = "kps-grafana-x   29m   272Mi\nprometheus-0   37m   1Gi\nnode   1m   512Ki\n"
        self.assertEqual(monitoring.memory_bytes(top), 272 * 1024**2 + 1024**3 + 512 * 1024)

    def test_every_dashboard_query_is_listed(self):
        queries = list(monitoring.dashboard_queries())
        self.assertIn(
            ("bss-memory.json", "Monitoring stack against its budget"),
            {(name, title) for name, title, _ in queries},
        )
        self.assertEqual(
            len(queries),
            sum(
                len(p["targets"])
                for name, content in monitoring.generated().items()
                if name.startswith("dashboards/")
                for p in json.loads(content)["panels"]
            ),
        )


if __name__ == "__main__":
    unittest.main()
