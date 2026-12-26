"""make lab-experiment NAME=worker-memory (#683): the variants it sets and how it reads the
workers' memory reports. No cluster."""

import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_worker_memory as wm  # noqa: E402

MIB = 1 << 20


class VariantTests(unittest.TestCase):
    def test_the_variants_are_known_in_order_and_without_repeats(self):
        self.assertEqual(wm.variant_names("trim, default,trim,"), ["trim", "default"])
        with self.assertRaisesRegex(lab.LabError, "unknown variant jemalloc"):
            wm.variant_names("default,jemalloc")
        with self.assertRaisesRegex(lab.LabError, "no variant"):
            wm.variant_names(" , ")

    def test_each_variant_sets_its_settings_and_undoes_the_others(self):
        self.assertEqual(
            wm.set_env_args("default"), ["MALLOC_ARENA_MAX-", "WORKER_MALLOC_TRIM=false"]
        )
        self.assertEqual(wm.set_env_args("trim"), ["MALLOC_ARENA_MAX-", "WORKER_MALLOC_TRIM=true"])
        self.assertEqual(
            wm.set_env_args("arena2-trim"), ["MALLOC_ARENA_MAX=2", "WORKER_MALLOC_TRIM=true"]
        )
        self.assertEqual(wm.reset_env_args(), ["MALLOC_ARENA_MAX-", "WORKER_MALLOC_TRIM-"])

    def test_the_variants_are_the_soaks(self):
        root = SCRIPTS.parent
        sys.path.insert(0, str(root))
        from loadtest import worker_soak  # noqa: PLC0415

        self.assertEqual(set(wm.VARIANTS), set(worker_soak.VARIANTS))
        for name, settings in worker_soak.VARIANTS.items():
            lab_settings = {k: v for k, v in wm.VARIANTS[name].items() if v is not None}
            self.assertEqual(lab_settings, settings, name)


class SummaryTests(unittest.TestCase):
    def sample(self, t, role, pod, rss_mib, limit_mib=1024):
        return {
            "t": t, "role": role, "pod": pod, "rss": rss_mib * MIB,
            "limit": limit_mib * MIB,
        }  # fmt: skip

    def test_samples_fall_in_the_phase_that_had_started(self):
        marks = {"review": 100, "run": 200, "steady": 300}
        self.assertIsNone(wm.phase_of(99, marks))
        self.assertEqual(wm.phase_of(100, marks), "review")
        self.assertEqual(wm.phase_of(250, marks), "run")
        self.assertEqual(wm.phase_of(1000, marks), "steady")
        self.assertEqual(wm.phase_of(150, {"review": 100}), "review")

    def test_per_pod_peak_and_last_rss_per_phase(self):
        marks = {"review": 100, "run": 200, "steady": 300}
        samples = [
            self.sample(50, "coordinator", "worker-a", 999),  # before the review: left out
            self.sample(100, "coordinator", "worker-a", 120),
            self.sample(150, "coordinator", "worker-a", 140),
            self.sample(160, "pool", "billing-worker-b", 90, limit_mib=512),
            self.sample(210, "coordinator", "worker-a", 180),
            self.sample(260, "coordinator", "worker-a", 170),
            self.sample(310, "coordinator", "worker-a", 150),
            {**self.sample(320, "pool", "billing-worker-b", 95), "limit": 0},
        ]
        pods = wm.pod_summary(samples, marks)
        self.assertEqual(list(pods), ["coordinator worker-a", "pool billing-worker-b"])
        worker = pods["coordinator worker-a"]
        self.assertEqual(worker["limit_mib"], 1024.0)
        self.assertEqual(worker["review"], {"peak_mib": 140.0, "last_mib": 140.0})
        self.assertEqual(worker["run"], {"peak_mib": 180.0, "last_mib": 170.0})
        self.assertEqual(worker["steady"], {"peak_mib": 150.0, "last_mib": 150.0})
        pool = pods["pool billing-worker-b"]
        self.assertEqual(pool["limit_mib"], 512.0)  # a sample without a limit keeps it
        self.assertEqual(set(pool) - {"role", "pod", "limit_mib"}, {"review", "steady"})

    def test_the_report_has_a_table_per_variant_and_a_grafana_link(self):
        marks = {"review": 100, "run": 200, "steady": 300}
        report = {
            "started": "2026-12-20T20:00:00Z",
            "dump": "seed100k-lab-settled-20261219",
            "pool": 3,
            "steady_seconds": 1800,
            "environment": {"revision": "abc"},
            "variants": [
                {
                    "variant": "trim",
                    "environment": {"WORKER_MALLOC_TRIM": "true"},
                    "review_seconds": 60.0,
                    "run_seconds": 700.0,
                    "run_status": "completed",
                    "day": "2026-12-20",
                    "grafana": wm.grafana_link(100, 400),
                    "pods": wm.pod_summary(
                        [self.sample(310, "coordinator", "worker-a", 150)], marks
                    ),
                }
            ],
        }
        text = wm.markdown(report)
        self.assertIn("## trim", text)
        self.assertIn("| coordinator | worker-a | 1024.0 |  |  |  |  | 150.0 | 150.0 |", text)
        self.assertIn("/d/bss-lab-memory?from=100000&to=400000", text)


class MeasureTests(unittest.TestCase):
    def test_the_runs_duration_does_not_come_from_the_workers_pinned_clock(self):
        """#880: under measurement mode the run's started_at equals its finished_at."""
        now = [1000.0]

        def sleep(seconds):
            now[0] += seconds

        def psql(query):
            return [["2026-11-04"]] if "max(run_date)" in query else [["0.0", "9", "9", "1"]]

        state = {"id": "r", "attempt": 1, "members": 9, "ok": 9, "failed": 0, "done": 9}
        states = [None, *[state | {"status": "running"}] * 10, state | {"status": "completed"}]
        run = mock.Mock(event=lambda message: now[0])
        with (
            mock.patch.multiple(
                wm.ex,
                psql=psql,
                billing_run=mock.Mock(side_effect=states),
                catch_up=mock.Mock(return_value=(202, b"")),
                scale_pool=mock.Mock(),
                worker_settled=lambda: True,
            ),
            mock.patch.multiple(wm, set_env=mock.Mock(), memory_rows=lambda: []),
            mock.patch.object(wm.workloads, "cmd_restore"),
            mock.patch.object(wm.time, "time", lambda: now[0]),
            mock.patch.object(wm.time, "monotonic", lambda: now[0]),
            mock.patch.object(wm.time, "sleep", sleep),
        ):
            result = wm.measure(run, "default", "a-dump", 3, 0)
        self.assertEqual(result["run_status"], "completed")
        self.assertEqual(result["run_seconds"], 20.0)  # ten reads, 2 s apart


if __name__ == "__main__":
    unittest.main()
