"""The optional traces profile on the lab (#937, K-13): the Application traces, Grafana's Tempo
data source and bss's tracing component in the rendered app-of-apps only while the root's
`traces` value is on, the Tempo chart rendered with the lab's values (one pod, its image by
digest, the restricted profile, 24 hours kept, OTLP over HTTP alone), and make lab-traces-on,
-off and -check against a fake cluster and Grafana. No cluster; the rendered cases need helm
(make lab-tools, or one on PATH) and fetch the pinned chart into the lab-tools cache.
"""

import copy
import json
import subprocess
import sys
import unittest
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
import lab_manifests as manifests  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402
import lab_traces as traces  # noqa: E402
import test_lab_logs as shared  # noqa: E402

ROOT = SCRIPTS.parent
COMPONENT = "../../k8s/components/tracing"


def apps(**profiles):
    """The app-of-apps rendered with profiles: {name: Application}."""
    args = gitops.apps_template(
        lab.tool("helm"), images={"bss": shared.BSS, "web": shared.WEB}, **profiles
    )
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == "Application"}


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.off, cls.on = apps(), apps(traces=True)

    def test_off_by_default_nothing_of_the_profile_is_rendered(self):
        values = yaml.safe_load((gitops.APPS / "values.yaml").read_text())
        self.assertIs(values["traces"], False)
        self.assertNotIn(traces.APP, self.off)
        for word in ("tempo", "tracing", "traces"):
            self.assertNotIn(word, json.dumps(self.off).lower())

    def test_on_adds_tempo_the_data_source_and_the_component_to_bss(self):
        self.assertEqual(set(self.on) - set(self.off), {traces.APP})
        stack = self.on["kube-prometheus-stack"]["spec"]["sources"][0]["helm"]["valueFiles"]
        self.assertEqual(stack[-1], "$values/deploy/k8s/traces/grafana-values.yaml")
        self.assertEqual(self.on["bss"]["spec"]["source"]["kustomize"]["components"], [COMPONENT])
        # bss-database holds bss's NetworkPolicies, the component's with them, and gets nothing else
        database = copy.deepcopy(self.on["bss-database"])
        self.assertEqual(database["spec"]["source"].pop("kustomize"), {"components": [COMPONENT]})
        self.assertEqual(database, self.off["bss-database"])
        for name, app in self.off.items():
            if name not in ("kube-prometheus-stack", "bss", "bss-database"):
                self.assertEqual(self.on[name], app, name)

    def test_beside_measurement_mode_and_the_logs_profile(self):
        args = gitops.apps_template(
            lab.tool("helm"),
            images={"bss": shared.BSS, "web": shared.WEB},
            logs=True,
            traces=True,
        )
        result = subprocess.run(  # noqa: S603 - the pinned helm
            [*args, "--set", "loadtest=true"], capture_output=True, text=True, check=True
        )
        docs = {d["metadata"]["name"]: d for d in yaml.safe_load_all(result.stdout) if d}
        self.assertEqual(
            docs["bss"]["spec"]["source"]["kustomize"]["components"],
            ["../../k8s/components/loadtest", COMPONENT],
        )
        stack = docs["kube-prometheus-stack"]["spec"]["sources"][0]["helm"]["valueFiles"]
        self.assertEqual([Path(f).parent.name for f in stack], ["monitoring", "logs", "traces"])

    def test_the_pinned_chart_its_values_and_the_policies_into_traces(self):
        app = self.on[traces.APP]
        tempo, values, policy = app["spec"]["sources"]
        (platform,) = gitops.TRACES_PLATFORM
        self.assertEqual(platform.tool, traces.TEMPO_CHART)
        self.assertEqual(tempo["repoURL"], platform.repository)
        self.assertEqual(
            (tempo["chart"], tempo["targetRevision"]), ("tempo", platform.tool.version)
        )
        self.assertEqual(tempo["helm"]["releaseName"], platform.release)
        self.assertEqual(
            tempo["helm"]["valueFiles"], ["$values/deploy/k8s/traces/tempo-values.yaml"]
        )
        self.assertEqual(values["ref"], "values")
        self.assertEqual(ROOT / policy["path"], traces.POLICY)
        self.assertEqual(app["spec"]["destination"]["namespace"], traces.NAMESPACE)
        self.assertEqual(app["metadata"]["finalizers"], ["resources-finalizer.argocd.argoproj.io"])
        labels = app["spec"]["syncPolicy"]["managedNamespaceMetadata"]["labels"]
        self.assertEqual(set(labels.values()), {"restricted"})
        self.assertIn(traces.TEMPO_CHART, checks.CHARTS)

    def test_a_share_is_patched_over_the_components_in_every_role(self):
        """What Argo CD does with the Application's source: the component, then the patches."""
        source = apps(traces=True, sample="0.25")["bss"]["spec"]["source"]["kustomize"]
        self.assertNotIn("patches", self.on["bss"]["spec"]["source"]["kustomize"])
        kustomize = lab.tool("kustomize")
        for patches, share in ((None, "0.1"), (source["patches"], "0.25")):
            docs = render(patches, kustomize)
            for name in ("api", "worker", "billing-worker", "mcp"):
                spec = manifests.find(docs, "Deployment", name)["spec"]["template"]["spec"]
                env = {e["name"]: e.get("value") for e in spec["containers"][0]["env"]}
                self.assertEqual(env["BSS_TRACING_SAMPLE"], share, name)
                self.assertEqual(
                    env["BSS_TRACING_URL"],
                    f"http://{traces.TEMPO_RELEASE}.{traces.NAMESPACE}.svc.cluster.local:4318"
                    "/v1/traces",
                )
                self.assertIn(
                    "BSS_SERVICE_SECRET" if name in ("api", "mcp") else "DATABASE_URL", env
                )
            web = manifests.find(docs, "Deployment", "web")
            self.assertNotIn("TRACING", json.dumps(web))


def render(patches, kustomize):
    import os
    import tempfile

    with tempfile.TemporaryDirectory(prefix="bss-test-traces-") as directory:
        root = Path(directory)
        document = {
            "apiVersion": "kustomize.config.k8s.io/v1beta1",
            "kind": "Kustomization",
            "resources": [os.path.relpath(ROOT / "deploy" / "argocd" / "bss", root)],
            "components": [os.path.relpath(manifests.TRACING, root)],
            **({"patches": patches} if patches else {}),
        }
        (root / "kustomization.yaml").write_text(yaml.safe_dump(document))
        return manifests.render(root, kustomize)


class TempoChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(shared.logs, "NAMESPACE", traces.NAMESPACE):
            cls.docs = shared.chart(traces.TEMPO_CHART, traces.TEMPO_VALUES, traces.TEMPO_RELEASE)
        cls.tempo = shared.find(cls.docs, "StatefulSet", "tempo")
        cls.config = yaml.safe_load(
            next(d["data"]["tempo.yaml"] for d in cls.docs if "tempo.yaml" in d.get("data", {}))
        )

    def test_one_pod_by_digest_that_the_restricted_profile_admits(self):
        kinds = [d["metadata"]["name"] for d in self.docs if d["kind"] in shared.WORKLOADS]
        self.assertEqual(kinds, ["tempo"])
        images = monitoring.chart_images(yaml.safe_dump_all(self.docs))
        self.assertTrue(images)
        self.assertEqual(monitoring.unpinned(images), [])
        spec = shared.pod_spec(self.tempo)
        self.assertEqual(shared.restricted_findings("tempo", spec), [])
        self.assertFalse(spec["automountServiceAccountToken"])

    def test_otlp_over_http_alone_kept_for_24_hours_and_no_reports(self):
        self.assertEqual(
            self.config["distributor"]["receivers"],
            {"otlp": {"protocols": {"http": {"endpoint": "0.0.0.0:4318"}}}},
        )
        for part in (
            self.config["backend_worker"]["compaction"],
            self.config["backend_scheduler"]["provider"]["compaction"]["compaction"],
        ):
            self.assertEqual(part["block_retention"], "24h")
        self.assertFalse(self.config["usage_report"]["reporting_enabled"])
        retention = self.tempo["spec"]["persistentVolumeClaimRetentionPolicy"]
        self.assertEqual(retention["whenDeleted"], "Delete")

    def test_an_overload_costs_spans_and_not_tempo(self):
        """#948: unbounded, or merging its blocks, Tempo outgrows its container."""
        defaults = self.config["overrides"]["defaults"]
        ingestion = defaults["ingestion"]
        self.assertLessEqual(ingestion["rate_limit_bytes"], 1_000_000)
        self.assertLessEqual(ingestion["burst_size_bytes"], 2_000_000)
        scheduled = self.config["backend_scheduler"]["provider"]["compaction"]["compaction"]
        self.assertEqual(scheduled["max_compaction_objects"], 1)
        # this switch would keep every block for ever: it stops their deletion too
        self.assertNotIn("compaction", defaults)

    def test_grafana_asks_the_service_where_it_is(self):
        service = shared.find(self.docs, "Service", "tempo")
        self.assertIn(3200, [p["port"] for p in service["spec"]["ports"]])
        self.assertIn(4318, [p["port"] for p in service["spec"]["ports"]])
        files = yaml.safe_load(traces.GRAFANA_VALUES.read_text())["grafana"]["datasources"]
        (source,) = files["traces.yaml"]["datasources"]
        self.assertEqual(source["uid"], traces.DATASOURCE)
        self.assertEqual(source["url"], "http://tempo.traces:3200/")
        # Helm merges the map of files: a file of the same name would replace the others
        for other in (monitoring.VALUES, logs.GRAFANA_VALUES):
            self.assertNotIn(
                "traces.yaml", yaml.safe_load(other.read_text())["grafana"]["datasources"]
            )


class SettingTests(unittest.TestCase):
    def test_traces_and_sample(self):
        for value, expected in (("1", True), ("off", False), ("", None)):
            self.assertIs(traces.wanted({"TRACES": value}), expected)
        for value in ("", "0", "1", "0.1", ".5", "1.0", "0.025"):
            self.assertEqual(traces.sample({"SAMPLE": value}), value)
        for value in ("2", "10%", "-1", "1.5", "0.1; x", "nan"):
            with self.assertRaises(lab.LabError):
                traces.sample({"SAMPLE": value})
        with self.assertRaises(lab.LabError):
            traces.wanted({"TRACES": "maybe"})

    def test_the_root_application_keeps_and_clears_it(self):
        images = {"bss": shared.BSS, "web": shared.WEB}
        with patch.object(gitops, "app_images", lambda found: found):
            root = gitops.root_application("master", images, traces=(True, "0.5"))
            self.assertEqual(traces.setting(root), (True, "0.5"))
            self.assertEqual(traces.setting(gitops.root_application("master", images)), (False, ""))
        values = traces.root_patch(False, "0.5")["spec"]["source"]["helm"]["valuesObject"]
        self.assertEqual(values, {"traces": False, "tracesSample": ""})
        self.assertEqual(traces.setting(None), (False, ""))


def trace(*parts):
    """An OTLP JSON answer of (service, name, id, parent, attributes)."""
    return {
        "trace": {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [{"key": "service.name", "value": {"stringValue": service}}]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "spanId": span,
                                    "name": name,
                                    **({"parentSpanId": parent} if parent else {}),
                                    "attributes": [
                                        {"key": k, "value": {"stringValue": v}}
                                        for k, v in given.items()
                                    ],
                                }
                            ]
                        }
                    ],
                }
                for service, name, span, parent, given in parts
            ]
        }
    }


TOOL = ("bss-mcp", "tool list_customers", "a", None, {})
REQUEST = ("bss-api", "GET /customer", "b", "a", {})
SQL = ("bss-api", "SELECT", "c", "b", {"db.query.text": "SELECT 1"})


class Clock:
    now = 1000.0

    def time(self):
        return self.now

    monotonic = time

    def sleep(self, seconds):
        self.now += seconds


class CheckTests(unittest.TestCase):
    def test_the_chain_is_tool_request_statement(self):
        found = traces.spans(trace(SQL, REQUEST, TOOL))
        self.assertEqual([s["name"] for s in traces.chain(found)], [TOOL[1], REQUEST[1], SQL[1]])
        wait = ("bss-api", "db.pool.wait", "c", "b", {})
        for parts in ((REQUEST, SQL), (TOOL, REQUEST), (TOOL, SQL), (TOOL, REQUEST, wait)):
            self.assertIsNone(traces.chain(traces.spans(trace(*parts))), parts)

    def find(self, answers, status=200):
        """traces.find against Tempo's `answers`: {number of calls made: its trace}."""
        made, clock = [], Clock()

        def call(number):
            made.append(number)
            return status

        def get(path):
            ready = [t for n, t in answers.items() if len(made) >= n]
            if path.startswith("/api/search"):
                self.assertIn("tool+list_customers", path)
                return {"traces": [{"traceID": "t"}] if ready else None}
            self.assertEqual(path, "/api/v2/traces/t")
            return ready[-1]

        return traces.find(call, get, clock), clock

    def test_it_calls_until_one_was_sampled(self):
        (calls, _, parts), _ = self.find({15: trace(TOOL, REQUEST, SQL)})
        self.assertEqual((calls, parts[2]["name"]), (20, "SELECT"))

    def test_without_a_whole_trace_it_fails(self):
        for answers in ({}, {1: trace(TOOL)}):
            with self.assertRaisesRegex(lab.LabError, "no whole trace"):
                self.find(answers)

    def test_the_spans_tempo_refused_are_read_from_its_counters(self):
        text = (
            "# TYPE tempo_discarded_spans_total counter\n"
            'tempo_discarded_spans_total{reason="rate_limited",tenant="single-tenant"} 1.5e+06\n'
            'tempo_discarded_spans_total{reason="live_traces_exceeded",tenant="a"} 0\n'
            'tempo_distributor_spans_received_total{tenant="single-tenant"} 9\n'
        )
        self.assertEqual(traces.refused(text), {"rate_limited": 1_500_000})
        self.assertEqual(traces.refused(""), {})

    def test_a_refused_call_fails_at_once(self):
        with self.assertRaisesRegex(lab.LabError, "answered 401"):
            self.find({}, status=401)


def span(name, parent, ms, **given):
    service = "bss-api"
    return {
        "service": service, "name": name, "id": name, "parent": parent, "ms": ms,
        "attributes": given,
    }  # fmt: skip


class TimeTests(unittest.TestCase):
    """Where a request's time went (#938)."""

    FOUND = (
        span("GET /a", None, 100.0, **{"http.route": "/a"}),
        span("db.pool.wait", "GET /a", 10.0),
        span("SELECT", "GET /a", 25.0, **{"db.query.text": "SELECT 1"}),
        span("UPDATE", "GET /a", 15.0, **{"db.query.text": "UPDATE x"}),
        span("SELECT", "another", 999.0, **{"db.query.text": "SELECT 2"}),
    )

    def test_a_request_is_its_wait_its_sql_and_the_rest(self):
        (row,) = traces.breakdown(list(self.FOUND))
        self.assertEqual(
            row,
            {"route": "GET /a", "total": 100.0, "wait": 10.0, "sql": 40.0, "statements": 2,
             "other": 50.0},
        )  # fmt: skip

    def test_the_shares_are_of_the_whole_time(self):
        rows = traces.breakdown(list(self.FOUND))
        shares = traces.time_shares([*rows, {**rows[0], "total": 300.0, "other": 250.0}])
        self.assertEqual((shares["requests"], shares["p50"]), (2, 200.0))
        self.assertEqual(shares["sql"], {"mean_ms": 40.0, "share": 0.2})
        self.assertEqual(shares["other"], {"mean_ms": 150.0, "share": 0.75})
        self.assertEqual((shares["statements"], shares["statement_ms"]), (2.0, 20.0))
        self.assertIsNone(traces.time_shares([]))

    def test_a_window_is_asked_for_in_parts_and_a_trace_counts_once(self):
        asked = []

        def get(path):
            asked.append(path)
            if path.startswith("/api/search"):
                return {"traces": [{"traceID": "t"}]}
            request = ("bss-api", "GET /a", "a", None, {"http.route": "/a"})
            return trace(request)

        rows = traces.requests_between(1000, 1600, get, limit=60)
        searches = [p for p in asked if p.startswith("/api/search")]
        self.assertEqual(len(searches), traces.SLICES)
        self.assertIn("start=1000&end=1100&limit=10", searches[0])
        self.assertIn("start=1500&end=1600&limit=10", searches[-1])
        self.assertEqual(len(rows), 1)

    def test_the_share_of_a_root_application(self):
        def root(**values):
            return {"spec": {"source": {"helm": {"valuesObject": values}}}}

        self.assertEqual(traces.share(root()), 0.0)
        self.assertEqual(traces.share(root(traces=True, tracesSample="")), 0.1)
        self.assertEqual(traces.share(root(traces=True, tracesSample="1")), 1.0)
        self.assertEqual(traces.share(root(traces=False, tracesSample="1")), 0.0)


class OffTests(unittest.TestCase):
    def test_what_still_sends_is_left_over(self):
        def deployment(name, env):
            spec = {"containers": [{"name": name, "env": env}]}
            return {"metadata": {"name": name}, "spec": {"template": {"spec": spec}}}

        listed = {
            "items": [
                deployment("api", [{"name": "BSS_TRACING_URL", "value": "http://tempo"}]),
                deployment("web", []),
                deployment("mcp", [{"name": "BSS_TRACING_URL", "value": ""}]),
            ]
        }

        def kubectl(*args, check=True):
            if "deployments" in args:
                return SimpleNamespace(returncode=0, stdout=json.dumps(listed))
            return SimpleNamespace(returncode=1, stdout="")

        with (
            patch.object(traces, "kubectl", kubectl),
            patch.object(gitops, "application", lambda name: None),
        ):
            self.assertEqual(traces.leftovers(), ["bss/api still sends spans"])
            listed["items"] = listed["items"][1:]
            self.assertEqual(traces.leftovers(), [])

    def test_a_paused_lab_or_one_without_argo_cd_is_refused(self):
        for root in (None, {"spec": {"syncPolicy": {}}}):
            with (
                patch.object(gitops, "application", lambda name, root=root: root),
                self.assertRaises(lab.LabError),
            ):
                traces.require_gitops("make lab-traces-on")


if __name__ == "__main__":
    unittest.main()
