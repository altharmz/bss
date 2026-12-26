"""make lab-bench-scale (#862): the counts it takes, which daily run it times, what its
reports record for make bench-summary, and one count end to end with the cluster stubbed."""

import contextlib
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_bench_scale as scale  # noqa: E402
import lab_experiment as ex  # noqa: E402

BILLING, REVIEW = ex.SCALE, ex.REVIEW_SCALE


class ChoiceTests(unittest.TestCase):
    def test_the_counts_and_keda(self):
        self.assertEqual(scale.worker_counts(BILLING, "", 5), [1, 2, 4, "keda"])
        self.assertEqual(scale.worker_counts(BILLING, "keda 1", 5), ["keda", 1])
        self.assertEqual(scale.worker_counts(REVIEW, None, 5), [1, 2, 4])
        for name, text in ((REVIEW, "1 keda"), (BILLING, "6"), (BILLING, "0"), (BILLING, "x")):
            with self.subTest(text), self.assertRaisesRegex(lab.LabError, "WORKERS="):
                scale.worker_counts(name, text, 5)

    def test_the_run_timed_is_the_dates_own_or_the_catch_up_of_a_gap(self):
        day = date(2026, 12, 22)
        self.assertEqual(scale.run_to_time(date(2026, 12, 21), day), (day, True))
        self.assertEqual(scale.run_to_time(date(2026, 11, 4), day), (date(2026, 11, 5), False))
        # billed already, or two dates in one wake-up: no single run to time
        for latest in (date(2026, 12, 22), date(2026, 12, 20), None):
            with self.subTest(latest), self.assertRaises(lab.LabError):
                scale.run_to_time(latest, day)

    def test_a_pool_left_to_keda_records_no_count(self):
        rows = [{"pods": {"billing-worker": n}} for n in (0, 3, 4, 1)]
        self.assertEqual(scale.scale_of(2, rows), {"workers": 2, "autoscaler": "held"})
        self.assertEqual(
            scale.scale_of("keda", rows), {"autoscaler": "free", "billing_workers_max": 4}
        )


class CountTests(unittest.TestCase):
    def measured(self, name, work, facts, first=None, after=None):
        """one_count with the cluster stubbed: its report and what it did, in order."""
        did = []

        def note(what, value=None):
            def call(*args, **kwargs):
                did.append((what, *args))
                return value

            return call

        start = {"checks": [{"name": "line_tax", "status": "fail", "violations": 5}]}
        with contextlib.ExitStack() as stack:
            out = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            manifest_dir = out / "bench-lab-10k-1"
            manifest_dir.mkdir()
            (manifest_dir / "reconcile-start.json").write_text(json.dumps(start))
            day = None if name == REVIEW else date(2026, 11, 5)
            measured = ((0.0, 100.0), work, facts, day)
            for owner, attribute, value in (
                (ex, "OUT", out),
                (scale.manifests, "find", lambda *a: {"spec": {"replicas": 2}}),
                (scale.lab_bench, "cmd_prepare", lambda held: did.append(("prepare", held))),
                (
                    scale.lab_bench,
                    "saved_state",
                    lambda: {"manifest": str(manifest_dir / "manifest.json")},
                ),
                (scale.api, "node_containers", lambda: ["n"]),
                (scale.api, "pin_nodes", note("pin", {"n": ""})),
                (scale.api, "unpin_nodes", note("unpin")),
                (scale.api.Sampler, "start", lambda self: None),
                (ex, "scale_pool", note("pool")),
                (ex, "release_pool", note("release")),
                (scale, "set_clock", note("clock")),
                (scale, "time_billing", note("measure", measured)),
                (scale, "time_review", note("measure", measured)),
                (ex, "reconcile", note("reconcile", after or start)),
                (ex, "leaked", lambda *a: []),
            ):
                stack.enter_context(patch.object(owner, attribute, value))
            stack.enter_context(patch("builtins.print"))
            report, found = scale.one_count(name, 4, first, [])
            written = json.loads((found["reconcile"].parent / "report.json").read_text())
        self.assertEqual(written["throughput"], report["throughput"])
        return report, [d[0] for d in did], did

    WORK = {"what": "Daily run", "count": 1000, "seconds": 50.0}
    FACTS = {"status": "completed", "accounts failed": 0}

    def test_a_count_starts_from_its_own_prepare_with_the_worker_held(self):
        report, order, did = self.measured(BILLING, self.WORK, self.FACTS)
        self.assertEqual(
            order, ["prepare", "pin", "pool", "measure", "reconcile", "unpin", "release"]
        )
        self.assertEqual(did[0], ("prepare", ("worker",)))
        self.assertEqual(did[2], ("pool", 3))  # the coordinator and three billing workers
        self.assertTrue(report["pass"])
        self.assertEqual(report["throughput"], 20.0)
        self.assertEqual(report["scale"]["workers"], 4)

    def test_a_failed_account_or_a_new_violation_fails_the_count(self):
        report, _, _ = self.measured(BILLING, self.WORK, {**self.FACTS, "accounts failed": 1})
        self.assertFalse(report["pass"])
        worse = {"checks": [{"name": "line_tax", "status": "fail", "violations": 6}]}
        report, _, _ = self.measured(BILLING, self.WORK, self.FACTS, after=worse)
        self.assertFalse(report["checks"]["reconciles"])
        self.assertFalse(report["pass"])

    def test_the_billing_digest_must_be_the_first_counts(self):
        after = {"checks": [{"name": "billing_digest", "status": "fail", "violations": 1}]}
        first = {"reconcile": Path("first.json"), "digest": None}
        report, _, did = self.measured(BILLING, self.WORK, self.FACTS, first, after)
        self.assertFalse(report["checks"]["digest equals the first count's"])
        self.assertIn(Path("first.json"), next(d for d in did if d[0] == "reconcile"))

    def test_the_review_runs_on_a_running_clock_and_compares_its_outcome(self):
        digest = {part: [1, "a"] for part in ex.REVIEW_OUTCOME}
        facts = {"review digest": {**digest, "messages": [7, "x"]}}
        first = {"reconcile": Path("first.json"), "digest": {**digest, "messages": [9, "y"]}}
        report, order, did = self.measured(REVIEW, self.WORK, facts, first)
        self.assertEqual(
            [d for d in did if d[0] == "clock"], [("clock", "running"), ("clock", None)]
        )
        self.assertLess(order.index("clock"), order.index("measure"))
        self.assertTrue(report["pass"])  # the messages follow the wall clock (#783)
        first["digest"]["products"] = [2, "b"]
        report, _, _ = self.measured(REVIEW, self.WORK, facts, first)
        self.assertFalse(report["pass"])


if __name__ == "__main__":
    unittest.main()
