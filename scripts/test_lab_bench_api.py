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


if __name__ == "__main__":
    unittest.main()
