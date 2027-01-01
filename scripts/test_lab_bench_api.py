"""make lab-bench-api (#791): how it reads kubectl top and docker stats into components,
the CPU and memory statistics it reports, and its checks. No cluster."""

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_bench_api as api  # noqa: E402

TOP = """\
bss            api-6d9f7c9b8-abcde                 250m   310Mi
bss            api-6d9f7c9b8-fghij                 150m   290Mi
bss            billing-worker-7c8d9-xyz12          5m     120Mi
bss            worker-5b6c7d8e9-qwert              12m    200Mi
bss            bss-db-1                            400m   1Gi
bss            mcp-6f7g8h9-asdfg                   3m     80Mi
kube-system    traefik-5d6e7f8g9-zxcvb             90m    60Mi
kube-system    svclb-traefik-abc12-def34           0m     512Ki
kube-system    coredns-7b8c9d-poiuy                4m     20Mi
monitoring     prometheus-kps-prometheus-0         120m   700Mi
"""


class ComponentTests(unittest.TestCase):
    def test_pods_count_towards_their_component(self):
        self.assertEqual(api.component_of("bss", "billing-worker-7c8d9-xyz12"), "billing-worker")
        self.assertEqual(api.component_of("bss", "worker-5b6c7d8e9-qwert"), "worker")
        self.assertEqual(api.component_of("bss", "bss-db-1"), "db")
        self.assertEqual(api.component_of("kube-system", "svclb-traefik-abc"), "ingress")
        self.assertEqual(api.component_of("kube-system", "coredns-1"), "platform: kube-system")
        self.assertEqual(api.component_of("bss", "something-else"), "bss (other)")

    def test_kubectl_top_units_as_docker_stats_counts_them(self):
        self.assertEqual(api.cpu_percent("250m"), 25.0)
        self.assertEqual(api.cpu_percent("2"), 200.0)
        self.assertEqual(api.memory_mb("1Gi"), 1024.0)
        self.assertEqual(api.memory_mb("512Ki"), 0.5)
        self.assertEqual(api.memory_mb("310Mi"), 310.0)

    def test_top_is_summed_per_component(self):
        found = api.top_components(TOP)
        self.assertEqual(found["api"], {"cpu": 40.0, "mem_mb": 600.0})
        self.assertEqual(found["db"], {"cpu": 40.0, "mem_mb": 1024.0})
        self.assertEqual(found["ingress"], {"cpu": 9.0, "mem_mb": 60.5})
        self.assertEqual(found["platform: monitoring"], {"cpu": 12.0, "mem_mb": 700.0})
        self.assertNotIn("bss (other)", found)


class StatisticsTests(unittest.TestCase):
    def test_series_stats_as_the_load_test_stack_reports_them(self):
        samples = [{"cpu": c, "mem_mb": m} for c, m in [(10, 100), (30, 100), (20, 110), (40, 110)]]
        self.assertEqual(
            api.series_stats(samples),
            {"cpu_avg": 25.0, "cpu_max": 40, "mem_avg_mb": 105.0, "mem_max_mb": 110,
             "mem_growth": 0.1},
        )  # fmt: skip
        self.assertIsNone(api.series_stats([]))

    def test_component_stats_only_from_the_window(self):
        rows = [
            {"t": 1, "components": {"api": {"cpu": 10.0, "mem_mb": 100.0}}},
            {"t": 2, "error": "kubectl top failed"},
            {"t": 3, "components": {"api": {"cpu": 30.0, "mem_mb": 100.0}}},
            {"t": 9, "components": {"api": {"cpu": 99.0, "mem_mb": 999.0}}},
        ]
        found = api.component_stats(api.window(rows, 1, 5))
        self.assertEqual(found["api"]["cpu_avg"], 20.0)
        self.assertEqual(found["api"]["mem_max_mb"], 100.0)


class CheckTests(unittest.TestCase):
    def summary(self, failed_rate=0.0, dropped=0):
        return {
            "metrics": {
                "http_reqs": {"values": {"count": 1000}},
                "http_req_failed": {"values": {"rate": failed_rate}},
                "dropped_iterations": {"values": {"count": dropped}},
            }
        }

    def test_a_run_passes_with_every_group_on_target_and_reconciled(self):
        groups = {g: {"pass": True} for g in api.compose_run.GROUPS}
        checks = api.checks_of(self.summary(), groups, [])
        self.assertTrue(all(v for v in checks.values() if isinstance(v, bool)))
        self.assertEqual(checks["requests"], 1000)

    def test_a_reconciliation_failure_or_a_missed_target_fails_it(self):
        groups = {g: {"pass": g != "write"} for g in api.compose_run.GROUPS}
        checks = api.checks_of(self.summary(dropped=3), groups, ["line_tax passes"])
        self.assertFalse(checks["every group meets the targets"])
        self.assertFalse(checks["no dropped iterations"])
        self.assertFalse(checks["reconciles"])


def pod(name, count, uid="u1", namespace="bss", container="postgres", ended=None):
    status = {"name": container, "restartCount": count}
    if ended:
        status["lastState"] = {"terminated": ended}
    return {
        "metadata": {"namespace": namespace, "name": name, "uid": uid},
        "status": {"containerStatuses": [status]},
    }


class RestartTests(unittest.TestCase):
    """The report lists the container restarts during the load (#899)."""

    KILLED = {"reason": "Error", "exitCode": 137, "finishedAt": "2026-12-27T02:45:00Z"}

    def between(self, before, after):
        return api.restarts_between(
            api.container_restarts({"items": before}), api.container_restarts({"items": after})
        )

    def test_only_the_restarts_since_the_start_count(self):
        found = self.between(
            [pod("bss-db-1", 5), pod("web-1", 2, container="web")],
            [pod("bss-db-1", 7, ended=self.KILLED), pod("web-1", 2, container="web")],
        )
        self.assertEqual(
            found,
            [{"namespace": "bss", "pod": "bss-db-1", "container": "postgres", "restarts": 2,
              "reason": "Error", "exit_code": 137, "last_ended": "2026-12-27T02:45:00Z"}],
        )  # fmt: skip

    def test_a_pod_created_or_replaced_meanwhile_counts_from_zero(self):
        found = self.between([pod("bss-db-1", 5)], [pod("bss-db-1", 1, uid="u2"), pod("api-1", 0)])
        self.assertEqual([(r["pod"], r["restarts"]) for r in found], [("bss-db-1", 1)])

    def test_a_pod_without_container_statuses_is_no_error(self):
        pending = {"metadata": {"namespace": "bss", "name": "api-2", "uid": "u"}, "status": {}}
        self.assertEqual(self.between([], [pending]), [])

    def test_a_node_container_that_started_again(self):
        before = {"server-0": "t1", "agent-0": "t1"}
        self.assertEqual(api.nodes_restarted(before, before), [])
        self.assertEqual(
            api.nodes_restarted(before, {"server-0": "t2", "agent-0": "t1"}), ["server-0"]
        )

    def test_the_report_names_them(self):
        rows = self.between([pod("bss-db-1", 0)], [pod("bss-db-1", 2, ended=self.KILLED)])
        text = "\n".join(api.restarts_markdown({"containers": rows, "nodes": ["server-0"]}))
        self.assertIn("bss/bss-db-1 (postgres): 2, the last Error (exit code 137)", text)
        self.assertIn("node container server-0", text)
        none = api.restarts_markdown({"containers": [], "nodes": []})
        self.assertIn("Container restarts during the load: none.", none)
        self.assertIn("unknown (timeout)", api.restarts_markdown({"error": "timeout"})[1])
        self.assertEqual(api.restarts_markdown(None), [])  # a report from before


class ReplicasTests(unittest.TestCase):
    """REPLICAS= (#826): the api held at N pods, or left to its autoscaler, and the scale
    the report records for make bench-summary BY=replicas."""

    SPEC = {"minReplicas": 2, "maxReplicas": 5}

    def test_the_setting_is_a_pod_count_or_hpa(self):
        self.assertIsNone(api.replicas_setting(""))
        self.assertIsNone(api.replicas_setting(None))
        self.assertEqual(api.replicas_setting(" 3 "), 3)
        self.assertEqual(api.replicas_setting("HPA"), "hpa")
        for wrong in ("0", "-1", "two", "1.5"):
            with self.assertRaises(api.lab.LabError):
                api.replicas_setting(wrong)

    def test_the_autoscaler_is_held_at_n_or_at_its_maximum(self):
        self.assertEqual(api.hpa_hold(self.SPEC, None), {"spec": {"minReplicas": 5}})
        self.assertEqual(api.hpa_hold(self.SPEC, 1), {"spec": {"minReplicas": 1, "maxReplicas": 1}})
        self.assertEqual(  # above the autoscaler's maximum, too
            api.hpa_hold(self.SPEC, 7), {"spec": {"minReplicas": 7, "maxReplicas": 7}}
        )
        self.assertIsNone(api.hpa_hold(self.SPEC, "hpa"))

    def test_pods_are_counted_per_component(self):
        counts = api.pod_counts(TOP)
        self.assertEqual(counts["api"], 2)
        self.assertEqual(counts["ingress"], 2)
        self.assertEqual(counts["db"], 1)

    def test_the_scale_records_the_pods(self):
        rows = [{"t": 1, "pods": {"api": 3}}, {"t": 2, "pods": {"api": 3}}]
        self.assertEqual(
            api.scale_of(self.SPEC, 3, rows),
            {"replicas": 3, "autoscaler": "held", "api_pods_min": 3, "api_pods_max": 3},
        )
        self.assertEqual(api.scale_of(self.SPEC, None, [])["replicas"], 5)
        free = [{"t": 1, "pods": {"api": 2}}, {"t": 2, "pods": {"api": 5}}, {"t": 3}]
        self.assertEqual(
            api.scale_of(self.SPEC, "hpa", free),
            {"autoscaler": "free", "min": 2, "max": 5, "api_pods_min": 2, "api_pods_max": 5},
        )

    def test_a_sample_kubectl_top_did_not_answer_is_no_pod_count(self):
        rows = [{"t": 1, "pods": {"api": 4, "db": 1}}, {"t": 2, "pods": {}}]
        self.assertEqual(api.scale_of(self.SPEC, 4, rows)["api_pods_min"], 4)

    def test_the_report_line_names_the_pods(self):
        self.assertEqual(api.api_line({"scale": {"replicas": 2}}), "api held at 2 pods")
        self.assertEqual(api.api_line({"api_replicas": 5}), "api held at 5 pods")  # before #826
        self.assertEqual(
            api.api_line({"scale": {"autoscaler": "free", "min": 2, "max": 5,
                                    "api_pods_min": 2, "api_pods_max": 4}}),
            "api left to its autoscaler (2 to 5 pods, ran 2 to 4)",
        )  # fmt: skip

    def test_bench_summary_by_replicas_gives_the_efficiency(self):
        from loadtest import summary

        runs = [
            {"platform": "lab", "dataset": "100k", "run": f"r{n}", "manifest": "m",
             "revision": "abc", "start_state": "s", "pass": True, "reconciled": True,
             "throughput": tput, "answered": tput, "steps": {}, "work": None,
             "error_rate": 0.0, "window": None, "groups": {},
             "whole_run": {"pass": True, "error_rate": 0.0}, "components": {},
             "platform_total": None, "idle": None,
             "scale": api.scale_of(self.SPEC, n, [{"pods": {"api": n}}])}
            for n, tput in ((1, 50.0), (2, 90.0), (4, 160.0))
        ]  # fmt: skip
        found = summary.summarize(runs, by="replicas")
        self.assertEqual(found["efficiency"]["lab 100k"], {"1": 1.0, "2": 0.9, "4": 0.8})


class StepTests(unittest.TestCase):
    """A stress run's load steps and its traces (#938)."""

    def test_step_is_whole_minutes(self):
        self.assertEqual(api.step_minutes(""), 10)
        self.assertEqual(api.step_minutes("4m"), 4)
        for text in ("4", "90s", "0m", "1.5m", "4m; x"):
            with self.assertRaises(lab.LabError):
                api.step_minutes(text)

    def test_the_windows_are_counted_back_from_the_end(self):
        windows = api.step_windows(10_000, 4)
        self.assertEqual(list(windows), ["1", "2", "3", "5"])
        self.assertEqual(windows["5"], (9805, 9955))
        self.assertEqual(windows["1"], (9805 - 3 * 270, 9955 - 3 * 270))

    def test_the_report_says_where_the_time_went(self):
        part = {"mean_ms": 5.0, "share": 0.25}
        row = {"requests": 9, "p50": 20.0, "p95": 40.0, "statements": 3.0, "statement_ms": 1.5,
               "wait": part, "sql": part, "other": {"mean_ms": 10.0, "share": 0.5}}  # fmt: skip
        text = "\n".join(api.traces_markdown({"2": row, "5": None}))
        self.assertIn(
            "| 2 | 9 | 20.0 | 40.0 | 5.0 ms, 25% | 5.0 ms, 25% | 10.0 ms, 50% | 3.0 | 1.5 |", text
        )
        self.assertIn("| 5 | 0 |", text)
        self.assertEqual(api.traces_markdown(None), [])
        self.assertIn("not read (gone)", api.traces_markdown({"error": "gone"})[1])


if __name__ == "__main__":
    unittest.main()
