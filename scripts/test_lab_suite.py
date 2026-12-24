"""make lab-experiments (#790): the nine experiments in one unattended run, each from the
controlled start state. No cluster: the prepare, the experiments and the release are
replaced, and their order, references and reports checked."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_experiment as ex  # noqa: E402
import lab_suite as suite  # noqa: E402


class PlanTests(unittest.TestCase):
    def test_the_nine_with_the_reference_before_the_first_that_needs_it(self):
        names = suite.plan("", None)
        self.assertEqual(len(suite.SUITE), 9)
        self.assertEqual([n for n in names if n != suite.REFERENCE], list(suite.SUITE))
        self.assertEqual(names.index(suite.REFERENCE), names.index("worker-failover") - 1)
        for name in ex.RELIABILITY + ("pod-kill", "drain", "worker-failover"):
            self.assertIn(name, ex.EXPERIMENTS)
        self.assertEqual(suite.SUITE[-1], ex.AUTOSCALE)

    def test_an_expected_report_replaces_the_reference_run(self):
        self.assertNotIn(suite.REFERENCE, suite.plan("", "loadtest/out/x/reconcile-after.json"))

    def test_only_keeps_the_suite_s_order_and_refuses_other_names(self):
        self.assertEqual(suite.plan("db-outage pod-kill", None), ["pod-kill", "db-outage"])
        self.assertEqual(
            suite.plan("billing-autoscale", None), [suite.REFERENCE, "billing-autoscale"]
        )
        with self.assertRaisesRegex(lab.LabError, "ONLY="):
            suite.plan("pod-kill autoscale", None)

    def test_grafana_links_cover_the_window(self):
        links = suite.grafana_links("db-outage", 100.0, 200.5)
        self.assertEqual(set(links), {"api", "postgresql"})
        self.assertIn("/d/bss-lab-api?from=100000&to=200500", links["api"])
        self.assertIn("billing", suite.grafana_links("worker-failover", 0, 1))


class RunTests(unittest.TestCase):
    def run_suite(self, fails=(), errors=()):
        """cmd_suite with everything on the cluster replaced: (calls, exit, suite.json)."""
        calls = []
        out = Path(self.directory.name)

        def prepare():
            calls.append(("prepare", os.environ.get("SETTLED")))
            manifest = out / f"bench-{len(calls)}" / "manifest.json"
            manifest.parent.mkdir()
            manifest.write_text(json.dumps({"start": {"sha256": "f" * 64}}))
            state["manifest"] = str(manifest)

        def experiment(name):
            calls.append(("experiment", name, os.environ.get("EXPECT")))
            if name in errors:
                raise lab.LabError("the database has no primary")
            directory = out / f"lab-{name}-20261222T10000{len(calls)}"
            directory.mkdir()
            (directory / "report.json").write_text(json.dumps({"summary": f"{name} ran"}))
            (directory / "reconcile-after.json").write_text("{}")
            return 1 if name in fails else 0

        state = {}
        env = {"DATASET": "100k", "DATE": "2026-12-20", "ONLY": "", "EXPECT": ""}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(suite.ex, "OUT", out),
            mock.patch.object(suite.lab, "ROOT", out),
            mock.patch.object(suite.lab_bench, "cmd_prepare", side_effect=prepare),
            mock.patch.object(suite.lab_bench, "saved_state", side_effect=lambda: state),
            mock.patch.object(
                suite.lab_bench, "cmd_release", side_effect=lambda: calls.append(("release",))
            ),
            mock.patch.object(suite, "run_one", side_effect=experiment),
            mock.patch("builtins.print"),
        ):
            code = suite.cmd_suite()
        [report] = out.glob("lab-experiments-*/suite.json")
        return calls, code, json.loads(report.read_text())

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def test_every_experiment_starts_from_a_prepare_and_the_suite_ends_released(self):
        calls, code, report = self.run_suite()
        self.assertEqual(code, 0)
        kinds = [c[0] for c in calls]
        self.assertEqual(kinds, ["prepare", "experiment"] * 10 + ["release"])
        ran = [c[1] for c in calls if c[0] == "experiment"]
        self.assertEqual(ran, suite.plan("", None))
        self.assertTrue(report["pass"])
        self.assertEqual(len(report["rows"]), 10)
        self.assertEqual(report["rows"][0]["start_state"], "f" * 16)

    def test_every_copy_is_from_the_template_settled_on_the_date(self):
        """#824: from the plain template each copy's first wake-up took two hours."""
        calls, _, _ = self.run_suite()
        self.assertEqual({c[1] for c in calls if c[0] == "prepare"}, {"1"})

    def test_the_reference_s_reconciliation_is_the_expected_digest(self):
        calls, _, _ = self.run_suite()
        expects = {c[1]: c[2] for c in calls if c[0] == "experiment"}
        reference = expects["worker-failover"]
        self.assertTrue(reference.endswith("reconcile-after.json"))
        self.assertIn(f"lab-{suite.REFERENCE}-", reference)
        self.assertEqual(expects["billing-autoscale"], reference)
        self.assertIsNone(expects["pod-kill"])  # only the two that compare a digest

    def test_a_failed_or_broken_experiment_does_not_stop_the_suite(self):
        calls, code, report = self.run_suite(fails=("drain",), errors=("node-stop",))
        self.assertEqual(code, 1)
        self.assertEqual(calls[-1], ("release",))
        rows = {r["experiment"]: r for r in report["rows"]}
        self.assertEqual(len(rows), 10)
        self.assertFalse(rows["drain"]["pass"])
        self.assertEqual(rows["node-stop"]["summary"], "error: the database has no primary")
        self.assertTrue(rows["rollout"]["pass"])
        self.assertFalse(report["pass"])

    def test_the_suite_needs_a_dataset_and_a_date(self):
        with mock.patch.dict(os.environ, {"DATASET": "", "DATE": "2026-12-20"}):
            with self.assertRaisesRegex(lab.LabError, "DATASET="):
                suite.cmd_suite()

    def test_the_markdown_has_a_row_per_experiment(self):
        _, _, report = self.run_suite(fails=("drain",))
        text = suite.suite_markdown(report)
        self.assertIn("Verdict: **FAIL**: 8 of 9 experiments passed", text)
        self.assertIn("| worker-baseline (reference) | pass |", text)
        self.assertIn("| drain | FAIL |", text)


if __name__ == "__main__":
    unittest.main()
