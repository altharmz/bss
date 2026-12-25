#!/usr/bin/env python3
"""scripts/nightly.py: the last passing full run, and the search for the breaking commit."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import nightly

LOG = """....F..
=========================== short test summary info ============================
FAILED tests/worker/test_memory.py::test_rows[a-1] - AssertionError: left
FAILED tests/worker/test_memory.py::test_rows[b-2] - AssertionError: left
ERROR tests/tmf/test_x.py::TestX::test_y - RuntimeError
ERROR tests/ops/test_broken.py
2 failed, 4064 passed, 2 errors in 604.79s
"""


class CulpritTests(unittest.TestCase):
    def find(self, commits, results, tests=("tests/a.py::test_a",)):
        """The line for `commits`, and the commits run; `results` names what each gives."""
        ran = []

        def outcome(commit):
            ran.append(commit)
            return results[commit]

        return nightly.culprit(list(tests), "base", list(commits), outcome), ran

    def test_the_failed_tests_come_from_the_summary_without_parameters(self):
        self.assertEqual(
            nightly.failing(LOG),
            [
                "tests/ops/test_broken.py",
                "tests/tmf/test_x.py::TestX::test_y",
                "tests/worker/test_memory.py::test_rows",
            ],
        )
        self.assertEqual(nightly.failing("4064 passed in 604.79s\n"), [])

    def test_every_position_of_the_breaking_commit_is_found(self):
        for count in range(1, 9):
            commits = [f"c{n}" for n in range(count)]
            for bad in range(count):
                with self.subTest(count=count, bad=bad):
                    results = {"base": "passed"} | {
                        commit: "failed" if n >= bad else "passed"
                        for n, commit in enumerate(commits)
                    }
                    line, ran = self.find(commits, results)
                    self.assertIn(f"First failing commit: c{bad}.", line)
                    self.assertLessEqual(len(ran), 2 + 3)

    def test_a_test_that_passes_again_is_flaky_and_blames_no_commit(self):
        line, ran = self.find(["c0", "c1"], {"c1": "passed"})
        self.assertIn("flaky", line)
        self.assertEqual(ran, ["c1"])

    def test_a_test_that_fails_on_the_passing_commit_blames_the_environment(self):
        line, _ = self.find(["c0", "c1"], {"c1": "failed", "base": "failed"})
        self.assertIn("environment or the date", line)
        self.assertNotIn("First failing", line)

    def test_a_run_without_a_result_names_no_commit(self):
        for results in (
            {"c2": "unknown"},
            {"c2": "failed", "base": "unknown"},
            {"c2": "failed", "base": "passed", "c1": "unknown"},
        ):
            with self.subTest(results=results):
                line, _ = self.find(["c0", "c1", "c2"], results)
                self.assertIn("The search stopped", line)
                self.assertNotIn("First failing", line)

    def test_nothing_to_search(self):
        self.assertIn("No backend test failed", self.find(["c0"], {}, tests=())[0])
        self.assertIn("No commit was merged", self.find([], {})[0])

    def test_a_long_list_is_cut(self):
        tests = [f"tests/a.py::test_{n}" for n in range(25)]
        self.assertIn("and 5 more", self.find([], {}, tests=tests)[0])


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        selectors = subprocess.run(
            ["git", "rev-parse", "--local-env-vars"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        environment = {k: v for k, v in os.environ.items() if k not in selectors}
        self.enterContext(patch.dict(os.environ, environment, clear=True))
        nightly.git(self.root, "init", "-q", "-b", "master")
        # make test-files fails, naming the tests it got, once the app is "broken"
        (self.root / "Makefile").write_text(
            "test-files:\n"
            "\t@grep -q broken app.py && echo 'FAILED $(TESTS) - x' && exit 1 || true\n"
        )
        (self.root / "tests").mkdir()
        self.commits = [self.commit("one")]
        (self.root / "tests/test_a.py").write_text("def test_a():\n    pass\n")
        for text in ("two", "broken", "broken again"):
            self.commits.append(self.commit(text))

    def commit(self, text):
        (self.root / "app.py").write_text(text + "\n")
        nightly.git(self.root, "add", "-A")
        identity = ("-c", "user.name=t", "-c", "user.email=t@t")
        nightly.git(self.root, *identity, "commit", "-qm", text)
        return nightly.git(self.root, "rev-parse", "HEAD")

    def search(self, passed):
        log = self.root / "run.log"
        log.write_text("FAILED tests/test_a.py::test_a[1] - x\n")
        output = io.StringIO()
        with (
            patch.object(nightly, "last_passed", return_value=passed),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            return nightly.search(self.root, log), output.getvalue()

    def test_the_breaking_commit_is_found_in_a_repository(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            code, output = self.search({"headSha": self.commits[0]})
        self.assertEqual(code, 0)
        self.assertEqual(
            output,
            f"Failed: `tests/test_a.py::test_a`. First failing commit: {self.commits[2]}.\n",
        )

    def test_it_never_resets_a_checkout_outside_ci(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": ""}):
            code, output = self.search({"headSha": self.commits[0]})
        self.assertEqual((code, output), (2, ""))
        self.assertEqual(nightly.git(self.root, "rev-parse", "HEAD"), self.commits[-1])

    def test_only_tests_a_commit_has_are_run(self):
        tests = ["tests/test_a.py::test_a", "tests/test_a.py::test_new", "tests/test_b.py"]
        self.assertEqual(nightly.present(self.root, tests), ["tests/test_a.py::test_a"])

    def test_status_names_the_commits_no_full_run_passed_on(self):
        nightly.git(self.root, "remote", "add", "origin", str(self.root))
        passed = {"headSha": self.commits[1], "createdAt": "2026-12-25T07:52:40Z", "url": "u"}
        for issue, expected in ((814, "master is red, see #814"), (None, "no open failure issue")):
            output = io.StringIO()
            with (
                patch.object(nightly, "last_passed", return_value=passed),
                patch.object(nightly.task_pr, "nightly_issue", return_value=issue),
                contextlib.redirect_stdout(output),
            ):
                nightly.status(self.root)
            self.assertIn(f"last passed on {self.commits[1][:8]}", output.getvalue())
            self.assertIn("2 commits on master not covered", output.getvalue())
            self.assertRegex(output.getvalue(), r"(?m)^  [0-9a-f]{7,} broken again")
            self.assertIn(expected, output.getvalue())


if __name__ == "__main__":
    unittest.main()
